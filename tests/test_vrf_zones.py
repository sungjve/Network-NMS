"""VRF design (2026-11-25, team VRF doc): zone map, HSRP zone, ASA SLA route track, ASA policy logs, new nameif aliases.

All ASA / HSRP shapes here are from Cisco message guides (unverified_format) until seen on PNET.
"""
import importlib.util
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder, gd = load("incident_builder"), load("grafana_dashboards")
CC1, ASA = "192.0.2.21", "192.0.2.11"
DEVICES = {CC1: "CC1", ASA: "ASAv11"}
T0 = datetime(2026, 11, 25, 1, 0, tzinfo=timezone.utc)


def line(source, message, second=0):
    at = T0 + timedelta(seconds=second)
    if source == ASA:
        raw = f"<164>{at:%b %d %Y %H:%M:%S}: {message}"
    else:
        raw = f"<189>: {at:%Y %b %d %H:%M:%S} UTC: {message}"
    return {"source_ip": source, "received_at": at.astimezone(timezone(timedelta(hours=9))).isoformat(),
            "device_time_text": "", "raw": raw}


class VrfZoneTest(unittest.TestCase):
    def setUp(self):
        builder.VRF_ZONES.clear()
        builder.VRF_ZONES.update(builder.load_vrf_zones(ROOT / "config/vrf-zones.csv"))
        builder.INTERFACE_ALIASES.clear()
        builder.INTERFACE_ALIASES.update(builder.load_interface_aliases(ROOT / "config/interface-aliases.csv"))

    def tearDown(self):
        builder.VRF_ZONES.clear()
        builder.INTERFACE_ALIASES.clear()

    def test_zone_map_from_the_vrf_doc(self):
        zones = builder.VRF_ZONES
        self.assertEqual({v: zones["vlans"][v] for v in (110, 130, 160, 200, 210, 213, 216, 220, 255)},
                         {110: "Default", 130: "Dev", 160: "Guest", 200: "AWS", 210: "Default", 213: "Dev", 216: "Guest",
                          220: "AWS", 255: "NMS"})
        self.assertEqual(zones["nameifs"]["inside"], "Default")
        self.assertEqual(zones["nameifs"]["outside_b"], "Internet")
        self.assertEqual(builder.load_vrf_zones(ROOT / "missing.csv"), {"vlans": {}, "nameifs": {}})

    def test_hsrp_event_carries_its_zone(self):
        event = builder.classify(line(CC1, "%HSRP_ENGINE-5-GRPSTATECHANGE: Interface Vlan213 IPv4 Grp 213 state changed from Active to Speak reason peer"),
                                 DEVICES)
        self.assertEqual((event["kind"], event["state"], event["vrf_zone"]), ("hsrp_role_change", "active", "Dev"))
        other = builder.classify(line(CC1, "%HSRP_ENGINE-5-GRPSTATECHANGE: Interface Vlan999 IPv4 Grp 1 state changed from Active to Speak reason peer"),
                                 DEVICES)
        self.assertNotIn("vrf_zone", other)

    def test_sla_route_track_is_a_wan_path_switch_incident(self):
        removed = builder.classify(line(ASA, "%ASA-6-622001: Removing tracked route 0.0.0.0 0.0.0.0 172.31.201.1, "
                                             "distance 1, table default, on interface outside_a"), DEVICES)
        self.assertEqual((removed["kind"], removed["state"], removed["interface"], removed["unverified_format"]),
                         ("wan_path_switch", "active", "port-channel2", True))  # outside_a = Po2 since 2026-11-28
        self.assertEqual((removed["tracked_route"], removed["next_hop"], removed["nameif"]),
                         ("0.0.0.0 0.0.0.0", "172.31.201.1", "outside_a"))
        added = builder.classify(line(ASA, "%ASA-6-622001: Adding tracked route 0.0.0.0 0.0.0.0 172.31.201.1, "
                                           "distance 1, table default, on interface outside_a", 120), DEVICES)
        self.assertEqual((added["kind"], added["state"]), ("wan_path_switch", "recovered"))
        incidents = builder.assemble([removed, added], [], T0 + timedelta(minutes=3), {}, None, None, None)[0]
        self.assertEqual([(i["kind"], i["status"]) for i in incidents], [("wan_path_switch", "recovered")])

    def test_policy_logs_are_unclassified_as_policy_not_as_a_gap(self):
        for message in ('%ASA-4-106023: Deny tcp src DEV:192.168.130.50/50000 dst INSIDE:192.168.120.50/445 '
                        'by access-group "DEV_IN" [0x0, 0x0]',
                        "%ASA-6-106100: access-list GUEST_IN denied tcp GUEST/192.168.160.20(51000) -> "
                        "INSIDE/192.168.100.5(445) hit-cnt 1 first hit [0x0, 0x0]"):
            event, info = builder.classify_record(line(ASA, message), DEVICES, {})
            self.assertIsNone(event)
            self.assertEqual(info[0][2], "vrf_policy_log", message)

    def test_new_nameifs_point_at_the_cc_link(self):
        event = builder.classify(line(ASA, "%ASA-4-411002: Line protocol on Interface DEV, changed state to down"), DEVICES)
        self.assertEqual((event["kind"], event["interface"]), ("port_channel_down", "port-channel1"))  # Po1.213 since 2026-11-28
        self.assertIsNone(builder.alias_interface("ASAv11", "inside_a"))  # removed with the Redundant/Gi0/3 design


class PolicyDashboardTest(unittest.TestCase):
    def test_zone_pair_table_without_addresses(self):
        boards = gd.generate(ROOT / "inventory.csv", ROOT / "config/inventory.synthetic.csv", ROOT / "config/topology-links.csv")
        panel = next(p for p in boards["nms-logs.json"]["panels"] if p["title"] == "VRF 구간별 ASA 차단 (정책 로그)")
        expr = panel["targets"][0]["expr"]
        self.assertIn("sum by (src_zone, dst_zone)", expr)
        self.assertIn('{{ if eq .src_if "DEV" }}Dev', expr)
        self.assertIn('{{ if eq .src_if "INSIDE" }}Default', expr)
        for forbidden in ("src_ip", "dst_ip", "port"):  # zone pairs only (CLAUDE.md: no IP/port analysis)
            self.assertNotIn(f"?P<{forbidden}", expr)
        self.assertIn("106023", expr)
        self.assertIn("106100", expr)


if __name__ == "__main__":
    unittest.main()
