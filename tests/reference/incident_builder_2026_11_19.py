#!/usr/bin/env python3
"""Build a conservative incident snapshot from known NX-OS syslog messages.

Classify records and project incident history from an append-only local ledger.
"""

import argparse
import csv
import fcntl
import hashlib
import importlib.util
import io
import json
import os
import sqlite3
import tempfile
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = Path("/var/log/remote/network-events.jsonl")
DEFAULT_OUTPUT = ROOT / "data/incidents/incident-snapshot.jsonl"
SYSLOG = re.compile(r"%([A-Z0-9_]+)-([0-7])-([A-Z0-9_]+):\s*(.*)")
LINK_FAILURE = re.compile(r"Interface\s+(\S+)\s+is down\s*\(Link failure\)", re.I)
OSPF_ADJCHANGE = re.compile(r"Nbr\s+(\S+)\s+on\s+(\S+)\s+went\s+(\S+)", re.I)
OSPF_NBRSTATE = re.compile(r"Nbr\s+(\S+)\s+on\s+(\S+)\s+from\s+\S+\s+to\s+(\S+)", re.I)
BGP_ADJCHANGE = re.compile(r"neighbor\s+(\S+)\s+(Up|Down)\b", re.I)
STP_GUARD = re.compile(r"(?:Root|Loop) guard (?:unblocking|blocking) port\s+(\S+)\s+on\s+(\S+)", re.I)
INTERFACE_UP = re.compile(r"Interface\s+(\S+)\s+is up\b", re.I)
ETHERNET = re.compile(r"^(?:e|et|eth|ethernet)(\d+)/(\d+)$", re.I)
GIGABIT = re.compile(r"^(?:gi|gig|gigabitethernet)(\d+)/(\d+)$", re.I)
PORT_CHANNEL = re.compile(r"(?:Po|Port-channel)(\d+)$", re.I)
LEGACY_DIAG = re.compile(r"NMSDIAG ([0-9a-f]{20})")
DEVICE_REPEAT = re.compile(r"\s*\(message repeated (\d+) times?\)$")
DIAG_PART = re.compile(r"([1-9]\d*)/([1-9]\d*)")
# --- unverified_format: shapes below are NOT confirmed by PNET captures yet (see README) ---
# NX-OS alphanumeric fallbacks: "/" is sent as "x" (or "X") between digits and restored here.
DIAG_TRIGS = ("LINK", "PO", "OSPF", "BGP", "STP", "VPC", "HSRP", "TEST")
DIAG_V1_SPACE = re.compile(r"NMSDIAGV1 ([A-Z0-9]+)(?: ([A-Za-z]+\d+(?:[xX]\d+)*))?")
DIAG_V1_COMPACT = re.compile(r"NMSDIAGV1(" + "|".join(DIAG_TRIGS) + r")([A-Z]+\d+(?:[xX]\d+)*)?")
# IOS link / line protocol and IOS EEM "action syslog" output (%HA_EM-<sev>-LOG: <applet>: <msg>).
IOS_LINK_UPDOWN = re.compile(r"Interface\s+(\S+?),\s+changed state to (down|up)", re.I)
IOS_LINEPROTO_UPDOWN = re.compile(r"Line protocol on Interface\s+(\S+?),\s+changed state to (down|up)", re.I)
HA_EM_APPLET = re.compile(r"([A-Za-z0-9_.-]+):\s+(NMSDIAG.*)")
# NX-OS vPC peer-link messages (e.g. "%VPC-2-VPC_SUSP_ALL_VPC: Peer-link going down, ...") and HSRP shapes.
# ASA interface line protocol and failover (codes from Cisco ASA syslog guide; shapes not captured from PNET).
ASA_LINE_PROTOCOL = re.compile(r"Line protocol on Interface\s+(\S+?),\s+changed state to (down|up)", re.I)
ASA_FAILOVER_CODES = {"104001": "switch_to_active", "104002": "switch_to_standby",
                      "103001": "mate_no_response", "105005": "failover_link_lost"}
VPC_PEER_LINK = re.compile(r"peer[- ]?link\b.*?\b(going down|down|up|restored)\b", re.I)
# --- end unverified_format ---
PORT_MEMBER = re.compile(r"(\S+):\s+(\S+)\s+is (up|down)\b", re.I)
HSRP = re.compile(r"Interface\s+(\S+).*?\bGrp\s+(\d+)\s+state changed from (\S+) to (\S+)(.*)", re.I)
OSPF_PROCESS = re.compile(r"\bProcess\s+([^, ]+)", re.I)
VRF = re.compile(r"\bvrf[ :=]+[\x27\x22]?([\w.-]+)", re.I)
WINDOW = timedelta(seconds=120)
LINK_KINDS = {"interface_link_failure", "port_channel_down"}
# NMSDIAG v1 trig -> incident kinds it may attach to (docs/stage1-eem-correlation.md 2.2).
# OSPF also matches a link incident that absorbed OSPF evidence. VPC/HSRP/TEST have no kind yet.
DIAG_TRIG_KINDS = {
    "LINK": {"interface_link_failure"},
    "PO": {"port_channel_down"},
    "OSPF": {"ospf_neighbor_down"},
    "BGP": {"bgp_neighbor_down"},
    "STP": {"stp_rootguard_block", "stp_loopguard_block"},
}
DIAG_WINDOW = (timedelta(seconds=-5), timedelta(seconds=60))  # proposal; tune after PNET timing
DIAG_DUPLICATE = timedelta(seconds=10)
EEM_MODES = {"full", "marker", "none"}
DIAG_FORMATS = {"v1", "v1_space", "v1_compact"}
# Topology chain grouping (config/topology-links.csv). Thresholds are tunables, not topology data.
TOPOLOGY_FIELDS = ("a_device", "a_if", "b_device", "b_if", "bundle", "vpc_id", "link_role", "source", "verified", "note")
DEVICE_CANDIDATE_MIN_LINKS = 3       # at least this many of the device's links down together
DEVICE_CANDIDATE_MIN_FRACTION = 0.5  # and at least this share of its links with known ports
DEVICE_CANDIDATE_MIN_NEIGHBORS = 2   # reported toward at least this many different neighbor devices
# SNMP evidence (InfluxDB measurement snmp_interface, Telegraf IF-MIB names). Error/discard counters are
# not collected in production yet; when absent they are reported as "missing", never as 0.
SNMP_FIELDS = ("ifAdminStatus", "ifOperStatus", "ifHCInOctets", "ifHCOutOctets",
               "ifInErrors", "ifOutErrors", "ifInDiscards", "ifOutDiscards")
ERROR_FIELDS = ("ifInErrors", "ifOutErrors", "ifInDiscards", "ifOutDiscards")
INT64_MAX = 2**63 - 1  # Telegraf clamps out-of-range counters here (seen on PNET n9k-1 since 2026-11-17)
# A nonzero counter increment that is an exact multiple of 2^32 means only the high word moves (PNET n9k-1
# NX-OS virtual, 2026-11-19). Real counters do that with probability ~2^-32 per poll: the field is untrusted.
HIGH_WORD = 2**32
SNMP_WINDOW = timedelta(seconds=300)
SNMP_AFTER = timedelta(seconds=120)
SNMP_POLL = timedelta(seconds=30)
PRODUCTION_SNMP_BUCKETS = {"network-snmp", "network-flow"}


def normalize_interface(value: str) -> str | None:
    """Eth1/1 = Ethernet1/1, e0/0 = Ethernet0/0, Gi0/2 = GigabitEthernet0/2, Po11 = port-channel11; None if unknown."""
    value = value.strip().rstrip(",:;.")
    if channel := PORT_CHANNEL.fullmatch(value):
        return f"port-channel{channel[1]}"
    if match := ETHERNET.fullmatch(value):
        return f"Ethernet{match[1]}/{match[2]}"
    match = GIGABIT.fullmatch(value)
    return f"GigabitEthernet{match[1]}/{match[2]}" if match else None


canonical_interface = normalize_interface


def parse_nmsdiag(message: str) -> dict | None:
    """Parse `NMSDIAG <hex20>` (legacy) or `NMSDIAG v1 trig=T [if=I] [part=k/n] [out=...]`."""
    text = message.strip()
    repeat = DEVICE_REPEAT.search(text)
    if repeat:
        text = text[:repeat.start()]
    parsed = {"diag_format": None, "related_event_id": None, "trig": None, "diag_if": None,
              "part": None, "out": None, "device_repeat_note": int(repeat[1]) if repeat else None}
    if legacy := LEGACY_DIAG.fullmatch(text):
        return {**parsed, "diag_format": "hex20", "related_event_id": legacy[1]}
    alnum = DIAG_V1_SPACE.fullmatch(text) or DIAG_V1_COMPACT.fullmatch(text)
    if alnum:
        raw_if = re.sub(r"(?<=\d)[xX](?=\d)", "/", alnum[2]) if alnum[2] else None
        return {**parsed, "diag_format": "v1_space" if " " in text else "v1_compact", "trig": alnum[1],
                "diag_if": (normalize_interface(raw_if) or raw_if) if raw_if else None}
    if not text.startswith("NMSDIAG v1 "):
        return None
    rest, fields = text[len("NMSDIAG v1 "):].lstrip(" "), {}
    while rest:
        if rest.startswith("out="):
            parsed["out"] = rest[len("out="):] or None
            break
        token, _, rest = rest.partition(" ")
        rest = rest.lstrip(" ")
        key, eq, value = token.partition("=")
        if key not in {"trig", "if", "part"} or not eq or not value or key in fields:
            return None
        fields[key] = value
    if not re.fullmatch(r"[A-Z0-9]+", fields.get("trig", "")):
        return None
    if "part" in fields:
        part = DIAG_PART.fullmatch(fields["part"])
        if not part or int(part[1]) > int(part[2]):
            return None
    raw_if = fields.get("if")
    return {**parsed, "diag_format": "v1", "trig": fields["trig"], "part": fields.get("part"),
            "diag_if": (normalize_interface(raw_if) or raw_if) if raw_if else None}


def event_time(item: dict) -> datetime:
    text = item.get("device_time_text", "")
    if isinstance(text, str) and text:
        try:
            return datetime.strptime(text, "%Y %b %d %H:%M:%S UTC").replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.fromisoformat(item["received_at"]).astimezone(timezone.utc)


def inventory(path: Path) -> dict[str, str]:
    """Source IP -> device. Rows without a management IP yet are skipped."""
    with path.open(newline="", encoding="utf-8") as stream:
        return {row["source_ip"].strip(): row["device"] for row in csv.DictReader(stream)
                if row["source_kind"] == "network" and row["environment"] != "test" and row["source_ip"].strip()}


def device_values(path: Path, column: str, allowed: set[str]) -> dict[str, str]:
    """Device -> per-device inventory value. Missing column or blank value = unknown."""
    values = {}
    with path.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            if row["source_kind"] != "network" or row["environment"] == "test":
                continue
            value = (row.get(column) or "").strip()
            if value and value not in allowed:
                raise ValueError(f"invalid {column}: {row}")
            if value and values.setdefault(row["device"], value) != value:
                raise ValueError(f"conflicting {column} for {row['device']}")
    return values


def eem_modes(path: Path) -> dict[str, str]:
    """Device -> eem_mode (full / marker / none)."""
    return device_values(path, "eem_mode", EEM_MODES)


def diag_formats(path: Path) -> dict[str, str]:
    """Device -> NMSDIAG format its applets are expected to send (v1 / v1_space / v1_compact)."""
    return device_values(path, "diag_format", DIAG_FORMATS)


class SnmpUnavailable(Exception):
    """The SNMP source could not be read (InfluxDB down, file missing, bad response)."""


def snmp_point(device, ifname, field, value, stamp) -> dict:
    return {"device": device, "ifName": ifname, "field": field, "value": value, "time": stamp}


def parse_line_protocol(text: str) -> list[dict]:
    """Minimal InfluxDB line protocol reader for snmp_interface points (no escaped spaces/commas)."""
    points = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        head, fields, stamp = line.rsplit(" ", 2)
        measurement, *tags = head.split(",")
        if measurement != "snmp_interface":
            continue
        tags = dict(tag.split("=", 1) for tag in tags)
        ns = int(stamp)
        when = datetime.fromtimestamp(ns // 10**9, timezone.utc) + timedelta(microseconds=(ns % 10**9) // 1000)
        for field in fields.split(","):
            key, value = field.split("=", 1)
            value = int(value[:-1]) if value.endswith("i") else float(value)
            points.append(snmp_point(tags.get("device"), tags.get("ifName"), key, value, when))
    return points


class SnmpFileSource:
    """Line-protocol file (simulator output). Lets tests and offline runs use the same evidence code."""

    def __init__(self, path: Path):
        self.path, self.label, self._points = path, f"file:{path.name}", None

    def query(self, device: str, start: datetime, stop: datetime) -> list[dict]:
        if self._points is None:
            try:
                self._points = parse_line_protocol(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                raise SnmpUnavailable(f"cannot read {self.path.name}: {error}") from error
        return [p for p in self._points if p["device"] == device and start <= p["time"] <= stop]


class SnmpInfluxSource:
    """InfluxDB 2.x Flux query for one device and time window. The token is never logged."""

    def __init__(self, url: str, org: str, bucket: str, token: str, tags: dict | None = None, timeout: float = 5):
        """`tags`: extra tag equality filters, e.g. {"sim_run": "<run>.<scenario>"} for the shared synthetic bucket."""
        for key in tags or {}:
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                raise ValueError(f"invalid tag key {key!r}")
        self.url, self.org, self.bucket, self.token, self.timeout = url.rstrip("/"), org, bucket, token, timeout
        self.tags = dict(tags or {})
        self.label = f"influx:{bucket}"

    def flux(self, device: str, start: datetime, stop: datetime) -> str:
        stamp = lambda t: t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return (f"from(bucket: {json.dumps(self.bucket)})\n"
                f"  |> range(start: {stamp(start)}, stop: {stamp(stop + timedelta(seconds=1))})\n"
                f"  |> filter(fn: (r) => r._measurement == \"snmp_interface\" and r.device == {json.dumps(device)})\n"
                + "".join(f"  |> filter(fn: (r) => r.{key} == {json.dumps(value)})\n" for key, value in self.tags.items())
                + f"  |> filter(fn: (r) => contains(value: r._field, set: {json.dumps(list(SNMP_FIELDS))}))\n"
                f"  |> keep(columns: [\"_time\", \"_field\", \"_value\", \"device\", \"ifName\"])")

    def query(self, device: str, start: datetime, stop: datetime) -> list[dict]:
        import urllib.error
        import urllib.parse
        import urllib.request
        body = json.dumps({"query": self.flux(device, start, stop), "dialect": {"annotations": []}}).encode()
        request = urllib.request.Request(
            f"{self.url}/api/v2/query?org={urllib.parse.quote(self.org)}", data=body, method="POST",
            headers={"Authorization": f"Token {self.token}", "Content-Type": "application/json", "Accept": "application/csv"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                text = response.read().decode("utf-8")
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise SnmpUnavailable(f"influx query failed: {getattr(error, 'reason', error)}") from error
        points = []
        try:
            for block in text.replace("\r\n", "\n").strip().split("\n\n"):
                for row in csv.DictReader(io.StringIO(block)):
                    if not row.get("_time") or row["_time"] == "_time":
                        continue
                    raw = row["_value"]
                    value = int(raw) if raw.lstrip("-").isdigit() else float(raw)
                    points.append(snmp_point(row.get("device"), row.get("ifName"), row["_field"], value,
                                             datetime.fromisoformat(row["_time"].replace("Z", "+00:00"))))
        except (KeyError, ValueError) as error:
            raise SnmpUnavailable(f"unexpected influx response: {error}") from error
        return points


def interface_evidence(points: list[dict], t0: datetime, role: str, window: timedelta, after: timedelta,
                       poll: timedelta) -> dict:
    """State change, average bps before/after and error/discard increase for one interface."""
    lo, hi = t0 - window, t0 + after
    series = {}
    for point in points:
        series.setdefault(point["field"], []).append((point["time"], point["value"]))
    for values in series.values():
        values.sort(key=lambda pair: pair[0])
    if not any(lo <= t <= hi for values in series.values() for t, _ in values):
        return {"status": "missing"}
    evidence, flags = {"status": "ok"}, {"counter_reset": False, "counter_invalid": False}
    suspect = set()
    oper = [(t, v) for t, v in series.get("ifOperStatus", []) if lo <= t <= hi]
    before = [pair for pair in oper if pair[0] < t0]
    later = [pair for pair in oper if pair[0] >= t0]
    evidence["oper_before"] = before[-1][1] if before else None
    evidence["oper_after"] = later[-1][1] if later else None
    change = next((t for t, v in oper if v != 1), None)
    evidence["state_change_at"] = change.isoformat().replace("+00:00", "Z") if change else None
    evidence["state_change_lag_sec"] = round((change - t0).total_seconds(), 3) if change else None
    if role == "target":
        if not oper:
            verdict = "missing"
        elif change is not None:
            lag = change - t0
            verdict = ("consistent" if -poll <= lag <= poll + timedelta(seconds=5)
                       else "consistent_delayed" if lag > timedelta(0) else "snmp_down_earlier")
        elif later and later[-1][0] - t0 >= 2 * poll:
            verdict = "snmp_still_up"
        else:
            verdict = "snmp_not_yet_updated"
        evidence["syslog_vs_snmp"] = verdict
    reference = oper or next(iter(series.values()))
    evidence["gaps"] = [[a.isoformat().replace("+00:00", "Z"), b.isoformat().replace("+00:00", "Z")]
                        for (a, _), (b, _) in zip(reference, reference[1:]) if b - a > poll * 2.5]
    evidence["samples"] = len(oper)
    evidence["after_window_complete"] = bool(oper) and oper[-1][0] >= hi - poll * 1.5

    def deltas(field):
        values = [(t, v) for t, v in series.get(field, []) if lo - poll * 3 <= t <= hi]
        out = []
        for (t1, v1), (t2, v2) in zip(values, values[1:]):
            if v1 >= INT64_MAX or v2 >= INT64_MAX:
                flags["counter_invalid"] = True
            elif v2 < v1:
                flags["counter_reset"] = True
            elif timedelta(0) < t2 - t1 <= poll * 2.5:
                if v2 != v1 and (v2 - v1) % HIGH_WORD == 0:
                    suspect.add(field)
                out.append((t1, t2, v2 - v1))
        return [] if field in suspect else out

    def average_bps(field, start, stop):
        rates = [delta * 8 / (b - a).total_seconds() for a, b, delta in deltas(field) if a >= start and b <= stop]
        return round(sum(rates) / len(rates), 1) if rates else None

    bps = {"in_before": average_bps("ifHCInOctets", lo, t0), "in_after": average_bps("ifHCInOctets", t0, hi),
           "out_before": average_bps("ifHCOutOctets", lo, t0), "out_after": average_bps("ifHCOutOctets", t0, hi)}
    evidence["bps"] = bps
    total = lambda a, b: None if a is None or b is None else a + b
    old, new = total(bps["in_before"], bps["out_before"]), total(bps["in_after"], bps["out_after"])
    if old is None or new is None:
        evidence["traffic_change"], evidence["traffic_change_pct"] = None, None
    else:
        pct = round((new - old) / old * 100, 1) + 0.0 if old else None  # + 0.0 avoids "-0.0"
        evidence["traffic_change_pct"] = pct
        evidence["traffic_change"] = ("idle" if not old and not new else "stopped" if old and not new
                                      else "started" if not old else "maintained" if abs(pct) <= 10
                                      else "increased" if pct > 0 else "decreased")
    evidence["errors"] = {}
    for field in ERROR_FIELDS:
        total_increase = sum(d for a, b, d in deltas(field) if a >= lo) if series.get(field) else "missing"
        evidence["errors"][field] = "counter_suspect" if field in suspect else total_increase
    evidence.update(flags)
    evidence["counter_suspect"] = bool(suspect)
    evidence["counter_suspect_fields"] = sorted(suspect)
    if not oper or None in bps.values() or evidence["gaps"] or flags["counter_invalid"] or suspect:
        evidence["status"] = "partial"
    return evidence


def snmp_interfaces(incident: dict, topology: dict | None) -> list[tuple[str, str, str, datetime]]:
    """(device, ifName, role, t0): link targets, members of a Po target, and the Po of a member target."""
    picked, seen = [], set()

    def pick(device, ifname, role, t0):
        if (device, ifname) not in seen:
            seen.add((device, ifname))
            picked.append((device, ifname, role, t0))
    targets = [(t["device"], t["interface"], datetime.fromisoformat(t["first_at"].replace("Z", "+00:00")))
               for t in incident["targets"] if t["kind"] in LINK_KINDS and t["interface"]]
    for device, ifname, t0 in targets:
        pick(device, ifname, "target", t0)
    for device, ifname, t0 in targets if topology else []:
        if PORT_CHANNEL.fullmatch(ifname):
            for group in topology["po_index"].get((device, ifname), [])[:1]:
                for link in topology["groups"][group]["links"]:
                    for end in topology["links"][link]["ends"]:
                        if end[0] == device:
                            pick(device, end[1], "member", t0)
        elif (link := topology["ports"].get((device, ifname))) is not None:
            group = topology["links"][link]["group"]
            if group is not None:
                pick(device, topology["groups"][group]["po"], "bundle", t0)
    return picked


def attach_snmp(incidents: list[dict], topology: dict | None, snmp: dict) -> int:
    """Add incident["snmp_evidence"]. Source failures mark evidence unavailable; incidents are kept."""
    source = snmp["source"]
    window, after, poll = snmp.get("window", SNMP_WINDOW), snmp.get("after", SNMP_AFTER), snmp.get("poll", SNMP_POLL)
    broken, unavailable = None, 0
    for incident in incidents:
        wanted = snmp_interfaces(incident, topology)
        if not wanted:
            continue
        header = {"source": source.label, "window_sec": window.total_seconds(), "after_sec": after.total_seconds(),
                  "poll_sec": poll.total_seconds()}
        if broken is None:
            try:
                points_by_device = {}
                for device in dict.fromkeys(device for device, *_ in wanted):
                    times = [t0 for d, _, _, t0 in wanted if d == device]
                    points_by_device[device] = source.query(device, min(times) - window - poll * 3, max(times) + after)
            except SnmpUnavailable as error:
                broken = str(error)
        if broken is not None:
            incident["snmp_evidence"] = {**header, "status": "unavailable", "error": broken}
            unavailable += 1
            continue
        rows = []
        for device, ifname, role, t0 in wanted:
            points = [p for p in points_by_device[device] if normalize_interface(p["ifName"] or "") == ifname]
            rows.append({"device": device, "ifName": ifname, "role": role,
                         **interface_evidence(points, t0, role, window, after, poll)})
        statuses = {row["status"] for row in rows}
        incident["snmp_evidence"] = {**header, "status": statuses.pop() if len(statuses) == 1 else "partial",
                                     "interfaces": rows}
    return unavailable


def influx_token(name: str = "INFLUX_TOKEN") -> str | None:
    """Token from the environment, else from the project .env (0600). Never printed."""
    if os.environ.get(name):
        return os.environ[name]
    try:
        for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
            if line.startswith(f"{name}="):
                return line.split("=", 1)[1].strip()
    except OSError:
        return None
    return None


def topology_port_key(interface: str) -> str | None:
    """Comparison key for a topology port name (kept raw in the CSV); None when unknown."""
    value = interface.strip()
    if not value or value.lower() == "unknown":
        return None
    return normalize_interface(value) or value.casefold()


def build_topology(rows) -> dict:
    """Index topology rows. Nothing here depends on specific device, port or bundle names."""
    links, ports, groups, group_ids = [], {}, [], {}
    device_links, po_index, peer_groups = {}, {}, {}
    for row in rows:
        missing = [field for field in TOPOLOGY_FIELDS if field not in row]
        if missing:
            raise ValueError(f"topology row missing {missing}: {row}")
        a = (row["a_device"].strip(), topology_port_key(row["a_if"]))
        b = (row["b_device"].strip(), topology_port_key(row["b_if"]))
        bundle, vpc_id, role = row["bundle"].strip(), row["vpc_id"].strip(), row["link_role"].strip()
        index, group = len(links), None
        if bundle and bundle.lower() != "unknown" and a[1] and b[1]:
            key = ("vpc", bundle, vpc_id) if vpc_id else ("bundle", bundle, frozenset((a[0], b[0])))
            if key not in group_ids:
                group_ids[key] = len(groups)
                groups.append({"bundle": bundle, "vpc_id": vpc_id or None, "link_role": role, "links": [],
                               "devices": set(), "po": normalize_interface(bundle) or bundle.casefold()})
            group = group_ids[key]
            groups[group]["links"].append(index)
            groups[group]["devices"].update((a[0], b[0]))
        links.append({"row": {f: row[f].strip() for f in TOPOLOGY_FIELDS if f not in {"verified", "note"}},
                      "ends": (a, b), "verified": row["verified"].strip().lower() == "true", "group": group})
        for end in (a, b):
            if end[1] is None:
                continue
            if end in ports:
                raise ValueError(f"topology port used by two links: {end}")
            ports[end] = index
        if a[1] and b[1]:
            device_links.setdefault(a[0], []).append(index)
            device_links.setdefault(b[0], []).append(index)
    for number, group in enumerate(groups):
        for device in sorted(group["devices"]):
            po_index.setdefault((device, group["po"]), []).append(number)
            if group["link_role"] == "vpc_peer_link":
                peer_groups.setdefault(device, []).append(number)
    return {"links": links, "ports": ports, "groups": groups, "device_links": device_links,
            "po_index": po_index, "peer_groups": peer_groups}


def load_topology(path: Path) -> dict:
    with path.open(newline="", encoding="utf-8") as stream:
        return build_topology(list(csv.DictReader(stream)))


def classify(item: dict, devices: dict[str, str]) -> dict | None:
    source_ip = item.get("source_ip", "")
    if source_ip not in devices:
        return None
    match = SYSLOG.search(item.get("raw", ""))
    if not match:
        return None
    facility, severity, code, message = match.groups()
    context = {}
    kind = interface = neighbor = scope = state = None
    if facility == "ETHPORT" and code == "IF_DOWN_LINK_FAILURE":
        link = LINK_FAILURE.search(message)
        if link:
            interface = canonical_interface(link[1])
            kind = "interface_link_failure"
            state = "active"
            scope = interface
    elif facility == "ETHPORT" and code == "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN":
        channel = re.match(r"Interface\s+(\S+)\s+is down\s*\(No operational members\)", message, re.I)
        if channel:
            interface = canonical_interface(channel[1])
            if interface and PORT_CHANNEL.fullmatch(interface):
                kind, state, scope = "port_channel_down", "active", interface
                context["port_channel"] = interface
    elif facility == "ETHPORT" and code == "IF_UP":
        up = INTERFACE_UP.search(message)
        if up:
            interface = canonical_interface(up[1])
            kind, state, scope = "interface_link_failure", "recovered", interface
            if interface and PORT_CHANNEL.fullmatch(interface):
                kind = "port_channel_down"
                context["port_channel"] = interface
    elif facility == "ETH_PORT_CHANNEL" and code in {"PORT_DOWN", "PORT_UP"}:
        member = PORT_MEMBER.match(message)
        if member:
            channel, interface = map(canonical_interface, member.groups()[:2])
            if channel and PORT_CHANNEL.fullmatch(channel) and interface and ETHERNET.fullmatch(interface):
                kind, state, scope = "port_channel_member", "observation", f"{channel}:{interface}"
                context.update(port_channel=channel, observed_state=member[3].lower())
    elif facility == "HSRP_ENGINE" and code == "GRPSTATECHANGE":
        role = HSRP.match(message)
        if role:
            # unverified_format: NX-OS HSRP shape assumed. Losing Active, or taking Active without
            # preempt (peer failure suspected), is an incident; preempt and other moves are observations.
            previous, observed, reason = role[3], role[4], role[5].strip()
            lost = previous.lower() == "active" and observed.lower() != "active"
            takeover = observed.lower() == "active" and "preempt" not in reason.lower()
            kind, scope = "hsrp_role_change", f"{role[1]}:{role[2]}"
            state = "active" if lost or takeover else "observation"
            interface = canonical_interface(role[1]) or role[1]
            context.update(group=role[2], previous_state=previous, observed_state=observed,
                           reason=reason or None, unverified_format=True)
    elif facility == "ASA" and code in {"411001", "411002"} and (
            line := ASA_LINE_PROTOCOL.fullmatch(message.strip())) and (interface := canonical_interface(line[1])):
        # unverified_format: ASA line protocol up/down. Admin up/down (411003/411004) is not classified.
        kind = "port_channel_down" if PORT_CHANNEL.fullmatch(interface) else "interface_link_failure"
        state, scope = ("active" if line[2].lower() == "down" else "recovered"), interface
        context["unverified_format"] = True
    elif facility == "ASA" and code in ASA_FAILOVER_CODES:
        # unverified_format: failover role switch / lost mate. Point events: no recovery message is assumed.
        kind, state, scope = "asa_failover", "active", "failover"
        context.update(failover_event=ASA_FAILOVER_CODES[code], unverified_format=True)
    elif facility == "VPC" and (peer := VPC_PEER_LINK.search(message)):
        # unverified_format: vPC message codes/shapes not yet captured from PNET.
        kind, scope = "vpc_peer_link_down", "vpc-peer-link"
        state = "recovered" if peer[1].lower() in {"up", "restored"} else "active"
        context.update(vpc_message=True, unverified_format=True)
    elif facility == "EEM_ACTION" and code == "NOTIF" and (diag := parse_nmsdiag(message)):
        kind, state = "eem_diagnostic", "observation"
        interface = diag.pop("diag_if")
        scope = diag["related_event_id"] or diag["trig"]
        context.update(diag)
    elif (facility == "HA_EM" and code == "LOG" and (applet := HA_EM_APPLET.fullmatch(message.strip()))
          and (diag := parse_nmsdiag(applet[2]))):
        # unverified_format: IOS EEM syslog shape assumed, not yet seen from PNET.
        kind, state = "eem_diagnostic", "observation"
        interface = diag.pop("diag_if")
        scope = diag["related_event_id"] or diag["trig"]
        context.update(diag, eem_applet=applet[1], unverified_format=True)
    elif facility in {"LINK", "LINEPROTO"} and code == "UPDOWN":
        # unverified_format: IOS shapes assumed. LINEPROTO also fires on admin shutdown, so it only
        # supports an existing link incident and never creates one.
        ios_link = (IOS_LINK_UPDOWN if facility == "LINK" else IOS_LINEPROTO_UPDOWN).fullmatch(message.strip())
        if ios_link and (interface := canonical_interface(ios_link[1])):
            kind = "port_channel_down" if PORT_CHANNEL.fullmatch(interface) else "interface_link_failure"
            scope = interface
            if facility == "LINK":
                state = "active" if ios_link[2].lower() == "down" else "recovered"
            else:
                state = "supporting"
                context["line_protocol"] = ios_link[2].lower()
            if kind == "port_channel_down":
                context["port_channel"] = interface
            context["unverified_format"] = True
    elif facility == "OSPF" and code in {"ADJCHANGE", "NBRSTATE"}:
        ospf = (OSPF_ADJCHANGE if code == "ADJCHANGE" else OSPF_NBRSTATE).search(message)
        if ospf and ospf[3].rstrip(",.;").upper() in {"DOWN", "UP", "FULL"}:
            neighbor, interface = ospf[1].rstrip(",.;"), canonical_interface(ospf[2])
            kind, state = "ospf_neighbor_down", "active" if ospf[3].rstrip(",.;").upper() == "DOWN" else "recovered"
            scope = f"{interface}:{neighbor}" if interface else None
            if process := OSPF_PROCESS.search(message):
                context["process"] = process[1]
    elif facility == "BGP" and code == "ADJCHANGE":
        bgp = BGP_ADJCHANGE.search(message)
        if bgp:
            neighbor = bgp[1].rstrip(",.;")
            kind, state, scope = "bgp_neighbor_down", "active" if bgp[2].upper() == "DOWN" else "recovered", neighbor
    elif facility == "STP" and code in {"ROOTGUARD_BLOCK", "ROOTGUARD_UNBLOCK", "LOOPGUARD_BLOCK", "LOOPGUARD_UNBLOCK"}:
        guard = STP_GUARD.search(message)
        if guard:
            interface = canonical_interface(guard[1])
            scope = f"{guard[2].rstrip(',.;')}:{interface}" if interface else None
            kind = "stp_rootguard_block" if code.startswith("ROOTGUARD") else "stp_loopguard_block"
            state = "recovered" if code.endswith("UNBLOCK") else "active"
    elif facility == "PLATFORM" and code in {"MEMORY_ALERT", "MEMORY_ALERT_RECOVERED"}:
        if message.startswith("Memory Status Alert"):
            kind, scope = "system_memory_alert", "memory"
            state = "recovered" if code.endswith("RECOVERED") else "active"
    if facility in {"OSPF", "BGP"} and (vrf := VRF.search(message)):
        context["vrf"] = vrf[1]
    if not kind or not scope:
        return None
    stamp = event_time(item)
    basis = f"{source_ip}\0{item.get('received_at', '')}\0{item.get('raw', '')}"
    return {
        "event_id": item.get("_record_id") or hashlib.sha256(basis.encode()).hexdigest()[:20],
        "message_code": f"{facility}-{severity}-{code}",
        **context,
        "kind": kind,
        "device": devices[source_ip],
        "source_ip": source_ip,
        "interface": interface,
        "neighbor": neighbor,
        "scope": scope,
        "state": state,
        "severity": int(severity),
        "time": stamp.isoformat().replace("+00:00", "Z"),
        "received_at": item.get("received_at"),
        "device_time_text": item.get("device_time_text"),
        "raw": item["raw"],
        "source_ref": item.get("_source_ref"),
        "processed_at": item.get("_processed_at"),
        "_datetime": stamp,
    }


def neighbor_inventory(path: Path) -> dict:
    mapping = {}
    if path.exists():
        with path.open(newline="", encoding="utf-8") as stream:
            for row in csv.DictReader(stream):
                key = (row["device"], canonical_interface(row["interface"]))
                if key[1] is None or not row["vrf"] or not row["neighbor"]:
                    raise ValueError(f"invalid neighbor mapping: {row}")
                mapping.setdefault(key, []).append(row)
    return mapping


def ospf_mapping(event: dict, mapping: dict) -> list[dict]:
    rows = mapping.get((event["device"], event["interface"]), [])
    return [
        row for row in rows
        if row["neighbor"] == event["neighbor"]
        and event.get("vrf", row["vrf"]) == row["vrf"]
        and event.get("process", row["process"]) == row["process"]
    ]


def ospf_relation(event: dict, mapping: dict) -> str | None:
    if len(ospf_mapping(event, mapping)) == 1:
        return "inventory_neighbor_device_interface_vrf"
    if (event["device"], event["interface"]) not in mapping and not event.get("vrf"):
        return "explicit_device_interface_vrf_unspecified"
    return None


def first_seen(incident: dict) -> datetime:
    return min(e["_datetime"] for e in incident["evidence"] if e["kind"] != "eem_diagnostic")


def diag_compatible(incident: dict, event: dict) -> bool:
    """A target of the incident on the diagnostic's device (and interface, if given) fits the trig."""
    trig, has_ospf = event["trig"], any(e["kind"] == "ospf_neighbor_down" for e in incident["evidence"])
    for observations in incident["_targets"].values():
        target = observations[0]
        if target["device"] != event["device"]:
            continue
        if event["interface"] is not None and target["interface"] != event["interface"]:
            continue
        if target["kind"] in DIAG_TRIG_KINDS[trig] or (trig == "OSPF" and target["kind"] in LINK_KINDS and has_ospf):
            return True
    return False


def has_device(incident: dict, device: str) -> bool:
    return any(observations[0]["device"] == device for observations in incident["_targets"].values())


def correlate_diagnostics(ordered, incidents: dict, event_owners: dict, attach,
                          formats: dict | None = None) -> list[dict]:
    """Attach EEM diagnostics as evidence only; never create incidents or change status."""
    rows, kept = [], {}
    for _, event in ordered:
        if event["kind"] != "eem_diagnostic":
            continue
        expected_format = (formats or {}).get(event["device"])
        mismatch = (None if expected_format is None or event["diag_format"] == "hex20"
                    else event["diag_format"] != expected_format)
        row = {
            "event_id": event["event_id"], "device": event["device"], "time": event["time"],
            "diag_format": event["diag_format"], "expected_format": expected_format, "format_mismatch": mismatch,
            "unverified_format": event.get("unverified_format", False),
            "trig": event["trig"], "if": event["interface"],
            "part": event["part"], "related_event_id": event["related_event_id"],
            "disposition": "orphan", "reason": None, "incident_id": None, "delay_sec": None,
            "candidate_incident_ids": [], "duplicate_of": None,
            "raw": event["raw"], "source_ref": event["source_ref"],
        }
        rows.append(row)
        key = (event["device"], event["trig"], event["interface"], event["part"], event["related_event_id"])
        previous = kept.get(key)
        if previous and event["_datetime"] - previous["_datetime"] <= DIAG_DUPLICATE:
            event["duplicate_of"] = previous["event_id"]
            row.update(disposition="duplicate", duplicate_of=previous["event_id"])
            continue
        kept[key] = event

        def link(incident, association, basis):
            delay = round((event["_datetime"] - first_seen(incident)).total_seconds(), 3)
            attach(incident, {**event, "association_basis": {**basis, "delay_sec": delay}}, association)
            incident.setdefault("_diag_items", []).append({
                "event_id": event["event_id"], "trig": event["trig"], "if": event["interface"],
                "part": event["part"], "delay_sec": delay, "association": association, "out": event["out"],
                "format": event["diag_format"],
            })
            row.update(disposition="attached", incident_id=incident["incident_id"], delay_sec=delay)

        if event["diag_format"] == "hex20":
            incident = event_owners.get(event["related_event_id"])
            if incident and has_device(incident, event["device"]):
                link(incident, "explicit_eem_event_reference",
                     {"device": event["device"], "related_event_id": event["related_event_id"]})
            else:
                row["reason"] = "no_incident"
            continue
        if event["trig"] not in DIAG_TRIG_KINDS:
            row["reason"] = "unsupported_trig"
            continue
        matching = [incident for incident in incidents.values() if diag_compatible(incident, event)]
        in_window = [incident for incident in matching
                     if DIAG_WINDOW[0] <= event["_datetime"] - first_seen(incident) <= DIAG_WINDOW[1]]
        if len(in_window) == 1:
            link(in_window[0], "eem_auto_match", {
                "device": event["device"], "trig": event["trig"], "if": event["interface"],
                "if_matched": event["interface"] is not None,
                "window_sec": [DIAG_WINDOW[0].total_seconds(), DIAG_WINDOW[1].total_seconds()],
            })
        elif in_window:
            row.update(reason="ambiguous", candidate_incident_ids=[i["incident_id"] for i in in_window])
            for incident in in_window:
                incident.setdefault("_diag_candidates", []).append(event["event_id"])
        else:
            row["reason"] = "out_of_window" if matching else "no_incident"
    return rows


def diagnostics_summary(items: list[dict], mode: str | None, first: datetime, as_of: datetime | None) -> dict:
    expected = mode in {"full", "marker"}
    if items:
        parts = {}
        for item in items:
            if item["part"]:
                k, n = map(int, item["part"].split("/"))
                parts.setdefault((item["trig"], item["if"], n), set()).add(k)
        if any(seen != set(range(1, n + 1)) for (_, _, n), seen in parts.items()):
            status = "truncated"
        else:
            status = "marker_only" if all(item["out"] is None for item in items) else "received"
    elif not expected:
        status = "not_supported"
    elif as_of is not None and as_of <= first + DIAG_WINDOW[1]:
        status = "pending"
    else:
        status = "missing"
    return {"expected": expected, "eem_mode": mode, "status": status, "items": items}


def topology_touch(incident: dict, topology: dict) -> tuple[set, set]:
    """Topology links and bundle groups an incident's targets (and vPC messages) refer to."""
    links, groups = set(), set()
    for observations in incident["_targets"].values():
        target = observations[0]
        if target["kind"] in LINK_KINDS and target["interface"]:
            port = (target["device"], target["interface"])
            if (link := topology["ports"].get(port)) is not None:
                links.add(link)
                if topology["links"][link]["group"] is not None:
                    groups.add(topology["links"][link]["group"])
            if len(found := topology["po_index"].get(port, [])) == 1:
                groups.add(found[0])
        elif target.get("vpc_message") and len(found := topology["peer_groups"].get(target["device"], [])) == 1:
            groups.add(found[0])
    return links, groups


def link_label(topology: dict, link: int) -> str:
    row = topology["links"][link]["row"]
    return f"{row['a_device']} {row['a_if']} <-> {row['b_device']} {row['b_if']}"


def correlate_topology(incidents: dict, topology: dict, event_owners: dict) -> None:
    """Merge incidents that share a topology link, a bundle, or a device-failure candidate (in WINDOW)."""
    nodes = [incident for incident in incidents.values()]
    touch = {incident["incident_id"]: topology_touch(incident, topology) for incident in nodes}
    nodes = [incident for incident in nodes if any(touch[incident["incident_id"]])]
    first = {incident["incident_id"]: first_seen(incident) for incident in nodes}
    parent = {incident["incident_id"]: incident["incident_id"] for incident in nodes}

    def find(node):
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def union(a, b):
        parent[find(b)] = find(a)

    def verified(link_ids):
        return all(topology["links"][link]["verified"] for link in link_ids)

    edges, candidates = [], []
    for position, a in enumerate(nodes):
        for b in nodes[position + 1:]:
            ida, idb = a["incident_id"], b["incident_id"]
            if abs(first[ida] - first[idb]) > WINDOW:
                continue
            if shared := touch[ida][0] & touch[idb][0]:
                edges.append({"relation": "topology_same_link", "incident_ids": [ida, idb],
                              "via": "; ".join(link_label(topology, l) for l in sorted(shared)),
                              "verified": verified(shared)})
                union(ida, idb)
            elif shared := touch[ida][1] & touch[idb][1]:
                group_links = [l for g in sorted(shared) for l in topology["groups"][g]["links"]]
                edges.append({"relation": "topology_same_bundle", "incident_ids": [ida, idb],
                              "via": ", ".join(topology["groups"][g]["bundle"] for g in sorted(shared)),
                              "verified": verified(group_links)})
                union(ida, idb)
    for device, device_links in topology["device_links"].items():
        own = set(device_links)
        touching = sorted((n for n in nodes if touch[n["incident_id"]][0] & own),
                          key=lambda n: (first[n["incident_id"]], n["incident_id"]))
        clusters = []
        for node in touching:
            if clusters and first[node["incident_id"]] - first[clusters[-1][-1]["incident_id"]] <= WINDOW:
                clusters[-1].append(node)
            else:
                clusters.append([node])
        for cluster in clusters:
            down = set().union(*(touch[n["incident_id"]][0] for n in cluster)) & own
            neighbors = {end[0] for link in down for end in topology["links"][link]["ends"] if end[0] != device}
            if (len(down) < DEVICE_CANDIDATE_MIN_LINKS or len(down) < DEVICE_CANDIDATE_MIN_FRACTION * len(own)
                    or len(neighbors) < DEVICE_CANDIDATE_MIN_NEIGHBORS):
                continue
            ids = [n["incident_id"] for n in cluster]
            candidates.append({"device": device, "incident_ids": ids, "links": sorted(down),
                               "links_total": len(own), "neighbors": sorted(neighbors),
                               "device_reported_events": any(has_device(n, device) for n in cluster)})
            edges.append({"relation": "topology_device_candidate", "incident_ids": ids, "via": device,
                          "verified": verified(down)})
            for node in cluster[1:]:
                union(cluster[0]["incident_id"], node["incident_id"])

    members = {}
    for node in nodes:
        members.setdefault(find(node["incident_id"]), []).append(node)
    for group in members.values():
        # Representative = earliest event time, ties by event_id (the incident id is its root event_id).
        # Not arrival order, so reordered input gives the same id and root (2026-11-19).
        winner = min(group, key=lambda n: (first[n["incident_id"]], n["incident_id"]))
        ids = {n["incident_id"] for n in group}
        for other in group:
            if other is winner:
                continue
            edge = next(e for e in edges if other["incident_id"] in e["incident_ids"])
            relation = {"relation": edge["relation"], "via": edge["via"], "link_verified": edge["verified"]}
            for evidence in other["evidence"]:
                winner["evidence"].append({**evidence, "topology_merged_from": other["incident_id"],
                                           "topology_relation": relation})
                event_owners[evidence["event_id"]] = winner
            for key, observations in other["_targets"].items():
                merged = winner["_targets"].setdefault(key, [])
                merged.extend(observations)
                merged.sort(key=lambda e: e["_datetime"])
            winner["merged_incident_ids"] += [other["incident_id"], *other["merged_incident_ids"]]
            del incidents[other["incident_id"]]
        winner["_topology"] = {
            "edges": [e for e in edges if set(e["incident_ids"]) <= ids],
            "candidates": [c for c in candidates if set(c["incident_ids"]) <= ids],
        }


def topology_summary(incident: dict, targets: dict, topology: dict) -> tuple[dict | None, set]:
    """Per-link / per-bundle state from the incident's own targets. Returns (summary, status-excluded keys)."""
    state, groups, member_groups, po_keys, vpc_keys = {}, set(), set(), {}, []
    for key, observations in targets.items():
        target = observations[0]
        if target["kind"] in LINK_KINDS and target["interface"]:
            port = (target["device"], target["interface"])
            if len(found := topology["po_index"].get(port, [])) == 1:
                groups.add(found[0])
                po_keys[key] = found[0]
            link = topology["ports"].get(port)
            if link is None:
                continue
            if topology["links"][link]["group"] is not None:
                groups.add(topology["links"][link]["group"])
                member_groups.add(topology["links"][link]["group"])
            entry = state.setdefault(link, {"peak": False, "last": None})
            for observation in observations:
                entry["peak"] = entry["peak"] or observation["state"] == "active"
                if entry["last"] is None or observation["_datetime"] >= entry["last"][0]:
                    entry["last"] = (observation["_datetime"], observation["state"])
        elif target.get("vpc_message") and len(found := topology["peer_groups"].get(target["device"], [])) == 1:
            groups.add(found[0])
            vpc_keys.append((key, found[0]))
    if not state and not groups:
        return None, set()
    down_now = {link for link, entry in state.items() if entry["last"][1] == "active"}
    links = [{**topology["links"][link]["row"], "verified": topology["links"][link]["verified"],
              "state_now": "down" if link in down_now else "recovered"} for link in sorted(state)]
    bundles = []
    for number in sorted(groups):
        group = topology["groups"][number]
        total = len(group["links"])
        peak = sum(1 for link in group["links"] if state.get(link, {}).get("peak"))
        now = sum(1 for link in group["links"] if link in down_now)
        peak_state = "members_not_observed" if not peak else "down" if peak == total else "redundancy_degraded"
        now_state = ("members_not_observed" if not peak else "down" if now == total
                     else "redundancy_degraded" if now else "recovered")
        bundles.append({"bundle": group["bundle"], "vpc_id": group["vpc_id"], "link_role": group["link_role"],
                        "members_total": total, "members_down_peak": peak, "members_down_now": now,
                        "peak_state": peak_state, "state_now": now_state,
                        "verified": all(topology["links"][link]["verified"] for link in group["links"])})
    internal = incident.pop("_topology", {"edges": [], "candidates": []})
    candidates = [{
        "device": c["device"], "links_down": len(c["links"]), "links_total": c["links_total"],
        "links_still_down": len(set(c["links"]) & down_now), "neighbors": c["neighbors"],
        "device_reported_events": c["device_reported_events"], "confirmed": False, "restart_evidence": [],
        "confirmation_required": "device restart evidence (reload / uptime reset) is not classified yet",
    } for c in internal["candidates"]]
    peer_down = any(b["link_role"] == "vpc_peer_link" and b["peak_state"] == "down" for b in bundles)
    peer_message_only = any(b["link_role"] == "vpc_peer_link" and b["peak_state"] == "members_not_observed"
                            for b in bundles) and bool(vpc_keys)
    assessment = []
    if candidates:
        assessment.append("device_failure_candidate")
    if peer_down or peer_message_only:
        assessment.append("vpc_peer_link_down")
    if any(b["link_role"] != "vpc_peer_link" and b["peak_state"] == "down" for b in bundles):
        assessment.append("port_channel_down")
    if any(b["peak_state"] == "redundancy_degraded" for b in bundles):
        assessment.append("redundancy_degraded")
    # Bundle state comes from member ports; Po interface events and unverified vPC messages are evidence only
    # when members of that bundle were observed in this incident.
    excluded = {key for key, number in po_keys.items() if number in member_groups}
    excluded |= {key for key, number in vpc_keys if number in member_groups}
    unverified = (any(not l["verified"] for l in links) or any(not e["verified"] for e in internal["edges"])
                  or any(not b["verified"] for b in bundles))
    summary = {"assessment": assessment, "links": links, "bundles": bundles,
               "device_failure_candidates": candidates, "relations": internal["edges"],
               "unverified_links_used": unverified}
    if unverified:
        summary["note"] = "grouped with topology rows marked verified=false (not confirmed by show-command evidence)"
    return summary, excluded


def integrate(events: list[dict], mapping: dict, modes: dict | None = None,
              as_of: datetime | None = None, formats: dict | None = None,
              topology: dict | None = None) -> tuple[list[dict], list[dict]]:
    incidents = {}
    owners = {}
    latest = {}
    event_owners = {}
    ordered = sorted(enumerate(events), key=lambda pair: (pair[1]["_datetime"], pair[0]))

    def entity(event):
        return (event["device"], event["kind"], event["scope"],
                event.get("vrf"), event.get("process"))

    def add(incident, event, key, reason):
        incident["evidence"].append({**event, "association": reason})
        event_owners[event["event_id"]] = incident
        if key is not None:
            incident["_targets"].setdefault(key, []).append(event)
            latest[key] = incident
            if event["state"] == "active":
                owners[key] = incident
            else:
                owners.pop(key, None)

    def link_matches(link, ospf):
        return (link["device"] == ospf["device"]
                and link["interface"] == ospf["interface"]
                and abs(link["_datetime"] - ospf["_datetime"]) <= WINDOW)

    def order_key(event):
        # Earliest event time, ties by event_id: the same rule as the topology representative. Not arrival
        # order, so reordered input keeps the same incident id (2026-11-19).
        return event["_datetime"], event["event_id"]

    def preserve_earlier_id(incident, event, index):
        if order_key(event) < incident["_key"]:
            old_id = incident["incident_id"]
            del incidents[old_id]
            incident.update(incident_id=event["event_id"], _index=index, _key=order_key(event),
                            created_at=event["processed_at"])
            incidents[incident["incident_id"]] = incident
            return old_id
        return event["event_id"]

    for index, event in ordered:
        key = entity(event)
        kind = event["kind"]
        if kind == "hsrp_role_change" and (open_role := owners.get(key)) \
                and event["observed_state"].lower() == open_role["_root"]["previous_state"].lower():
            add(open_role, {**event, "state": "recovered"}, key, "hsrp_role_restored")
            continue
        if event["state"] == "observation":
            continue
        if event["state"] == "supporting":
            # Evidence only: open incident for the same resource, or its last observation within WINDOW.
            incident = owners.get(key) or latest.get(key)
            if incident and (owners.get(key) is incident
                             or event["_datetime"] - incident["_targets"][key][-1]["_datetime"] <= WINDOW):
                add(incident, event, None, "supporting_line_protocol")
            continue
        incident = owners.get(key)
        if event["state"] == "recovered":
            if incident:
                add(incident, event, key, "matching_open_resource_recovery")
            continue
        if incident:
            add(incident, event, key, "repeat_observation_of_open_resource")
            continue
        if kind in {"interface_link_failure", "port_channel_down"}:
            partial = next((entry for entry in reversed(incidents.values())
                            if entity(entry["_root"]) == key
                            and any(owners.get(target) is entry for target in entry["_targets"])), None)
            if partial:
                add(partial, event, key, "root_down_before_all_targets_recovered")
                continue

        relation = ospf_relation(event, mapping) if kind == "ospf_neighbor_down" else None
        if kind == "ospf_neighbor_down":
            links = [entry for entry in incidents.values()
                     if entry["_root"]["kind"] in {"interface_link_failure", "port_channel_down"}
                     and link_matches(entry["_root"], event)]
            open_links = [entry for entry in links if owners.get(entity(entry["_root"])) is entry]
            if relation and len(open_links) == 1:
                if order_key(event) < open_links[0]["_key"]:
                    retired = preserve_earlier_id(open_links[0], event, index)
                    open_links[0]["merged_incident_ids"].append(retired)
                add(open_links[0], event, key, relation)
                continue

        incident = {
            "incident_id": event["event_id"], "kind": kind,
            **{field: event[field] for field in ("device", "interface", "neighbor", "scope", "time")},
            "_root": event, "_index": index, "_key": order_key(event), "_targets": {}, "evidence": [],
            "merged_incident_ids": [],
            "created_at": event["processed_at"],
        }
        incidents[incident["incident_id"]] = incident
        add(incident, event, key, "initial_observation")
        if kind in {"interface_link_failure", "port_channel_down"}:
            for other in list(incidents.values()):
                root = other["_root"]
                if root["kind"] != "ospf_neighbor_down" or not link_matches(event, root):
                    continue
                relation = ospf_relation(root, mapping)
                if not relation or owners.get(entity(root)) is not other:
                    continue
                old_id = other["incident_id"]
                del incidents[old_id]
                old_id = preserve_earlier_id(incident, root, other["_index"])
                incident["merged_incident_ids"].append(old_id)
                for evidence in other["evidence"]:
                    add(incident, evidence, entity(evidence), relation)

    if topology:
        correlate_topology(incidents, topology, event_owners)

    # Diagnostics: legacy explicit reference, or device + trig + if + time window (one candidate only).
    diagnostics = correlate_diagnostics(
        ordered, incidents, event_owners,
        lambda incident, event, reason: add(incident, event, None, reason), formats)

    result = []
    link_roots = [(entry["incident_id"], entry["_root"]) for entry in incidents.values()
                  if entry["_root"]["kind"] in {"interface_link_failure", "port_channel_down"}]
    for incident in incidents.values():
        targets = incident.pop("_targets")
        root = incident.pop("_root")
        if root["kind"] == "ospf_neighbor_down":
            incident["association_candidates"] = [
                link_id for link_id, link in link_roots if link_matches(link, root)
            ]
        incident.pop("_index")
        incident.pop("_key")
        if candidates := incident.pop("_diag_candidates", []):
            incident["association_candidates"] = incident.get("association_candidates", []) + candidates
        incident["diagnostics"] = diagnostics_summary(
            incident.pop("_diag_items", []), (modes or {}).get(incident["device"]), first_seen(incident), as_of)
        summary, excluded = topology_summary(incident, targets, topology) if topology else (None, set())
        incident.pop("_topology", None)
        if summary:
            incident["topology"] = summary
            if summary["assessment"]:
                incident["kind"] = summary["assessment"][0]
        target_rows, counted = [], []
        for key, observations in targets.items():
            first, last = observations[0], observations[-1]
            if key not in excluded:
                counted.append(last["state"])
            target_rows.append({
                "device": first["device"],
                **{k: first.get(k) for k in ("kind", "scope", "interface", "neighbor", "vrf", "process")},
                "state": last["state"], "first_at": first["time"], "last_at": last["time"],
                "observations": len(observations),
                "down_observations": sum(e["state"] == "active" for e in observations),
                "recovery_event_ids": [e["event_id"] for e in observations if e["state"] == "recovered"],
                **({"counts_for_status": False} if key in excluded else {}),
            })
        recovered = sum(state == "recovered" for state in counted)
        incident["status"] = "recovered" if recovered == len(counted) else "partial_recovery" if recovered else "open"
        incident["targets"] = target_rows
        incident["evidence"].sort(key=lambda e: e["_datetime"])
        for event in incident["evidence"]:
            del event["_datetime"]
        result.append(incident)
    return sorted(result, key=lambda entry: (entry["time"], entry["incident_id"])), diagnostics


def analyze(items: list[dict], devices: dict, mapping: dict, modes: dict | None = None,
            formats: dict | None = None, topology: dict | None = None, snmp: dict | None = None):
    """Return (incidents, unclassified, events, diagnostics)."""
    events = []
    unclassified = {}
    seen = set()
    for item in items:
        event = classify(item, devices)
        if event:
            if event["kind"] == "ospf_neighbor_down":
                matches = ospf_mapping(event, mapping)
                if len(matches) == 1:
                    row = matches[0]
                    event.update(vrf=row["vrf"], process=row["process"] or None,
                                 neighbor_mapping={k: row[k] for k in ("verified_at", "source")})
            if event["event_id"] not in seen:
                events.append(event)
                seen.add(event["event_id"])
            continue
        match = SYSLOG.search(item.get("raw", ""))
        source = item.get("source_ip", "")
        device = devices.get(source, source)
        code = "-".join(match.groups()[:3]) if match else "NO_NXOS_CODE"
        reason = ("source_not_in_network_inventory" if source not in devices
                  else "missing_nxos_code" if not match else "unsupported_code_or_message_shape")
        timestamp = event_time({"received_at": item["received_at"]}).isoformat()
        entry = unclassified.setdefault((device, code, reason), {
            "device": device, "message_code": code, "reason": reason, "count": 0,
            "first_received_at": timestamp, "last_received_at": timestamp,
            "example": item.get("raw"), "source_ref": item.get("_source_ref"),
        })
        entry["count"] += 1
        if timestamp < entry["first_received_at"]:
            entry.update(first_received_at=timestamp, example=item.get("raw"), source_ref=item.get("_source_ref"))
        entry["last_received_at"] = max(entry["last_received_at"], timestamp)
    # Reference clock for "window still open": newest server receive time, so replays stay deterministic.
    as_of = max((datetime.fromisoformat(item["received_at"]).astimezone(timezone.utc) for item in items), default=None)
    incidents, diagnostics = integrate(events, mapping, modes, as_of, formats, topology)
    if snmp:
        snmp["unavailable"] = attach_snmp(incidents, topology, snmp)
    return incidents, list(unclassified.values()), [
        {k: v for k, v in event.items() if k != "_datetime"} for event in events
    ], diagnostics


def evaluate(items: list[dict], devices: dict, mapping: dict):
    return analyze(items, devices, mapping)[:3]


def build(items: list[dict], devices: dict, mapping: dict | None = None, modes: dict | None = None,
          formats: dict | None = None) -> list[dict]:
    return analyze(items, devices, mapping or {}, modes, formats)[0]


def ingest(db, path: Path) -> tuple[int, int]:
    """Commit complete records and their stream cursor in the same transaction."""
    stream_path = str(path.resolve())
    added = invalid = 0
    with path.open("rb") as stream, db:
        stat = os.fstat(stream.fileno())
        identity = f"{stream_path}:{stat.st_dev}:{stat.st_ino}"
        cursor = db.execute("SELECT offset, anchor FROM cursors WHERE stream = ?", (identity,)).fetchone()
        offset, anchor = cursor or (0, b"")
        stream.seek(max(0, offset - len(anchor)))
        if stat.st_size < offset or stream.read(len(anchor)) != anchor:
            raise ValueError(f"input truncated or overwritten at saved cursor: {stream_path}")
        stream.seek(offset)
        processed_at = datetime.now(timezone.utc).isoformat()
        while stream.tell() < stat.st_size:
            start = stream.tell()
            line = stream.readline(stat.st_size - start)
            if not line.endswith(b"\n"):
                break
            offset = stream.tell()
            if not line.strip():
                continue
            try:
                item = json.loads(line)
                if not isinstance(item, dict) or not isinstance(item.get("raw"), str):
                    raise ValueError("not a syslog record")
                stamp = datetime.fromisoformat(item["received_at"])
                if stamp.tzinfo is None or not isinstance(item.get("source_ip"), str):
                    raise ValueError("missing source or timezone")
            except (UnicodeError, ValueError, TypeError, KeyError):
                invalid += 1
                print(f"invalid_json_record offset={start}")
                continue
            item["_record_id"] = hashlib.sha256(f"{identity}:{start}:".encode() + line).hexdigest()[:20]
            item["_source_ref"] = {"path": stream_path, "device": stat.st_dev, "inode": stat.st_ino, "offset": start}
            item["_processed_at"] = processed_at
            added += db.execute(
                "INSERT OR IGNORE INTO records(record_id, payload) VALUES (?, ?)",
                (item["_record_id"], json.dumps(item)),
            ).rowcount
        stream.seek(max(0, offset - 256))
        anchor = stream.read(min(offset, 256))
        db.execute("INSERT OR REPLACE INTO cursors VALUES (?, ?, ?)", (identity, offset, anchor))
    return added, invalid


def load_incident_state():
    """scripts/incident_state.py, loaded by path like topology_check loads this module."""
    spec = importlib.util.spec_from_file_location("incident_state", Path(__file__).resolve().parent / "incident_state.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_snapshot(path: Path, rows: list[dict]) -> None:
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        try:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
            Path(stream.name).replace(path)
        finally:
            Path(stream.name).unlink(missing_ok=True)


def synthetic_guard(inventory_path: Path, input_path: Path, output_path: Path, state_path: Path) -> str | None:
    """Refuse synthetic inventories (environment=synthetic) on production input/output/state paths."""
    with inventory_path.open(newline="", encoding="utf-8") as stream:
        environments = {row["environment"] for row in csv.DictReader(stream)}
    if "synthetic" not in environments:
        return None
    if environments != {"synthetic"}:
        return f"inventory mixes synthetic and non-synthetic rows: {inventory_path}"
    production = (DEFAULT_OUTPUT.parent.resolve(),)
    for label, path in (("output", output_path), ("state", state_path)):
        if path.resolve().parent in production:
            return f"synthetic inventory must not write production {label}: {path} (use --output/--state elsewhere)"
    if input_path.resolve() == DEFAULT_INPUT.resolve():
        return f"synthetic inventory must not read the production input: {input_path} (use --input)"
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--state", type=Path)
    parser.add_argument("--inventory", type=Path, default=ROOT / "inventory.csv",
                        help="production inventory by default; synthetic tests pass config/inventory.synthetic.csv "
                             "together with separate --input/--output/--state paths")
    parser.add_argument("--neighbors", type=Path, default=ROOT / "config/incident-neighbors.csv")
    parser.add_argument("--snmp-source", choices=["none", "influx", "file"], default="none",
                        help="attach SNMP evidence to incidents (default none)")
    parser.add_argument("--snmp-bucket", default="network-snmp", help="InfluxDB bucket (synthetic: nms_synthetic)")
    parser.add_argument("--snmp-file", type=Path, help="line-protocol file for --snmp-source file")
    parser.add_argument("--snmp-tag", action="append", default=[], metavar="KEY=VALUE",
                        help="extra InfluxDB tag filter (the simulator uses sim_run=<run>.<scenario>)")
    parser.add_argument("--influx-url", default="http://127.0.0.1:8086")
    parser.add_argument("--influx-org", default="network-nms")
    parser.add_argument("--snmp-window", type=float, default=SNMP_WINDOW.total_seconds())
    parser.add_argument("--snmp-after", type=float, default=SNMP_AFTER.total_seconds())
    parser.add_argument("--snmp-poll", type=float, default=SNMP_POLL.total_seconds())
    parser.add_argument("--topology", type=Path, default=ROOT / "config/topology-links.csv",
                        help="topology links CSV for chain grouping; a missing or invalid file disables it")
    args = parser.parse_args()
    state = args.state or args.output.with_suffix(".sqlite")
    if problem := synthetic_guard(args.inventory, args.input, args.output, state):
        parser.error(problem)
    snmp = None
    if args.snmp_source != "none":
        with args.inventory.open(newline="", encoding="utf-8") as stream:
            synthetic = any(row["environment"] == "synthetic" for row in csv.DictReader(stream))
        if synthetic and args.snmp_source == "influx" and args.snmp_bucket in PRODUCTION_SNMP_BUCKETS:
            parser.error(f"synthetic inventory must not read production SNMP bucket {args.snmp_bucket}")
        if args.snmp_source == "file":
            if not args.snmp_file:
                parser.error("--snmp-source file needs --snmp-file")
            source = SnmpFileSource(args.snmp_file)
        else:
            try:
                tags = dict(item.split("=", 1) for item in args.snmp_tag)
                source = SnmpInfluxSource(args.influx_url, args.influx_org, args.snmp_bucket, influx_token() or "", tags)
            except ValueError as error:
                parser.error(f"--snmp-tag: {error}")
        snmp = {"source": source, "window": timedelta(seconds=args.snmp_window),
                "after": timedelta(seconds=args.snmp_after), "poll": timedelta(seconds=args.snmp_poll)}
    devices = inventory(args.inventory)
    modes = eem_modes(args.inventory)
    formats = diag_formats(args.inventory)
    mapping = neighbor_inventory(args.neighbors)
    topology, topology_status = None, "missing"
    if args.topology.exists():
        try:
            topology = load_topology(args.topology)
            topology_status = f"{len(topology['links'])}_links"
        except (ValueError, KeyError, UnicodeError, csv.Error) as error:
            # Topology is auxiliary: a bad file must not stop record ingestion or incident building.
            topology_status = "invalid"
            print(f"topology_disabled reason={error}")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    state.parent.mkdir(parents=True, exist_ok=True)
    with state.with_suffix(state.suffix + ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with sqlite3.connect(state) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS records (
                    seq INTEGER PRIMARY KEY, record_id TEXT NOT NULL UNIQUE, payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS cursors (
                    stream TEXT PRIMARY KEY, offset INTEGER NOT NULL, anchor BLOB NOT NULL
                );
            """)
            added, invalid = ingest(db, args.input)
            items = [json.loads(row[0]) for row in db.execute("SELECT payload FROM records ORDER BY seq")]
            incidents, unclassified, events, diagnostics = analyze(items, devices, mapping, modes, formats, topology, snmp)
            for path, rows in (
                (args.output, incidents),
                (args.output.with_suffix(".diagnostics.jsonl"), diagnostics),
                (args.output.with_suffix(".unclassified.jsonl"), unclassified),
                (args.output.with_suffix(".events.jsonl"), events),
            ):
                write_snapshot(path, rows)
            # Incident state is auxiliary: a failure here must not block records or snapshots (written above).
            try:
                incident_state = load_incident_state()
                incident_state.ensure_schema(db)
                db.execute("SAVEPOINT incident_state")
                try:
                    counts = incident_state.reconcile(db, incidents, datetime.now(timezone.utc))
                except Exception:
                    db.execute("ROLLBACK TO incident_state")
                    raise
                finally:
                    db.execute("RELEASE incident_state")
                state_status = (f"state=ok state_changes={counts['changes']} ai_due={counts['ai_due']} "
                                f"notify_due={counts['notify_due']} ")
            except Exception as error:  # noqa: BLE001 - reported, never fatal
                print(f"state_error reason={type(error).__name__}: {error}")
                state_status = "state=error "
    print(f"new_records={added} total_records={len(items)} invalid_json={invalid} "
          f"events={len(events)} incidents={len(incidents)} unclassified_groups={len(unclassified)} "
          f"diagnostics={len(diagnostics)} diag_orphans={sum(d['disposition'] == 'orphan' for d in diagnostics)} "
          f"topology={topology_status} "
          + (f"snmp={snmp['source'].label} snmp_unavailable={snmp.get('unavailable', 0)} " if snmp else "")
          + state_status + f"output={args.output}")


if __name__ == "__main__":
    main()
