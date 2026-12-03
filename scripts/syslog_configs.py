#!/usr/bin/env python3
"""Make SYSLOG_CONFIGS.md: per-device Syslog + NTP settings to paste on the lab devices (2026-11-21).

Input: inventory.csv (management source_ip, os, role) and config/topology-links.csv (trunks that must carry VLAN 255).
2026-11-28 in-band design (user decision): the OOB network is gone. The server stays 192.168.255.254 but hangs off
SRV1 Ethernet1/7, every device gets `interface Vlan255` with its existing 192.168.255.x address, and there is no
management VRF (default VRF only):
  NX-OS       Vlan255 SVI, default VRF         -> VLAN 255 on peer-link / vPC trunks, logging server ... use-vrf default
  IOS access  Vlan255 SVI                      -> VLAN 255 on the uplink Port-channel, logging host ..., source Vlan255
  IOS wan     Loopback255 /32, routed via ASA  -> WAN has no L2 path to VLAN 255 (only ASA / ISP links), so it keeps its
                                                  .11/.12 on a /32 loopback; CC, server and ASA get /32 routes back
  ASA         Port-channel1.255 nameif MGMT    -> VLAN 255 subinterface on the CC trunk, .21 standby .22 (2026-11-28)
The server receives UDP 514 (rsyslog) and serves NTP (chrony) on 192.168.255.254, and tells devices apart by the
source IP, so every device must send from its management IP (the inventory source_ip).

Nothing is applied automatically; the user pastes the blocks. Lines marked "실기 확인 필요" are not confirmed yet.
  python3 scripts/syslog_configs.py          (rewrite SYSLOG_CONFIGS.md)
  python3 scripts/syslog_configs.py --check  (exit 1 when SYSLOG_CONFIGS.md is out of date)
"""
import argparse
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs/device-configs/SYSLOG_CONFIGS.md"
SERVER = "192.168.255.254"
OS_LABEL = {"nxos": "NX-OS", "ios": "IOS", "asa": "ASA"}
SEVERITY = {"nxos": "6 (informational)", "ios": "informational", "asa": "notifications (5)"}


def read_inventory(path: Path) -> list[dict]:
    """Network devices with a management IP, in inventory order; several rows per device keep the first IP."""
    out, seen = [], set()
    with path.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            if (row.get("source_kind") == "network" and row.get("environment") != "test" and row.get("source_ip")
                    and row.get("device") and row["device"] not in seen):
                seen.add(row["device"])
                out.append(row)
    return out


TOPOLOGY = ROOT / "config/topology-links.csv"
INBAND_VLAN = 255
# The server NIC (ens35) is cabled to this port (PNET diagram 2026-11-28, "NMS" cloud).
SERVER_PORT = ("SRV1", "Ethernet1/7")
TRUNK_ROLES = {"vpc_peer_link", "access_uplink", "dc_vpc", "fw_core"}  # fw_core: CC Po30 to the ASA (MGMT VLAN 255)


def trunk_bundles(device: str, path: Path = TOPOLOGY) -> list[str]:
    """Port-channels on this device that must carry VLAN 255, from the topology table (bundle names as written there).

    The bundle name is the one in topology-links.csv for both ends; on access switches it is assumed to equal the
    CC-side number (Po11..Po16) — check with `show etherchannel summary`.
    """
    found = set()
    with path.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            if row.get("link_role") in TRUNK_ROLES and row.get("bundle") and device in (row["a_device"], row["b_device"]):
                found.add(int(row["bundle"].lower().removeprefix("po")))
    return [f"port-channel{n}" for n in sorted(found)]


# 2026-11-26: WAN1 show run has e2/3 in the global table (no VRF MGMT after the PNET rebuild). Set to " vrf MGMT" if
# the management VRF comes back.
WAN_VRF = ""
# 2026-11-28: WAN reaches the server through the ASA. Next hop on the WAN = the ASA address on its WAN-facing
# segment (not known here, the user fills it in); CC -> ASA uses the ASA INSIDE active address (Vlan210, seen as the
# ASA syslog source 192.168.210.1 on 2026-11-28); the server reaches the loopbacks through the CC Vlan255 gateway .1.
WAN_LOOPBACK = "Loopback255"
# From the ASA / WAN show run (2026-11-28): ASA outside_a = Port-channel2 172.31.201.4/29 (standby .5) in VLAN 201,
# WAN1 Vlan201 .2, WAN2 Vlan201 .3 (HSRP .1). The WANs have no route to 192.168.0.0/16 today (inside users are PAT'd).
WAN_NEXTHOP = "172.31.201.4"
ASA_OUTSIDE = "outside_a"
WAN_ASA_LINK = {"WAN1": "172.31.201.2", "WAN2": "172.31.201.3"}
ASA_INSIDE_ACTIVE = "192.168.210.1"
# 2026-11-28 10:20: the Vlan255 HSRP VIP .1 stopped answering ARP and the path via CC2 (.3) lost 80%, so the server
# routes point at CC1 (.2) directly until the HSRP / CC2 issue is fixed.
CC_VLAN255_GATEWAY = "192.168.255.2"
# ASA MGMT (VLAN 255) active / standby addresses = inventory ASAv11 / ASAv12 (team address list, 2026-11-28).
ASA_MGMT = ("192.168.255.21", "192.168.255.22")


def path_of(row: dict) -> tuple[str, str]:
    """(관리 경로 설명, source interface) by device type."""
    os_name, role = row.get("os"), row.get("role")
    if os_name == "nxos":
        return "Vlan255 SVI (default VRF, 인밴드)", "Vlan255"
    if os_name == "asa":
        return "Port-channel1.255 nameif MGMT (VLAN 255, Active .21 / Standby .22)", "MGMT"
    if os_name == "ios" and role == "wan":
        return f"{WAN_LOOPBACK} /32 (ASA 경유 라우팅)", WAN_LOOPBACK
    if os_name == "ios":
        return "Vlan255 SVI (업링크 trunk로 인밴드)", "Vlan255"
    raise ValueError(f"no management path for {row.get('device')} (os={os_name}, role={role})")


def mask(prefix: int = 24) -> str:
    bits = (0xFFFFFFFF << (32 - prefix)) & 0xFFFFFFFF
    return ".".join(str((bits >> shift) & 0xFF) for shift in (24, 16, 8, 0))


def vlan_lines(row: dict) -> list[str]:
    """VLAN 255 + trunks + SVI (+ the server access port on SRV1). Empty for WAN / ASA (path unchanged)."""
    os_name, role, device, ip = row.get("os"), row.get("role"), row["device"], row["source_ip"]
    if os_name == "nxos":
        out = ["feature interface-vlan", f"vlan {INBAND_VLAN}", "  name NMS-MGMT"]
        for po in trunk_bundles(device):
            out += [f"interface {po}", f"  switchport trunk allowed vlan add {INBAND_VLAN}"]
        if device == SERVER_PORT[0]:
            out += [f"interface {SERVER_PORT[1]}", "  description NMS-SERVER", "  switchport", "  switchport mode access",
                    f"  switchport access vlan {INBAND_VLAN}", "  spanning-tree port type edge", "  no shutdown"]
        return out + [f"interface Vlan{INBAND_VLAN}", "  description NMS-MGMT", f"  ip address {ip}/24", "  no shutdown"]
    if os_name == "ios" and role != "wan":
        out = [f"vlan {INBAND_VLAN}", " name NMS-MGMT"]
        for po in trunk_bundles(device):
            out += [f"interface {po.replace('port-channel', 'Port-channel')}", f" switchport trunk allowed vlan add {INBAND_VLAN}"]
        return out + [f"interface Vlan{INBAND_VLAN}", " description NMS-MGMT", f" ip address {ip} {mask()}", " no shutdown",
                      "exit"]
    return []


def config_lines(row: dict) -> list[str]:
    os_name, role = row.get("os"), row.get("role")
    _, source = path_of(row)
    if os_name == "nxos":
        return ["configure terminal",
                *vlan_lines(row),
                f"logging server {SERVER} 6 use-vrf default",
                f"logging source-interface {source}",
                f"ntp server {SERVER} use-vrf default",
                f"ntp source-interface {source}",
                "end"]
    if os_name == "asa":
        # 2026-11-28 show run: the ASA logged from INSIDE (192.168.210.1/.2, outside the server's source filter) and had
        # a static route for 192.168.255.0/24 via the CC; a VLAN 255 subinterface makes it a direct neighbour instead.
        return ["configure terminal",
                f"interface Port-channel1.{INBAND_VLAN}",
                " description NMS-MGMT",
                f" vlan {INBAND_VLAN}",
                " nameif MGMT",
                " security-level 100",
                f" ip address {ASA_MGMT[0]} {mask()} standby {ASA_MGMT[1]}",
                "exit",
                "no route INSIDE 192.168.255.0 255.255.255.0 192.168.210.5 1",
                f"no logging host INSIDE {SERVER}",
                "logging enable",
                "logging timestamp",
                "logging standby",
                "logging trap notifications",
                f"logging host MGMT {SERVER}",
                f"no ntp server {SERVER}",
                f"ntp server {SERVER} source MGMT",
                "end"]
    vrf = WAN_VRF if role == "wan" else ""
    wan = ([f"interface {WAN_LOOPBACK}", " description NMS-MGMT (ASA 경유)", f" ip address {row['source_ip']} 255.255.255.255",
            "exit", f"ip route {SERVER} 255.255.255.255 {WAN_NEXTHOP}"] if role == "wan" else [])
    return ["configure terminal",
            *vlan_lines(row),
            *wan,
            "service timestamps log datetime year show-timezone",
            "logging trap informational",
            f"logging source-interface {source}{vrf}",
            f"logging host {SERVER}{vrf}",
            f"ntp server{vrf} {SERVER}",
            *([] if vrf else [f"ntp source {source}"]),
            "end"]


def rollback_lines(row: dict) -> list[str]:
    os_name, role = row.get("os"), row.get("role")
    _, source = path_of(row)
    if os_name == "nxos":
        return ["configure terminal", f"no logging server {SERVER} 6 use-vrf default", "no logging source-interface",
                f"no ntp server {SERVER}", "no ntp source-interface", "end"]
    if os_name == "asa":
        return ["configure terminal", f"no logging host MGMT {SERVER}", f"logging host INSIDE {SERVER}",
                f"no ntp server {SERVER}", f"ntp server {SERVER} source INSIDE",
                "route INSIDE 192.168.255.0 255.255.255.0 192.168.210.5 1", f"no interface Port-channel1.{INBAND_VLAN}", "end"]
    vrf = WAN_VRF if role == "wan" else ""
    wan = ([f"no ip route {SERVER} 255.255.255.255 {WAN_NEXTHOP}", f"no interface {WAN_LOOPBACK}"] if role == "wan" else [])
    return ["configure terminal", f"no logging host {SERVER}{vrf}", f"no logging source-interface {source}{vrf}",
            f"no ntp server{vrf} {SERVER}", *([] if vrf else ["no ntp source"]), *wan, "end"]


def wan_path_section(rows: list[dict]) -> list[str]:
    """Return path for the WAN loopbacks: CC static routes, server routes, what the ASA must allow."""
    wans = [r for r in rows if r.get("role") == "wan"]
    if not wans:
        return []
    cc = [r for r in rows if r.get("role") == "core"]
    out = ["## WAN 경로 — ASA 경유 (2026-11-28)", "",
           "WAN은 ASA·ISP와만 연결돼 VLAN 255(코어 L2)에 닿을 길이 없다. 그래서 주소(" +
           ", ".join(f"{r['device']} {r['source_ip']}" for r in wans) + f")를 `{WAN_LOOPBACK}` /32에 두고 ASA를 거쳐 보낸다. "
           "서버와 같은 192.168.255.0/24라서, **돌아오는 길에 /32 경로**가 있어야 SNMP 응답·NTP가 된다(Syslog는 한 방향이라 없어도 도착한다).",
           "",
           f"1. WAN 블록의 다음 홉 `{WAN_NEXTHOP}`는 ASA `{ASA_OUTSIDE}`(Port-channel2, VLAN 201) Active 주소다(2026-11-28 show run). "
           "WAN에는 지금 192.168.0.0/16 경로가 없다(내부 사용자는 ASA에서 PAT). 그래서 서버 /32 경로가 꼭 있어야 한다.",
           f"2. CC1·CC2: ASA에 VLAN 255 MGMT(.21)가 생기기 **전까지만** 필요한 /32 경로(다음 홉 = ASA INSIDE Active `{ASA_INSIDE_ACTIVE}`). "
           "ASA MGMT가 올라오고 서버 경로를 ASA로 바꾼 뒤에는 `no`로 지운다(서버 ↔ WAN이 ASA MGMT 한 곳으로만 지나가야 응답이 같은 길로 돌아온다).",
           "", "```", "configure terminal",
           *[f"ip route {r['source_ip']}/32 {ASA_INSIDE_ACTIVE}" for r in wans],
           "end", "copy running-config startup-config", "```", "",
           "되돌리기: 같은 줄 앞에 `no`.", "",
           *([f"(대상: {', '.join(r['device'] for r in cc)})", ""] if cc else []),
           f"3. 서버(2026-11-28 10:40 적용): WAN 루프백 /32의 다음 홉 = **ASA MGMT Active `{ASA_MGMT[0]}`**(그 전 10:20~10:40은 CC1 `{CC_VLAN255_GATEWAY}`). "
           "NetworkManager 연결에 넣어 재부팅 뒤에도 남긴다.", "",
           "```", *[f"ip route replace {r['source_ip']}/32 via {ASA_MGMT[0]} dev ens35" for r in wans],
           "nmcli connection modify <ens35 연결 UUID> +ipv4.routes \"" +
           ", ".join(f"{r['source_ip']}/32 {ASA_MGMT[0]}" for r in wans) + "\"", "```", "",
           f"4. ASA(Active 유닛에서, Standby로 복제, 2026-11-28 적용됨): `{ASA_OUTSIDE}`에는 원래 access-group이 없어 보안 수준 0 → 100(INSIDE)이 막혀 있다. "
           "WAN → 서버 Syslog·NTP만 허용하고, WAN 루프백 /32 경로를 넣는다. 서버 → WAN SNMP는 `INSIDE_IN`(permit ip any any)이 이미 허용하고, "
           "응답은 상태 추적으로 돌아온다. 서버 192.168.255.254는 PAT 대상(`NAT-DEFAULT` 192.168.96.0/19)이 아니고 WAN 루프백에도 NAT 규칙이 없어 "
           "**주소 변환 없이** 지나간다(따로 NAT 제외를 넣을 필요 없음). 서버 쪽 경로 `route INSIDE 192.168.255.0 255.255.255.0 192.168.210.5`는 이미 있다.", "",
           "```", "configure terminal", "object network NMS-SERVER", f" host {SERVER}", "object-group network NMS-WAN-MGMT",
           *[f" network-object host {r['source_ip']}" for r in wans],
           "access-list OUTSIDE_A_IN extended permit udp object-group NMS-WAN-MGMT object NMS-SERVER eq syslog",
           "access-list OUTSIDE_A_IN extended permit udp object-group NMS-WAN-MGMT object NMS-SERVER eq ntp",
           f"access-group OUTSIDE_A_IN in interface {ASA_OUTSIDE}",
           *[f"route {ASA_OUTSIDE} {r['source_ip']} 255.255.255.255 {WAN_ASA_LINK[r['device']]} 1" for r in wans if r['device'] in WAN_ASA_LINK],
           "end", "write memory", "```", "",
           f"되돌리기: `no access-group OUTSIDE_A_IN in interface {ASA_OUTSIDE}` → `clear configure access-list OUTSIDE_A_IN` → "
           "route 줄 앞에 `no` → `no object-group network NMS-WAN-MGMT` → `no object network NMS-SERVER`.", "",
           "흐름 정리(주소 변환 없음):", "",
           "| 출발 | 목적 | 프로토콜 | 용도 |", "|---|---|---|---|",
           *[f"| {r['device']} {r['source_ip']} | 서버 {SERVER} | UDP 514 | Syslog |" for r in wans],
           *[f"| {r['device']} {r['source_ip']} | 서버 {SERVER} | UDP 123 | NTP |" for r in wans],
           *[f"| 서버 {SERVER} | {r['device']} {r['source_ip']} | UDP 161 | SNMP 조회 |" for r in wans],
           "",
           "서버는 출발지 IP로 장비 이름을 붙이므로 WAN 로그는 .11·.12 그대로 도착해야 한다.", ""]
    return out


SAVE = {"nxos": "copy running-config startup-config", "ios": "write memory", "asa": "write memory"}
VERIFY = {"nxos": "show logging server ; show ntp peer-status ; show clock",
          "ios": "show logging | include Trap|Logging to|source ; show ntp associations ; show clock",
          "asa": "show logging setting ; show ntp associations ; show clock"}


def device_section(row: dict) -> list[str]:
    device, os_name = row["device"], row.get("os")
    where, _ = path_of(row)
    out = [f"### {device} — {row['source_ip']} ({OS_LABEL.get(os_name, os_name)}, {row.get('role')})", "",
           f"관리 경로: {where}. 보내는 수준: {SEVERITY[os_name]}.", ""]
    if os_name == "asa":
        if row["device"].endswith("12"):
            return out + ["**따로 넣지 않는다.** Failover로 Active 유닛의 설정이 복제된다. `logging standby`로 Standby도 "
                          f"자기 standby IP({row['source_ip']})에서 로그를 보낸다.", "",
                          "확인: `" + VERIFY[os_name] + "`", ""]
        out += ["**Active 유닛에서만** 넣는다(Standby로 복제됨, 프롬프트에 `act`). 먼저 **CC1·CC2의 ASA 쪽 trunk(port-channel30)에 VLAN 255**를 더한다(CC 블록에 포함). "
                "주소는 역할을 따라간다: Active 유닛이 .21, Standby가 .22에서 보낸다(서버의 ASAv11/ASAv12 이름 = 그 시점 Active/Standby). `logging trap notifications`(5)는 연결 생성·해제(302013 등, 수준 6)를 "
                "빼고 인터페이스(411001~4, 수준 4)·Failover(104001/104002 수준 2, 105005 수준 1)는 보낸다.", ""]
    out += ["```", *config_lines(row), SAVE[os_name], "```", "",
            "확인: `" + VERIFY[os_name] + "`", "", "되돌리기:", "", "```", *rollback_lines(row), "```", ""]
    return out


def render() -> str:
    rows = read_inventory(ROOT / "inventory.csv")
    out = ["# 장비별 Syslog·NTP 설정",
           "",
           "> **초안 — 장비에 적용하지 않았다.** 이 파일은 `scripts/syslog_configs.py`가 `inventory.csv`(관리 IP·OS·역할)와 "
           "`config/topology-links.csv`(VLAN 255를 실어야 할 trunk)로 만든다. 손으로 고치지 말고 inventory나 생성기를 고친 뒤 다시 실행한다.",
           "",
           "**2026-11-28 인밴드 전환(사용자 결정):** OOB 관리망을 없앴다. 서버 `192.168.255.254`는 그대로이고 **SRV1 Ethernet1/7**에 붙는다. "
           "장비마다 `interface Vlan255`에 주소를 주고, 관리 VRF 없이 default VRF만 쓴다. 같은 날 주소표가 바뀌었다"
           "(CC1 .2, CC2 .3, WAN1 .11, WAN2 .12, ASA .21·.22, SRV·access는 그대로 — 아래 제목의 주소). "
           "예전 주소의 과거 로그는 `config/inventory-history.csv`로 예전 장비 이름을 유지한다. "
           "서버와 장비가 같은 VLAN 255 대역이라 기본 게이트웨이·서버 경로는 필요 없다.",
           "",
           f"서버 `{SERVER}`가 UDP 514로 Syslog를 받고(rsyslog) NTP를 제공한다(chrony, `allow 192.168.255.0/24`). "
           "서버는 **출발지 IP로 장비를 구분**하므로 source 인터페이스를 Vlan255로 고정한다.",
           "",
           "## 적용 순서",
           "",
           "0. 기존 OOB 설정(mgmt0 주소·`use-vrf management`·access e2/3·VRF)을 먼저 지운다(사용자 노션 되돌리기 명령). "
           "**mgmt0에 같은 주소가 남아 있으면 Vlan255와 주소가 겹친다.**",
           "1. **SRV1부터** 넣는다(서버 포트 E1/7과 Po200·Po20이 여기 있다). 서버에서 `ping 192.168.255.31`이 되면 다음으로 간다.",
           "2. SRV2 → CC1 → CC2(peer-link Po1·access Po11~16·서버 쪽 Po20에 VLAN 255) → access 6대 순서로 넣고, 장비마다 서버에서 ping과 "
           "`python3 scripts/syslog_sources.py`로 `수신`을 본다(설정 모드를 들어갔다 나오면 변경 로그 1줄이 생긴다).",
           "3. 마지막에 장비마다 설정 저장(블록 마지막 줄)을 한다. `show clock`이 서버 시각과 1초 안쪽인지 본다(R-4).",
           "",
           "## 실기 확인 필요",
           "",
           "| 대상 | 줄 | 확인할 것 |",
           "|---|---|---|",
           "| 전체 | `switchport trunk allowed vlan add 255` | trunk가 이미 all이면 바뀌는 것 없음. 허용 목록이 있으면 255만 더한다(`add` 없이 쓰면 목록이 덮어써진다) |",
           "| access | `interface Port-channel1x` | access 쪽 Port-channel 번호를 CC 쪽(Po11~16)과 같다고 가정했다. `show etherchannel summary`로 확인하고 다르면 번호만 바꾼다. 업링크가 LACP로 안 묶여 있으면 물리 포트(e0/0~3)에도 같은 줄이 필요하다 |",
           "| CC | Vlan255 HSRP | 2026-11-28 서버에서 192.168.255.1이 HSRP 가상 MAC(0000.0c9f.f0ff)으로 보였다(CC 게이트웨이로 보임). 새 주소표에서 .1은 장비 주소가 아니라 겹치지 않는다. 장비·서버가 같은 대역이라 로그·SNMP에는 게이트웨이가 필요 없다 |",
           "| NX-OS | `use-vrf default` | 이미지가 `use-vrf default`를 받는지. 안 받으면 `use-vrf`를 빼고 넣는다(기본이 default VRF) |",
           "| NX-OS | 시각 형식 | `logging timestamp`를 milliseconds로 바꾸지 않는다. 서버(rsyslog `re_extract`)는 `2026 Nov 21 05:40:00 UTC` 형식만 읽는다 |",
           "| IOS | `service timestamps log datetime year show-timezone` | 원문 시각 형식(R-5). 서버가 못 읽으면 수신 시각을 쓴다(사건 판단은 동작) |",
           "| IOS WAN | `ip route 192.168.255.254 255.255.255.255 172.31.201.4` | ASA outside_a Active 주소(Failover 뒤에도 Active가 이 주소를 가짐). 아래 \"WAN 경로 — ASA 경유\"의 CC·서버 /32 경로와 ASA 허용이 함께 있어야 SNMP·NTP가 된다 |",
           "| ASA | 전체 | 보류(사용자, 2026-11-28). 지금 ASA는 192.168.210.1·.2에서 보내고 있어 서버 필터에 걸린다(unexpected-514.log에만 남음) |",
           "",
           "## 요약",
           "",
           "| 장비 | 관리 IP | OS | 관리 경로 | 보내는 수준 |",
           "|---|---|---|---|---|"]
    for row in rows:
        out.append(f"| {row['device']} | {row['source_ip']} | {OS_LABEL.get(row.get('os'), row.get('os'))} | {path_of(row)[0]} | "
                   f"{SEVERITY[row.get('os')]} |")
    out += ["", *wan_path_section(rows), "## 장비별 설정", ""]
    for row in rows:
        out += device_section(row)
    return "\n".join(out).rstrip("\n") + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    text = render()
    current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.exists() else ""
    if args.check:
        print("up to date" if text == current else "stale: run python3 scripts/syslog_configs.py")
        return 0 if text == current else 1
    OUTPUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUTPUT.name} ({text.count(chr(10))} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
