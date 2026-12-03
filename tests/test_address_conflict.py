"""Address conflict (2026-11-26, VRF record problems #6/#7): another device answering for a gateway address.

Real ASA lines from 2026-11-21 (mgmt .252) and 2026-11-26 (DEV transit HSRP VIP 192.168.213.5 vs the HSRP virtual MAC).
"""
import importlib.util
import sys
import unittest
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder, notify, eem = load("incident_builder"), load("notify_discord"), load("eem_configs")
ASA11, ASA12, ACCESS = "192.0.2.11", "192.0.2.12", "192.0.2.101"
DEVICES = {ASA11: "ASAv11", ASA12: "ASAv12", ACCESS: "1F1"}


def row(source, message, minute, second=0):
    return {"source_ip": source, "received_at": f"2026-11-26T11:{minute:02d}:{second:02d}+09:00", "device_time_text": "",
            "raw": f"<164>Nov 26 2026 02:{minute:02d}:{second:02d}: {message}"}


RESPONSE = "%ASA-4-405001: Received ARP response collision from 192.168.213.5/5000.0b00.1b08 on interface DEV with existing ARP entry 192.168.213.5/0000.0c9f.f0d5"
REQUEST = "%ASA-4-405001: Received ARP request collision from 192.168.213.5/0000.0c9f.f0d5 on interface DEV with existing ARP entry 192.168.213.5/5000.0b00.1b08"


class AddressConflictTest(unittest.TestCase):
    def setUp(self):
        builder.VRF_ZONES.clear()
        builder.VRF_ZONES.update(builder.load_vrf_zones(ROOT / "config/vrf-zones.csv"))

    def tearDown(self):
        builder.VRF_ZONES.clear()

    def test_real_asa_arp_collision(self):
        event = builder.classify(row(ASA11, RESPONSE, 43, 46), DEVICES)
        self.assertEqual((event["kind"], event["state"], event["scope"]), ("address_conflict", "active", "ip:192.168.213.5"))
        self.assertEqual((event["conflict_ip"], event["new_mac"], event["old_mac"], event["nameif"], event["vrf_zone"]),
                         ("192.168.213.5", "5000.0b00.1b08", "0000.0c9f.f0d5", "DEV", "Dev"))
        self.assertTrue(event["hsrp_virtual_mac"])  # 0000.0c9f.fXXX = HSRPv2 virtual MAC
        self.assertFalse(event.get("unverified_format"))
        mgmt = builder.classify(row(ASA12, "%ASA-4-405001: Received ARP response collision from 192.168.255.252/0050.5688.5087 on interface mgmt with existing ARP entry 192.168.255.252/aabb.cc80.0100", 0), DEVICES)
        self.assertEqual((mgmt["conflict_ip"], mgmt["hsrp_virtual_mac"]), ("192.168.255.252", False))

    def test_one_point_incident_per_address_and_quiet_close(self):
        rows = [row(ASA11, RESPONSE, 43, 46), row(ASA12, REQUEST, 50, 18), row(ASA11, REQUEST, 50, 19)]
        events = [builder.classify(r, DEVICES) for r in rows]
        incidents = builder.analyze(rows, DEVICES, {}, None, None, None)[0]
        self.assertEqual(sorted((i["kind"], i["device"]) for i in incidents), [("address_conflict", "ASAv11"), ("address_conflict", "ASAv12")])
        self.assertEqual(len(next(i for i in incidents if i["device"] == "ASAv11")["evidence"]), 2)
        self.assertIn("address_conflict", builder.POINT_KINDS)
        later = builder.assemble(events, [], max(e["_datetime"] for e in events) + timedelta(minutes=20), {}, None, None, None)[0]
        self.assertEqual({i["status"] for i in later}, {"recovered"})

    def test_ios_duplicate_address_shape(self):
        # unverified_format: Cisco IOS message guide shape
        event = builder.classify({"source_ip": ACCESS, "received_at": "2026-11-26T11:00:00+09:00", "device_time_text": "",
                                  "raw": "<188>12: *Nov 26 2026 02:00:00 UTC: %IP-4-DUPADDR: Duplicate address 192.168.255.101 on Vlan255, sourced by 5000.0b00.1b08"}, DEVICES)
        self.assertEqual((event["kind"], event["conflict_ip"], event["new_mac"], event["interface"], event["unverified_format"]),
                         ("address_conflict", "192.168.255.101", "5000.0b00.1b08", "Vlan255", True))

    def test_label_and_extra_eem_ports(self):
        self.assertEqual(notify.KIND_LABEL["address_conflict"], "주소 충돌(ARP)")
        extra = eem.read_extra_ports(ROOT / "config/eem-extra-ports.csv")
        self.assertIn("E1/20", [p[0] for p in extra["CC1"]])
        self.assertIn("E1/6", [p[0] for p in extra["SRV1"]])
        text = (ROOT / "docs/device-configs/EEM_CONFIGS.md").read_text(encoding="utf-8")
        cc1 = text.split("### CC1 (")[1].split("\n### ")[0]
        self.assertIn("NMS-LINK-ETH1x20", cc1)
        srv1 = text.split("### SRV1 (")[1].split("\n### ")[0]
        self.assertIn("NMS-LINK-ETH1x6", srv1)


if __name__ == "__main__":
    unittest.main()
