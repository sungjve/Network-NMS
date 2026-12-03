#!/usr/bin/env python3
"""Make EEM_CONFIGS.md: per-device EEM applets to paste on the PNET devices (2026-11-21).

Inputs: inventory.csv (os, eem_mode, diag_format per device) and config/topology-links.csv (ports and bundles).
  NX-OS (CC1, CC2, SRV1, SRV2): diag_format v1_compact, eem_mode marker. NX-OS EEM cannot pull the
    interface out of the triggering message (assumed until checklist N-3 says otherwise), so there is one applet per
    port / Port-channel with the interface fixed in an alphanumeric message, e.g. NMSDIAGV1LINKETH1x4.
  IOS (WAN1, WAN2, 1F1~3F2): diag_format v1, eem_mode full. One applet per device extracts the interface with regexp
    and sends "NMSDIAG v1 trig=LINK if=<if> out=<show output>".
  ASA: eem_mode none (stage 1 excluded): nothing to apply.
Every message is checked against the server parser (incident_builder.parse_nmsdiag) by tests/test_eem_configs.py.

Nothing here is applied automatically; the user pastes the blocks on the devices. Lines marked "PNET 실기 확인 필요"
follow docs/eem/*.md and are not confirmed yet.
  python3 scripts/eem_configs.py          (rewrite EEM_CONFIGS.md)
  python3 scripts/eem_configs.py --check  (exit 1 when EEM_CONFIGS.md is out of date)
"""
import argparse
import csv
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs/device-configs/EEM_CONFIGS.md"
TEST_DEVICE = "CC1"  # path test first; n9k-1 (the 2026-11-17 PNET test switch) left the lab on 2026-11-21
OS_LABEL = {"nxos": "NX-OS", "ios": "IOS", "asa": "ASA"}


def read_inventory(path: Path) -> dict:
    out = {}
    with path.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            if row.get("source_kind") == "network" and row.get("environment") != "test" and row.get("device"):
                out.setdefault(row["device"], row)
    return out


def read_topology(path: Path) -> dict:
    """device -> {"ports": [(port, bundle, role, peer, peer_port)], "bundles": {bundle: [ports]}} (unknown skipped)."""
    out = {}
    with path.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            for side, other in (("a", "b"), ("b", "a")):
                device, port = row[f"{side}_device"], row[f"{side}_if"]
                if not device or not port or port == "unknown":
                    continue
                entry = out.setdefault(device, {"ports": [], "bundles": {}})
                bundle = row["bundle"] if row["bundle"] not in ("", "unknown") else ""
                entry["ports"].append((port, bundle, row["link_role"], row[f"{other}_device"], row[f"{other}_if"]))
                if bundle:
                    entry["bundles"].setdefault(bundle, []).append(port)
    for entry in out.values():
        entry["ports"].sort(key=lambda p: port_key(p[0]))
        entry["bundles"] = {b: sorted(set(v), key=port_key) for b, v in sorted(entry["bundles"].items(), key=lambda kv: int(re.sub(r"\D", "", kv[0]) or 0))}
    return out


def read_extra_ports(path: Path) -> dict:
    """device -> [(port, peer, note)] for NX-OS link applets on ports outside topology-links.csv (WLC, vDS; 2026-11-26)."""
    out = {}
    if not path.exists():
        return out
    with path.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            if row.get("device") and row.get("port"):
                out.setdefault(row["device"], []).append((row["port"], row.get("peer") or "", row.get("note") or ""))
    return out


def port_key(port: str):
    return [int(n) for n in re.findall(r"\d+", port)]


def nxos_ifname(port: str) -> str:
    """E1/4 -> Ethernet1/4 (the name NX-OS prints in ETHPORT messages)."""
    m = re.fullmatch(r"[eE](?:th(?:ernet)?)?(\d+/\d+)", port)
    return f"Ethernet{m.group(1)}" if m else port


def compact_if(port: str) -> str:
    """E1/4 -> ETH1x4, Po11 -> PO11 (alphanumeric, "/" as "x"; checklist N-11 decides x or X)."""
    if m := re.fullmatch(r"[Pp]o(\d+)", port):
        return f"PO{m.group(1)}"
    m = re.fullmatch(r"[eE](?:th(?:ernet)?)?(\d+)/(\d+)", port)
    return f"ETH{m.group(1)}x{m.group(2)}"


# 2026-11-27: NX-OS evidence stays on the device (EEM cannot put CLI output in its syslog message): each applet appends
# show output to one bootflash file the operator reads with "show file bootflash:nms-diag.log" (PNET 실기 확인 필요, E-10).
EVIDENCE = "bootflash:nms-diag.log"
# Real CC shapes (2026-11-21~26): a peer-side failure is IF_DOWN_INITIALIZING / IF_DOWN_NONE, a member that loses LACP is
# ETH_PORT_CHANNEL-5-PORT_SUSPENDED. IF_DOWN_LINK_FAILURE was never seen on the lab; admin / config downs are left out.
NXOS_DOWN_CODES = "LINK_FAILURE|INITIALIZING|NONE|ERROR_DISABLED"


def nxos_evidence(label: str, command: str) -> str:
    return f"  action {label} cli {command} >> {EVIDENCE}\n"


def nxos_link_applet(port: str) -> tuple[str, str, str]:
    """(applet name, config lines, message) for one physical port."""
    name, msg, ifname = f"NMS-LINK-{compact_if(port)}", f"NMSDIAGV1LINK{compact_if(port)}", nxos_ifname(port)
    lines = (f"event manager applet {name}\n"
             f"  event syslog pattern \"(IF_DOWN_({NXOS_DOWN_CODES}): Interface {ifname} is down|PORT_SUSPENDED: {ifname}: {ifname} is suspended)\"\n"
             f"  action 1.0 syslog priority notifications msg {msg}\n"
             + nxos_evidence("2.0", f"show interface {ifname.lower()} brief")
             + nxos_evidence("3.0", f"show interface {ifname.lower()} counters errors"))
    return name, lines, msg


def nxos_po_applet(bundle: str) -> tuple[str, str, str]:
    number = re.sub(r"\D", "", bundle)
    name, msg = f"NMS-PO-PO{number}", f"NMSDIAGV1POPO{number}"
    lines = (f"event manager applet {name}\n"
             f"  event syslog pattern \"IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel{number} is down\"\n"
             f"  action 1.0 syslog priority notifications msg {msg}\n"
             + nxos_evidence("2.0", "show port-channel summary"))
    return name, lines, msg


NXOS_TEST = ("NMS-DIAG-TEST", "event manager applet NMS-DIAG-TEST\n  event none\n"
                              "  action 1.0 syslog priority notifications msg NMSDIAGV1TEST\n", "NMSDIAGV1TEST")
# 2026-11-27: a port that goes down 3 times in 120 s (flap: cable, SFP, duplex, STP) sends its reset / carrier counters.
IOS_FLAP = ("NMS-LINK-FLAP",
            "event manager applet NMS-LINK-FLAP\n"
            " event syslog occurs 3 period 120 pattern \"%LINK-3-UPDOWN: Interface .*, changed state to down\"\n"
            " action 010 regexp \"Interface ([A-Za-z0-9/.-]+),\" \"$_syslog_msg\" match ifname\n"
            " action 020 cli command \"enable\"\n"
            " action 030 cli command \"show interface $ifname | include line protocol|resets|carrier|input errors\"\n"
            " action 040 syslog priority notifications msg \"NMSDIAG v1 trig=LINK if=$ifname out=FLAP3x120s $_cli_result\"\n",
            "NMSDIAG v1 trig=LINK if=$ifname out=FLAP3x120s $_cli_result")
IOS_LINK = ("NMS-LINK-DOWN",
            "event manager applet NMS-LINK-DOWN\n"
            " event syslog pattern \"%LINK-3-UPDOWN: Interface .*, changed state to down\" ratelimit 10\n"
            " action 010 regexp \"Interface ([A-Za-z0-9/.-]+),\" \"$_syslog_msg\" match ifname\n"
            " action 020 cli command \"enable\"\n"
            " action 030 cli command \"show interface $ifname | include line protocol|errors|drops\"\n"
            " action 040 syslog priority notifications msg \"NMSDIAG v1 trig=LINK if=$ifname out=$_cli_result\"\n",
            "NMSDIAG v1 trig=LINK if=$ifname out=$_cli_result")
# 2026-11-23 stage 1: OSPF neighbor down (IOS WAN; NX-OS core as marker) and IOS LACP member suspended.
# OSPF devices by role (VRF-lite OSPF on WAN and core; access/server switches are L2 only). BGP can follow the same shape.
# 2026-11-25 VRF design: CC <-> ASA <-> WAN use static routes (the VLAN 300/301 OSPF was removed) and no OSPF line has
# ever been received, so no role gets the OSPF applet. Put roles back here if OSPF returns.
OSPF_ROLES: set = set()
LACP_ROLES = {"access", "wan"}
IOS_OSPF = ("NMS-OSPF-DOWN",
            "event manager applet NMS-OSPF-DOWN\n"
            " event syslog pattern \"%OSPF-5-ADJCHANGE: .* to DOWN\" ratelimit 10\n"
            " action 010 regexp \" on ([A-Za-z0-9/.-]+) from \" \"$_syslog_msg\" match ifname\n"
            " action 020 cli command \"enable\"\n"
            " action 030 cli command \"show ip ospf neighbor | include FULL|DOWN|INIT|EXSTART\"\n"
            " action 040 syslog priority notifications msg \"NMSDIAG v1 trig=OSPF if=$ifname out=$_cli_result\"\n",
            "NMSDIAG v1 trig=OSPF if=$ifname out=$_cli_result")
IOS_LACP = ("NMS-LACP-SUSP",
            "event manager applet NMS-LACP-SUSP\n"
            " event syslog pattern \"%EC-5-L3DONTBNDL2: .* suspended\" ratelimit 10\n"
            " action 010 regexp \"L3DONTBNDL2: ([A-Za-z0-9/.-]+) suspended\" \"$_syslog_msg\" match ifname\n"
            " action 020 cli command \"enable\"\n"
            " action 030 cli command \"show etherchannel summary | include Po\"\n"
            " action 040 syslog priority notifications msg \"NMSDIAG v1 trig=LINK if=$ifname out=$_cli_result\"\n",
            "NMSDIAG v1 trig=LINK if=$ifname out=$_cli_result")
NXOS_OSPF = ("NMS-OSPF-DOWN", "event manager applet NMS-OSPF-DOWN\n"
                              "  event syslog pattern \"OSPF-5-ADJCHANGE.*went DOWN\"\n"
                              "  action 1.0 syslog priority notifications msg NMSDIAGV1OSPF\n", "NMSDIAGV1OSPF")
# 2026-11-23 stage 2: HSRP / vPC / MAC flapping. NX-OS sends markers (no interface); IOS sends the MAC table entry.
# BGP is prepared but off until BGP use is confirmed (WAN-ISP); add "wan" to BGP_ROLES to emit it.
# 2026-11-25: WAN eBGP to ISP1/ISP2 seen (WAN2 reload 2026-11-23: neighbors 198.51.100.5, 203.0.113.5 Up) -> BGP on WAN.
# HSRP: CC SVIs (user and ASA transit VLANs 210/213/216/220) as NX-OS marker; WAN Vlan201/202 (ASA outside gateways) on IOS.
HSRP_ROLES, VPC_ROLES, MAC_ROLES, BGP_ROLES = {"core"}, {"core", "server-sw"}, {"core", "server-sw", "access"}, {"wan"}
STP_ROLES = {"core", "server-sw"}  # conditional block only (2026-11-27)
IOS_HSRP_ROLES = {"wan"}
NXOS_HSRP = ("NMS-HSRP-CHANGE", "event manager applet NMS-HSRP-CHANGE\n"
                                "  event syslog pattern \"HSRP_ENGINE-5-GRPSTATECHANGE.*(from Active|to Active)\"\n"
                                "  action 1.0 syslog priority notifications msg NMSDIAGV1HSRP\n"
                                + nxos_evidence("2.0", "show hsrp brief"), "NMSDIAGV1HSRP")
NXOS_VPC = ("NMS-VPC-DOWN", "event manager applet NMS-VPC-DOWN\n"
                            "  event syslog pattern \"VPC-2-(PEER_KEEP_ALIVE_RECV_FAIL|VPC_SUSP_ALL_VPC)\"\n"
                            "  action 1.0 syslog priority notifications msg NMSDIAGV1VPC\n"
                            + nxos_evidence("2.0", "show vpc brief") + nxos_evidence("3.0", "show vpc peer-keepalive"), "NMSDIAGV1VPC")
# 2026-11-27, conditional: CC1 logged STP-2-DISPUTE_DETECTED on Po11~16 about 340 times a day (access uplinks not bundled
# by LACP). Applied now it would run on every line, so it is listed apart and goes on after the LACP fix.
NXOS_STP = ("NMS-STP-DISPUTE", "event manager applet NMS-STP-DISPUTE\n"
                               "  event syslog pattern \"STP-2-DISPUTE_DETECTED\"\n"
                               "  action 1.0 syslog priority notifications msg NMSDIAGV1STP\n"
                               + nxos_evidence("2.0", "show spanning-tree blockedports")
                               + nxos_evidence("3.0", "show port-channel summary"), "NMSDIAGV1STP")
# 2026-11-27, optional: ASA EEM (9.2+) cannot send its output as syslog, so it appends to a disk0: file; the server
# keeps using the ASA's own messages (failover, 622001, 405001). PNET 실기 확인 필요(E-13).
ASA_APPLETS = [
    ("NMS-ASA-FAILOVER", "104001-104004", ["show failover state", "show failover interface"], "disk0:/nms-eem-failover.txt",
     "Failover 전환(104001~104004)"),
    ("NMS-ASA-FO-COMM", "105005", ["show failover state", "show interface ip brief"], "disk0:/nms-eem-failover.txt",
     "Failover 통신 상실(105005, 11-26 실제 수신)"),
    ("NMS-ASA-SLA-ROUTE", "622001", ["show route 0.0.0.0", "show sla monitor operational-state"], "disk0:/nms-eem-sla.txt",
     "SLA 추적 경로 제거·추가(622001)"),
    ("NMS-ASA-ARP-COLL", "405001", ["show arp"], "disk0:/nms-eem-arp.txt", "ARP 충돌(405001, 11-26 실제 수신)"),
]


def asa_applet(name: str, ids: str, commands: list[str], output: str) -> str:
    body = f"event manager applet {name}\n event syslog id {ids}\n"
    body += "".join(f" action {i} cli command \"{c}\"\n" for i, c in enumerate(commands))
    return body + f" output file append {output}\n"
NXOS_MAC = ("NMS-MAC-MOVE", "event manager applet NMS-MAC-MOVE\n"
                            "  event syslog pattern \"L2FM_MAC_MOVE\"\n"
                            "  action 1.0 syslog priority notifications msg NMSDIAGV1MAC\n", "NMSDIAGV1MAC")
IOS_MAC = ("NMS-MAC-FLAP",
           "event manager applet NMS-MAC-FLAP\n"
           " event syslog pattern \"%SW_MATM-4-MACFLAP_NOTIF\" ratelimit 60\n"
           " action 010 regexp \"Host ([A-Za-z0-9/.-]+) in vlan\" \"$_syslog_msg\" match mac\n"
           " action 020 cli command \"enable\"\n"
           " action 030 cli command \"show mac address-table address $mac\"\n"
           " action 040 syslog priority notifications msg \"NMSDIAG v1 trig=MAC out=$_cli_result\"\n",
           "NMSDIAG v1 trig=MAC out=$_cli_result")
IOS_HSRP = ("NMS-HSRP-CHANGE",
            "event manager applet NMS-HSRP-CHANGE\n"
            " event syslog pattern \"%HSRP-5-STATECHANGE: .*Active\" ratelimit 10\n"
            " action 010 regexp \"STATECHANGE: ([A-Za-z0-9/.-]+) Grp\" \"$_syslog_msg\" match ifname\n"
            " action 020 cli command \"enable\"\n"
            " action 030 cli command \"show standby brief\"\n"
            " action 040 syslog priority notifications msg \"NMSDIAG v1 trig=HSRP if=$ifname out=$_cli_result\"\n",
            "NMSDIAG v1 trig=HSRP if=$ifname out=$_cli_result")
IOS_BGP = ("NMS-BGP-DOWN",
           "event manager applet NMS-BGP-DOWN\n"
           " event syslog pattern \"%BGP-5-ADJCHANGE: neighbor .* Down\" ratelimit 10\n"
           " action 010 cli command \"enable\"\n"
           " action 020 cli command \"show ip bgp summary | begin Neighbor\"\n"
           " action 030 syslog priority notifications msg \"NMSDIAG v1 trig=BGP out=$_cli_result\"\n",
           "NMSDIAG v1 trig=BGP out=$_cli_result")
# NX-OS marker applets by role: (applet, 잡는 로그, 서버 해석)
NXOS_MARKERS = [(OSPF_ROLES, NXOS_OSPF, "OSPF 이웃 Down(`went DOWN`)", "trig=OSPF"),
                (HSRP_ROLES, NXOS_HSRP, "HSRP Active 상실·인계(`from Active`, `to Active`; 사용자·ASA 연결 VLAN)", "trig=HSRP"),
                (VPC_ROLES, NXOS_VPC, "vPC keep-alive 실패·peer-link로 vPC 정지", "trig=VPC"),
                (MAC_ROLES, NXOS_MAC, "MAC 이동(`L2FM_MAC_MOVE`, L2 루프 의심)", "trig=MAC")]
IOS_BY_ROLE = [(None, IOS_LINK, "링크 Down(`%LINK-3-UPDOWN`)"), (None, IOS_FLAP, "링크 플랩(2분 안에 Down 3번)"), (LACP_ROLES, IOS_LACP, "LACP 멤버 suspended(`%EC-5-L3DONTBNDL2`)"),
               (OSPF_ROLES, IOS_OSPF, "OSPF 이웃 Down(`%OSPF-5-ADJCHANGE ... to DOWN`)"),
               (MAC_ROLES, IOS_MAC, "MAC flapping(`%SW_MATM-4-MACFLAP_NOTIF`, L2 루프 의심)"),
               (BGP_ROLES, IOS_BGP, "BGP 이웃 Down(`%BGP-5-ADJCHANGE ... Down`, ISP1·ISP2)"),
               (IOS_HSRP_ROLES, IOS_HSRP, "HSRP Active 상실·인계(`%HSRP-5-STATECHANGE`, ASA outside 게이트웨이 Vlan201·202)")]


def nxos_markers(role: str) -> list:
    return [(applet, what, server) for roles, applet, what, server in NXOS_MARKERS if role in roles]


def ios_applets(role: str) -> list:
    return [(applet, what) for roles, applet, what in IOS_BY_ROLE if roles is None or role in roles]


IOS_TEST = ("NMS-DIAG-TEST", "event manager applet NMS-DIAG-TEST\n event none\n"
                             " action 010 syslog priority notifications msg \"NMSDIAG v1 trig=TEST\"\n", "NMSDIAG v1 trig=TEST")


def rollback(names: list[str], os_name: str) -> str:
    body = "".join(f"no event manager applet {n}\n" for n in names)
    return "configure terminal\n" + body + "end\n" if os_name else body


def device_section(device: str, row: dict, topo: dict) -> list[str]:
    os_name, mode, fmt = row.get("os", ""), row.get("eem_mode", ""), row.get("diag_format", "")
    role = row.get("role", "")
    out = [f"### {device} ({OS_LABEL.get(os_name, os_name)}, {role}) — eem_mode `{mode}`, diag_format `{fmt or '-'}`", ""]
    if mode == "none" or os_name == "asa":
        out += ["**적용할 EEM 없음.** 1단계에서 ASA는 제외했다(inventory `eem_mode=none`, 사건의 진단 상태는 `not_supported`). "
                "IOS·NX-OS 문법을 ASA에 그대로 쓰지 않는다([docs/eem/asa.md](../eem/asa.md)).", ""]
        return out
    entry = topo.get(device, {"ports": [], "bundles": {}})
    if os_name == "nxos":
        applets = [nxos_link_applet(p[0]) for p in entry["ports"]] + [nxos_po_applet(b) for b in entry["bundles"]]
        markers = nxos_markers(role)
        applets += [m[0] for m in markers]
        out += [f"포트 {len(entry['ports'])}개 + Port-channel {len(entry['bundles'])}개 = 애플릿 {len(applets)}개. "
                "NX-OS는 메시지에서 인터페이스를 꺼내는 기능이 확인되지 않아 포트마다 애플릿을 하나씩 둔다.", "",
                "```", "configure terminal", "feature evmed"]
        out += [a[1].rstrip("\n") for a in applets]
        out += ["end", "```", "", "| 애플릿 | 잡는 장비 로그 | 보내는 메시지 | 연결 | 서버 해석 |", "|---|---|---|---|---|"]
        peers = {p[0]: p for p in entry["ports"]}
        for (name, _, msg), port in zip(applets, [p[0] for p in entry["ports"]] + list(entry["bundles"]) + [m[1:] for m in markers]):
            if isinstance(port, tuple):
                out.append(f"| `{name}` | {port[0]} | `{msg}` | 인터페이스 없음(서버가 같은 장비의 해당 사건 1건에 붙임) | {port[1]} |")
                continue
            if port in peers:
                _, bundle, link_role, peer, peer_port = peers[port]
                what = f"{nxos_ifname(port)} Link failure"
                link = f"{peer} {peer_port}" + (f" ({bundle})" if bundle else "") + f", {link_role}"
                server = f"trig=LINK, if=Ethernet{port[1:]}"
            else:
                number = re.sub(r"\D", "", port)
                what = f"port-channel{number} 멤버 전부 Down"
                link = "멤버 " + ", ".join(entry["bundles"][port])
                server = f"trig=PO, if=port-channel{number}"
            out.append(f"| `{name}` | {what} | `{msg}` | {link} | {server} |")
    else:
        chosen = ios_applets(role)
        applets = [a for a, _ in chosen]
        out += [f"애플릿 {len(applets)}개: " + ", ".join(w for _, w in chosen) + ". 각 애플릿이 로그에서 인터페이스(MAC은 주소)를 꺼내 show 출력과 함께 보낸다. "
                "이 장비의 토폴로지 포트: " + (", ".join(f"{p[0]}→{p[3]} {p[4]}" + (f"({p[1]})" if p[1] else "") for p in entry["ports"]) or "없음") + ".",
                "", "```", "configure terminal"] + [a[1].rstrip("\n") for a in applets] + ["end", "```", ""]
    names = [a[0] for a in applets]
    out += ["되돌리기:", "", "```", rollback(names, os_name).rstrip("\n"), "```", ""]
    return out


# ================================================================ EEM v2 (2026-11-27, user design reviewed + decided)
# One line per event "NMSDIAG v2 trig=T st=S [if=I] key=value ... test=0|1" (IOS), NX-OS markers NMSDIAGV2<trig><state><target>.
# Values come out of show output with regexp (default NA), the raw show stays on the device, a failed key extraction
# sends st=PARSEFAIL and stops, a LAB_SIM_ONLY line (send log) sets test=1. Actions are 3-digit (EEM sorts action
# labels as strings). Only show / wait / syslog run: no configuration change, no recovery action.
IF_CLASS = "[A-Za-z0-9/.-]+"  # not [^,] / [^ ]: Notion turns "[^" into a footnote (TS-006)
HB_SECONDS = 600  # user decision 2026-11-27: heartbeat every 10 min (server: silent 25 min = 수집 경로 끊김)
IOS_FILE = "unix:nms-diag.txt"


def ios_head(trig: str, regexp: str, match: str) -> str:
    """010~024: lab-simulation flag, key extraction, PARSEFAIL exit."""
    return (" action 010 set tf 0\n"
            " action 011 regexp \"LAB_SIM_ONLY\" \"$_syslog_msg\"\n"
            " action 012 if $_regexp_result eq 1\n"
            " action 013  set tf 1\n"
            " action 014 end\n"
            f" action 020 regexp \"{regexp}\" \"$_syslog_msg\" match {match}\n"
            " action 021 if $_regexp_result ne 1\n"
            f" action 022  syslog priority notifications msg \"NMSDIAG v2 trig={trig} st=PARSEFAIL test=$tf\"\n"
            " action 023  exit\n"
            " action 024 end\n")


def ios_values(start: int, pairs: list[tuple[str, str]], source: str = "$_cli_result") -> str:
    out = ""
    for i, (name, regexp) in enumerate(pairs):
        out += f" action {start + 2 * i:03d} set {name} NA\n action {start + 2 * i + 1:03d} regexp \"{regexp}\" \"{source}\" match {name}\n"
    return out


IOS2_LINK_DOWN = ("NMS-LINK-DOWN",
                  "event manager applet NMS-LINK-DOWN\n"
                  f" event syslog pattern \"%LINK-3-UPDOWN: Interface {IF_CLASS}, changed state to down\" maxrun 30\n"
                  + ios_head("LINK", f"Interface ({IF_CLASS}),", "ifname")
                  + " action 030 cli command \"enable\"\n action 031 cli command \"show interfaces $ifname\"\n"
                  + ios_values(40, [("proto", "line protocol is ([a-z]+)"), ("inerr", "([0-9]+) input errors"), ("crc", "([0-9]+) CRC"),
                                    ("resets", "([0-9]+) interface resets"), ("lostcar", "([0-9]+) lost carrier")])
                  + " action 050 syslog priority notifications msg \"NMSDIAG v2 trig=LINK st=DOWN if=$ifname proto=$proto inerr=$inerr crc=$crc resets=$resets lostcar=$lostcar test=$tf\"\n"
                  f" action 060 cli command \"show clock | append {IOS_FILE}\"\n"
                  f" action 061 cli command \"show interfaces $ifname | append {IOS_FILE}\"\n",
                  "NMSDIAG v2 trig=LINK st=DOWN if=$ifname proto=$proto inerr=$inerr crc=$crc resets=$resets lostcar=$lostcar test=$tf")
IOS2_LINK_UP = ("NMS-LINK-UP",
                "event manager applet NMS-LINK-UP\n"
                f" event syslog pattern \"%LINK-3-UPDOWN: Interface {IF_CLASS}, changed state to up\" maxrun 30\n"
                + ios_head("LINK", f"Interface ({IF_CLASS}),", "ifname")
                + " action 030 cli command \"enable\"\n action 031 cli command \"show interfaces $ifname\"\n"
                + ios_values(42, [("inerr", "([0-9]+) input errors"), ("crc", "([0-9]+) CRC"), ("resets", "([0-9]+) interface resets")])
                + " action 050 syslog priority notifications msg \"NMSDIAG v2 trig=LINK st=UP if=$ifname inerr=$inerr crc=$crc resets=$resets test=$tf\"\n",
                "NMSDIAG v2 trig=LINK st=UP if=$ifname inerr=$inerr crc=$crc resets=$resets test=$tf")
IOS2_LACP = ("NMS-LACP-SUSP",
             "event manager applet NMS-LACP-SUSP\n"
             f" event syslog pattern \"%EC-5-L3DONTBNDL2: {IF_CLASS} suspended\" maxrun 30\n"
             + ios_head("LACP", f"L3DONTBNDL2: ({IF_CLASS}) suspended", "ifname")
             + " action 030 cli command \"enable\"\n action 031 cli command \"show running-config interface $ifname\"\n"
             + ios_values(32, [("po", "channel-group ([0-9]+)")])
             + " action 040 syslog priority notifications msg \"NMSDIAG v2 trig=LACP st=SUSP if=$ifname po=$po reason=PARTNER_NO_LACP test=$tf\"\n",
             "NMSDIAG v2 trig=LACP st=SUSP if=$ifname po=$po reason=PARTNER_NO_LACP test=$tf")
IOS2_BOOT = ("NMS-BOOT",
             "event manager applet NMS-BOOT\n"
             " event timer cron cron-entry \"@reboot\" maxrun 180\n"
             " action 010 wait 90\n action 020 cli command \"enable\"\n action 021 cli command \"show version\"\n"
             + ios_values(30, [("reason", "reload reason: ([A-Za-z-]+)")])
             + " action 040 syslog priority notifications msg \"NMSDIAG v2 trig=BOOT st=UP reason=$reason test=0\"\n",
             "NMSDIAG v2 trig=BOOT st=UP reason=$reason test=0")
IOS2_HB = ("NMS-HB",
           "event manager applet NMS-HB\n"
           f" event timer watchdog time {HB_SECONDS} maxrun 10\n"
           " action 010 syslog priority notifications msg \"NMSDIAG v2 trig=HB st=OK test=0\"\n",
           "NMSDIAG v2 trig=HB st=OK test=0")
IOS2_ERRDIS = ("NMS-ERRDIS",
               "event manager applet NMS-ERRDIS\n"
               " event syslog pattern \"%PM-4-ERR_DISABLE: \" maxrun 30\n"
               + ios_head("ERRDIS", f"ERR_DISABLE: ([A-Za-z0-9_-]+) error detected on ({IF_CLASS}),", "cause ifname")
               + " action 030 syslog priority notifications msg \"NMSDIAG v2 trig=ERRDIS st=DOWN if=$ifname cause=$cause test=$tf\"\n",
               "NMSDIAG v2 trig=ERRDIS st=DOWN if=$ifname cause=$cause test=$tf")
IOS2_STP = ("NMS-STP-GUARD",
            "event manager applet NMS-STP-GUARD\n"
            " event syslog pattern \"%SPANTREE-2-(ROOTGUARD|LOOPGUARD)_BLOCK\" ratelimit 30 maxrun 30\n"
            + ios_head("STP", f"(ROOT|LOOP)GUARD_BLOCK: .* port ({IF_CLASS}) on (VLAN[0-9]+)", "kind ifname vlan")
            + " action 030 syslog priority notifications msg \"NMSDIAG v2 trig=STP st=GUARD kind=$kind if=$ifname vlan=$vlan test=$tf\"\n",
            "NMSDIAG v2 trig=STP st=GUARD kind=$kind if=$ifname vlan=$vlan test=$tf")
IOS2_MAC = ("NMS-MAC-FLAP",
            "event manager applet NMS-MAC-FLAP\n"
            " event syslog pattern \"%SW_MATM-4-MACFLAP_NOTIF\" ratelimit 60 maxrun 30\n"
            + ios_head("MAC", f"Host ([0-9a-fA-F.]+) in vlan ([0-9]+) is flapping between port ({IF_CLASS}) and port ({IF_CLASS})", "mac vlan p1 p2")
            + " action 030 syslog priority notifications msg \"NMSDIAG v2 trig=MAC st=FLAP mac=$mac vlan=$vlan p1=$p1 p2=$p2 test=$tf\"\n",
            "NMSDIAG v2 trig=MAC st=FLAP mac=$mac vlan=$vlan p1=$p1 p2=$p2 test=$tf")
BGP_REASONS = [("Notification sent", "NOTIFY_SENT"), ("Notification received", "NOTIFY_RCVD"), ("Peer closed", "PEER_CLOSED"),
               ("Interface flap", "IF_FLAP"), ("Admin", "ADMIN")]
IOS2_BGP_DOWN = ("NMS-BGP-DOWN",
                 "event manager applet NMS-BGP-DOWN\n"
                 " event syslog pattern \"%BGP-5-ADJCHANGE: neighbor [0-9.]+ Down\" maxrun 30\n"
                 + ios_head("BGP", "neighbor ([0-9.]+) Down", "peer")
                 + " action 030 set reason OTHER\n"
                 + "".join(f" action {31 + 4 * i:03d} regexp \"{text}\" \"$_syslog_msg\"\n action {32 + 4 * i:03d} if $_regexp_result eq 1\n"
                           f" action {33 + 4 * i:03d}  set reason {token}\n action {34 + 4 * i:03d} end\n" for i, (text, token) in enumerate(BGP_REASONS))
                 + " action 060 cli command \"enable\"\n action 061 cli command \"show ip bgp neighbors $peer\"\n"
                 + ios_values(62, [("bstate", "BGP state = ([A-Za-z]+)")])
                 + " action 064 regexp \"hold time expired\" \"$_cli_result\"\n action 065 if $_regexp_result eq 1\n"
                 " action 066  set reason HOLD\n action 067 end\n"
                 " action 070 syslog priority notifications msg \"NMSDIAG v2 trig=BGP st=DOWN peer=$peer reason=$reason bstate=$bstate test=$tf\"\n"
                 f" action 080 cli command \"show clock | append {IOS_FILE}\"\n"
                 f" action 081 cli command \"show ip bgp summary | append {IOS_FILE}\"\n",
                 "NMSDIAG v2 trig=BGP st=DOWN peer=$peer reason=$reason bstate=$bstate test=$tf")
IOS2_BGP_UP = ("NMS-BGP-UP",
               "event manager applet NMS-BGP-UP\n"
               " event syslog pattern \"%BGP-5-ADJCHANGE: neighbor [0-9.]+ Up\" maxrun 60\n"
               + ios_head("BGP", "neighbor ([0-9.]+) Up", "peer")
               + " action 030 wait 30\n action 031 cli command \"enable\"\n action 032 cli command \"show ip bgp neighbors $peer\"\n"
               + ios_values(33, [("pfx", "([0-9]+) accepted prefixes")])
               + " action 040 syslog priority notifications msg \"NMSDIAG v2 trig=BGP st=UP peer=$peer pfx=$pfx test=$tf\"\n",
               "NMSDIAG v2 trig=BGP st=UP peer=$peer pfx=$pfx test=$tf")
IOS2_HSRP = ("NMS-HSRP-CHANGE",
             "event manager applet NMS-HSRP-CHANGE\n"
             " event syslog pattern \"%HSRP-5-STATECHANGE: .*Active\" maxrun 30\n"
             + ios_head("HSRP", f"STATECHANGE: ({IF_CLASS}) Grp ([0-9]+) state ([A-Za-z]+) -> ([A-Za-z]+)", "ifname grp from to")
             + " action 030 set st LOSS\n action 031 if $to eq Active\n action 032  set st GAIN\n action 033 end\n"
             " action 040 cli command \"enable\"\n action 041 cli command \"show standby $ifname $grp\"\n"
             + ios_values(42, [("prio", "Priority ([0-9]+)"), ("act", "Active router is ([a-z0-9.]+)")])
             + " action 050 syslog priority notifications msg \"NMSDIAG v2 trig=HSRP st=$st if=$ifname grp=$grp from=$from to=$to prio=$prio act=$act test=$tf\"\n",
             "NMSDIAG v2 trig=HSRP st=$st if=$ifname grp=$grp from=$from to=$to prio=$prio act=$act test=$tf")
IOS2_COMMON = [IOS2_LINK_DOWN, IOS2_LINK_UP, IOS2_LACP, IOS2_BOOT, IOS2_HB]
IOS2_BY_ROLE = {"access": [IOS2_ERRDIS, IOS2_STP, IOS2_MAC], "wan": [IOS2_BGP_DOWN, IOS2_BGP_UP, IOS2_HSRP]}
IOS2_REMOVE = {"access": ["NMS-LINK-FLAP"], "wan": ["NMS-LINK-FLAP", "NMS-BGP-DOWN", "NMS-HSRP-CHANGE"]}  # v1 names re-created


def ios2_applets(role: str) -> list:
    return IOS2_COMMON + IOS2_BY_ROLE.get(role, [])


# NX-OS v2: per-port applets stay (the only shape proven on CC1). Pattern "<if> is (down .[BD-Z]|suspended)": every
# down reason except "(Administratively" and "(Channel membership update" (config work), plus LACP suspended; no
# nested alternation and no "[^" (Notion). Checked against the real CC lines of 2026-11-21~26.
def nxos_clock(label: str) -> str:
    return f"  action {label} cli show clock >> {EVIDENCE}\n"


def nxos2_link(port: str) -> tuple[str, str, str]:
    name, ifname = f"NMS-LINK-{compact_if(port)}", nxos_ifname(port)
    msg = f"NMSDIAGV2LINKDOWN{compact_if(port)}"
    return name, (f"event manager applet {name}\n"
                  f"  event syslog pattern \"{ifname} is (down .[BD-Z]|suspended)\"\n"
                  f"  action 1.0 syslog priority notifications msg {msg}\n"
                  + nxos_clock("2.0") + f"  action 2.1 cli show logging last 5 >> {EVIDENCE}\n"
                  + f"  action 3.0 cli show interface {ifname.lower()} >> {EVIDENCE}\n"), msg


def nxos2_po(bundle: str) -> tuple[str, str, str]:
    number = re.sub(r"\D", "", bundle)
    name, msg = f"NMS-PO-PO{number}", f"NMSDIAGV2PODOWNPO{number}"
    return name, (f"event manager applet {name}\n"
                  f"  event syslog pattern \"IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel{number} is down\"\n"
                  f"  action 1.0 syslog priority notifications msg {msg}\n"
                  + nxos_clock("2.0") + f"  action 3.0 cli show port-channel summary >> {EVIDENCE}\n"), msg


def nxos2_hsrp(rep: str) -> list:
    """GAIN / LOSS for the device's representative group only (inventory hsrp_rep "Vlan210:210", user decision)."""
    vlan, group = rep.split(":")
    shape = f"{vlan} IPv4 Grp {group} state changed from"  # NX-OS shape assumed by the server parser (not yet seen)
    out = []
    for st, pattern in (("GAIN", f"{shape} .* to Active"), ("LOSS", f"{shape} Active")):
        name, msg = f"NMS-HSRP-{st}", f"NMSDIAGV2HSRP{st}"
        out.append((name, f"event manager applet {name}\n  event syslog pattern \"{pattern}\"\n"
                          f"  action 1.0 syslog priority notifications msg {msg}\n"
                          + nxos_clock("2.0") + f"  action 3.0 cli show hsrp brief >> {EVIDENCE}\n", msg))
    return out


NXOS2_VPC_PL = ("NMS-VPC-PL", "event manager applet NMS-VPC-PL\n  event syslog pattern \"VPC_SUSP_ALL_VPC\"\n"
                              "  action 1.0 syslog priority notifications msg NMSDIAGV2VPCPL\n"
                              + nxos_clock("2.0") + f"  action 3.0 cli show vpc brief >> {EVIDENCE}\n", "NMSDIAGV2VPCPL")
NXOS2_MAC = ("NMS-MAC-MOVE", "event manager applet NMS-MAC-MOVE\n  event syslog pattern \"L2FM_MAC_MOVE\"\n"
                             "  action 1.0 syslog priority notifications msg NMSDIAGV2MACFLAP\n", "NMSDIAGV2MACFLAP")
NXOS2_HB = ("NMS-HB", "event manager applet NMS-HB\n  event none\n  action 1.0 syslog priority notifications msg NMSDIAGV2HB\n",
            "NMSDIAGV2HB")
NXOS2_SCHEDULER = ("feature scheduler\nscheduler job name NMS-HB\nevent manager run NMS-HB\nend-job\n"
                   f"scheduler schedule name NMS-HB-10M\n  job name NMS-HB\n  time start now repeat {HB_SECONDS // 60}\n")
NXOS2_VPC_KA = ("NMS-VPC-KA", "event manager applet NMS-VPC-KA\n  event syslog pattern \"PEER_KEEP_ALIVE_RECV_FAIL\"\n"
                              "  action 1.0 syslog priority notifications msg NMSDIAGV2VPCKA\n"
                              + nxos_clock("2.0") + f"  action 3.0 cli show vpc peer-keepalive >> {EVIDENCE}\n", "NMSDIAGV2VPCKA")
NXOS2_STP = ("NMS-STP-DISPUTE", "event manager applet NMS-STP-DISPUTE\n  event syslog pattern \"STP-2-DISPUTE_DETECTED\"\n"
                                "  action 1.0 syslog priority notifications msg NMSDIAGV2STP\n"
                                + nxos_clock("2.0") + f"  action 3.0 cli show spanning-tree blockedports >> {EVIDENCE}\n", "NMSDIAGV2STP")


def nxos2_applets(device: str, row: dict, entry: dict) -> list:
    applets = [nxos2_link(p[0]) for p in entry["ports"]] + [nxos2_po(b) for b in entry["bundles"]]
    if row.get("role") in HSRP_ROLES and row.get("hsrp_rep"):
        applets += nxos2_hsrp(row["hsrp_rep"])
    if row.get("role") in VPC_ROLES:
        applets.append(NXOS2_VPC_PL)
    if row.get("role") in MAC_ROLES:
        applets.append(NXOS2_MAC)
    return applets + [NXOS2_HB]


V2_SIM = ['send log 5 "LAB_SIM_ONLY %LINK-3-UPDOWN: Interface Ethernet0/3, changed state to down"',
          'send log 5 "LAB_SIM_ONLY %PM-4-ERR_DISABLE: bpduguard error detected on Et0/3, putting Et0/3 in err-disable state"',
          'send log 5 "LAB_SIM_ONLY %BGP-5-ADJCHANGE: neighbor 192.0.2.1 Down Peer closed the session"']


def device_section_v2(device: str, row: dict, topo: dict) -> list[str]:
    os_name, role = row.get("os", ""), row.get("role", "")
    out = [f"### {device} ({OS_LABEL.get(os_name, os_name)}, {role}) — diag_format `{row.get('diag_format')}`", ""]
    entry = topo.get(device, {"ports": [], "bundles": {}})
    if os_name == "nxos":
        applets = nxos2_applets(device, row, entry)
        out += [f"애플릿 {len(applets)}개: 포트 {len(entry['ports'])} + Port-channel {len(entry['bundles'])}"
                + (" + HSRP GAIN·LOSS(대표 " + row["hsrp_rep"].replace(":", " Grp ") + ")" if role in HSRP_ROLES and row.get("hsrp_rep") else "")
                + (" + vPC peer-link" if role in VPC_ROLES else "") + (" + MAC 이동" if role in MAC_ROLES else "")
                + " + 하트비트(10분 scheduler). 증거는 `" + EVIDENCE + "`(시각 머리줄 포함).", "",
                "```", "configure terminal", "feature evmed", "no event manager applet NMS-HSRP-CHANGE", "no event manager applet NMS-VPC-DOWN"]
        out += [a[1].rstrip("\n") for a in applets] + [NXOS2_SCHEDULER.rstrip("\n"), "end", "```", ""]
        names = [a[0] for a in applets]
        back = rollback(names, os_name).rstrip("\n").replace("end", "no scheduler schedule name NMS-HB-10M\nno scheduler job name NMS-HB\nend")
    else:
        applets = ios2_applets(role)
        out += [f"애플릿 {len(applets)}개: " + ", ".join(a[0] for a in applets) + ". 메시지는 한 줄 key=value, 원본 show는 `" + IOS_FILE + "`.", "",
                "```", "configure terminal"] + [f"no event manager applet {n}" for n in IOS2_REMOVE.get(role, [])]
        out += [a[1].rstrip("\n") for a in applets] + ["end", "```", ""]
        names = [a[0] for a in applets]
        back = rollback(names, os_name).rstrip("\n")
    return out + ["되돌리기:", "", "```", back, "```", ""]


V2_TEXT = [
    "## EEM v2 — 생애주기 설계 (2026-11-27, 사용자 결정 반영)", "",
    "v1은 Down 순간만 잡았다. v2는 장애를 ① 징후 ② 발생 ③ 영향 ④ 복구 ⑤ 증거로 나누고, 메시지를 한 줄 key=value로 바꿨다. "
    "여러 장비·여러 시각을 봐야 하는 판정(플랩, split brain, 침묵 장비)은 서버가 하고, 장애 순간의 값은 장비가 꺼낸다. 검토 보고서: "
    "Notion \"EEM 설계 v2 — 검토 보고서\".", "",
    "**메시지 형식**: IOS `NMSDIAG v2 trig=<유형> st=<상태> [if=<인터페이스>] [키=값 ...] test=<0|1>`, NX-OS 압축 표식 "
    "`NMSDIAGV2<유형><상태><대상>`(예 `NMSDIAGV2LINKDOWNETH1x4`, `NMSDIAGV2HSRPGAIN`, `NMSDIAGV2HB`). 못 꺼낸 값은 `NA`, 핵심 값(인터페이스·이웃)을 "
    "못 꺼내면 `st=PARSEFAIL`. 서버는 v1·v2를 모두 받는다(`incident_builder.parse_nmsdiag`).", "",
    "| 결정(2026-11-27) | 내용 |", "|---|---|",
    "| 복구 판정 | 원본 로그(IOS `LINK-3-UPDOWN up`, NX-OS `IF_UP`, BGP Up)가 사건을 닫는다. EEM `st=UP`은 복구 시점 카운터·prefix 수를 붙이는 보조 근거 |",
    "| 하트비트 | 10분마다(`NMS-HB`). 25분(두 번 빠짐 + 5분) 없으면 서버가 \"수집 경로 끊김\" 사건 → Discord 알림, AI 분석 안 함. 한 번이라도 하트비트를 보낸 장비만 판정 |",
    "| 모의 시험 | `send log`로 `LAB_SIM_ONLY`가 붙은 줄 → `test=1` → \"EEM 모의 시험\" 사건 → Discord 알림만, AI 분석 안 함(15분 조용하면 닫힘) |",
    "| CC 대표 HSRP | Vlan210 Grp 210(ASA 연결 Default 구역, inventory `hsrp_rep`). 나머지 그룹은 서버가 원본 로그로 본다 |",
    "| 로그 양 | 하루 2만 줄까지 허용. 하트비트 14대 × 144번 = 하루 약 2,000줄 |", "",
    "**왜 코어·서버 스위치가 Nexus이고, 그래서 NX-OS EEM은 왜 이렇게 생겼나**", "",
    "- 코어(CC1·CC2)와 서버 스위치(SRV1·SRV2)는 **vPC**(Multi-Chassis Port-channel)가 필요해서 Nexus를 쓴다. access 6대의 업링크(Po11~16)와 서버 쪽 "
    "Po20이 두 장비에 걸쳐 하나의 Port-channel로 묶이고, 두 코어가 동시에 HSRP 게이트웨이(SVI)가 된다. 그래서 Nexus에만 있는 장애 — peer-link 장애로 보조 "
    "장비의 vPC 포트가 멈추는 것(`VPC_SUSP_ALL_VPC`), keep-alive 끊김, split brain(두 CC가 모두 HSRP Active) — 를 따로 잡는다(`NMS-VPC-PL`, `NMS-VPC-KA`, "
    "`NMS-HSRP-GAIN`·`LOSS`).",
    "- NX-OS EEM은 IOS처럼 원문에서 인터페이스를 변수로 꺼내 show를 돌리고 그 값을 syslog로 보내는 것이 확인되지 않았다(`$_syslog_msg` 미확인). "
    "CC1에서 확인된 것은 정해진 문자열을 보내는 표식뿐이라, **포트마다 애플릿**을 두고 포트 이름을 표식에 넣는다. 장애 순간의 상태는 장비 bootflash에 "
    "시각 머리줄과 함께 남긴다.",
    "- 다음 단계(선택지 B): NX-OS는 애플릿에서 **Python**을 부를 수 있다. PNET에서 ① 애플릿이 원문을 스크립트에 넘길 수 있는지 ② 스크립트가 syslog를 보낼 수 "
    "있는지 확인되면, 포트별 애플릿 32개를 6개 정도로 줄이고 NX-OS도 IOS처럼 `crc=`·`resets=` 값을 보낸다. 확인 전까지 생성기는 포트별 방식만 만든다.", "",
    "| 분류 | ① 징후 | ② 발생 | ③ 영향 | ④ 복구 | ⑤ 증거 |", "|---|---|---|---|---|---|",
    "| A 물리·링크 | 서버: 같은 포트 Down 반복, SNMP 오류 | IOS LINK DOWN(crc·resets·lostcar), NX-OS 포트 표식, IOS ERRDIS | → B | 원본 Up + IOS LINK UP(카운터) | IOS unix:, NX-OS bootflash |",
    "| B 묶음·vPC | IOS LACP SUSP(po), vPC KA(조건부) | NX-OS Po Down, VPC PL | 서버: 저하·고립·split brain 후보 | 원본 복구 로그 | show port-channel·vpc |",
    "| C L2 제어 | STP 분쟁(조건부) | IOS STP GUARD, MAC FLAP(포트 쌍) | 루프 위치 | 원본 해제 로그 | — |",
    "| D 게이트웨이 | — | HSRP LOSS | HSRP GAIN(양쪽이면 split brain) | 원래 역할 복귀 | show standby·hsrp |",
    "| E 외부 | — | BGP DOWN(peer·reason·bstate) | 남은 ISP로 | BGP UP(30초 뒤 prefix 수) | show ip bgp |",
    "| F 방화벽 | 서버: 105005 | 서버: 104001 | 서버: 622001 | 서버 | ASA 선택 블록 |",
    "| G 장비·수집 경로 | 하트비트 끊김 | 서버: sysUpTime 감소 | — | BOOT UP(재부팅 사유), 하트비트 재개 | — |", "",
    "**모의 시험(망 영향 없음, 먼저)**: IOS 장비에서", "", "```", *V2_SIM, "```", "",
    "**실제 장애 시험은 반대편 장비에서 조작한다**: 자기 포트를 shutdown하면 관리적 Down(`%LINK-5-CHANGED ... administratively down`, NX-OS "
    "`(Administratively down)`)이라 애플릿이 돌지 않는다.", "",
]


# 2026-11-27: failure taxonomy for this topology. "관측" = seen in the lab logs 2026-11-20~27 (Loki), "미관측" = shape from
# Cisco guides only. Columns: 분류, 유형, 우리 토폴로지에서, 장비 로그, EEM(이 문서), 서버 사건.
TAXONOMY = [
    ("A 물리·링크", "A1 링크 Down", "CC↔access·SRV·ASA, WAN↔ISP·ASA 포트",
     "NX-OS `IF_DOWN_INITIALIZING`·`IF_DOWN_NONE`(관측 CC1·CC2), IOS `%LINK-3-UPDOWN`(관측 1F1·WAN2)",
     "NX-OS `NMS-LINK-<포트>`(+bootflash show interface), IOS `NMS-LINK-DOWN`(show interface 동봉)", "링크 장애"),
    ("A 물리·링크", "A2 링크 플랩", "같은 포트 반복 up/down(케이블·SFP·duplex)", "IOS `%LINK-3-UPDOWN` 반복",
     "IOS `NMS-LINK-FLAP`(2분 안에 3번, resets·carrier 카운터)", "링크 장애(같은 사건 안에서 반복)"),
    ("A 물리·링크", "A3 err-disable", "BPDU guard 등으로 포트 차단", "NX-OS `IF_DOWN_ERROR_DISABLED`, IOS `PM-4-ERR_DISABLE`(미관측)",
     "NX-OS 링크 애플릿에 포함", "링크 장애(err_disabled 이유)"),
    ("A 물리·링크", "A4 오류·드롭 증가", "로그 없이 CRC·드롭만 증가", "없음(SNMP ifInErrors·Discards)", "없음", "사건 아님(NMS 2·4 화면)"),
    ("B 묶음·vPC", "B1 LACP 멤버 이탈", "access Po11~16, WAN Po1",
     "IOS `%EC-5-L3DONTBNDL2`(관측 1F1), NX-OS `ETH_PORT_CHANNEL-5-PORT_SUSPENDED`(관측 CC1)",
     "IOS `NMS-LACP-SUSP`, NX-OS 링크 애플릿(suspended 포함)", "링크 장애 → 이중화 저하"),
    ("B 묶음·vPC", "B2 Port-channel 전체 Down", "한 access의 업링크 전부", "NX-OS `IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN`(관측 11-21)",
     "NX-OS `NMS-PO-PO<n>`(+show port-channel summary)", "Port-channel 장애 / 장비 장애 후보"),
    ("B 묶음·vPC", "B3 vPC Peer-link Down", "CC Po1, SRV Po200", "`VPC-2-VPC_SUSP_ALL_VPC`, Po1 멤버 Down(미관측)",
     "`NMS-PO-PO1`·`NMS-PO-PO200`, `NMS-VPC-DOWN`", "vPC Peer-link 장애"),
    ("B 묶음·vPC", "B4 vPC Keepalive 끊김", "CC domain 10, SRV domain 20(전용 링크 없음)",
     "`VPC-2-PEER_KEEP_ALIVE_RECV_FAIL`(관측, 지금도 하루 약 20번)", "`NMS-VPC-DOWN`(+show vpc peer-keepalive). keep-alive를 고치기 전에는 계속 실행된다",
     "vPC Keepalive 장애"),
    ("C L2 제어", "C1 STP 분쟁(Dispute)", "CC1 Po11~16(access 업링크가 LACP로 안 묶여 개별 포트로 동작)",
     "`STP-2-DISPUTE_DETECTED`·`CLEARED`(관측 각 2,385번/7일)", "`NMS-STP-DISPUTE` — 조건부(LACP 정상화 후)", "사건 아님(미분류, NMS 3 이벤트 추이)"),
    ("C L2 제어", "C2 STP Guard 차단", "Root·Loop guard", "`STP-2-ROOTGUARD_BLOCK`·`LOOPGUARD_BLOCK`(미관측)", "없음", "STP Root/Loop Guard"),
    ("C L2 제어", "C3 MAC flapping(L2 루프)", "access·CC·SRV", "IOS `SW_MATM-4-MACFLAP_NOTIF`, NX-OS `L2FM_MAC_MOVE`(미관측)",
     "IOS `NMS-MAC-FLAP`, NX-OS `NMS-MAC-MOVE`", "MAC flapping"),
    ("D 게이트웨이·주소", "D1 HSRP 역할 변경", "CC SVI(210·213·216·220 등), WAN Vlan201·202", "`HSRP-5-STATECHANGE`(관측 WAN2)",
     "NX-OS `NMS-HSRP-CHANGE`(+show hsrp brief), IOS `NMS-HSRP-CHANGE`", "HSRP 역할 변경"),
    ("D 게이트웨이·주소", "D2 주소 충돌(ARP)", "Dev VLAN 213 게이트웨이 192.168.213.5", "ASA `405001`(관측)", "ASA 선택 `NMS-ASA-ARP-COLL`", "주소 충돌(ARP)"),
    ("E 외부·경로", "E1 BGP 이웃 Down", "WAN ↔ ISP1·ISP2 eBGP", "`BGP-5-ADJCHANGE`(관측 Up)", "IOS `NMS-BGP-DOWN`", "BGP 이웃 끊김"),
    ("E 외부·경로", "E2 ASA WAN 경로 전환", "ASA SLA가 outside_a 게이트웨이 추적", "ASA `622001`(미관측)", "ASA 선택 `NMS-ASA-SLA-ROUTE`", "WAN 경로 전환"),
    ("F 방화벽", "F1 ASA Failover", "ASAv11 ↔ ASAv12", "`105005`·`105008`·`105009`(관측), `104001`(미관측)",
     "ASA 선택 `NMS-ASA-FAILOVER`·`NMS-ASA-FO-COMM`", "ASA Failover"),
    ("F 방화벽", "F2 VRF 정책 차단", "구역 간 ACL", "`106014`(관측 1,250번/7일)", "없음", "사건 아님(NMS 3 deny)"),
    ("F 방화벽", "F3 단편화·스캔 탐지", "외부 → ASA", "`209005`·`209006`·`733100`(관측)", "없음", "사건 아님(로그로만)"),
    ("G 장비", "G1 재부팅", "전 장비", "SNMP sysUpTime 감소(관측 WAN2), IOS `SYS-5-RESTART`(재부팅 직후 로깅 재연결 전이라 오지 않음)",
     "없음(부팅 직후 EEM 메시지도 유실될 수 있음)", "장비 재부팅 / 장비 장애 후보"),
    ("G 장비", "G2 CPU·메모리", "ASAv 메모리 86%(RAM 2GB)", "ASA `321006`·`321008`(관측), SNMP", "없음(SNMP 임계값)", "CPU·메모리 과다"),
    ("G 장비", "G3 설정 변경·인증 실패", "전 장비", "`SYS-5-CONFIG_I`·`VSHD_SYSLOG_CONFIG_I`, `AUTHPRIV-3-SYSTEM_MSG`(관측)", "없음",
     "사건에 \"설정 작업과 겹침\" 표시 / 관찰"),
]
TAXONOMY_TEXT = (["## 장애 유형 분류와 EEM (2026-11-27)", "",
                  "EEM은 장애 유형마다 \"무엇을 잡고 무엇을 남길지\"가 다르다. 아래는 이 토폴로지에서 생길 수 있는 장애를 7개 분류로 나누고, "
                  "실제 로그(2026-11-20~27 Loki, \"관측\")와 Cisco 문서 형식(\"미관측\")을 구분해 EEM·서버 사건을 맞춘 표다. "
                  "EEM이 하는 일은 두 가지다: ① 서버에 진단 표식을 보내 사건에 붙이기(IOS는 show 출력까지) ② 장애 순간의 장비 상태를 남기기"
                  "(NX-OS는 bootflash, ASA는 disk0 파일). 설정 변경·자동 복구는 하지 않는다.", "",
                  "| 분류 | 유형 | 우리 토폴로지에서 | 장비 로그 | EEM | 서버 사건 |", "|---|---|---|---|---|---|"]
                 + [f"| {' | '.join(row)} |" for row in TAXONOMY]
                 + ["", "### 적용 우선순위", "",
                    "1. **CC·SRV 링크·Port-channel 애플릿**(A1·B1·B2·B3): 실제로 놓치던 NX-OS 쪽 근거(`IF_DOWN_INITIALIZING`·`NONE`·`PORT_SUSPENDED`)를 잡는다. CC1 먼저.",
                    "2. **IOS 링크·LACP·플랩**(WAN·access): 인터페이스와 show 출력이 메시지에 같이 온다(WAN2에서 경로 확인됨).",
                    "3. **HSRP·BGP**: 게이트웨이·외부 연결 이중화 시험(CC1 E1/18 shutdown, ISP1 끊기) 전에.",
                    "4. **vPC**: keep-alive 전용 경로를 고친 뒤(지금 넣으면 하루 약 20번 실행).",
                    "5. **STP 분쟁(조건부)**: access 업링크 LACP가 묶인 뒤(지금 넣으면 하루 약 340번 실행).",
                    "6. **ASA(선택)**: 서버는 ASA 자체 로그로 이미 사건을 만든다. 장비에 증거 파일을 남기고 싶을 때만.",
                    "", "증거 확인: NX-OS `show file " + "bootflash:nms-diag.log" + "`(커지면 `delete bootflash:nms-diag.log`), "
                    "ASA `more disk0:/nms-eem-failover.txt`.", ""])


# 2026-11-25: failures the VRF design (team doc "최종 프로젝트 VRF 통신 정책") makes likely, and what catches them.
SCENARIOS = [
    "## VRF 구성에서 예상 장애와 진단", "",
    "VRF 문서(CC ↔ ASA 연결 VLAN 210·213·216·220, ASA는 Gi0/2 서브인터페이스, CC·ASA 정적 경로, ASA SLA로 outside_a 추적)와 "
    "실제 받은 로그(WAN eBGP·HSRP Vlan201/202, OSPF 없음)를 기준으로 정리했다. \"서버 사건\"은 incident_builder가 만드는 사건이고, "
    "같은 시각의 사건들은 AI가 한 번에 분석한다(README \"AI 묶음 분석\"). ASA는 EEM 대상이 아니다(ASA 로그가 근거).", "",
    "| # | 장애 | 생기는 일 | 장비 로그 | EEM 진단(이 문서) | 서버 사건 |",
    "|---|---|---|---|---|---|",
    "| 1 | CC1 장애 또는 CC1 E1/18 ↔ ASAv11 Gi0/2 끊김 | ASAv11 INSIDE·DEV·GUEST·AWS가 같이 끊김 → `monitor-interface`로 ASAv12 Active. "
    "CC2가 사용자·연결 VLAN HSRP Active를 넘겨받음 | CC1 E1/18 Link failure(CC1이 살아 있을 때), ASA 411002·104001, CC2 HSRP `to Active` | "
    "CC1 `NMS-LINK-ETH1x18`, CC2 `NMS-HSRP-CHANGE` | 링크 장애, ASA Failover, HSRP 역할 변경(인계) |",
    "| 2 | vPC Peer-link(Po1) 끊김 | 연결 VLAN이 Peer-link를 지나므로 CC2 쪽 VRF 트래픽이 ASAv11(CC1 쪽)에 못 감. 보조 CC는 vPC 포트를 멈춤 | "
    "CC Po1 멤버 Down, `VPC-2-VPC_SUSP_ALL_VPC`, HSRP 변화 | `NMS-PO-PO1`, `NMS-VPC-DOWN`, `NMS-HSRP-CHANGE` | vPC Peer-link 장애 |",
    "| 3 | Peer-link + Keep-alive 동시 끊김 | 두 CC가 모두 HSRP Active(split brain), VRF 기본 경로는 그대로라 일부 흐름만 끊김 | "
    "`VPC-2-PEER_KEEP_ALIVE_RECV_FAIL`, 양쪽 `to Active` | `NMS-VPC-DOWN`, `NMS-HSRP-CHANGE` | vPC Keepalive 장애 + Peer-link 장애 |",
    "| 4 | ISP1 장애 | WAN1·WAN2 모두 ISP1 BGP 이웃 Down, 인터넷은 ISP2로. ASA SLA는 WAN 쪽 게이트웨이(172.31.201.1)만 보므로 이 경우 ASA 경로는 그대로(추정) | "
    "`%BGP-5-ADJCHANGE: neighbor ... Down` 2건 | WAN `NMS-BGP-DOWN` | BGP 이웃 Down |",
    "| 5 | WAN1 장애 | WAN2가 Vlan201·202 HSRP Active를 넘겨받음. ASA SLA 대상이 HSRP 가상 주소면 ASA 경로는 그대로(추정) | "
    "WAN2 `HSRP-5-STATECHANGE ... -> Active`, WAN2 Po1 멤버 Down, ASA 411002 | WAN2 `NMS-HSRP-CHANGE`, `NMS-LINK-DOWN`, `NMS-LACP-SUSP` | "
    "링크 장애(HSRP 인계는 관찰. IOS 원문에 preempt 이유가 없어 사건으로 만들지 않음) |",
    "| 6 | ASAv11 outside_a 경로 끊김(WAN1 e0/0 등) | SLA 실패 → outside_a 기본 경로 제거, outside_b(WAN2)로 전환 | "
    "ASA `622001 Removing tracked route`, 411002 | WAN1 `NMS-LINK-DOWN`(e0/0) | WAN 경로 전환(F-28) |",
    "| 7 | Access 업링크 LACP suspended | 층 스위치 업링크 Po11~16이 묶이지 않음(현재 상태: CC 쪽 Po12~16 미구성) | `EC-5-L3DONTBNDL2` | Access `NMS-LACP-SUSP` | 링크 장애 |",
    "| 8 | VRF 정책 차단 | 정책이 정상 동작한 것 | ASA 106023·106100 | 없음 | 사건 아님. Grafana 3 \"VRF 구간별 ASA 차단\" |",
"| 9 | 게이트웨이 주소 충돌(VRF 기록 문제 #6·#7: 같은 vDS의 다른 팀 장비가 HSRP 게이트웨이 MAC 사용 → Dev DHCP 실패) | ASA·CC가 같은 IP에 MAC 두 개를 봄 | "
    "ASA `405001 ARP response/request collision`(2026-11-26 실제 수신), IOS `%IP-4-DUPADDR` | 없음(ASA 로그가 근거) | 주소 충돌(ARP) |",
    "| 10 | WLC·vDS 쪽 링크(VRF 기록 문제 #6·#9: L2 우회·HSRP MAC이 SRV1 E1/6에서 학습) | CC E1/20(9800CL), SRV1 E1/6(vDS) Down·재연결 | "
    "NX-OS Link failure | CC `NMS-LINK-ETH1x20`, SRV1 `NMS-LINK-ETH1x6`(config/eem-extra-ports.csv) | 링크 장애 |",
        "",
    "빠진 것(장비 로그로 안 보임): DHCP 릴레이 실패(Dev·Guest는 ASA를 지남), VRF 정적 경로 오류(설정 실수), vPC VLAN 불일치(type-2, VLAN 160을 한쪽 CC에만 추가). "
    "이것들은 SNMP·시연 점검으로 확인한다.",
]


def render() -> str:
    inventory = read_inventory(ROOT / "inventory.csv")
    topo = read_topology(ROOT / "config/topology-links.csv")
    # 2026-11-26: link applets also for ports outside the topology (WLC, vDS) from config/eem-extra-ports.csv
    for device, ports in read_extra_ports(ROOT / "config/eem-extra-ports.csv").items():
        entry = topo.setdefault(device, {"ports": [], "bundles": {}})
        known = {p[0] for p in entry["ports"]}
        entry["ports"] += [(port, "", "extra_port", peer, "") for port, peer, _ in ports if port not in known]
        entry["ports"].sort(key=lambda p: port_key(p[0]))
    devices = list(inventory)
    v2_any = any(r.get("diag_format") in {"v2", "v2_compact"} for r in inventory.values())
    out = ["# 장비별 EEM 설정",
           "",
           "> **초안 — 어느 장비에도 적용하지 않았고, PNET 실기 확인 전이다.** 이 파일은 `scripts/eem_configs.py`가 `inventory.csv`(os·eem_mode·diag_format)와 "
           "`config/topology-links.csv`(포트·Port-channel)로 만든다. 손으로 고치지 말고 입력이나 생성기를 고친 뒤 다시 실행한다. "
           "보내는 메시지는 모두 서버 파서(`incident_builder.parse_nmsdiag`)로 해석되는지 테스트로 확인한다.",
           "",
           "근거와 대안: [docs/eem/README.md](../eem/README.md)(서버가 받는 형식), [docs/eem/nxos.md](../eem/nxos.md), "
           "[docs/eem/ios.md](../eem/ios.md), [docs/eem/asa.md](../eem/asa.md). 확인 순서: [docs/eem/pnet-checklist.md](../eem/pnet-checklist.md), "
           "[INTEGRATION_CHECKLIST.md](../../INTEGRATION_CHECKLIST.md) E 항목.",
           "",
           "## 적용 순서",
           "",
           f"1. **{TEST_DEVICE}에서 먼저 시험**(아래 \"수집 경로 시험\"). [SYSLOG_CONFIGS.md](SYSLOG_CONFIGS.md)로 Syslog를 먼저 켠 뒤, 시험 애플릿을 실행해 서버 `.diagnostics.jsonl`에 `trig=TEST`가 남는지 본다.",
           "2. pnet-checklist.md의 N-1~N-11(NX-OS), I-1~(IOS)을 확인한다. 특히 아래 \"실기 확인 필요\" 줄.",
           "3. 결과에 따라 형식이 바뀌면(예: 소문자 `x`가 거부되면 대문자 `X`, 공백이 되면 `v1_space`) inventory `diag_format`과 이 생성기를 고치고 다시 만든다.",
           "4. 장비마다 아래 블록을 붙여 넣는다. 설정 변경·shutdown·자동 복구 액션은 없다(진단 메시지만 보낸다).",
           "5. 링크 하나를 shut/no shut 해서 Discord·사건 이력 대시보드에 진단이 붙는지 본다(INTEGRATION_CHECKLIST E·N 항목).",
           "",
           "## 실기 확인 필요 (PNET)",
           "",
           "| 대상 | 줄 | 확인할 것 | 근거 |",
           "|---|---|---|---|",
           "| NX-OS | `event syslog pattern \"...\"` | 따옴표와 공백이 든 패턴을 받는지, 패턴이 정규식인지 부분 문자열인지 | nxos.md 초안 1 |",
           "| NX-OS | `msg NMSDIAGV1LINKETH1x4` | 따옴표 없는 영숫자 한 단어는 통과(2026-11-17 C2). 소문자 `x`는 미시험 — 거부되면 `X` | pnet-checklist N-11 |",
           "| NX-OS | 포트별 애플릿 | 메시지에서 인터페이스를 변수로 꺼낼 수 있으면 애플릿 하나로 줄일 수 있다 | pnet-checklist N-3 |",
           "| NX-OS | 실행 횟수 제한 | `event syslog`에 횟수·주기 옵션이 있는지(서버는 10초 중복 제거를 따로 함) | nxos.md 초안 1 |",
           "| IOS | `ratelimit 10`, `regexp ... match ifname` | 이미지별 지원, 캡처 변수 순서 | ios.md |",
           "| IOS | `out=$_cli_result` | 개행·프롬프트 포함, syslog 길이 제한으로 잘림, rsyslog가 `#012`로 바꿈 | ios.md \"길이 제한 대응\" |",
           "| IOS | `%HA_EM-<sev>-LOG: NMS-LINK-DOWN: NMSDIAG ...` | 애플릿명 접두어가 붙는지(서버는 붙어야 받음) — 2026-11-21 WAN1 시험 애플릿으로 확인 | pnet-checklist I-1 |",
           "| IOS | `NMS-LACP-SUSP`(2026-11-23) | LACP `L3DONTBNDL2: <if> suspended`에서 인터페이스가 추출되는지 | INTEGRATION_CHECKLIST E-6 |",
           "| NX-OS | `NMS-HSRP-CHANGE`(`(from Active\\|to Active)`), `NMS-VPC-DOWN`(`(A\\|B)` 선택), `NMS-MAC-MOVE` | 정규식 선택(`|`)을 받는지, 원문 코드(HSRP_ENGINE, VPC, L2FM_MAC_MOVE)가 맞는지 | INTEGRATION_CHECKLIST E-7 |",
           "| IOS | `NMS-BGP-DOWN`, `NMS-HSRP-CHANGE`(2026-11-25 WAN) | `show ip bgp summary`·`show standby brief` 출력이 잘리지 않고 오는지, HSRP 원문 `Vlan201 Grp 201 state Active -> Speak`에서 인터페이스가 추출되는지 | INTEGRATION_CHECKLIST E-8 |",
           "| NX-OS | `action 2.0 cli show ... >> bootflash:nms-diag.log`(2026-11-27) | EEM `cli` 액션이 출력 재지정(`>>`)을 받는지, 파일이 쌓이는지(`show file`) | INTEGRATION_CHECKLIST E-10 |",
           "| NX-OS | 링크 애플릿 패턴 `(IF_DOWN_(LINK_FAILURE\\|INITIALIZING\\|NONE\\|ERROR_DISABLED): ...\\|PORT_SUSPENDED: ...)` | 중첩 선택을 받는지. 안 되면 IF_DOWN용·SUSPENDED용 두 애플릿으로 나눈다 | INTEGRATION_CHECKLIST E-11 |",
           "| IOS | `NMS-LINK-FLAP` `event syslog occurs 3 period 120` | IOL에서 occurs·period를 받는지, 세 번째 Down에 한 번만 실행되는지 | INTEGRATION_CHECKLIST E-12 |",
           "| ASA | 선택 블록 `event syslog id`, `output file append disk0:` | ASAv 이미지가 EEM을 지원하는지, 범위(104001-104004) 문법 | INTEGRATION_CHECKLIST E-13 |",
           "| IOS | `NMS-MAC-FLAP`(2026-11-23) | IOL L2 이미지가 `%SW_MATM-4-MACFLAP_NOTIF`를 내는지, `show mac address-table address` 출력 | INTEGRATION_CHECKLIST E-7 |",
           "",
           "## 요약",
           "",
           "| 장비 | OS | 역할 | eem_mode | diag_format | 애플릿 수 |",
           "|---|---|---|---|---|---|"]
    for device in devices:
        row, entry = inventory[device], topo.get(device, {"ports": [], "bundles": {}})
        role = row.get("role")
        if row.get("eem_mode") == "none":
            count = 0
        elif row.get("diag_format") == "v2_compact":
            count = len(nxos2_applets(device, row, entry))
        elif row.get("diag_format") == "v2":
            count = len(ios2_applets(role))
        elif row.get("os") == "nxos":
            count = len(entry["ports"]) + len(entry["bundles"]) + len(nxos_markers(role))
        else:
            count = len(ios_applets(role))
        out.append(f"| {device} | {OS_LABEL.get(row.get('os'), row.get('os'))} | {row.get('role')} | {row.get('eem_mode')} | "
                   f"{row.get('diag_format') or '-'} | {count} |")
    out += ["", f"## 수집 경로 시험 — {TEST_DEVICE} (NX-OS)", "",
            "실행하면 바로 메시지 1줄을 보내는 시험 애플릿. 링크 애플릿은 아래 장비별 블록에 있다. "
            "서버 예상: `trig=TEST`는 사건에 붙지 않는 orphan(`unsupported_trig`)으로 남는다.",
            "", "```", "configure terminal", "feature evmed", NXOS_TEST[1].rstrip("\n"), "end",
            f"event manager run {NXOS_TEST[0]}", "```", "", "되돌리기:", "", "```",
            rollback([NXOS_TEST[0]], "nxos").rstrip("\n"), "```", "",
            "IOS 장비에서 먼저 경로만 볼 때:", "", "```", "configure terminal", IOS_TEST[1].rstrip("\n"), "end",
            f"event manager run {IOS_TEST[0]}", "```", "",
            *(V2_TEXT if v2_any else []), *TAXONOMY_TEXT, *SCENARIOS, "",
            "## 장비별 설정", ""]
    for device in devices:
        row = inventory[device]
        out += (device_section_v2(device, row, topo) if row.get("diag_format") in {"v2", "v2_compact"}
                else device_section(device, row, topo))
    stp_devices = [d for d, r in inventory.items() if r.get("os") == "nxos" and r.get("role") in STP_ROLES]
    v2 = any(r.get("diag_format") == "v2_compact" for r in inventory.values())
    if v2:
        vpc_devices = [d for d, r in inventory.items() if r.get("os") == "nxos" and r.get("role") in VPC_ROLES]
        out += ["## 조건부 — vPC keep-alive 애플릿 (keep-alive 경로를 고친 뒤)", "",
                f"대상: {', '.join(vpc_devices)}. 지금 `PEER_KEEP_ALIVE_RECV_FAIL`이 하루 약 20번 나와 넣으면 매번 실행된다. peer-link 장애(`NMS-VPC-PL`)는 "
                "장비별 블록에 이미 들어 있어 이것과 분리했다.", "", "```", "configure terminal", NXOS2_VPC_KA[1].rstrip("\n"), "end", "```", "",
                "되돌리기:", "", "```", rollback([NXOS2_VPC_KA[0]], "nxos").rstrip("\n"), "```", ""]
    stp = NXOS2_STP if v2 else NXOS_STP
    out += ["## 조건부 — STP 분쟁 애플릿 (access 업링크 LACP 정상화 후)", "",
            f"대상: {', '.join(stp_devices)}. CC1은 지금 Po11~16에서 `STP-2-DISPUTE_DETECTED`를 하루 약 340번 낸다(업링크가 LACP로 묶이지 않아 "
            "개별 포트로 BPDU를 주고받음). 이 상태에서 넣으면 매번 실행되므로 LACP를 고친 뒤 붙인다. 서버는 아직 분쟁을 사건으로 만들지 않는다"
            "(EEM 표식은 붙을 사건이 없어 orphan으로 남는다).", "",
            "```", "configure terminal", stp[1].rstrip("\n"), "end", "```", "", "되돌리기:", "", "```",
            rollback([stp[0]], "nxos").rstrip("\n"), "```", "",
            "## 선택 — ASA EEM (장비에 증거 파일 남기기)", "",
            "ASA EEM(9.2+)은 결과를 syslog로 보내지 못하고 파일에 남긴다. 서버 사건은 ASA 자체 로그(Failover·622001·405001)로 이미 만들어지므로 "
            "적용은 선택이다. ASAv11·ASAv12 둘 다(Failover는 양쪽 기록이 있어야 비교 가능). PNET 실기 확인 필요(E-13).", "",
            "| 애플릿 | 잡는 로그 | 남기는 것 | 파일 |", "|---|---|---|---|"]
    out += [f"| `{name}` | {what} | {', '.join(f'`{c}`' for c in cmds)} | `{output}` |" for name, ids, cmds, output, what in ASA_APPLETS]
    out += ["", "```", "configure terminal"] + [asa_applet(n, i, c, o).rstrip("\n") for n, i, c, o, _ in ASA_APPLETS] + ["end", "```", "",
            "되돌리기:", "", "```", rollback([a[0] for a in ASA_APPLETS], "asa").rstrip("\n"), "```", ""]
    return "\n".join(out).rstrip("\n") + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    text = render()
    current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.exists() else ""
    if args.check:
        print("up to date" if text == current else "stale: run python3 scripts/eem_configs.py")
        return 0 if text == current else 1
    OUTPUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUTPUT.name} ({text.count(chr(10))} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
