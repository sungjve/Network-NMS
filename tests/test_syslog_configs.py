"""SYSLOG_CONFIGS.md (scripts/syslog_configs.py) and the read-only receive check scripts/syslog_sources.py (2026-11-21).

Every device must send from its management IP (the server tells devices apart by source IP), over the management
VRF where there is one, and the blocks must only touch logging / NTP.
"""
import importlib.util
import json
import re
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gen = load("syslog_configs")
sources = load("syslog_sources")
TEXT = (ROOT / "docs/device-configs/SYSLOG_CONFIGS.md").read_text(encoding="utf-8")


class SyslogConfigsTest(unittest.TestCase):
    def test_file_matches_generator(self):
        self.assertEqual(gen.render(), TEXT, "run python3 scripts/syslog_configs.py")

    def test_every_device_sends_from_its_management_path(self):
        rows = gen.read_inventory(ROOT / "inventory.csv")
        self.assertEqual(len(rows), 14)
        for row in rows:
            self.assertIn(f"### {row['device']} — {row['source_ip']} (", TEXT)
            lines = "\n".join(gen.config_lines(row))
            if row["os"] == "nxos":  # in-band Vlan255, default VRF since 2026-11-28
                self.assertIn(f"logging server {gen.SERVER} 6 use-vrf default", lines)
                self.assertIn("ntp server 192.168.255.254 use-vrf default", lines)
                self.assertIn(f"interface Vlan255\n  description NMS-MGMT\n  ip address {row['source_ip']}/24", lines)
                self.assertNotIn("management", lines)
            elif row["os"] == "asa":
                # VLAN 255 subinterface on the CC trunk since 2026-11-28 (was INSIDE / 192.168.210.x)
                self.assertIn(f"interface Port-channel1.255\n description NMS-MGMT\n vlan 255\n nameif MGMT", lines)
                self.assertIn(" ip address 192.168.255.21 255.255.255.0 standby 192.168.255.22", lines)
                self.assertIn(f"logging host MGMT {gen.SERVER}", lines)
                self.assertIn(f"no logging host INSIDE {gen.SERVER}", lines)
            elif row["role"] == "wan":  # /32 loopback routed through the ASA since 2026-11-28
                self.assertIn(f"interface Loopback255\n description NMS-MGMT (ASA 경유)\n ip address {row['source_ip']} 255.255.255.255", lines)
                self.assertIn(f"ip route {gen.SERVER} 255.255.255.255 {gen.WAN_NEXTHOP}", lines)
                self.assertIn("logging source-interface Loopback255", lines)
                self.assertIn(f"logging host {gen.SERVER}\n", lines + "\n")
            else:
                self.assertIn(f"logging host {gen.SERVER}\n", lines + "\n")
                self.assertIn("logging source-interface Vlan255", lines)
                self.assertIn(f" ip address {row['source_ip']} 255.255.255.0", lines)

    def test_only_logging_ntp_and_vlan255_lines(self):
        allowed = re.compile(r"(configure terminal|end|exit|write memory|copy running-config startup-config|"
                             r"(no )?(logging|ntp) .*|service timestamps log datetime year show-timezone|"
                             r"feature interface-vlan|vlan 255|\s+name NMS-MGMT|interface (port-channel|Port-channel)\d+|"
                             r"\s+switchport trunk allowed vlan add 255|interface Vlan255|interface Ethernet1/7|"
                             r"\s+description NMS-(MGMT|SERVER)|\s+ip address 192\.168\.255\.\d+(/24| 255\.255\.255\.0)|"
                             r"\s+no shutdown|\s+switchport|\s+switchport mode access|\s+switchport access vlan 255|"
                             r"\s+spanning-tree port type edge|interface Loopback255|no interface Loopback255|"
                             r"\s+description NMS-MGMT \(ASA 경유\)|\s+ip address 192\.168\.255\.\d+ 255\.255\.255\.255|"
                             r"(no )?ip route 192\.168\.255\.254 255\.255\.255\.255 172\.31\.201\.4|"
                             r"object network NMS-SERVER|\s+host 192\.168\.255\.254|object-group network NMS-WAN-MGMT|"
                             r"\s+network-object host 192\.168\.255\.1[12]|"
                             r"access-list OUTSIDE_A_IN extended permit udp object-group NMS-WAN-MGMT object NMS-SERVER eq (syslog|ntp)|"
                             r"access-group OUTSIDE_A_IN in interface outside_a|"
                             r"route outside_a 192\.168\.255\.1[12] 255\.255\.255\.255 172\.31\.201\.[23] 1|"
                             r"ip route 192\.168\.255\.\d+/32 192\.168\.210\.1|"
                             r"ip route replace 192\.168\.255\.\d+/32 via 192\.168\.255\.21 dev ens35|"
                             r"nmcli connection modify <ens35 연결 UUID> \+ipv4\.routes \"[0-9./ ,]+\"|"
                             r"interface Port-channel1\.255|no interface Port-channel1\.255|\s+vlan 255|\s+nameif MGMT|"
                             r"\s+security-level 100|\s+ip address 192\.168\.255\.21 255\.255\.255\.0 standby 192\.168\.255\.22|"
                             r"(no )?route INSIDE 192\.168\.255\.0 255\.255\.255\.0 192\.168\.210\.5 1)")
        blocks = re.findall(r"```\n(.*?)```", TEXT, re.S)
        self.assertTrue(blocks)
        for block in blocks:
            for line in block.splitlines():
                self.assertRegex(line, allowed, line)
                self.assertNotRegex(line, r"^\s*shutdown|timestamp milliseconds|allowed vlan 255|use-vrf management")

    def test_vlan255_trunks_follow_topology(self):
        rows = {r["device"]: r for r in gen.read_inventory(ROOT / "inventory.csv")}
        self.assertEqual(gen.trunk_bundles("CC1"), [f"port-channel{n}" for n in (1, 11, 12, 13, 14, 15, 16, 20, 30)])
        self.assertEqual(gen.trunk_bundles("SRV2"), ["port-channel20", "port-channel200"])
        self.assertEqual(gen.trunk_bundles("1F1"), ["port-channel11"])
        srv1 = "\n".join(gen.config_lines(rows["SRV1"]))
        self.assertIn("interface Ethernet1/7\n  description NMS-SERVER\n  switchport\n  switchport mode access\n"
                      "  switchport access vlan 255", srv1)
        self.assertNotIn("Ethernet1/7", "\n".join(gen.config_lines(rows["SRV2"])))
        self.assertEqual(gen.vlan_lines(rows["WAN1"]), [])  # WAN has no L2 path to VLAN 255: loopback via the ASA
        path = TEXT.split("## WAN 경로 — ASA 경유")[1].split("## 장비별 설정")[0]
        for wan in ("WAN1", "WAN2"):
            ip = rows[wan]["source_ip"]
            self.assertIn(f"ip route {ip}/32 {gen.ASA_INSIDE_ACTIVE}", path)  # CC return route
            self.assertIn(f"ip route replace {ip}/32 via {gen.ASA_MGMT[0]} dev ens35", path)  # server
            self.assertIn(f"| 서버 {gen.SERVER} | {wan} {ip} | UDP 161 | SNMP 조회 |", path)
            self.assertIn(f"route outside_a {ip} 255.255.255.255 {gen.WAN_ASA_LINK[wan]} 1", path)  # ASA -> WAN loopback
        self.assertIn("access-group OUTSIDE_A_IN in interface outside_a", path)
        self.assertNotIn("<ASA-WAN-IP>", TEXT)

    def test_standby_asa_gets_no_block(self):
        section = TEXT.split("### ASAv12 — ")[1].split("\n### ")[0]
        self.assertNotIn("```", section)
        self.assertIn("logging standby", "\n".join(gen.config_lines({"device": "ASAv11", "os": "asa", "role": "firewall"})))


class SyslogSourcesTest(unittest.TestCase):
    def test_summary_and_unknown_sources(self):
        now = datetime(2026, 11, 21, 6, 0, tzinfo=timezone.utc)
        row = lambda ip, minutes, dt="2026 Nov 21 05:59:00 UTC": json.dumps(
            {"received_at": (now - timedelta(minutes=minutes)).isoformat(), "source_ip": ip, "device_time_text": dt,
             "raw": "<189>: 2026 Nov 21 05:59:00 UTC: %VSHD-5-VSHD_SYSLOG_CONFIG_I: Configured from vty"})
        lines = [row("192.168.255.21", 5), row("192.168.255.21", 1, ""), row("192.168.255.111", 2),
                 row("192.168.255.22", 120), "not json"]
        seen = sources.summarize(lines, now - timedelta(hours=1))
        self.assertEqual((seen["192.168.255.21"]["count"], seen["192.168.255.21"]["with_device_time"]), (2, 1))
        self.assertNotIn("192.168.255.22", seen)  # outside the window
        text = "\n".join(sources.report([("192.168.255.21", "CC1"), ("192.168.255.22", "CC2")], seen, 1))
        self.assertRegex(text, r"CC1\s+192\.168\.255\.21\s+수신\s+2\s+1/2")
        self.assertRegex(text, r"CC2\s+192\.168\.255\.22\s+없음")
        self.assertIn("192.168.255.111: 1줄", text)

    def test_read_only(self):
        source = (ROOT / "scripts/syslog_sources.py").read_text(encoding="utf-8")
        self.assertNotRegex(source, r"open\([^)]*['\"][wa]|write_text|unlink|subprocess")


if __name__ == "__main__":
    unittest.main()
