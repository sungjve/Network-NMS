#!/usr/bin/env python3
"""Generate the five Network NMS Grafana dashboards (provisioning JSON) from inventory.csv, the synthetic inventory
and topology-links.csv (2026-11-20).

  1 전체 현황 (nms-overview)   2 장비 상세 (nms-device)   3 로그·진단 (nms-logs)
  4 인터페이스 트래픽 (nms-traffic)   5 사건 이력 (nms-incidents)

Output: config/grafana/provisioning/dashboards/nms-*.json (Grafana's file provider reloads them; no manual dashboard).
Run again after inventory / topology changes; tests check the committed files equal the generated ones.

Data: Loki (uid network-loki) and InfluxDB Flux (uid network-influxdb), time zone Asia/Seoul.
Variable environment = network | synthetic:
  Loki raw logs     {source_kind="$environment"}           (virtualization never matches)
  Loki history      {source_kind="incident_summary", environment="$environment"}   (scripts/incident_summary.py)
  InfluxDB bucket   network-snmp | nms_synthetic             (chosen inside each Flux query)
Missing data stays visible as missing: panels set noValue texts, bps series drop counter_invalid (int64 max),
counter_suspect (exact 2^32 steps) and counter resets and insert gaps instead of zeros.
"""

import argparse
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "config/grafana/provisioning/dashboards"
LOKI = {"type": "loki", "uid": "network-loki"}
INFLUX = {"type": "influxdb", "uid": "network-influxdb"}
ROLES = ["core", "access", "wan", "firewall", "server-sw"]
INT64_MAX = 2**63 - 1
HIGH_WORD = 2**32
TAGS = ["nms"]

BUCKET = 'bucket = if "${environment}" == "synthetic" then "nms_synthetic" else "network-snmp"\n'
RAW = '{source_kind="$environment"}'
RAW_DEV = '{source_kind="$environment", device=~"$device"}'
HIST = 'source_kind="incident_summary", environment="$environment"'
EVENT_RE = r'%(?P<event>[A-Z][A-Z0-9_]*-[0-7]-[A-Z0-9_]+)'


# ---------------------------------------------------------------- inputs

def read_csv(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def devices(path: Path) -> dict:
    """device -> role for source_kind=network rows (one entry per device even with several IPs)."""
    out = {}
    for row in read_csv(path):
        if row.get("source_kind") == "network" and row.get("device"):
            out.setdefault(row["device"], row.get("role") or "")
    return out


def nxos_devices(path: Path) -> list[str]:
    """network devices with os=nxos: their ifHC*Octets grow in whole 2^32 steps (see octets_to_bps)."""
    return sorted({row["device"] for row in read_csv(path)
                   if row.get("source_kind") == "network" and row.get("os") == "nxos" and row.get("device")})


def if_names(port: str) -> list[str]:
    """Topology short names and the SNMP ifName forms they may appear as (E1/4 -> Ethernet1/4, Po11 -> port-channel11)."""
    names = [port]
    if m := re.fullmatch(r"[eE](\d.*)", port):
        names += [f"Ethernet{m.group(1)}", f"Eth{m.group(1)}"]
    if m := re.fullmatch(r"[Pp]o(\d+)", port):
        names += [f"port-channel{m.group(1)}", f"Port-channel{m.group(1)}"]
    return names


def bundle_members(path: Path) -> dict:
    """"device|ifName" -> bundle, for members and the Port-channel itself."""
    out = {}
    for row in read_csv(path):
        if not row.get("bundle"):
            continue
        for device, port in ((row["a_device"], row["a_if"]), (row["b_device"], row["b_if"])):
            if device and port:
                for name in if_names(port) + if_names(row["bundle"]):
                    out[f"{device}|{name}"] = row["bundle"]
    return dict(sorted(out.items()))


# ---------------------------------------------------------------- topology map (2026-11-26, WhaTap-style overview)

ROLE_RANK = {"isp": 0, "wan": 1, "firewall": 2, "core": 3, "server-sw": 4, "access": 4, "nms": 5}
ROLE_TITLE = {"isp": "ISP", "wan": "WAN", "firewall": "Firewall", "core": "Core", "server-sw": "Server SW", "access": "Access",
              "nms": "NMS 서버"}
NMS_NODE = {"id": "NMS", "ip": "192.168.255.254"}  # this server, SRV1 E1/7 (topology-links.csv, 2026-11-28 in-band)


def asa_aliases(path: Path) -> dict:
    """(device, canonical port) -> [nameif ...] from config/interface-aliases.csv (ASA SNMP ifName is the nameif)."""
    out = {}
    if not path.exists():
        return out
    for row in read_csv(path):
        m = re.fullmatch(r"GigabitEthernet(\d+/\d+)", row.get("interface", ""))
        if m:
            out.setdefault((row["device"], f"Gi{m.group(1)}"), []).append(row["alias"])
        elif re.fullmatch(r"Ethernet\d+", row.get("interface", "")):  # ASA one-number port (FO Ethernet4, 2026-11-28)
            out.setdefault((row["device"], row["interface"]), []).append(row["alias"])
    return out


def snmp_port_names(device: str, port: str, aliases: dict) -> list[str]:
    """Every SNMP ifName a topology port may appear as (IOS Et0/0, NX-OS Ethernet1/4, ASA nameif)."""
    names = if_names(port)
    if m := re.fullmatch(r"[eE](\d+/\d+)", port):
        names += [f"Et{m.group(1)}", f"Ethernet{m.group(1)}"]
    names += aliases.get((device, port), [])
    return sorted(set(names))


def topology_map(inventory: Path, topology: Path, aliases_path: Path) -> tuple[list, list, dict]:
    """(nodes, edges, endpoint map) for the node graph: one node per device (+ ISPs), one edge per device pair.

    Edges go from the upper layer to the lower one (ISP -> WAN -> ASA -> core -> access / server) so the layered layout
    draws the network top-down. The endpoint map ("device|ifName" -> edge id) joins SNMP ifOperStatus to edges.
    """
    roles = {row["device"]: row.get("role") or "unknown" for row in read_csv(inventory)
             if row.get("source_kind") == "network" and row.get("device") and row.get("role")}
    ips = {row["device"]: row["source_ip"] for row in read_csv(inventory) if row.get("device") in roles}
    aliases = asa_aliases(aliases_path)
    pairs, ends = {}, {}
    for row in read_csv(topology):
        a, b = row["a_device"], row["b_device"]
        if row["link_role"] == "vpc_peer_keepalive" or not a or not b:
            continue
        for d in (a, b):
            if d not in roles and d.startswith("ISP"):
                roles[d] = "isp"
            if d not in roles and d == NMS_NODE["id"]:
                roles[d] = "nms"
        if a not in roles or b not in roles:
            continue
        ra, rb = ROLE_RANK.get(roles[a], 9), ROLE_RANK.get(roles[b], 9)
        src, dst = (a, b) if (ra, a) <= (rb, b) else (b, a)
        edge = pairs.setdefault(f"{src}~{dst}", {"id": f"{src}~{dst}", "source": src, "target": dst, "links": 0, "bundle": set(), "ports": []})
        edge["links"] += 1
        ports = {a: row["a_if"], b: row["b_if"]}
        edge["ports"].append(f"{ports[src]}↔{ports[dst]}")
        if row["bundle"] and row["bundle"] != "unknown":
            edge["bundle"].add(row["bundle"])
        for device, port in ((a, row["a_if"]), (b, row["b_if"])):
            if roles.get(device) not in {"isp", "nms"} and port and port != "unknown":
                for name in snmp_port_names(device, port, aliases):
                    ends[f"{device}|{name}"] = edge["id"]
    ips.setdefault(NMS_NODE["id"], NMS_NODE["ip"])
    nodes = [{"id": d, "title": d, "subtitle": ROLE_TITLE.get(r, r), "ip": ips.get(d, "외부"), "rank": ROLE_RANK.get(r, 9)}
             for d, r in sorted(roles.items(), key=lambda kv: (ROLE_RANK.get(kv[1], 9), kv[0]))]
    edges = [{"id": e["id"], "source": e["source"], "target": e["target"],
              "label": "/".join(sorted(e["bundle"])) or f"{e['links']} link" + ("s" if e["links"] > 1 else ""),
              "ports": e["ports"]}
             for e in sorted(pairs.values(), key=lambda e: e["id"])]
    return nodes, edges, dict(sorted(ends.items()))


# Syslog severity digit (%FAC-<0..7>-MNEMONIC) -> Grafana log level, so log panels get WhaTap-style colour bars.
LEVEL = ('| regexp `%(?P<code>[A-Z][A-Z0-9_]*-(?P<sev>[0-7])-[A-Z0-9_]+)` | label_format level=`'
         # 2026-11-26: ASA ACL deny is policy, not a fault -> its own lower level "deny" whatever its severity digit
         '{{ if and (hasPrefix "ASA-" .code) (or (hasSuffix "-106014" .code) (hasSuffix "-106023" .code) (hasSuffix "-106100" .code)) }}deny'
         '{{ else if or (eq .sev "0") (eq .sev "1") (eq .sev "2") }}critical'
         '{{ else if eq .sev "3" }}error{{ else if eq .sev "4" }}warning{{ else if or (eq .sev "5") (eq .sev "6") }}info'
         '{{ else if eq .sev "7" }}debug{{ else }}unknown{{ end }}`'
         # Grafana colours a level it does not know by Loki's detected_level (deny showed ERROR): keep them equal
         ' | label_format detected_level=`{{ .level }}`')
# device + message from "%FAC-SEV-..." on (drops the RFC5424 receive header) for narrow log panels
SHORT = ('| line_format `{{ .device }}  {{ regexReplaceAll "^.*(%[A-Z][A-Z0-9_]*-[0-7]-)" __line__ "${1}" }}`')
NOISE = '!~ "ASA-4-711004|CDP-4-DUPLEX_MISMATCH|CDP-4-NATIVE_VLAN_MISMATCH"'  # repeating, not actionable


def role_count_query(nodes: list) -> str:
    """Per role: devices answering SNMP / devices (WhaTap "Device Count")."""
    rows = [{"device": n["id"], "role": n["subtitle"], "rank": n["rank"]} for n in nodes
            if n["ip"] != "외부" and n["id"] != NMS_NODE["id"]]  # the NMS server is drawn but not polled
    return ('import "array"\nimport "join"\n' + BUCKET
            + f"inv = array.from(rows: {flux_rows(rows)})\n"
            + 'polled = from(bucket: bucket)\n  |> range(start: -15m)\n'
            + '  |> filter(fn: (r) => r._measurement == "snmp_system" and r._field == "sysUpTime")\n'
            + '  |> group(columns: ["device"])\n  |> last()\n  |> group()\n'
            + '  |> map(fn: (r) => ({device: r.device, age: float(v: int(v: now()) - int(v: r._time)) / 1000000000.0}))\n'
            + 'polledAny = union(tables: [polled, array.from(rows: [{device: "", age: -1.0}])])\n'
            + 'join.left(left: inv, right: polledAny, on: (l, r) => l.device == r.device,\n'
            + '  as: (l, r) => ({role: l.role, rank: l.rank, up: if exists r.age and r.age >= 0.0 and r.age <= 120.0 then 1 else 0}))\n'
            + '  |> group(columns: ["role", "rank"])\n'
            + '  |> reduce(identity: {up: 0, total: 0}, fn: (r, accumulator) => ({up: accumulator.up + r.up, total: accumulator.total + 1}))\n'
            + '  |> map(fn: (r) => ({r with _value: string(v: r.up) + " / " + string(v: r.total), down: r.total - r.up}))\n'
            + '  |> group()\n  |> sort(columns: ["rank"])\n  |> keep(columns: ["role", "_value", "down"])\n')


def iface_summary_query() -> str:
    """One row: interfaces / link up / link down (admin up) / admin down, from the last admin/oper status."""
    return (snmp_from(["ifAdminStatus", "ifOperStatus"], interfaces=False)
            + '  |> group(columns: ["ifName", "_field"])\n  |> last()\n  |> group()\n'
            + '  |> pivot(rowKey: ["ifName"], columnKey: ["_field"], valueColumn: "_value")\n'
            + '  |> filter(fn: (r) => exists r.ifAdminStatus and exists r.ifOperStatus)\n'
            + '  |> map(fn: (r) => ({k: "x", total: 1, up: if r.ifOperStatus == 1 then 1 else 0,\n'
            + '       down: if r.ifAdminStatus == 1 and r.ifOperStatus != 1 then 1 else 0, admin: if r.ifAdminStatus == 2 then 1 else 0}))\n'
            + '  |> group(columns: ["k"])\n'
            + '  |> reduce(identity: {total: 0, up: 0, down: 0, admin: 0}, fn: (r, accumulator) => ({total: accumulator.total + r.total,\n'
            + '       up: accumulator.up + r.up, down: accumulator.down + r.down, admin: accumulator.admin + r.admin}))\n'
            + '  |> group()\n  |> keep(columns: ["total", "up", "down", "admin"])\n')


PHYSICAL = r'^(Et|Eth|Ethernet|Gi|GigabitEthernet)[0-9]'


def health_tiles_query() -> str:
    """One series per device: seconds since the last SNMP answer (-1 = no data) -> coloured tiles."""
    return (BUCKET + 'from(bucket: bucket)\n  |> range(start: -24h)\n'
            + '  |> filter(fn: (r) => r._measurement == "snmp_system" and r._field == "sysUpTime")\n'
            + '  |> group(columns: ["device"])\n  |> last()\n'
            + '  |> map(fn: (r) => ({_time: r._time, device: r.device, _value: float(v: int(v: now()) - int(v: r._time)) / 1000000000.0}))\n'
            + '  |> group(columns: ["device"])\n')


# Node graph topology (2026-11-26: back from the canvas at the user's request — clicking a line tells which link it is).
# Grafana 13.2 node graph takes fixed node positions from the node frame fields "fixedx" / "fixedy" (all rows filled;
# found in the 13.2 bundle, not in the docs we had). The positions follow the PNET drawing: rows top-down by role, access
# switches on the left of the bottom row, server switches on the right. Without them "layered" only runs left -> right.
# The panel opens centred on (0, 0) at scale 1, so the drawing is centred on the origin and sized for an 18x24 panel.
GRAPH_ROW_Y = {"isp": -330, "wan": -195, "firewall": -60, "core": 75, "access": 265, "server-sw": 265, "nms": 370}
GRAPH_SPAN = {"access": (-560, 180), "server-sw": (360, 560), "nms": (460, 460)}  # NMS server under SRV1 (E1/7)  # x range per row; other rows centred around 0
GRAPH_PAIR_GAP = 520  # x distance of the two devices of an upper row (ISP / WAN / ASA / core pairs)
# 2026-11-26 user request: the site name in the empty space left of ISP1, as a node with a 1-px circle (title only)
SITE_LABEL = {"id": "site", "title": "라파 대구 계명대", "x": -560.0, "y": -330.0}


def graph_positions(nodes: list) -> dict:
    """device -> (x, y) for the node graph, like the PNET drawing."""
    role_of = {"ISP": "isp", "WAN": "wan", "Firewall": "firewall", "Core": "core", "Access": "access", "Server SW": "server-sw",
               "NMS 서버": "nms"}
    rows = {}
    for n in nodes:
        rows.setdefault(role_of.get(n["subtitle"], "access"), []).append(n["id"])
    out = {}
    for role, ids in rows.items():
        lo, hi = GRAPH_SPAN.get(role, (-GRAPH_PAIR_GAP / 2, GRAPH_PAIR_GAP / 2))
        step = (hi - lo) / max(len(ids) - 1, 1)
        for i, d in enumerate(ids):
            out[d] = (round((lo + hi) / 2 if len(ids) == 1 else lo + i * step), GRAPH_ROW_Y[role])
    return out


def port_pairs(e: dict) -> str:
    return ", ".join(f"{e['source']} {pair.split('↔')[0]} ↔ {e['target']} {pair.split('↔')[1]}" for pair in e["ports"])


EDGE_STATUS = ('status = from(bucket: bucket)\n  |> range(start: -15m)\n'
               '  |> filter(fn: (r) => r._measurement == "snmp_interface" and r._field == "ifOperStatus")\n'
               '  |> group(columns: ["device", "ifName"])\n  |> last()\n  |> group()\n'
               '  |> map(fn: (r) => ({edge: dict.get(dict: ends, key: r.device + "|" + r.ifName, default: ""), v: r._value}))\n'
               '  |> filter(fn: (r) => r.edge != "")\n'
               '  |> group(columns: ["edge"])\n'
               '  |> reduce(identity: {up: 0, down: 0}, fn: (r, accumulator) => ({up: accumulator.up + (if r.v == 1 then 1 else 0),\n'
               '       down: accumulator.down + (if r.v == 1 then 0 else 1)}))\n  |> group()\n'
               'statusAny = union(tables: [status, array.from(rows: [{edge: "", up: 0, down: 0}])])\n')


def topology_nodes_query(nodes: list) -> str:
    """Node frame: SNMP answer age -> arcs (응답 green / 무응답 red / 데이터 없음 gray), fixed PNET-like positions."""
    pos = graph_positions(nodes)
    rows = [{"id": n["id"], "title": n["title"], "subtitle": f"{n['subtitle']} · {n['ip']}",
             "ip": "서버" if n["id"] == NMS_NODE["id"] else n["ip"],
             "x": float(pos[n["id"]][0]), "y": float(pos[n["id"]][1]), "r": 40.0} for n in nodes]
    rows.append({"id": SITE_LABEL["id"], "title": SITE_LABEL["title"], "subtitle": "", "ip": "label",
                 "x": SITE_LABEL["x"], "y": SITE_LABEL["y"], "r": 1.0})
    return ('import "array"\nimport "join"\n' + BUCKET
            + f"nodes = array.from(rows: {flux_rows(rows)})\n"
            + 'polled = from(bucket: bucket)\n  |> range(start: -15m)\n'
            + '  |> filter(fn: (r) => r._measurement == "snmp_system" and r._field == "sysUpTime")\n'
            + '  |> group(columns: ["device"])\n  |> last()\n  |> group()\n'
            + '  |> map(fn: (r) => ({device: r.device, age: float(v: int(v: now()) - int(v: r._time)) / 1000000000.0}))\n'
            + 'polledAny = union(tables: [polled, array.from(rows: [{device: "", age: -1.0}])])\n'
            + 'join.left(left: nodes, right: polledAny, on: (l, r) => l.id == r.device,\n'
            + '  as: (l, r) => {\n    age = if exists r.age then r.age else -1.0\n'
            + '    return {id: l.id, title: l.title, subtitle: l.subtitle, fixedx: l.x, fixedy: l.y, noderadius: l.r,\n'
            + '      mainstat: if l.ip == "label" then "" else if l.ip == "서버" then "수집 서버" else if l.ip == "외부" then "수집 안 함" else if age < 0.0 then "데이터 없음" else if age <= 120.0 then "응답" else "무응답",\n'
            + '      secondarystat: if age > 120.0 then string(v: int(v: age / 60.0)) + "분 전" else "",\n'
            + '      arc__응답: if l.ip == "서버" or (age >= 0.0 and age <= 120.0) then 1.0 else 0.0,\n'
            + '      arc__무응답: if age > 120.0 then 1.0 else 0.0,\n'
            + '      arc__데이터없음: if age < 0.0 and l.ip != "label" and l.ip != "서버" then 1.0 else 0.0}\n  })\n')


def topology_edges_query(edges: list, ends: dict) -> str:
    """Edge frame: ifOperStatus of the link ends (last 15 min) -> green / red / gray, port pairs as detail."""
    rows = [{"id": e["id"], "source": e["source"], "target": e["target"], "label": e["label"], "ports": port_pairs(e)} for e in edges]
    return ('import "array"\nimport "dict"\nimport "join"\n' + BUCKET
            + f"ends = {flux_dict(ends)}\n"
            + f"edges = array.from(rows: {flux_rows(rows)})\n"
            + EDGE_STATUS
            + 'join.left(left: edges, right: statusAny, on: (l, r) => l.id == r.edge,\n'
            + '  as: (l, r) => {\n    up = if exists r.up then r.up else 0\n    down = if exists r.down then r.down else 0\n'
            + '    return {id: l.id, source: l.source, target: l.target, mainstat: l.label,\n'
            + '      secondarystat: if up + down == 0 then "상태 없음" else if down > 0 then "down 포트 " + string(v: down) else "up",\n'
            + '      detail__포트: l.ports,\n'
            + '      color: if up + down == 0 then "gray" else if down > 0 then "red" else "green", highlighted: down > 0}\n  })\n')


# ---------------------------------------------------------------- query snippets

def ip_names(path: Path) -> dict:
    """source_ip -> device for network rows (Loki lines stored before the Alloy device labels carry the IP)."""
    return {row["source_ip"]: row["device"] for row in read_csv(path)
            if row.get("source_kind") == "network" and row.get("device") and row.get("source_ip")}


def go_name_template(names: dict) -> str:
    """Go template: an IP-valued device label -> the inventory device name (others unchanged)."""
    chain = "".join(f'{{{{ if eq .device "{ip}" }}}}{name}{{{{ else }}}}' for ip, name in sorted(names.items()))
    return chain + "{{ .device }}" + "{{ end }}" * len(names)


def nameif_zones(path: Path) -> dict:
    """ASA nameif -> VRF zone from config/vrf-zones.csv (2026-11-25); a missing file gives none."""
    if not path.exists():
        return {}
    return {nameif.strip(): row["zone"] for row in read_csv(path) for nameif in (row.get("asa_nameif") or "").split(";")
            if nameif.strip() and row.get("zone")}


def go_zone_template(label: str, zones: dict) -> str:
    chain = "".join(f'{{{{ if eq .{label} "{nameif}" }}}}{zone}{{{{ else }}}}' for nameif, zone in sorted(zones.items()))
    return chain + f"{{{{ .{label} }}}}" + "{{ end }}" * len(zones)


def go_role_template(role_of: dict) -> str:
    """LogQL label_format template: device label -> inventory role (unknown otherwise)."""
    parts = []
    for role in ROLES + sorted({r for r in role_of.values() if r and r not in ROLES}):
        names = sorted(d for d, r in role_of.items() if r == role)
        if names:
            cond = " ".join(f'(eq .device "{d}")' for d in names)
            parts.append(f"{{{{ if or {cond} false }}}}{role}" if not parts else f"{{{{ else if or {cond} false }}}}{role}")
    if not parts:
        return "unknown"
    return "".join(parts) + "{{ else }}unknown{{ end }}"


def flux_dict(values: dict) -> str:
    if not values:
        return '["": ""]'
    return "[" + ", ".join(f"{json.dumps(k)}: {json.dumps(v)}" for k, v in values.items()) + "]"


def flux_rows(rows: list[dict]) -> str:
    return "[" + ", ".join("{" + ", ".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in r.items()) + "}" for r in rows) + "]"


HIGH_WORD_DEVICES: list[str] = []  # set by generate(): network NX-OS devices
IP_NAMES: dict = {}  # set by generate(): network source_ip -> device
TOPO: tuple = ([], [], {})  # set by generate(): (nodes, edges, endpoint map) for the topology map
NAMEIF_ZONES: dict = {}  # set by generate(): ASA nameif -> VRF zone
ASA_DEVICES = "ASAv11|ASAv12"  # set by generate(): os=asa devices (network and synthetic)
LINK_NEIGHBORS: dict = {}  # set by generate(): "device|ifName" -> "neighbor port" (topology-links.csv)


def high_word_fix() -> str:
    """2026-11-23: on NX-OSv (CC1·CC2·SRV1·SRV2) every ifHC*Octets delta of front-panel ports and port-channels is a whole
    multiple of 2^32 (15 min, every sample); delta / 2^32 is the real byte count (n9k-1 E1/1 matched the CLI on 2026-11-19).
    Only for the network environment and those devices; anywhere else such a delta stays counter_suspect and is dropped."""
    if not HIGH_WORD_DEVICES:
        return ""
    names = " or ".join(f"r.device == {json.dumps(d)}" for d in HIGH_WORD_DEVICES)
    return (f'  |> map(fn: (r) => ({{r with _value: if "${{environment}}" == "network" and ({names}) and r._value > 0'
            f' and r._value % {HIGH_WORD} == 0 then r._value / {HIGH_WORD} else r._value}}))\n')


def octets_to_bps(series_expr: str) -> str:
    """Counter -> bps; invalid / suspect / reset samples are dropped (gaps, never 0). NX-OS 2^32 steps are scaled."""
    return (f'  |> duplicate(column: "_value", as: "raw")\n'
            f'  |> difference(keepFirst: false)\n'
            + high_word_fix() +
            f'  |> elapsed(unit: 1s)\n'
            f'  |> filter(fn: (r) => r.raw < {INT64_MAX} and r._value >= 0 and (r._value == 0 or r._value % {HIGH_WORD} != 0) and r.elapsed > 0)\n'
            f'  |> map(fn: (r) => ({{_time: r._time, _value: float(v: r._value) * 8.0 / float(v: r.elapsed), series: {series_expr}}}))\n'
            f'  |> group(columns: ["series"])\n'
            f'  |> aggregateWindow(every: v.windowPeriod, fn: mean, createEmpty: false)\n')


def snmp_from(fields: list[str], device_filter: str = 'r.device == "${device}"', interfaces: bool = True) -> str:
    field_or = " or ".join(f'r._field == "{f}"' for f in fields)
    # one filter with plain comparisons and a regex literal so InfluxDB pushes it down to storage
    # (contains() is not pushed down and timed out on 65 interfaces); "All" is .* (allValue)
    iface = ' and r.ifName =~ /^${interface:regex}$/' if interfaces else ""
    flt = f'  |> filter(fn: (r) => r._measurement == "snmp_interface" and {device_filter}{iface} and ({field_or}))\n'
    return BUCKET + 'from(bucket: bucket)\n  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n' + flt


def cpu_mem_query() -> str:
    """CPU 1-minute % (snmp_system for IOS scalars, snmp_resource for NX-OS/ASA tables) and memory used %.

    Several CPU / memory rows of one device (NX-OS index 22 and 48, ASA 1~3) are averaged per window. Memory % is
    used / (used + free) from snmp_resource (NX-OS, KB) or the ASA "System memory" pool in snmp_mempool (bytes).
    """
    source = ('from(bucket: bucket)\n  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n'
              '  |> filter(fn: (r) => r.device == "${device}" and ')
    window = '  |> group(columns: ["_field"])\n  |> aggregateWindow(every: v.windowPeriod, fn: mean, createEmpty: false)\n'
    return (BUCKET
            + "cpu = " + source + '(r._measurement == "snmp_system" or r._measurement == "snmp_resource") and r._field == "cpu_1min")\n'
            + window + '  |> map(fn: (r) => ({_time: r._time, _value: float(v: r._value), _field: "CPU 1분 평균"}))\n'
            + "mem = " + source + '(r._measurement == "snmp_resource" or (r._measurement == "snmp_mempool" and r.pool =~ /System memory/))'
            ' and (r._field == "mem_used" or r._field == "mem_free"))\n'
            + window + '  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")\n'
            '  |> filter(fn: (r) => exists r.mem_used and exists r.mem_free and r.mem_used + r.mem_free > 0.0)\n'
            '  |> map(fn: (r) => ({_time: r._time, _value: r.mem_used / (r.mem_used + r.mem_free) * 100.0, _field: "메모리 사용률"}))\n'
            'union(tables: [cpu, mem])\n  |> group(columns: ["_field"])\n')


def bps_query() -> str:
    return snmp_from(["ifHCInOctets", "ifHCOutOctets"]) + octets_to_bps(
        'r.ifName + (if r._field == "ifHCInOctets" then " in" else " out")')


def nxos_test() -> str:
    names = " or ".join(f"r.device == {json.dumps(d)}" for d in HIGH_WORD_DEVICES) or "false"
    return f'"${{environment}}" == "network" and ({names})'


def counter_state_query() -> str:
    return (snmp_from(["ifHCInOctets", "ifHCOutOctets"])
            + '  |> duplicate(column: "_value", as: "raw")\n  |> difference(keepFirst: false)\n'
            + f'  |> map(fn: (r) => ({{ifName: r.ifName, field: r._field, _value: 1, verdict: if r.raw >= {INT64_MAX} then "counter_invalid (int64 최댓값)"'
            + ' else if r._value < 0 then "counter_reset" '
            + f'else if r._value != 0 and r._value % {HIGH_WORD} == 0 then (if {nxos_test()} then "2^32 단위(NX-OS, ÷2^32 보정해 그림)" else "counter_suspect (2^32 단위 증가)") else "정상"}}))\n'
            + '  |> group(columns: ["ifName", "field", "verdict"])\n  |> sum()\n  |> group()\n'
            + '  |> rename(columns: {ifName: "인터페이스", field: "카운터", verdict: "판정", _value: "표본 수"})\n')


# ---------------------------------------------------------------- 2026-11-26 NMS 2~5 rework (user feedback)

DENY_RE = "%ASA-[0-7]-(106014|106023|106100):"  # ASA ACL deny = policy, shown as level "deny" (not error)
MSG_ONLY = '| line_format `{{ regexReplaceAll "^.*(%[A-Z][A-Z0-9_]*-[0-7]-)" __line__ "${1}" }}`'


def octet_samples(fields_filter: str = "") -> str:
    """Per-sample byte deltas of the device's physical ports (invalid / suspect / reset dropped, NX-OS scaled)."""
    return (snmp_from(["ifHCInOctets", "ifHCOutOctets"], interfaces=False)
            + f'  |> filter(fn: (r) => r.ifName =~ /{PHYSICAL}/{fields_filter})\n'
            + '  |> duplicate(column: "_value", as: "raw")\n  |> difference(keepFirst: false)\n'
            + high_word_fix()
            + '  |> elapsed(unit: 1s)\n'
            + f'  |> filter(fn: (r) => r.raw < {INT64_MAX} and r._value >= 0 and (r._value == 0 or r._value % {HIGH_WORD} != 0) and r.elapsed > 0)\n')


def port_rows(name_filter: str = "", with_status: bool = False) -> str:
    """One row per port: bps_in / bps_out (last valid sample) and bytes_in / bytes_out (sum over the range)."""
    q = ("data = " + octet_samples(name_filter).replace(BUCKET, "", 1)
         + '  |> map(fn: (r) => ({r with bytes: float(v: r._value), bps: float(v: r._value) * 8.0 / float(v: r.elapsed)}))\n'
         + '  |> reduce(identity: {bytes: 0.0, bps: 0.0}, fn: (r, accumulator) => ({bytes: accumulator.bytes + r.bytes, bps: r.bps}))\n'
         + '  |> group()\n'
         + '  |> map(fn: (r) => ({port: r.ifName, dir: if r._field == "ifHCInOctets" then "in" else "out", bytes: r.bytes, bps: r.bps}))\n'
         + 'a = data |> map(fn: (r) => ({port: r.port, _field: "bps_" + r.dir, _value: r.bps}))\n'
         + 'b = data |> map(fn: (r) => ({port: r.port, _field: "bytes_" + r.dir, _value: r.bytes}))\n')
    # 2026-11-26: link speed (ifHighSpeed, Mbps) for utilisation; -1 = speed not collected
    q += ("d = from(bucket: bucket)\n  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n"
          '  |> filter(fn: (r) => r._measurement == "snmp_interface" and r.device == "${device}" and r._field == "ifHighSpeed"'
          + name_filter + ')\n'
          '  |> group(columns: ["ifName"])\n  |> last()\n  |> group()\n'
          '  |> map(fn: (r) => ({port: r.ifName, _field: "speed", _value: float(v: r._value)}))\n')
    tables = "[a, b, d]"
    if with_status:
        q += ("c = from(bucket: bucket)\n  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n"
              '  |> filter(fn: (r) => r._measurement == "snmp_interface" and r.device == "${device}" and r._field == "ifOperStatus"'
              + name_filter + ')\n'
              '  |> group(columns: ["ifName"])\n  |> last()\n  |> group()\n'
              '  |> map(fn: (r) => ({port: r.ifName, _field: "oper", _value: float(v: r._value)}))\n')
        tables = "[a, b, c, d]"
    return (BUCKET + q + f'union(tables: {tables})\n  |> group()\n'
            '  |> pivot(rowKey: ["port"], columnKey: ["_field"], valueColumn: "_value")\n'
            '  |> map(fn: (r) => ({r with util: if exists r.speed and r.speed > 0.0 then '
            '(if exists r.bps_in and exists r.bps_out and r.bps_out > r.bps_in then r.bps_out else if exists r.bps_in then r.bps_in else if exists r.bps_out then r.bps_out else 0.0)'
            ' / (r.speed * 1000000.0) * 100.0 else -1.0}))\n')


def top_ports_query() -> str:
    return (port_rows()
            + '  |> map(fn: (r) => ({r with now_total: (if exists r.bps_in then r.bps_in else 0.0) + (if exists r.bps_out then r.bps_out else 0.0)}))\n'
            + '  |> sort(columns: ["now_total"], desc: true)\n  |> limit(n: 8)\n'
            + '  |> keep(columns: ["port", "bps_in", "bps_out", "util", "speed", "bytes_in", "bytes_out"])\n')


def device_throughput_query() -> str:
    """Sum of physical-port bps per direction: mean per port per window, then the sum of ports (2026-11-26 fix: the
    old query averaged ports and lost the in/out series)."""
    return (octet_samples()
            + '  |> map(fn: (r) => ({r with _value: float(v: r._value) * 8.0 / float(v: r.elapsed)}))\n'
            + '  |> keep(columns: ["_time", "_value", "_field", "ifName"])\n'
            + '  |> aggregateWindow(every: v.windowPeriod, fn: mean, createEmpty: false)\n'
            + '  |> group(columns: ["_field", "_time"])\n  |> sum()\n'
            + '  |> map(fn: (r) => ({_time: r._time, _value: r._value, series: if r._field == "ifHCInOctets" then "수신(in)" else "송신(out)"}))\n'
            + '  |> group(columns: ["series"])\n  |> sort(columns: ["_time"])\n')


def oper_state_query() -> str:
    """Operational state only (2026-11-26 feedback); admin-down ports are marked shutdown instead of a second column."""
    return (snmp_from(["ifAdminStatus", "ifOperStatus"])
            + '  |> group(columns: ["ifName", "_field"])\n  |> last()\n'
            + '  |> map(fn: (r) => ({ifName: r.ifName, _field: r._field, _value: r._value}))\n'
            + '  |> group()\n'
            + '  |> pivot(rowKey: ["ifName"], columnKey: ["_field"], valueColumn: "_value")\n'
            + '  |> map(fn: (r) => ({ifName: r.ifName, state: if exists r.ifAdminStatus and r.ifAdminStatus == 2 then 0 else if exists r.ifOperStatus then r.ifOperStatus else -1}))\n'
            + '  |> sort(columns: ["state", "ifName"])\n'
            + '  |> rename(columns: {ifName: "인터페이스", state: "운영 상태"})\n')


ERR_SANE = 1000000  # more than 1e6 errors in one 30 s poll is a broken counter (CC1 E1/16 jumped 69,315,841 at once on 2026-11-26), not traffic


def error_ports_query() -> str:
    """Ports whose error / discard counters grew in the range (one row per port)."""
    return (snmp_from(["ifInErrors", "ifOutErrors", "ifInDiscards", "ifOutDiscards"])
            + '  |> difference(nonNegative: true, keepFirst: false)\n'
            + f'  |> filter(fn: (r) => r._value < {ERR_SANE})\n'
            + '  |> sum()\n  |> group()\n'
            + '  |> map(fn: (r) => ({ifName: r.ifName, _field: r._field, _value: r._value}))\n'
            + '  |> pivot(rowKey: ["ifName"], columnKey: ["_field"], valueColumn: "_value")\n'
            + '  |> map(fn: (r) => ({r with total: (if exists r.ifInErrors then r.ifInErrors else 0) + (if exists r.ifOutErrors then r.ifOutErrors else 0)'
            + ' + (if exists r.ifInDiscards then r.ifInDiscards else 0) + (if exists r.ifOutDiscards then r.ifOutDiscards else 0)}))\n'
            + '  |> filter(fn: (r) => r.total > 0)\n  |> sort(columns: ["total"], desc: true)\n'
            + '  |> rename(columns: {ifName: "포트", ifInErrors: "수신 오류", ifOutErrors: "송신 오류", ifInDiscards: "수신 드롭", ifOutDiscards: "송신 드롭", total: "합계"})\n')


def errors_trend_query() -> str:
    return (snmp_from(["ifInErrors", "ifOutErrors", "ifInDiscards", "ifOutDiscards"])
            + '  |> difference(nonNegative: true, keepFirst: false)\n'
            + f'  |> filter(fn: (r) => r._value < {ERR_SANE})\n'
            + '  |> map(fn: (r) => ({_time: r._time, _value: r._value, series: r.ifName + " " + r._field}))\n'
            + '  |> group(columns: ["series"])\n'
            + '  |> aggregateWindow(every: v.windowPeriod, fn: sum, createEmpty: false)\n'
            + '  |> filter(fn: (r) => r._value > 0)\n')


def link_neighbors(topology: Path, aliases_path: Path) -> dict:
    """"device|ifName" -> "neighbor port" for every cabled port in topology-links.csv (all SNMP name forms)."""
    aliases = asa_aliases(aliases_path)
    out = {}
    for row in read_csv(topology):
        a, b, ap, bp = row["a_device"], row["b_device"], row["a_if"], row["b_if"]
        if not (a and b and ap and bp) or "unknown" in (ap, bp):
            continue
        note = " (keepalive)" if row["link_role"] == "vpc_peer_keepalive" else ""
        for me, port, other, oport in ((a, ap, b, bp), (b, bp, a, ap)):
            for name in snmp_port_names(me, port, aliases):
                out[f"{me}|{name}"] = f"{other} {oport}{note}"
    return dict(sorted(out.items()))


def link_traffic_query(neighbors: dict) -> str:
    names = sorted({k.split("|", 1)[1] for k in neighbors})
    name_re = "|".join(re.sub(r"([\\^$*+?.()|\[\]{}/])", r"\\\1", n) for n in names) or "none"
    flt = f" and r.ifName =~ /^({name_re})$/"
    return ('import "dict"\n' + f"nb = {flux_dict(neighbors)}\n" + port_rows(flt, with_status=True)
            + '  |> map(fn: (r) => ({r with peer: dict.get(dict: nb, key: "${device}|" + r.port, default: "")}))\n'
            + '  |> filter(fn: (r) => r.peer != "")\n  |> sort(columns: ["port"])\n'
            + '  |> keep(columns: ["port", "peer", "oper", "bps_in", "bps_out", "util", "speed", "bytes_in", "bytes_out"])\n')


def util_columns() -> list:
    """Utilisation (busier direction / ifHighSpeed) and link speed columns of the port tables (2026-11-26)."""
    return [by_name("사용률", ("unit", "percent"), ("decimals", 2), ("min", 0), ("max", 100),
            ("custom.cellOptions", {"type": "gauge", "mode": "basic", "valueDisplayMode": "text"}),
            ("thresholds", {"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "orange", "value": 50}, {"color": "red", "value": 80}]}),
            ("color", {"mode": "thresholds"}),
            ("mappings", [{"type": "value", "options": {"-1": {"text": "속도 없음", "color": "#5a5a5a", "index": 0}}}])),
            by_name("링크 속도", ("unit", "Mbits"), ("decimals", 0), ("custom.width", 90))]


OPER_MAP = [{"type": "value", "options": {"1": {"text": "up", "color": "green", "index": 0},
                                          "2": {"text": "down", "color": "#8e8e8e", "index": 1},
                                          "0": {"text": "shutdown", "color": "#5a5a5a", "index": 2},
                                          "7": {"text": "lowerLayerDown", "color": "#8e8e8e", "index": 3},
                                          "-1": {"text": "상태 없음", "color": "#5a5a5a", "index": 4}}}]
LEVEL_COLORS = (("critical", "dark-red"), ("error", "red"), ("warning", "orange"), ("deny", "purple"), ("info", "green"),
                ("debug", "#8e8e8e"), ("unknown", "#5a5a5a"))


def by_name(name: str, *props) -> dict:
    return {"matcher": {"id": "byName", "options": name}, "properties": [{"id": k, "value": v} for k, v in props]}


# ---------------------------------------------------------------- dashboard building blocks

class Board:
    def __init__(self, uid: str, title: str, description: str, time_from: str = "now-24h"):
        self.uid, self.title, self.description, self.time_from = uid, title, description, time_from
        self.panels, self.variables, self.next_id, self.y = [], [], 1, 0

    def var(self, item: dict):
        self.variables.append(item)

    def row(self, title: str, collapsed: bool = False) -> dict:
        row = {"id": self.next_id, "type": "row", "title": title, "collapsed": collapsed,
               "gridPos": {"h": 1, "w": 24, "x": 0, "y": self.y}, "panels": []}
        self.panels.append(row)
        self.next_id += 1
        self.y += 1
        return row

    def fold(self, row: dict):
        """Move the panels added after a collapsed row into it (Grafana keeps a collapsed row's panels inside the row)."""
        at = self.panels.index(row)
        row["panels"], self.panels[at + 1:] = self.panels[at + 1:], []

    def add(self, kind: str, title: str, w: int, h: int, x: int, targets: list, description: str = "",
            no_value: str | None = None, options: dict | None = None, defaults: dict | None = None,
            overrides: list | None = None, transformations: list | None = None, datasource: dict | None = None,
            newline: bool = False, time_from: str | None = None, extra: dict | None = None):
        panel = {"id": self.next_id, "type": kind, "title": title, "description": description,
                 "gridPos": {"h": h, "w": w, "x": x, "y": self.y},
                 "fieldConfig": {"defaults": dict(defaults or {}), "overrides": overrides or []},
                 "options": options or {}, "targets": targets}
        if datasource or targets:
            panel["datasource"] = datasource or targets[0]["datasource"]
        if no_value is not None:
            panel["fieldConfig"]["defaults"]["noValue"] = no_value
        if transformations:
            panel["transformations"] = transformations
        if time_from:
            # 2026-11-23: "now" panels ignore the dashboard range (an absolute past range showed every device as
            # 응답 없음 and hid incidents opened before the range)
            panel["timeFrom"] = time_from
        panel.update(extra or {})
        self.panels.append(panel)
        self.next_id += 1
        if newline or x + w >= 24:
            self.y += h
        return panel

    def text(self, title: str, content: str, w: int, h: int, x: int, newline: bool = False):
        panel = {"id": self.next_id, "type": "text", "title": title, "gridPos": {"h": h, "w": w, "x": x, "y": self.y},
                 "options": {"mode": "markdown", "content": content}}
        self.panels.append(panel)
        self.next_id += 1
        if newline or x + w >= 24:
            self.y += h

    def json(self) -> dict:
        return {"uid": self.uid, "title": self.title, "description": self.description, "tags": TAGS,
                "timezone": "Asia/Seoul", "editable": False, "graphTooltip": 1, "schemaVersion": 39, "version": 1,
                "refresh": "30s", "time": {"from": self.time_from, "to": "now"},
                "links": [{"type": "dashboards", "tags": TAGS, "asDropdown": True, "title": "NMS 대시보드",
                           "includeVars": True, "keepTime": True}],
                "templating": {"list": self.variables}, "panels": self.panels, "annotations": {"list": []}}


def loki(expr: str, ref: str = "A", instant: bool = False, legend: str = "", lines: int | None = None) -> dict:
    target = {"refId": ref, "datasource": LOKI, "expr": expr, "queryType": "instant" if instant else "range",
              "editorMode": "code"}
    if legend:
        target["legendFormat"] = legend
    if lines:
        target["maxLines"] = lines
    if instant:
        target["instant"] = True
        target["range"] = False
    return target


def flux(query: str, ref: str = "A") -> dict:
    return {"refId": ref, "datasource": INFLUX, "query": query}


def environment_var() -> dict:
    return {"type": "custom", "name": "environment", "label": "환경", "query": "network,synthetic",
            "current": {"selected": True, "text": "network", "value": "network"},
            "options": [{"selected": True, "text": "network", "value": "network"},
                        {"selected": False, "text": "synthetic", "value": "synthetic"}],
            "description": "network: 실제 장비(Loki source_kind=network, InfluxDB network-snmp). "
                           "synthetic: 합성 시나리오(source_kind=synthetic, nms_synthetic)."}


def loki_device_var(multi: bool = True) -> dict:
    return {"type": "query", "name": "device", "label": "장비", "datasource": LOKI,
            "query": f"label_values({RAW}, device)", "definition": f"label_values({RAW}, device)",
            "refresh": 2, "sort": 1, "multi": multi, "includeAll": multi, "allValue": ".+" if multi else None,
            "current": {"selected": True, "text": "All", "value": "$__all"} if multi else {}}


def snmp_device_var() -> dict:
    query = 'import "influxdata/influxdb/schema"\n' + BUCKET + ('schema.tagValues(bucket: bucket, tag: "device", predicate: (r) => r._measurement == "snmp_interface", start: -30d)')
    return {"type": "query", "name": "device", "label": "장비(SNMP)", "datasource": INFLUX, "query": query,
            "definition": query, "refresh": 2, "sort": 1, "multi": False, "includeAll": False}


def interface_var() -> dict:
    query = 'import "influxdata/influxdb/schema"\n' + BUCKET + ('schema.tagValues(bucket: bucket, tag: "ifName", predicate: (r) => r._measurement == "snmp_interface" and r.device == "${device}", start: -30d)')
    return {"type": "query", "name": "interface", "label": "인터페이스", "datasource": INFLUX, "query": query,
            "definition": query, "refresh": 2, "sort": 1, "multi": True, "includeAll": True, "allValue": ".*",
            "current": {"selected": True, "text": "All", "value": "$__all"}}


VERDICT = [{"type": "value", "options": {"정상": {"color": "green", "index": 0}}},
           {"type": "regex", "options": {"pattern": "2\\^32 단위\\(NX-OS.*", "result": {"color": "blue", "index": 2}}},
           {"type": "regex", "options": {"pattern": "counter_.*", "result": {"color": "orange", "index": 1}}}]
TIMESERIES_GAPS = {"custom": {"insertNulls": 120000, "spanNulls": False, "showPoints": "auto", "lineWidth": 1}}


def incident_link(field_title: str = "사건 ID") -> list:
    return [{"matcher": {"id": "byName", "options": field_title},
             "properties": [{"id": "links", "value": [{"title": "사건 이력에서 보기",
                                                       "url": "/d/nms-incidents/?var-environment=${environment}&var-incident_id=${__value.raw}&${__url_time_range}"}]}]}]


# ---------------------------------------------------------------- dashboards

CLOSE_URL = "http://192.168.0.8:3001"  # scripts/close_web.py (network-nms-close-web.service, 2026-11-30)


def close_button() -> dict:
    """"처리" column: the status once more, shown as a button-like link to the manual close page."""
    return {"matcher": {"id": "byName", "options": "처리"}, "properties": [
        {"id": "mappings", "value": [{"type": "value", "options": {"감지": {"text": "✔ 완료하기", "color": "blue", "index": 0},
                                                                   "부분 복구": {"text": "✔ 완료하기", "color": "blue", "index": 1},
                                                                   "복구": {"text": "-", "color": "text", "index": 2}}}]},
        {"id": "custom.cellOptions", "value": {"type": "color-text"}}, {"id": "custom.width", "value": 105},
        {"id": "links", "value": [{"title": "이 사건 완료 처리", "url": CLOSE_URL + '/?id=${__data.fields["사건 ID"]}', "targetBlank": True},
                                  # 2026-12-02 승인 복구 (BPDU Guard 차단·루프 포트만 화면에 나옴, 실행은 감지기가 재검증 후)
                                  {"title": "포트 승인 복구 (차단·루프)", "url": CLOSE_URL + '/recover?id=${__data.fields["사건 ID"]}',
                                   "targetBlank": True}]}]}


STATUS_COLORS = [{"type": "value", "options": {"감지": {"color": "red", "index": 0}, "부분 복구": {"color": "orange", "index": 1},
                                                "복구": {"color": "green", "index": 2}}}]


def link_to(uid: str, title: str, params: str) -> dict:
    """Data link to another NMS dashboard, keeping the time range and environment."""
    return {"title": title, "url": f"/d/{uid}/?${{__url_time_range}}&var-environment=${{environment}}{params}", "targetBlank": False}


def recent_incidents_transform() -> list:
    """Newest state per incident; last_event_at split into date / time (KST) columns (2026-11-26 feedback).
    2026-12-03: a merged incident's newest state line has last_event_at / root_device null, and "last" showed "Invalid date".
    last_event_at becomes a time field before grouping so date = lastNotNull and time = max both skip nulls."""
    cols = ("kind_label", "status_label", "confidence", "ai_cause")
    fields = {"incident_id": {"aggregations": [], "operation": "groupby"}}
    fields.update({c: {"aggregations": ["last"], "operation": "aggregate"} for c in cols})
    fields["root_device"] = {"aggregations": ["lastNotNull"], "operation": "aggregate"}
    fields["last_event_at"] = {"aggregations": ["lastNotNull", "max"], "operation": "aggregate"}
    fields["status_label"] = {"aggregations": ["last", "lastNotNull"], "operation": "aggregate"}  # second copy = "처리" button
    names = {"incident_id": "사건 ID", "last_event_at (lastNotNull)": "날짜", "last_event_at (max)": "시각",
             "status_label (last)": "상태", "status_label (lastNotNull)": "처리", "kind_label (last)": "종류",
             "root_device (lastNotNull)": "루트 장비", "confidence (last)": "확신", "ai_cause (last)": "AI 원인 요약"}
    order = ["incident_id", "last_event_at (lastNotNull)", "last_event_at (max)", "status_label (last)",
             "status_label (lastNotNull)", "kind_label (last)", "root_device (lastNotNull)", "confidence (last)", "ai_cause (last)"]  # organize indexes by the original names
    return [{"id": "extractFields", "options": {"source": "Line", "format": "json", "replace": True, "keepTime": True}},
            {"id": "convertFieldType", "options": {"conversions": [
                {"targetField": "last_event_at", "destinationType": "time"}], "fields": {}}},
            {"id": "sortBy", "options": {"fields": {}, "sort": [{"field": "Time", "desc": False}]}},
            {"id": "groupBy", "options": {"fields": fields}},
            {"id": "sortBy", "options": {"fields": {}, "sort": [{"field": "last_event_at (max)", "desc": True}]}},
            {"id": "limit", "options": {"limitField": 10}},
            {"id": "formatTime", "options": {"timeField": "last_event_at (lastNotNull)", "outputFormat": "YYYY/MM/DD", "useTimezone": True}},
            {"id": "formatTime", "options": {"timeField": "last_event_at (max)", "outputFormat": "HH:mm", "useTimezone": True}},
            {"id": "organize", "options": {"renameByName": names, "indexByName": {n: i for i, n in enumerate(order)}}}]


# 2026-12-03: an incident whose only state lines in range have no time (merged) would show "Invalid date" after formatTime
NO_DATE = ("mappings", [{"type": "value", "options": {"Invalid date": {"text": "-", "index": 0}}}])


def overview(net: dict, syn: dict) -> dict:
    """NMS 1 (2026-11-26 rework from user feedback): node graph topology steered to the PNET drawing, small online list, wide
    recent logs, clickable incident counts, readable incident table, neutral role colours with drill-down links."""
    role_of = {**syn, **net}
    role_tpl = go_role_template(role_of)
    b = Board("nms-overview", "NMS 1. 전체 현황",
              "토폴로지(장비 SNMP 응답·링크 포트 상태), 온라인 장비, 최근 주요 로그, 열린 사건, 역할별 로그. 숫자·막대를 누르면 해당 목록 화면으로 간다.")
    b.var(environment_var())
    nodes, edges, ends = TOPO
    b.row("네트워크 지도")
    b.add("table", "장비 수 (응답 / 전체)", 6, 8, 0, [flux(role_count_query(nodes))],
          "역할별로 최근 2분 안에 SNMP에 응답한 장비 수 / inventory 장비 수.", no_value="SNMP 데이터 없음",
          transformations=[{"id": "organize", "options": {"excludeByName": {"down": True}, "renameByName": {"role": "역할", "_value": "응답 / 전체"},
                                                          "indexByName": {"역할": 0, "응답 / 전체": 1}}}],
          overrides=[{"matcher": {"id": "byName", "options": "응답 / 전체"}, "properties": [{"id": "custom.cellOptions", "value": {"type": "color-text"}},
                                                                                            {"id": "color", "value": {"mode": "fixed", "fixedColor": "green"}}]}],
          options={"cellHeight": "sm", "showHeader": True})
    graph = b.add("nodeGraph", "토폴로지", 18, 24, 6,
                  [flux(topology_nodes_query(nodes), "nodes"), flux(topology_edges_query(edges, ends), "edges")],
                  "PNET 그림과 같은 배치(위 ISP → WAN → ASA → 코어, 아래 왼쪽 access·오른쪽 서버 스위치, fixedx/fixedy 고정 좌표). 장비 고리: 초록 = 2분 안에 SNMP 응답, "
                  "빨강 = 무응답, 회색 = 데이터 없음(ISP는 수집 안 함). 선: 양쪽 포트 ifOperStatus가 모두 up이면 초록, 하나라도 down이면 빨강, 없으면 회색. "
                  "선을 누르면 어떤 포트끼리의 링크인지(포트), 장비를 누르면 NMS 2 링크. Ctrl+휠로 확대·축소, 끌어서 이동. 연결은 config/topology-links.csv.",
                  no_value="토폴로지 데이터 없음",
                  options={"nodes": {"arcs": [{"field": "arc__응답", "color": "green"}, {"field": "arc__무응답", "color": "red"},
                                              {"field": "arc__데이터없음", "color": "#8e8e8e"}]},
                           "edges": {}, "layoutAlgorithm": "layered", "zoomMode": "cooperative"},
                  overrides=[{"matcher": {"id": "byName", "options": "title"},
                              "properties": [{"id": "links", "value": [link_to("nms-device", "장비 상세 (NMS 2)", "&var-device=${__value.raw}")]}]}])  # displayName overrides do not reach the node graph context menu (it shows raw field names)
    online = b.add("stat", "온라인 상태", 6, 16, 0, [flux(health_tiles_query())],
          "장비마다 마지막 SNMP 응답. 초록 = 2분 안(온라인), 빨강 = 2분 넘음(오프라인). 누르면 장비 상세로 간다.",
          no_value="SNMP 데이터 없음",
          options={"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}, "textMode": "name",
                   "colorMode": "background_solid", "graphMode": "none", "orientation": "auto", "justifyMode": "center",
                   "wideLayout": False, "showPercentChange": False, "text": {"titleSize": 11}},
          defaults={"displayName": "${__field.labels.device}", "unit": "s",
                    "thresholds": {"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "red", "value": 120}]},
                    "links": [link_to("nms-device", "장비 상세", "&var-device=${__field.labels.device}")]})
    online["gridPos"]["y"] = graph["gridPos"]["y"] + 8  # left column under the device count, beside the map
    b.add("logs", "최근 주요 로그 (critical · error · warning)", 24, 9, 0,
          [loki(f'{RAW} |~ "%[A-Z][A-Z0-9_]*-[0-4]-" {NOISE} !~ "{DENY_RE}" {LEVEL} {SHORT}', lines=300)],
          "장비 Syslog 중 심각도 0~4만, 최신이 위. 왼쪽 색: 빨강 critical·error, 주황 warning. 반복 경고(ASA 711004, CDP mismatch)는 뺀다.",
          no_value="이 기간 주요 로그 없음",
          options={"showTime": True, "showLabels": False, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": True,
                   "dedupStrategy": "none"}, newline=True)
    b.row("사건")
    open_q = lambda field, ref: loki(f'last_over_time({{{HIST}, record="open"}} | json v="{field}" | unwrap v [2h])', ref, instant=True, legend=field)
    b.add("stat", "열린 사건 (누르면 목록)", 6, 9, 0,
          [open_q("open_detected", "A"), open_q("open_partial", "B"), open_q("open_total", "C")],
          "지금 열려 있는 사건 수(incident_summary record=open 최신 값). 숫자를 누르면 사건 이력에서 그 상태의 사건만 보여 준다.",
          no_value="기록 없음 (사건 이력 기록이 동작하지 않음)", time_from="7d",
          options={"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}, "textMode": "value_and_name",
                   "colorMode": "value", "graphMode": "none", "orientation": "horizontal", "justifyMode": "auto"},
          defaults={"thresholds": {"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "orange", "value": 1}]}},
          overrides=[{"matcher": {"id": "byFrameRefID", "options": ref}, "properties": [
              {"id": "displayName", "value": name}, {"id": "links", "value": [link_to("nms-incidents", f"{name} 사건 보기", f"&var-status={status}")]}]}
              for ref, name, status in (("A", "감지(미복구)", "감지"), ("B", "부분 복구", "부분 복구"), ("C", "열린 사건 합계", "감지|부분 복구"))])
    b.add("table", "최근 사건 (7일, 최신 10건)", 18, 9, 6,
          [loki(f'{{{HIST}, record="state"}}', lines=5000)],
          "최근 7일에 상태가 기록된 사건. 날짜·시각은 마지막 이벤트(KST). 사건 ID를 누르면 사건 이력으로 간다.",
          no_value="-", time_from="7d", transformations=recent_incidents_transform(),
          overrides=incident_link() + [close_button()] + [
              {"matcher": {"id": "byName", "options": n}, "properties": [{"id": "custom.width", "value": w}]}
              for n, w in (("사건 ID", 175), ("날짜", 95), ("시각", 60), ("상태", 85), ("종류", 140), ("루트 장비", 90), ("확신", 58))] + [by_name("날짜", NO_DATE), by_name("시각", NO_DATE)] + [
              {"matcher": {"id": "byName", "options": "상태"}, "properties": [{"id": "mappings", "value": STATUS_COLORS},
                                                                            {"id": "custom.cellOptions", "value": {"type": "color-text"}}]},
              {"matcher": {"id": "byName", "options": "AI 원인 요약"}, "properties": [{"id": "custom.cellOptions", "value": {"type": "auto", "wrapText": True}}]}],
          options={"cellHeight": "sm", "showHeader": True})
    b.row("역할별 로그")
    b.add("bargauge", "역할별 로그 수 (누르면 로그)", 12, 7, 0,
          [loki(f'sum by (role) (count_over_time({RAW} | label_format role=`{role_tpl}` [$__interval]))', legend="{{role}}")],
          "inventory 역할로 묶은 이 기간 Syslog 수(장애 여부가 아니라 양). 막대를 누르면 그 역할의 로그를 연다.",
          no_value="이 기간에 받은 로그 없음",
          options={"orientation": "horizontal", "displayMode": "gradient", "valueMode": "color", "showUnfilled": True,
                   "reduceOptions": {"calcs": [], "values": True, "fields": "/^Total$/"}},
          transformations=[{"id": "reduce", "options": {"mode": "seriesToRows", "reducers": ["sum"], "includeTimeField": False}}],
          defaults={"color": {"mode": "fixed", "fixedColor": "blue"},
                    "links": [link_to("nms-logs", "이 역할의 로그", "&var-role=${__data.fields.Field}")]})
    b.add("bargauge", "역할별 오류 로그 수 (critical·error, 누르면 로그)", 12, 7, 12,
          [loki(f'sum by (role) (count_over_time({RAW} |~ "%[A-Z0-9_]+-[0-3]-" !~ "{DENY_RE}" | label_format role=`{role_tpl}` [$__interval]))', legend="{{role}}")],
          "심각도 0~3(%FAC-0~3-) 줄 수. 0이면 초록, 1건부터 주황, 20건부터 빨강. 막대를 누르면 그 역할의 오류 로그를 연다.",
          no_value="이 기간 오류 로그 없음",
          options={"orientation": "horizontal", "displayMode": "gradient", "valueMode": "color", "showUnfilled": True,
                   "reduceOptions": {"calcs": [], "values": True, "fields": "/^Total$/"}},
          transformations=[{"id": "reduce", "options": {"mode": "seriesToRows", "reducers": ["sum"], "includeTimeField": False}}],
          defaults={"thresholds": {"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "orange", "value": 1},
                                                                  {"color": "red", "value": 20}]},
                    "links": [link_to("nms-logs", "이 역할의 오류 로그", "&var-role=${__data.fields.Field}&var-level=critical%7Cerror")]})
    b.row("장비별 로그 수신")
    rename = f'| label_format device=`{go_name_template(IP_NAMES)}` ' if IP_NAMES else ""
    last_seen = (f'max by (device, role) (max_over_time({RAW} {rename}| label_format role=`{role_tpl}` '
                 '| label_format ts=`{{ __timestamp__ | unixEpoch }}` | unwrap ts [$__range])) * 1000')
    count_lines = f'sum by (device, role) (count_over_time({RAW} {rename}| label_format role=`{role_tpl}` [$__range]))'
    b.add("table", "장비별 마지막 로그 수신 (7일)", 24, 9, 0,
          [dict(loki(last_seen, "A", instant=True), format="table"), dict(loki(count_lines, "B", instant=True), format="table")],
          "Loki 원본 로그 기준(가상화 로그 제외), 최근 7일. 마지막 수신이 오래된 장비는 로그 설정·전송을 확인한다.",
          no_value="-", time_from="7d",
          transformations=[{"id": "merge", "options": {}},
                           {"id": "organize", "options": {"excludeByName": {"Time": True},
                                                          "renameByName": {"device": "장비", "role": "역할", "Value #A": "마지막 수신", "Value #B": "로그 수(7일)"}}},
                           {"id": "sortBy", "options": {"sort": [{"field": "역할", "desc": False}]}}],
          overrides=[{"matcher": {"id": "byName", "options": "마지막 수신"}, "properties": [{"id": "unit", "value": "dateTimeAsLocal"}]}],
          newline=True)
    return b.json()


def device_detail(net: dict, syn: dict) -> dict:
    """NMS 2 (2026-11-26 user feedback): neutral interface counts, busiest ports with rate and volume, throughput line,
    CPU / memory blocks, operational state only, port picker traffic, error ports table, readable device logs."""
    b = Board("nms-device", "NMS 2. 장비 상세", "장비 한 대의 인터페이스 요약·트래픽·CPU·메모리·포트 상태·오류·최근 로그. 위 '장비'에서 고른다.")
    b.var(environment_var())
    b.var(snmp_device_var())
    b.var(interface_var())
    b.add("stat", "인터페이스 요약", 7, 6, 0, [flux(iface_summary_query())],
          "마지막 SNMP 표본 기준. 사용 중 = 운영 상태 up, 다운 = 켜 두었지만 연결 안 된 포트(대부분 미사용 포트), shutdown = 관리자가 끈 포트.",
          no_value="SNMP 데이터 없음",
          options={"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}, "textMode": "value_and_name",
                   "colorMode": "value", "graphMode": "none", "orientation": "vertical", "justifyMode": "center", "wideLayout": True},
          transformations=[{"id": "organize", "options": {"indexByName": {"total": 0, "up": 1, "down": 2, "admin": 3}}}],
          overrides=[by_name(n, ("displayName", t), ("color", {"mode": "fixed", "fixedColor": c}))
                     for n, t, c in (("total", "전체", "text"), ("up", "사용 중", "green"), ("down", "다운", "#8e8e8e"),
                                     ("admin", "shutdown", "#5a5a5a"))])
    b.add("table", "트래픽이 큰 포트 (현재 처리량 / 기간 누적량)", 10, 6, 7, [flux(top_ports_query())],
          "물리 포트 8개, 현재 처리량(마지막 표본 bps) 큰 순서. 누적량 = 대시보드 기간 동안 오간 바이트. NX-OS는 ÷2^32 보정값. "
          "사용률 = 수신·송신 중 큰 쪽 ÷ 링크 속도(ifHighSpeed, 2026-11-26부터 수집). IOS(IOL) 포트는 장비가 10 Mbps로 보고한다.", no_value="처리량 표본 없음",
          transformations=[{"id": "organize", "options": {"excludeByName": {"speed": True},
                                                          "indexByName": {"port": 0, "bps_in": 1, "bps_out": 2, "util": 3, "bytes_in": 4, "bytes_out": 5},
                                                          "renameByName": {"port": "포트", "bps_in": "현재 수신", "bps_out": "현재 송신", "util": "사용률",
                                                                           "bytes_in": "누적 수신", "bytes_out": "누적 송신"}}}],
          overrides=[by_name(n, ("unit", "bps"), ("decimals", 1)) for n in ("현재 수신", "현재 송신")]
          + [by_name(n, ("unit", "decbytes"), ("decimals", 1)) for n in ("누적 수신", "누적 송신")] + util_columns(),
          options={"cellHeight": "sm", "showHeader": True})
    b.add("stat", "CPU·메모리", 7, 6, 17, [flux(cpu_mem_query())],
          "현재값(블록)과 기간 추이(배경 선). CPU 1분 평균, 메모리 사용률. 70% 주황, 90% 빨강. NX-OS·ASA는 CISCO-PROCESS-MIB, 메모리는 NX-OS cpmCPUMemory, "
          "ASA System memory 풀. IOS(IOL)는 OLD-CISCO-CPU-MIB만 응답하고 메모리 MIB는 응답하지 않는다(2026-11-23).",
          no_value="CPU·메모리 표본 없음(이 장비·기간)",
          defaults={"unit": "percent", "min": 0, "max": 100, "decimals": 0, "color": {"mode": "thresholds"},
                    "thresholds": {"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "orange", "value": 70},
                                                                 {"color": "red", "value": 90}]}},
          options={"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}, "textMode": "value_and_name",
                   "colorMode": "background", "graphMode": "area", "orientation": "vertical", "justifyMode": "center"}, newline=True)
    b.add("timeseries", "장비 전체 처리량", 24, 7, 0, [flux(device_throughput_query())],
          "물리 포트 bps의 합(수신·송신). Port-channel·SVI는 겹쳐 세지 않도록 뺀다. 2분 넘게 표본이 없으면 선을 끊는다.", no_value="bps 없음",
          defaults={"unit": "bps", "displayName": "${__field.labels.series}",
                    "custom": {"drawStyle": "line", "lineInterpolation": "smooth", "lineWidth": 2, "fillOpacity": 15, "showPoints": "never",
                               "insertNulls": 120000, "spanNulls": False, "stacking": {"mode": "none"}}},
          overrides=[by_name("수신(in)", ("color", {"mode": "fixed", "fixedColor": "green"})),
                     by_name("송신(out)", ("color", {"mode": "fixed", "fixedColor": "blue"}))],
          options={"legend": {"displayMode": "list", "placement": "right", "calcs": ["lastNotNull", "max"]}, "tooltip": {"mode": "multi"}},
          extra={"interval": "1m"}, newline=True)
    b.add("table", "인터페이스 상태", 6, 11, 0, [flux(oper_state_query())],
          "운영 상태만(마지막 SNMP 표본). up 초록, down 회색(연결 안 됨), shutdown 어두운 회색(관리자가 끈 포트). down이 위로 온다.",
          no_value="SNMP 데이터 없음(이 장비·기간)",
          overrides=[by_name("운영 상태", ("mappings", OPER_MAP), ("custom.cellOptions", {"type": "color-text"}), ("custom.width", 120))],
          options={"cellHeight": "sm", "showHeader": True})
    b.add("timeseries", "포트별 트래픽 (bps)", 18, 11, 6, [flux(bps_query())],
          "위 '인터페이스'에서 볼 포트를 고른다(여러 개 가능). 오른쪽 범례에서 포트 이름을 누르면 그 포트만, Ctrl(⌘)+클릭으로 여러 개를 본다. "
          "NX-OS(CC·SRV)는 ÷2^32 보정. counter_invalid·counter_suspect·리셋 표본은 빈칸(카운터 판정은 NMS 4).",
          no_value="bps 없음 — SNMP 표본 없음 또는 전부 신뢰 불가(NMS 4 카운터 상태 참고)",
          defaults={"unit": "bps", **TIMESERIES_GAPS, "custom": {**TIMESERIES_GAPS["custom"], "showPoints": "never", "lineWidth": 1}},
          options={"legend": {"displayMode": "table", "placement": "right", "calcs": ["lastNotNull", "max"], "sortBy": "Max", "sortDesc": True},
                   "tooltip": {"mode": "multi", "sort": "desc"}}, newline=True)
    b.add("table", "오류·드롭이 늘어난 포트", 24, 5, 0, [flux(error_ports_query())],
          "이 기간 ifIn/OutErrors·ifIn/OutDiscards 증가량(포트마다 한 줄). 늘어난 포트가 없으면 비어 있다. 한 폴링(30초)에 100만 넘게 늘면 카운터 이상으로 보고 뺀다. "
          "추이는 NMS 4.", no_value="이 기간 오류·드롭이 늘어난 포트 없음 (SNMP 표본 자체가 없어도 비어 보임: 인터페이스 요약 확인)",
          overrides=[{"matcher": {"id": "byRegexp", "options": "수신.*|송신.*|합계"},
                      "properties": [{"id": "custom.cellOptions", "value": {"type": "color-text"}}, {"id": "color", "value": {"mode": "fixed", "fixedColor": "orange"}}]}],
          options={"cellHeight": "sm", "showHeader": True}, newline=True)
    rename = f' | label_format device=`{go_name_template(IP_NAMES)}`' if IP_NAMES else ""
    b.add("logs", "이 장비의 최근 로그", 24, 12, 0, [loki(RAW + rename + ' | device="$device" ' + LEVEL + " " + MSG_ONLY, lines=300)],
          "최신이 위. 시각은 서버 수신 시각(KST). 왼쪽 색 = 심각도(빨강 critical·error, 주황 warning, 초록 info, 보라 ASA 차단). "
          "장비 라벨이 SNMP 장비 이름과 같아야 나온다(체크리스트 R-6). 장비 이름 라벨 전(2026-11-21)의 IP 라벨 로그도 inventory로 이름을 붙여 찾는다.",
          no_value="이 장비의 로그 없음(이 기간)",
          options={"showTime": True, "showLabels": False, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": True,
                   "dedupStrategy": "none"}, newline=True)
    return b.json()


def logs_diag(net: dict, syn: dict) -> dict:
    """NMS 3 (2026-11-26 user feedback): level donut + counts (incl. AI analyses) top-left, wide Syslog, ASA deny as its
    own lower level with the deny lines next to the zone table, EEM / unclassified tools folded at the bottom."""
    b = Board("nms-logs", "NMS 3. 로그·진단", "수준별 비율·로그 수·AI 분석 횟수, 이벤트 종류, Syslog, ASA 차단(VRF 정책). 숫자를 누르면 그 수준 로그만 본다.")
    b.var(environment_var())
    b.var(loki_device_var())
    b.var({"type": "custom", "name": "role", "label": "역할", "query": "전체 : .+,core : core,access : access,wan : wan,firewall : firewall,server-sw : server-sw",
           "current": {"selected": True, "text": "전체", "value": ".+"}})
    b.var({"type": "custom", "name": "level", "label": "수준",
           "query": "전체 : .+,critical·error : critical|error,warning : warning,info·debug : info|debug,ASA 차단(deny) : deny,critical : critical,error : error,info : info",
           "current": {"selected": True, "text": "전체", "value": ".+"},
           "description": "deny = ASA ACL 차단(106014·106023·106100). 정책이 막은 것이라 error보다 낮게 따로 본다."})
    b.var({"type": "textbox", "name": "event", "label": "이벤트(정규식)", "query": "", "current": {"text": "", "value": ""},
           "description": "예: IF_DOWN|LINK_FAILURE, ASA-1-104001"})
    base = f'{RAW_DEV} |~ "$event" | label_format role=`{go_role_template({**syn, **net})}` | role=~"$role" {LEVEL}'
    picked = f'{base} | level=~"$level"'
    b.add("piechart", "수준별 비율", 6, 9, 0,
          [loki(f'sum by (level) (count_over_time({picked} [$__interval]))', legend="{{level}}")],  # instant showed one slice
          "Syslog 심각도(%FAC-<0~7>-): critical 0~2, error 3, warning 4, info 5~6, debug 7. deny = ASA ACL 차단(심각도와 상관없이). "
          "unknown = 메시지 코드 없음. 조각을 누르면 그 수준만 본다.", no_value="이 기간·조건에 로그 없음",
          defaults={"links": [link_to("nms-logs", "이 수준 로그만", "&var-level=${__field.labels.level}&var-role=${role}")]},
          overrides=[by_name(n, ("color", {"mode": "fixed", "fixedColor": c})) for n, c in LEVEL_COLORS],
          options={"pieType": "donut", "reduceOptions": {"calcs": ["sum"], "fields": "", "values": False},
                   "legend": {"displayMode": "table", "placement": "right", "values": ["value", "percent"], "showLegend": True},
                   "tooltip": {"mode": "single"}, "displayLabels": []})
    counts = (("A", "전체 로그", ".+", "text"), ("B", "위험 (critical·error)", "critical|error", "red"),
              ("C", "주의 (warning)", "warning", "orange"), ("D", "안전 (info·debug)", "info|debug", "green"),
              ("E", "ASA 차단 (deny)", "deny", "purple"))
    targets = [loki(f'sum(count_over_time({base} | level=~"{lv}" [$__range]))', ref, instant=True, legend=title) for ref, title, lv, _ in counts]
    targets.append(loki(f'sum(count_over_time({{{HIST}, record="ai"}} [$__range]))', "F", instant=True, legend="AI 분석 횟수"))
    b.add("stat", "로그 수 · AI 분석 횟수", 8, 9, 6, targets,
          "이 기간·장비·역할 조건의 줄 수. 숫자를 누르면 아래 Syslog가 그 수준만 보여 준다. AI 분석 횟수 = 저장된 AI 결과 수"
          "(사건 묶음마다 대표 1번, 사건 이력 기준, 장비·역할 조건과 무관).", no_value="0",
          options={"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}, "textMode": "value_and_name",
                   "colorMode": "value", "graphMode": "none", "orientation": "auto", "justifyMode": "center", "wideLayout": True},
          overrides=[{"matcher": {"id": "byFrameRefID", "options": ref},
                      "properties": [{"id": "displayName", "value": title}, {"id": "color", "value": {"mode": "fixed", "fixedColor": c}},
                                     {"id": "links", "value": [link_to("nms-logs", "이 수준 로그 보기", f"&var-level={lv.replace('|', '%7C')}&var-role=${{role}}")]}]}
                     for ref, title, lv, c in counts]
          + [{"matcher": {"id": "byFrameRefID", "options": "F"},
              "properties": [{"id": "displayName", "value": "AI 분석 횟수"}, {"id": "color", "value": {"mode": "fixed", "fixedColor": "blue"}},
                             {"id": "links", "value": [link_to("nms-incidents", "사건 이력 보기", "")]}]}])
    by_event = (f'sum by (event) (count_over_time({picked} | regexp `{EVENT_RE}` '
                '| label_format event=`{{ if .event }}{{ .event }}{{ else }}(메시지 코드 없음){{ end }}` [$__interval]))')
    b.add("timeseries", "이벤트 종류별 로그 수", 10, 9, 14, [loki(by_event, legend="{{event}}")],
          "Cisco 메시지 코드(%FAC-SEV-MNEMONIC) 기준. 범례를 누르면 그 종류만.", no_value="이 기간·조건에 로그 없음",
          defaults={"custom": {"drawStyle": "bars", "stacking": {"mode": "normal"}, "fillOpacity": 70, "lineWidth": 0}},
          options={"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi", "sort": "desc"}}, newline=True)
    b.add("logs", "Syslog", 24, 14, 0, [loki(f'{picked} {SHORT}', lines=1000)],
          "최신이 위. 가상화 로그(source_kind=virtualization)는 포함하지 않는다. 왼쪽 색 = 수준(빨강 critical·error, 주황 warning, 초록 info, 보라 ASA 차단).",
          no_value="이 기간·조건에 로그 없음",
          options={"showTime": True, "showLabels": False, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": True,
                   "dedupStrategy": "none"}, newline=True)
    b.row("ASA 차단 (VRF 정책)")
    # 2026-11-25 VRF design: ASA ACL deny lines counted per zone pair (nameif = VRF). Only the interface names are
    # extracted, never addresses or ports (CLAUDE.md: no IP / port / service analysis).
    pair = (r'(?:Deny (?:inbound )?\S+ src |access-list \S+ denied \S+ )(?P<src_if>[A-Za-z0-9_.-]+)[:/]\S+ (?:dst|->) '
            r'(?P<dst_if>[A-Za-z0-9_.-]+)[:/]')
    asa = f'{{source_kind="$environment", device=~"{ASA_DEVICES}"}} |~ "{DENY_RE}"'
    denies = (f'sum by (src_zone, dst_zone) (count_over_time({{source_kind="$environment", device=~"{ASA_DEVICES}"}} '
              f'|~ "%ASA-[0-7]-(106014|106023|106100):" |~ "Deny |denied " | regexp `{pair}` '
              f'| label_format src_zone=`{go_zone_template("src_if", NAMEIF_ZONES)}` '
              f'| label_format dst_zone=`{go_zone_template("dst_if", NAMEIF_ZONES)}` [$__range]))')
    b.add("table", "VRF 구간별 ASA 차단 (정책 로그)", 7, 8, 0, [dict(loki(denies, instant=True), format="table")],
          "ASA ACL 차단 줄(106014 inbound ICMP deny, 106023 access-group deny, 106100 log 붙은 ACE)을 출발 구역 → 목적 구역(ASA nameif = VRF, "
          "config/vrf-zones.csv)으로 센다. 정책이 막은 것이라 사건·알림은 만들지 않는다. 주소·포트는 보지 않는다. 오른쪽에 차단 원본 로그.",
          no_value="이 기간 차단 로그 없음 (ASA logging 수준·ACL log 확인: INTEGRATION_CHECKLIST F-30)",
          transformations=[{"id": "organize", "options": {"excludeByName": {"Time": True},
                                                          "indexByName": {"src_zone": 0, "dst_zone": 1, "Value #A": 2, "Value": 2},
                                                          "renameByName": {"src_zone": "출발 구역", "dst_zone": "목적 구역", "Value #A": "차단 수", "Value": "차단 수"}}},
                           {"id": "sortBy", "options": {"sort": [{"field": "차단 수", "desc": True}]}}],
          overrides=[by_name("차단 수", ("links", [link_to("nms-logs", "차단 로그만 보기", "&var-level=deny")]),
                             ("custom.cellOptions", {"type": "color-text"}), ("color", {"mode": "fixed", "fixedColor": "purple"}))],
          options={"cellHeight": "sm", "showHeader": True})
    b.add("logs", "ASA 차단 로그 (원본)", 17, 8, 7, [loki(f'{asa} {LEVEL} {SHORT}', lines=300)],
          "왼쪽 표의 원본 줄(최신이 위). 주소·포트는 원문에 있지만 NMS가 분석하지 않는다.", no_value="이 기간 차단 로그 없음",
          options={"showTime": True, "showLabels": False, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": True,
                   "dedupStrategy": "none"}, newline=True)
    fold = b.row("EEM 진단 · 미분류 (관리용, 눌러서 펼침)", collapsed=True)
    b.add("stat", "NMSDIAG 진단 로그 수", 4, 5, 0,
          [loki(f'sum(count_over_time({RAW_DEV} |= "NMSDIAG" [$__range]))', instant=True)],
          "EEM 진단 표식(NMSDIAG) 줄 수. EEM을 장비에 넣기 전에는 0이 정상.", no_value="0 — 이 기간 진단 로그 없음(EEM 미적용이면 정상)",
          options={"reduceOptions": {"calcs": ["lastNotNull"], "values": False}, "colorMode": "none", "graphMode": "none"})
    b.add("stat", "미분류 로그 수", 5, 5, 4,
          [loki(f'last_over_time({{{HIST}, record="unclassified"}} | json v="records" | unwrap v [2h])', "A", instant=True, legend="레코드"),
           loki(f'last_over_time({{{HIST}, record="unclassified"}} | json v="groups" | unwrap v [2h])', "B", instant=True, legend="묶음")],
          "Incident Builder가 사건으로 만들지 않은 레코드·묶음 수(1시간마다 갱신). 대부분 반복 설정 경고라 정상.", no_value="기록 없음",
          options={"reduceOptions": {"calcs": ["lastNotNull"], "values": False}, "textMode": "value_and_name", "colorMode": "none", "graphMode": "none"},
          overrides=[{"matcher": {"id": "byFrameRefID", "options": "A"}, "properties": [{"id": "displayName", "value": "레코드"}]},
                     {"matcher": {"id": "byFrameRefID", "options": "B"}, "properties": [{"id": "displayName", "value": "묶음"}]}])
    reasons = ('| json | line_format `미분류 {{.records}}건({{.groups}}묶음) · 매분 설정 경고 {{or .by_reason_config_warning 0}} · '
               '형식 미지원 {{or .by_reason_unsupported_code_or_message_shape 0}} · 메시지 코드 없음 {{or .by_reason_missing_nxos_code 0}} · '
               'VRF 정책 로그 {{or .by_reason_vrf_policy_log 0}} · inventory 밖 장비 {{or .by_reason_source_not_in_network_inventory 0}}`')
    b.add("logs", "미분류 사유 (최근 요약)", 15, 5, 9, [loki(f'{{{HIST}, record="unclassified"}} ' + reasons, lines=3)],
          "사유별 레코드 수(최신 줄이 위). 매분 설정 경고 = CDP duplex/native VLAN mismatch처럼 반복되는 경고(사건 아님). "
          "형식 미지원이 늘면 새 로그 종류가 생긴 것이라 규칙 추가를 검토한다(장비별 목록은 data/incidents/*.unclassified.jsonl).", no_value="기록 없음",
          options={"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending"}, newline=True)
    b.add("logs", "NMSDIAG 진단 로그", 24, 8, 0, [loki(f'{RAW_DEV} |= "NMSDIAG"', lines=500)],
          "EEM 진단 표식 줄과 이어지는 진단 출력.", no_value="진단 로그 없음(EEM 미적용이면 정상)",
          options={"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending"}, newline=True)
    b.fold(fold)
    return b.json()


def traffic(net: dict, syn: dict, members: dict) -> dict:
    """NMS 4 (2026-11-26): port-level detail that NMS 2 does not show — traffic per cabled link with its neighbour,
    Port-channel member balance, error / discard trend, counter verdicts."""
    b = Board("nms-traffic", "NMS 4. 인터페이스 트래픽", "연결 링크별 트래픽(상대 장비·포트), Port-channel 멤버 균형, 오류·드롭 추이, 카운터 판정. 장비 요약은 NMS 2.")
    b.var(environment_var())
    b.var(snmp_device_var())
    b.var(interface_var())
    b.add("table", "연결 링크별 트래픽 (상대 장비·포트)", 24, 9, 0, [flux(link_traffic_query(LINK_NEIGHBORS))],
          "config/topology-links.csv에 있는 이 장비의 케이블 연결만. 상태 = 마지막 ifOperStatus, 현재 = 마지막 표본 bps, 누적 = 대시보드 기간의 바이트, "
          "사용률 = 수신·송신 중 큰 쪽 ÷ 링크 속도(ifHighSpeed). "
          "NX-OS는 ÷2^32 보정, 신뢰 불가 표본은 뺀다.", no_value="이 장비의 연결표 포트에 SNMP 표본 없음",
          transformations=[{"id": "organize", "options": {"indexByName": {"port": 0, "peer": 1, "oper": 2, "speed": 3, "bps_in": 4, "bps_out": 5, "util": 6, "bytes_in": 7, "bytes_out": 8},
                                                          "renameByName": {"port": "내 포트", "peer": "상대 장비·포트", "oper": "상태", "speed": "링크 속도", "bps_in": "현재 수신",
                                                                           "bps_out": "현재 송신", "util": "사용률", "bytes_in": "누적 수신", "bytes_out": "누적 송신"}}}],
          overrides=[by_name("상태", ("mappings", OPER_MAP), ("custom.cellOptions", {"type": "color-text"}), ("custom.width", 110))]
          + [by_name(n, ("unit", "bps"), ("decimals", 1), ("custom.cellOptions", {"type": "gauge", "mode": "basic"}),
                     ("color", {"mode": "fixed", "fixedColor": "blue"})) for n in ("현재 수신", "현재 송신")]
          + [by_name(n, ("unit", "decbytes"), ("decimals", 1)) for n in ("누적 수신", "누적 송신")] + util_columns(),
          options={"cellHeight": "sm", "showHeader": True}, newline=True)
    member_re = "|".join(sorted({re.sub(r"([\\^$*+?.()|\[\]{}/])", r"\\\1", key.split("|", 1)[1]) for key in members})) or "none"
    # bundle label by an if-chain on (device, ifName): dict.get per row took 60 s on one day of one device
    groups = {}
    for key, bundle in members.items():
        device, name = key.split("|", 1)
        groups.setdefault((device, bundle), []).append(name)
    chain = " else ".join(f'if r.device == {json.dumps(d)} and ({" or ".join(f"r.ifName == {json.dumps(n)}" for n in sorted(names))}) then {json.dumps(b)}'
                          for (d, b), names in sorted(groups.items())) + ' else ""' if groups else '""'
    pc = (BUCKET
          + 'from(bucket: bucket)\n  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n'
          + f'  |> filter(fn: (r) => r._measurement == "snmp_interface" and r.device == "${{device}}" and r.ifName =~ /^({member_re})$/ and (r._field == "ifHCInOctets" or r._field == "ifHCOutOctets"))\n'
          + f'  |> map(fn: (r) => ({{r with bundle: {chain}}}))\n'
          + '  |> filter(fn: (r) => r.bundle != "")\n'
          + octets_to_bps('r.bundle + " · " + r.ifName + (if r._field == "ifHCInOctets" then " in" else " out")'))
    b.add("timeseries", "Port-channel 멤버별 bps", 24, 9, 0, [flux(pc)],
          "topology-links.csv의 bundle 기준(Port-channel 합계 + 멤버). 멤버 선이 한쪽으로 몰리면 해시 불균형, 0이면 멤버 이탈을 의심한다.",
          no_value="이 장비에 Port-channel 멤버 데이터 없음(연결표에 없거나 SNMP 표본 없음)",
          defaults={"unit": "bps", **TIMESERIES_GAPS, "custom": {**TIMESERIES_GAPS["custom"], "showPoints": "never"}},
          options={"legend": {"displayMode": "table", "placement": "right", "calcs": ["lastNotNull", "max"]}, "tooltip": {"mode": "multi", "sort": "desc"}},
          newline=True)
    b.add("timeseries", "오류·드롭 추이 (폴링 간 증가량)", 14, 8, 0, [flux(errors_trend_query())],
          "늘어난 시점만 막대로(0은 그리지 않음). 위 '인터페이스'로 포트를 좁힌다. 한 폴링(30초)에 100만 넘게 늘면 카운터 이상으로 보고 뺀다.",
          no_value="이 기간 오류·드롭 증가 없음 (SNMP 표본이 없어도 비어 보임)",
          defaults={"unit": "short", "custom": {"drawStyle": "bars", "fillOpacity": 70, "lineWidth": 0, "stacking": {"mode": "normal"}}})
    b.add("table", "카운터 상태 (counter_suspect 구분)", 10, 8, 14, [flux(counter_state_query())],
          "Octets 표본 판정. 정상이 아닌 표본은 bps 그래프에서 빠진다. 2^32 단위(NX-OS)는 보정해서 그리므로 정상 취급.",
          no_value="SNMP 데이터 없음",
          transformations=[{"id": "organize", "options": {"indexByName": {"인터페이스": 0, "카운터": 1, "판정": 2, "표본 수": 3}}}],
          overrides=[by_name("판정", ("mappings", VERDICT), ("custom.cellOptions", {"type": "color-text"}))],
          options={"cellHeight": "sm", "showHeader": True}, newline=True)
    note = ("**Top Talker · IP·서비스별 통신**: 수집 미구성(후속 확장). SNMP 카운터로는 알 수 없고 NetFlow·SPAN 수집은 초기 범위에서 제외했다"
            " (README \"NetFlow\" 문단). 0이나 빈 그래프 대신 미구성임을 표시한다.")
    b.text("수집 미구성(후속 확장)", note, 24, 2, 0)
    return b.json()


INCIDENT_LIST = ("kind_label", "status_label", "lifecycle_label", "root_device", "targets_down", "targets_total", "confidence",
                 "ai_cause", "first_at", "last_event_at")


def incident_list_transform() -> list:
    """Newest state per incident, filtered by status / lifecycle, readable times (2026-11-26: organize by original names)."""
    fields = {"incident_id": {"aggregations": [], "operation": "groupby"}}
    fields.update({c: {"aggregations": ["last"], "operation": "aggregate"} for c in INCIDENT_LIST})
    # 2026-12-03: merged incidents' newest state line has these null ("Invalid date", "-"): keep the last known value
    fields["root_device"] = {"aggregations": ["lastNotNull"], "operation": "aggregate"}
    fields["last_event_at"] = {"aggregations": ["lastNotNull"], "operation": "aggregate"}
    fields["status_label"] = {"aggregations": ["last", "lastNotNull"], "operation": "aggregate"}  # second copy = "처리" button
    names = {"incident_id": "사건 ID", "status_label (last)": "상태", "status_label (lastNotNull)": "처리", "kind_label (last)": "종류", "root_device (lastNotNull)": "루트 장비",
             "targets_down (last)": "장애 대상", "targets_total (last)": "영향 대상 수", "first_at (last)": "최초 시각",
             "last_event_at (lastNotNull)": "최근 시각", "confidence (last)": "확신", "ai_cause (last)": "AI 원인 요약"}
    order = ["incident_id", "status_label (last)", "status_label (lastNotNull)", "kind_label (last)", "root_device (lastNotNull)", "targets_down (last)", "targets_total (last)",
             "first_at (last)", "last_event_at (lastNotNull)", "confidence (last)", "ai_cause (last)"]
    return [{"id": "extractFields", "options": {"source": "Line", "format": "json", "replace": True, "keepTime": True}},
            {"id": "convertFieldType", "options": {"conversions": [{"targetField": "last_event_at", "destinationType": "time"}],
                                                   "fields": {}}},
            {"id": "sortBy", "options": {"fields": {}, "sort": [{"field": "Time", "desc": False}]}},
            {"id": "groupBy", "options": {"fields": fields}},
            {"id": "filterByValue", "options": {"type": "include", "match": "all", "filters": [
                {"fieldName": "status_label (last)", "config": {"id": "regex", "options": {"value": "^(${status})$"}}},
                {"fieldName": "lifecycle_label (last)", "config": {"id": "regex", "options": {"value": "^(${lifecycle})$"}}}]}},
            {"id": "convertFieldType", "options": {"conversions": [{"targetField": "first_at (last)", "destinationType": "time"}], "fields": {}}},
            {"id": "sortBy", "options": {"fields": {}, "sort": [{"field": "last_event_at (lastNotNull)", "desc": True}]}},
            {"id": "formatTime", "options": {"timeField": "first_at (last)", "outputFormat": "MM/DD HH:mm", "useTimezone": True}},
            {"id": "formatTime", "options": {"timeField": "last_event_at (lastNotNull)", "outputFormat": "MM/DD HH:mm", "useTimezone": True}},
            {"id": "organize", "options": {"excludeByName": {"lifecycle_label (last)": True}, "renameByName": names,
                                           "indexByName": {n: i for i, n in enumerate(order)}}}]


SUMMARY_FIELDS = (("incident_id", "사건 ID"), ("kind_label", "종류"),  # transpose uses the first field as the (hidden) header ("status_label", "상태"), ("lifecycle_label", "진행"), ("root_device", "루트 장비"),
                  ("root_interface", "루트 포트·이웃"), ("failure_candidates", "장애 후보 장비"), ("targets_down", "장애 대상(현재 down)"),
                  ("targets_total", "영향 대상 수"), ("targets", "영향 대상"), ("first_at", "최초 로그 시각"), ("detected_at", "NMS 감지 시각"),
                  ("last_event_at", "마지막 근거 로그"), ("ai_status_label", "AI 분석"), ("confidence", "확신"), ("ai_cause", "AI 원인"),
                  ("ai_impact", "영향(AI)"))


STATE_OTHER_KEYS = ("record", "environment", "kind", "status", "lifecycle", "successor_id", "first_log_device", "ai_status",
                    "ai_basis", "analysis_version", "Time", "Line", "labels", "id", "tsNs", "detected_level")


ANSIBLE_ROWS = (  # (collect.yaml kind, 장애, 자동 조치) — 2026-12-03, shown as "Ansible 장애별 대응표" in NMS 5
    ("port_err_disabled", "포트 err-disable", "**BPDU Guard + 사용자 포트만 자동 복구**: 30초 대기 → shutdown / no shutdown → 30초 확인 → 판정. 다른 원인은 진단만"),
    ("l2_loop", "L2 루프 (BPDU Guard 2포트 이상, MAC flap)", "자동 조치 없음 → 원인 제거 후 **Grafana 승인 복구**(점검 → 승인)"),
    ("interface_link_failure", "링크 장애", "진단만"),
    ("port_channel_down", "Port-channel 장애", "진단만"),
    ("vpc_peer_link_down", "vPC peer-link · keep-alive", "진단만"),
    ("hsrp_role_change", "HSRP 역할 변경", "진단만"),
    ("mac_flapping", "MAC flapping 사건", "진단만"),
    ("device_restart", "장비 재부팅", "진단만"),
    ("cpu_high", "CPU · 메모리 과다", "진단만"),
    ("asa_failover", "ASA Failover", "진단만"),
)


def ansible_matrix(path: Path = ROOT / "config/collect.yaml") -> str:
    """Markdown table of what Ansible runs per incident kind, read from config/collect.yaml (no copy to drift)."""
    import yaml
    config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    table = config.get("commands") or {}
    common, kinds = table.get("common") or {}, table.get("kinds") or {}
    logins = ", ".join(["NX-OS(SSH)" if "nxos" in (config.get("only_os") or []) else ""] + [f"{d}(telnet)" for d in config.get("telnet_devices") or []]).strip(", ")

    def cell(kind):
        parts = []
        for os_name, label in (("nxos", "NX-OS"), ("ios", "IOS"), ("asa", "ASA")):
            cmds = (kinds.get(kind) or {}).get(os_name)
            if cmds:
                parts.append(f"**{label}** " + " · ".join(f"`{c}`" for c in cmds))
        return "<br>".join(parts) or "공통 명령만"

    lines = ["모든 진단은 **읽기 전용 show 명령만** 쓴다(running-config·startup-config·tech-support는 코드에서 거부). "
             f"공통: NX-OS {' · '.join(f'`{c}`' for c in common.get('nxos') or [])}, IOS {' · '.join(f'`{c}`' for c in common.get('ios') or [])}. "
             f"`<if>` = 사건 포트, `<po>` = 사건의 Port-channel. 접속 가능: {logins or '없음'} (그 밖의 장비는 no_login으로 기록, 계정을 만들지 않음). "
             f"빈도: 같은 장비·유형·포트 5분 1번, 일반 장애 장비당 30분 1번, MAC flap 장비+VLAN 10분 1번, 하루 {config.get('daily_max_devices', 200)}회(err-disable·루프 제외). "
             "자동 복구 정책: config/remediation.yaml(같은 포트 30분 1번·하루 3번, 5분 안 3포트 이상이면 중단, 최근 10분 관리자 설정 변경이면 건너뜀, 정지 스위치).",
             "", "| 장애 | Ansible 진단 명령 (추가분) | 자동 조치 |", "| --- | --- | --- |"]
    for kind, name, action in ANSIBLE_ROWS:
        lines.append(f"| {name} | {cell(kind)} | {action} |")
    return "\n".join(lines)


def ai_readable() -> str:
    """AI result JSON -> readable text (2026-11-26: the raw JSON was hard to read). Fixed slots: 3 causes, 8 facts,
    6 commands, 4 first actions, 4 recovery suggestions, 5 missing items."""
    ext = ['cause{i}="result.cause_candidates[{i}].cause", conf{i}="result.cause_candidates[{i}].confidence", '
           'basis{i}="result.cause_candidates[{i}].basis", und{i}="result.cause_candidates[{i}].undetermined"'.format(i=i) for i in range(3)]
    ext += [f'fact{i}="result.confirmed_facts[{i}]"' for i in range(8)]
    ext += [f'cd{i}="result.check_commands[{i}].device", cc{i}="result.check_commands[{i}].command", cp{i}="result.check_commands[{i}].purpose"' for i in range(6)]
    ext += [f'fa{i}="result.first_actions[{i}].action", fd{i}="result.first_actions[{i}].device", fc{i}="result.first_actions[{i}].command"' for i in range(4)]
    ext += [f'ra{i}="result.recovery_suggestions[{i}].action", rn{i}="result.recovery_suggestions[{i}].note", rc{i}="result.recovery_suggestions[{i}].changes_config"' for i in range(4)]
    ext += [f'miss{i}="result.missing_data[{i}]"' for i in range(5)]
    ext += ['impact="result.impact"', 'caution="result.caution"', 'ver="analysis_version"', 'model="model"']
    t = "■ 원인 후보 (AI 추정, 확정 아님 · 분석 버전 {{.ver}})\n"
    for i in range(3):
        t += (f"{{{{ if .cause{i} }}}}\n{i + 1}. {{{{.cause{i}}}}}  [확신 {{{{.conf{i}}}}}]\n   근거: {{{{.basis{i}}}}}\n"
              f"{{{{ if .und{i} }}}}   확인 안 된 것: {{{{.und{i}}}}}\n{{{{ end }}}}{{{{ end }}}}")
    t += "{{ if .impact }}\n■ 영향\n{{.impact}}\n{{ end }}"
    t += "\n■ 확인된 사실\n" + "".join(f"{{{{ if .fact{i} }}}}· {{{{.fact{i}}}}}\n{{{{ end }}}}" for i in range(8))
    t += "{{ if .fa0 }}\n■ 먼저 할 일\n{{ end }}" + "".join(
        f"{{{{ if .fa{i} }}}}· {{{{.fa{i}}}}}{{{{ if .fc{i} }}}}  →  {{{{.fd{i}}}}}# {{{{.fc{i}}}}}{{{{ end }}}}\n{{{{ end }}}}" for i in range(4))
    t += "{{ if .cd0 }}\n■ 확인 명령 (장비에서 직접 실행, NMS는 실행하지 않음)\n{{ end }}" + "".join(
        f"{{{{ if .cc{i} }}}}· {{{{.cd{i}}}}}# {{{{.cc{i}}}}}  — {{{{.cp{i}}}}}\n{{{{ end }}}}" for i in range(6))
    t += "{{ if .ra0 }}\n■ 복구 제안 (자동 복구 없음)\n{{ end }}" + "".join(
        f"{{{{ if .ra{i} }}}}· {{{{.ra{i}}}}}{{{{ if eq .rc{i} \"true\" }}}} [설정 변경]{{{{ end }}}}{{{{ if .rn{i} }}}} — {{{{.rn{i}}}}}{{{{ end }}}}\n{{{{ end }}}}" for i in range(4))
    t += "{{ if .miss0 }}\n■ 부족한 자료\n{{ end }}" + "".join(f"{{{{ if .miss{i} }}}}· {{{{.miss{i}}}}}\n{{{{ end }}}}" for i in range(5))
    t += "{{ if .caution }}\n■ 주의: {{.caution}}{{ end }}"
    return "| json " + ", ".join(ext) + " | line_format `" + t + "`"


def incidents() -> dict:
    """NMS 5 (2026-11-26 rework from user feedback): list -> selected incident summary, one timeline of the raw logs and
    the NMS decisions (why / when the state changed), readable AI analysis; raw JSON folded."""
    b = Board("nms-incidents", "NMS 5. 사건 이력",
              "① 사건 목록에서 사건 ID를 누른다 → ② 요약 ③ 타임라인(원본 로그와 NMS 판단을 시간순으로) ④ AI 분석. Loki source_kind=incident_summary, 14일 보존.",
              time_from="now-7d")
    b.var(environment_var())
    query = f'label_values({{{HIST}}}, incident_id)'
    b.var({"type": "custom", "name": "status", "label": "사건 상태",
           "query": "전체 : .*,열린 사건 : 감지|부분 복구,감지 : 감지,부분 복구 : 부분 복구,복구 : 복구",
           "current": {"selected": True, "text": "전체", "value": ".*"},
           "description": "NMS 1 열린 사건 숫자를 누르면 이 값이 정해진다 (2026-11-26)."})
    b.var({"type": "custom", "name": "lifecycle", "label": "진행 여부",
           "query": "진행 중 사건만 : 진행,병합·재분류 포함 : .*", "current": {"selected": True, "text": "진행 중 사건만", "value": "진행"},
           "description": "병합됨·재분류됨·대체됨은 다른 사건으로 합쳐졌거나 근거가 사라진 기록이다."})
    b.var({"type": "query", "name": "incident_id", "label": "사건 ID", "datasource": LOKI, "query": query, "definition": query,
           "refresh": 2, "sort": 0, "multi": False, "includeAll": False})
    b.add("table", "사건 목록 (사건마다 최신 상태)", 24, 9, 0, [loki(f'{{{HIST}, record="state"}}', lines=5000)],
          "보존 기간 14일 전체(대시보드 시간 범위와 상관없음), 최근 로그가 늦은 사건이 위. 사건 ID를 누르면 아래가 그 사건으로 바뀐다. "
          "확신·AI 원인은 AI 분석이 끝난 사건만 채워진다.",
          no_value="-", time_from="14d", transformations=incident_list_transform(),
          overrides=incident_link() + [close_button(), by_name("상태", ("mappings", STATUS_COLORS), ("custom.cellOptions", {"type": "color-text"}), ("custom.width", 80)),
                                       by_name("사건 ID", ("custom.width", 175)), by_name("종류", ("custom.width", 130)),
                                       by_name("루트 장비", ("custom.width", 85)), by_name("장애 대상", ("custom.width", 75)),
                                       by_name("영향 대상 수", ("custom.width", 90)), by_name("최초 시각", ("custom.width", 100)),
                                       by_name("최근 시각", ("custom.width", 100), NO_DATE), by_name("확신", ("custom.width", 55))],
          options={"cellHeight": "sm", "showHeader": True}, newline=True)
    sel = f'{{{HIST}, incident_id="$incident_id"'
    b.row("선택한 사건: $incident_id")
    b.add("table", "사건 요약", 8, 13, 0, [loki(sel + ', record="state"}', lines=1)],
          "선택한 사건의 최신 기록. 최초 로그 = 장애 첫 로그 시각, NMS 감지 = Incident Builder가 사건을 만든 시각, 마지막 근거 로그 = 사건에 붙은 가장 늦은 로그.",
          no_value="-", time_from="14d",  # noValue also fills empty cells (root_interface of a keepalive incident)
          transformations=[{"id": "extractFields", "options": {"source": "Line", "format": "json", "replace": True, "keepTime": False}},
                           {"id": "limit", "options": {"limitField": 1}},
                           {"id": "convertFieldType", "options": {"conversions": [{"targetField": f, "destinationType": "time"} for f in ("first_at", "detected_at", "last_event_at")], "fields": {}}},
                           {"id": "formatTime", "options": {"timeField": "first_at", "outputFormat": "YYYY/MM/DD HH:mm:ss", "useTimezone": True}},
                           {"id": "formatTime", "options": {"timeField": "detected_at", "outputFormat": "YYYY/MM/DD HH:mm:ss", "useTimezone": True}},
                           {"id": "formatTime", "options": {"timeField": "last_event_at", "outputFormat": "YYYY/MM/DD HH:mm:ss", "useTimezone": True}},
                           # includeByName + indexByName dropped some rows on Grafana 13.2: exclude the rest instead
                           {"id": "organize", "options": {"excludeByName": {k: True for k in STATE_OTHER_KEYS},
                                                          "indexByName": {k: i for i, (k, _) in enumerate(SUMMARY_FIELDS)},
                                                          "renameByName": dict(SUMMARY_FIELDS)}},
                           {"id": "organize", "options": {"renameByName": {"status_label": "상태", "lifecycle_label": "진행", "root_device": "루트 장비"},
                                                          "indexByName": {n: i for i, n in enumerate(["사건 ID", "종류", "상태", "진행", "루트 장비"])}}},
                           {"id": "transpose", "options": {"firstFieldName": "항목", "restFieldsName": "내용"}}],
          overrides=[by_name("항목", ("custom.width", 130),
                             ("mappings", [{"type": "value", "options": {"status_label": {"text": "상태", "index": 0}, "lifecycle_label": {"text": "진행", "index": 1},
                                                                          "root_device": {"text": "루트 장비", "index": 2}}}]))],
          options={"cellHeight": "sm", "showHeader": False})
    evidence = (sel + ', record="evidence"} | json raw="raw", dev="device" '
                '| line_format `{{.dev}}  {{ regexReplaceAll "^.*(%[A-Z][A-Z0-9_]*-[0-7]-)" .raw "${1}" }}` ' + LEVEL
                + ' | keep level, detected_level, dev')
    # 2026-11-26: the decision line carries its evidence (incident_summary evidence_lines); clicking the line opens
    # log details with log_1..log_8 only (keep drops the parser labels)
    logs = ", ".join(f'log_{i + 1}="evidence_lines[{i}]"' for i in range(8))
    decision = (sel + ', record="state"} | json st="status_label", down="targets_down", total="targets_total", life="lifecycle_label", '
                'ai="ai_status_label", cause="ai_cause", tg="targets", n="evidence_total", ' + logs + ' '
                '| line_format `▶ NMS 판단: {{.st}} · 장애 {{.down}}/{{.total}} · {{.life}} · AI {{.ai}}{{ if .cause }} — {{.cause}}{{ end }}'
                '{{ if .tg }}\n   대상: {{ regexReplaceAll "[\\\\[\\\\]\\"]" .tg "" }}{{ end }}'
                '{{ if .log_1 }}\n   근거 로그 {{.n}}건 — 줄을 누르면 최근 원본 로그(log_1~){{ end }}` '
                '| label_format level=`{{ if eq .st "감지" }}error{{ else if eq .st "부분 복구" }}warning{{ else }}info{{ end }}` '
                '| label_format detected_level=`{{ .level }}` | keep level, detected_level, ' + ", ".join(f"log_{i + 1}" for i in range(8))
                + ' | drop ' + ", ".join(f'log_{i + 1}=""' for i in range(8)))  # empty slots would show as blank rows
    b.add("logs", "타임라인 — 원본 로그와 NMS 판단 (최신이 위)", 16, 13, 8, [loki(evidence, "A", lines=500), loki(decision, "B", lines=200)],
          "장비 원본 로그(근거)와 '▶ NMS 판단' 줄을 시간순으로 섞어 보여 준다. 판단 줄은 상태·장애 대상 수·AI 상태가 바뀌거나 새 근거 로그가 붙을 때마다 한 줄씩 생긴다. "
          "판단 줄 바로 아래(이전 시각)의 원본 로그가 그 변화의 이유다. 판단 줄을 누르면 그 판단에 쓰인 최근 원본 로그(log_1~log_8, KST)가 아래에 펼쳐진다"
          "(2026-11-26 이후 새로 기록된 판단부터). 원본 로그 시각 = 서버 수신 시각.",
          no_value="위 사건 목록에서 사건 ID를 누르세요", time_from="14d",
          options={"showTime": True, "showLabels": False, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": True,
                   "dedupStrategy": "none"}, newline=True)
    b.add("logs", "AI 분석 (읽기 쉬운 형태)", 24, 24, 0, [loki(sel + ', record="ai"} ' + ai_readable(), lines=1)],
          "가장 최근 AI 분석 결과 1건(이전 버전은 맨 아래 원본 JSON). 묶음 분석의 다른 사건은 대표 사건에만 결과가 있다(Discord 메시지에 대표 사건 ID). "
          "AI는 추정이며 확정이 아니다. 원본 JSON은 맨 아래 접힌 행.",
          no_value="AI 결과 없음(분석 전·실패·한도 초과·묶음 대표가 아님)", time_from="14d",
          options={"showTime": True, "showLabels": False, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": False,
                   "dedupStrategy": "none"}, newline=True)
    # 2026-12-03: the show commands Ansible ran for this incident and their output (incident_summary record=collected).
    # Loki sets detected_level=error when the output contains "input error" etc.; these are command outputs, not errors.
    # dedup exact: Loki keeps an identical line pushed twice (same time, same text) as two lines; show it once.
    b.add("logs", "Ansible 진단 — 실행한 명령과 출력", 24, 20, 0,
          [loki(sel + ', record="collected"} | json | label_format detected_level="unknown" | line_format `▶ {{.device}}# {{.command}}   (수집 {{.collected_kst}})\n{{.output}}`', lines=200)],
          "사건이 생긴 뒤 서버가 Ansible로 장비에 접속해 실행한 읽기 전용 show 명령과 그 출력(AI 분석에 들어간 자료와 같음). "
          "출력 시각은 수집 시각이며 장애 순간이 아니다. running-config는 실행하지 않는다. 비밀값은 수집할 때 가린다. 장애별 명령은 아래 'Ansible 장애별 대응표'.",
          no_value="Ansible 수집 없음(접속 수단 없는 장비·수집 대상 아님·수집 전)", time_from="14d",
          options={"showTime": False, "showLabels": False, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": False,
                   "dedupStrategy": "exact"}, newline=True)
    # 2026-12-02: Ansible automation history (scripts/detector.py pushes source_kind=automation straight to Loki, no Alloy change)
    b.row("자동화 이력 (Ansible 진단·자동 복구)")
    b.add("table", "자동화 작업 (최근이 위)", 24, 8, 0,
          [loki('{source_kind="automation", environment="$environment", phase="end"}', lines=500)],
          "감지기(scripts/detector.py)가 실행한 진단·루프 추적·포트 복구의 끝 기록. status: recovered 자동 복구 완료, reblocked 다시 차단(현장 확인 필요), "
          "ok 진단 완료, not_errdisabled 이미 풀림, no_login 접속 수단 없음, daily_cap 하루 상한, failed·timeout 실패. 결과 원문은 서버 data/remediation, data/evidence/diag.",
          no_value="자동화 기록 없음", time_from="7d",
          transformations=[{"id": "extractFields", "options": {"source": "Line", "format": "json", "replace": True, "keepTime": False}},
                           {"id": "organize", "options": {"includeByName": {k: True for k in ("ts", "device", "job", "event_type", "intf", "ports", "status", "mode", "approved_by", "duration_sec", "event_id")},
                                                          "indexByName": {k: i for i, k in enumerate(("ts", "device", "job", "event_type", "intf", "ports", "status", "mode", "approved_by", "duration_sec", "event_id"))},
                                                          "renameByName": {"ts": "시각", "device": "장비", "job": "작업", "event_type": "장애 유형", "intf": "포트",
                                                                           "ports": "함께 막힌 포트", "status": "결과", "mode": "방식", "approved_by": "승인자",
                                                                           "duration_sec": "걸린 시간(초)", "event_id": "작업 ID"}}},
                           {"id": "sortBy", "options": {"sort": [{"field": "시각", "desc": True}]}}],
          overrides=[by_name("결과", ("mappings", [{"type": "value", "options": {
              "recovered": {"text": "복구 완료", "color": "green", "index": 0}, "reblocked": {"text": "현장 확인 필요", "color": "red", "index": 1},
              "failed": {"text": "실패", "color": "red", "index": 2}, "timeout": {"text": "시간 초과", "color": "red", "index": 3},
              "ok": {"text": "진단 완료", "color": "blue", "index": 4}, "dry_run": {"text": "점검만(변경 없음)", "color": "blue", "index": 5},
              "not_errdisabled": {"text": "이미 정상", "color": "green", "index": 6}}}]), ("custom.cellOptions", {"type": "color-text"})),
                     by_name("방식", ("mappings", [{"type": "value", "options": {
              "auto": {"text": "자동", "index": 0}, "manual": {"text": "관리자 승인", "color": "orange", "index": 1}}}]))],
          options={"cellHeight": "sm", "showHeader": True}, newline=True)
    b.text("Ansible 장애별 대응표 (config/collect.yaml에서 자동 생성)", ansible_matrix(), 24, 14, 0, newline=True)
    fold = b.row("원본 기록 (관리용, 눌러서 펼침)", collapsed=True)
    b.add("table", "상태 변화 기록 (원본 필드)", 24, 7, 0, [loki(sel + ', record="state"}', lines=200)],
          "사건 이력에 기록된 상태 줄 그대로. 기록 시각 = 판단이 바뀐 시각.", no_value="-", time_from="14d",
          transformations=[{"id": "extractFields", "options": {"source": "Line", "format": "json", "replace": True, "keepTime": True}},
                           {"id": "organize", "options": {"includeByName": {k: True for k in ("Time", "status_label", "lifecycle_label", "targets_down", "targets_total", "ai_status_label", "confidence", "analysis_version")},
                                                          "renameByName": {"Time": "기록 시각", "status_label": "상태", "lifecycle_label": "진행", "targets_down": "Down 대상",
                                                                           "targets_total": "영향 대상", "ai_status_label": "AI", "confidence": "확신", "analysis_version": "분석 버전"}}},
                           {"id": "sortBy", "options": {"sort": [{"field": "기록 시각", "desc": True}]}}],  # newest first (2026-11-26)
          newline=True)
    b.add("logs", "AI 결과 원본 JSON", 24, 10, 0, [loki(sel + ', record="ai"}', lines=20)],
          "저장된 AI 분석 결과 JSON 전체.", no_value="AI 결과 없음", time_from="14d",
          options={"showTime": True, "wrapLogMessage": True, "prettifyLogMessage": True, "sortOrder": "Descending"}, newline=True)
    b.fold(fold)
    return b.json()


ANSIBLE_JOB_NAMES = [{"type": "value", "options": {"diagnose": {"text": "진단", "index": 0}, "loop": {"text": "루프 추적", "index": 1},
                                                    "recover": {"text": "포트 복구", "index": 2}}}]
ANSIBLE_RESULT = [{"type": "value", "options": {
    "ok": {"text": "진단 완료", "color": "blue", "index": 0}, "partial": {"text": "일부 수집", "color": "orange", "index": 1},
    "recovered": {"text": "복구 완료", "color": "green", "index": 2}, "reblocked": {"text": "다시 차단(현장 확인)", "color": "red", "index": 3},
    "failed": {"text": "실패", "color": "red", "index": 4}, "unreachable": {"text": "접속 불가", "color": "red", "index": 5},
    "timeout": {"text": "시간 초과", "color": "red", "index": 6}, "dry_run": {"text": "점검만(변경 없음)", "color": "text", "index": 7},
    "not_errdisabled": {"text": "이미 정상", "color": "text", "index": 8}, "rejected": {"text": "거절", "color": "text", "index": 9},
    "no_login": {"text": "로그인 정보 없음", "color": "red", "index": 10}, "daily_cap": {"text": "하루 상한", "color": "orange", "index": 11}}}]
ANSIBLE_LINK = [{"type": "value", "options": {"trigger": {"text": "원인 로그 일치", "index": 0},
                                               "remediation": {"text": "포트 차단 사건 연결", "index": 1}}}]


def ansible_select_link(field_title: str = "사건 ID") -> dict:
    return {"matcher": {"id": "byName", "options": field_title},
            "properties": [{"id": "links", "value": [
                {"title": "이 사건의 Ansible 작업 보기", "url": "/d/nms-ansible/?var-environment=${environment}&var-incident_id=${__value.raw}&${__url_time_range}"},
                {"title": "사건 이력(NMS 5)에서 보기", "url": "/d/nms-incidents/?var-environment=${environment}&var-incident_id=${__value.raw}&${__url_time_range}"}]}]}


def ansible() -> dict:
    """NMS 6 (2026-12-03, user request): what Ansible did for one incident, matched exactly.

    Two kinds of Ansible work: (1) the detector's diagnosis / loop trace / port recovery, linked to an incident only when
    a log line that started the job is in the incident's evidence (trigger_event_ids = builder event ids) or the
    port-block view names the job; (2) the evidence collection, stored per incident id from the start."""
    b = Board("nms-ansible", "NMS 6. Ansible 작업",
              "사건 ID를 고르면 그 사건에서 Ansible이 한 일(감지기 진단·루프 추적·포트 복구, 사건 증거 수집)을 시간순으로 본다. "
              "작업과 사건은 '원인 로그 event_id 일치' 또는 '포트 차단 사건 연결'일 때만 묶는다(시간만으로 묶지 않음).",
              time_from="now-7d")
    b.var(environment_var())
    query = f'label_values({{{HIST}, record=~"ansible_job|collected"}}, incident_id)'
    b.var({"type": "query", "name": "incident_id", "label": "사건 ID", "datasource": LOKI, "query": query, "definition": query,
           "refresh": 2, "sort": 0, "multi": False, "includeAll": False})
    jobs_cols = {"incident_id": "사건 ID", "started_kst": "시작(KST)", "device": "장비", "job": "작업", "event_type": "장애 유형",
                 "intf": "포트", "status": "결과", "duration_sec": "걸린 시간(초)", "mode": "방식", "approved_by": "승인자",
                 "link": "사건 연결", "job_id": "작업 ID"}
    b.add("table", "사건별 감지기 Ansible 작업 (진단·루프 추적·포트 복구)", 24, 8, 0,
          [loki(f'{{{HIST}, record="ansible_job"}}', lines=2000)],
          "감지기(scripts/detector.py)가 장애 로그를 보고 Ansible로 실행한 작업. 2026-12-03 이후 작업부터 원인 로그 event_id가 기록되어 "
          "사건에 정확히 연결된다(그 전 작업은 포트 차단 사건으로 연결된 복구만). 사건 ID를 누르면 아래가 그 사건으로 바뀐다.",
          no_value="아직 사건에 연결된 감지기 작업 없음", time_from="14d",
          transformations=[{"id": "merge", "options": {}},  # one table even when the result comes in several frames
                           {"id": "extractFields", "options": {"source": "Line", "format": "json", "replace": True, "keepTime": False}},
                           {"id": "organize", "options": {"includeByName": {k: True for k in jobs_cols}, "renameByName": jobs_cols,
                                                          "indexByName": {k: i for i, k in enumerate(jobs_cols)}}},
                           {"id": "sortBy", "options": {"fields": {}, "sort": [{"field": "시작(KST)", "desc": True}]}}],
          overrides=[ansible_select_link(), by_name("작업", ("mappings", ANSIBLE_JOB_NAMES)),
                     by_name("결과", ("mappings", ANSIBLE_RESULT), ("custom.cellOptions", {"type": "color-text"})),
                     by_name("사건 연결", ("mappings", ANSIBLE_LINK)), by_name("방식", ("mappings", [{"type": "value", "options": {
                         "auto": {"text": "자동", "index": 0}, "manual": {"text": "관리자 승인", "index": 1}}}])),
                     by_name("사건 ID", ("custom.width", 175))],
          options={"cellHeight": "sm", "showHeader": True}, newline=True)
    collect_cols = {"incident_id": "사건 ID", "collected_kst (lastNotNull)": "수집(KST)", "device (lastNotNull)": "장비",
                    "command (count)": "실행한 명령 수", "status (lastNotNull)": "수집 결과"}
    b.add("table", "사건별 증거 수집 (사건이 생긴 뒤 Ansible show 명령, 사건 ID로 저장)", 24, 8, 0,
          [loki(f'{{{HIST}, record="collected"}}', lines=5000)],
          "Incident Builder가 사건을 만든 뒤 수집기(scripts/evidence_collect.py)가 장비에 접속해 실행한 읽기 전용 show 명령. "
          "처음부터 사건 ID로 저장되므로 지난 사건도 정확하다. 사건 ID를 누르면 아래가 그 사건으로 바뀐다.",
          no_value="증거 수집 기록 없음", time_from="14d",
          transformations=[{"id": "merge", "options": {}},  # one table even when the result comes in several frames
                           {"id": "extractFields", "options": {"source": "Line", "format": "json", "replace": True, "keepTime": False}},
                           {"id": "groupBy", "options": {"fields": {"incident_id": {"aggregations": [], "operation": "groupby"},
                                                                    "collected_kst": {"aggregations": ["lastNotNull"], "operation": "aggregate"},
                                                                    "device": {"aggregations": ["lastNotNull"], "operation": "aggregate"},
                                                                    "command": {"aggregations": ["count"], "operation": "aggregate"},
                                                                    "status": {"aggregations": ["lastNotNull"], "operation": "aggregate"}}}},
                           {"id": "organize", "options": {"renameByName": collect_cols, "indexByName": {k: i for i, k in enumerate(collect_cols)}}},
                           {"id": "sortBy", "options": {"fields": {}, "sort": [{"field": "수집(KST)", "desc": True}]}}],
          overrides=[ansible_select_link(), by_name("수집 결과", ("mappings", ANSIBLE_RESULT), ("custom.cellOptions", {"type": "color-text"})),
                     by_name("사건 ID", ("custom.width", 175))],
          options={"cellHeight": "sm", "showHeader": True}, newline=True)
    sel = f'{{{HIST}, incident_id="$incident_id"'
    b.row("선택한 사건: $incident_id")
    b.add("logs", "사건 정보", 24, 4, 0,
          [loki(sel + ', record="state"} | json | line_format `{{.kind_label}} · {{.status_label}} · 루트 장비 {{.root_device}}'
                '{{ if .ai_cause }} · AI 원인: {{.ai_cause}}{{ end }}` | label_format detected_level="unknown"', lines=1)],
          "선택한 사건의 최신 상태 기록 1줄(시각 = 기록 시각).", no_value="위 표에서 사건 ID를 누르세요", time_from="14d",
          options={"showTime": True, "showLabels": False, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": False,
                   "dedupStrategy": "none"}, newline=True)
    first_logs = (sel + ', record="evidence"} | json | label_format detected_level="unknown" | line_format '
                  '`① 장애 로그   {{.device}}  {{ regexReplaceAll "^.*(%[A-Z][A-Z0-9_]*-[0-7]-)" .raw "${1}" }}`')
    flow = (sel + ', record=~"ansible_job|collected|ai"} | json | label_format detected_level="unknown" | line_format `'
            # the stream label job="nms" hides the JSON field "job": json puts it in job_extracted
            '{{ if eq .record "ansible_job" }}② 감지기 Ansible '
            '{{ if eq .job_extracted "diagnose" }}진단{{ else if eq .job_extracted "loop" }}루프 추적{{ else if eq .job_extracted "recover" }}포트 복구{{ else }}{{.job_extracted}}{{ end }}'
            ' 시작 → {{ if eq .status "ok" }}진단 완료{{ else if eq .status "partial" }}일부 수집{{ else if eq .status "recovered" }}복구 완료'
            '{{ else if eq .status "reblocked" }}다시 차단(현장 확인){{ else if eq .status "no_login" }}로그인 정보 없음{{ else }}{{.status}}{{ end }}'
            '{{ if .duration_sec }} ({{.duration_sec}}초){{ end }}'
            '   장비 {{.device}}{{ if .intf }} {{.intf}}{{ end }} · 작업 {{.job_id}} · '
            '{{ if eq .link "trigger" }}원인 로그 일치{{ else }}포트 차단 사건 연결{{ end }}'
            '{{ else if eq .record "collected" }}③ 증거 수집  {{.device}}# {{.command}}'
            '{{ else }}④ AI 분석 완료 (모델 {{.model}}){{ end }}`')
    first = loki(first_logs, "B", lines=5)
    first["direction"] = "forward"   # the first 5 log lines of the incident (what started it), not the newest
    b.add("logs", "Ansible 흐름 — ① 처음 장애 로그 5줄 → ② 감지기 작업 → ③ 증거 수집 → ④ AI (최신이 위)", 24, 14, 0,
          [loki(flow, "A", lines=400), first],
          "① 사건의 처음 장애 로그 5줄(서버 수신 시각, 전체는 NMS 5 타임라인) ② 감지기 Ansible 작업 시작 시각과 결과·걸린 시간 "
          "③ 증거 수집 명령(수집 시각) ④ AI 분석 완료 시각. 감지기 작업은 원인 로그 event_id가 이 사건 근거와 같을 때만 나온다.",
          no_value="이 사건의 기록 없음", time_from="14d",
          options={"showTime": True, "showLabels": False, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": True,
                   "dedupStrategy": "exact"}, newline=True)
    b.add("logs", "감지기 Ansible — 실행한 명령과 출력", 12, 20, 0,
          [loki(sel + ', record="ansible_output"} | json | label_format detected_level="unknown" | line_format '
                '`▶ [{{.job_id}}] {{.device}}# {{.command}}   (수집 {{.collected_kst}})\n{{.output}}`', lines=300)],
          "감지기 작업(진단·루프 추적·복구 전 증거)이 장비에서 실행한 show 명령과 출력. 비밀값은 수집할 때 가린다.",
          no_value="이 사건에 연결된 감지기 작업 없음(2026-12-03 이전 작업이거나 작업 없음)", time_from="14d",
          options={"showTime": False, "showLabels": False, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": False,
                   "dedupStrategy": "exact"})
    b.add("logs", "사건 증거 수집 — 실행한 명령과 출력", 12, 20, 12,
          [loki(sel + ', record="collected"} | json | label_format detected_level="unknown" | line_format '
                '`▶ {{.device}}# {{.command}}   (수집 {{.collected_kst}})\n{{.output}}`', lines=200)],
          "사건이 생긴 뒤 수집기가 실행한 읽기 전용 show 명령과 출력(AI 분석에 들어간 자료와 같음). running-config는 실행하지 않는다.",
          no_value="Ansible 수집 없음(접속 수단 없는 장비·수집 대상 아님·수집 전)", time_from="14d",
          options={"showTime": False, "showLabels": False, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": False,
                   "dedupStrategy": "exact"}, newline=True)
    row = b.row("Ansible 장애별 대응표 (config/collect.yaml)", collapsed=True)
    b.text("장애 종류별로 Ansible이 실행하는 명령", ansible_matrix(), 24, 14, 0, newline=True)
    b.fold(row)
    return b.json()


def generate(inventory: Path, synthetic: Path, topology: Path) -> dict:
    net, syn, members = devices(inventory), devices(synthetic), bundle_members(topology)
    HIGH_WORD_DEVICES[:] = nxos_devices(inventory)
    global TOPO
    TOPO = topology_map(inventory, topology, ROOT / "config/interface-aliases.csv")
    IP_NAMES.clear()
    IP_NAMES.update(ip_names(inventory))
    LINK_NEIGHBORS.clear()
    LINK_NEIGHBORS.update(link_neighbors(topology, ROOT / "config/interface-aliases.csv"))
    NAMEIF_ZONES.clear()
    NAMEIF_ZONES.update(nameif_zones(ROOT / "config/vrf-zones.csv"))
    global ASA_DEVICES
    asa = sorted({row["device"] for path in (inventory, synthetic) for row in read_csv(path) if row.get("os") == "asa" and row.get("device")})
    ASA_DEVICES = "|".join(asa) or "none"
    return {"nms-overview.json": overview(net, syn), "nms-device.json": device_detail(net, syn),
            "nms-logs.json": logs_diag(net, syn), "nms-traffic.json": traffic(net, syn, members),
            "nms-incidents.json": incidents(), "nms-ansible.json": ansible()}


def render(board: dict) -> str:
    return json.dumps(board, ensure_ascii=False, indent=2) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--inventory", type=Path, default=ROOT / "inventory.csv")
    parser.add_argument("--synthetic-inventory", type=Path, default=ROOT / "config/inventory.synthetic.csv")
    parser.add_argument("--topology", type=Path, default=ROOT / "config/topology-links.csv")
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR)
    parser.add_argument("--check", action="store_true", help="exit 1 if the files on disk differ from the generated ones")
    args = parser.parse_args()
    boards = generate(args.inventory, args.synthetic_inventory, args.topology)
    stale = [name for name, board in boards.items()
             if not (args.out_dir / name).exists() or (args.out_dir / name).read_text(encoding="utf-8") != render(board)]
    if args.check:
        print("stale: " + ", ".join(stale) if stale else "up to date")
        return 1 if stale else 0
    for name, board in boards.items():
        (args.out_dir / name).write_text(render(board), encoding="utf-8")
    print(f"wrote {len(boards)} dashboards to {args.out_dir} ({len(stale)} changed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
