"""NX-OS link-down shapes seen on the lab that the builder missed (2026-11-27, EEM redesign).

Real CC lines: a peer-side failure shows up on NX-OS as `IF_DOWN_INITIALIZING` / `IF_DOWN_NONE`, and a member that
loses LACP as `ETH_PORT_CHANNEL-5-PORT_SUSPENDED` (the IOS twin `EC-5-L3DONTBNDL2` was already a link failure).
Only `IF_DOWN_LINK_FAILURE` used to count, so the core side of the 1F1 uplink failures never reached an incident.
"""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("incident_builder", ROOT / "scripts/incident_builder.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)

CC1, CC2, ACCESS = "192.168.255.21", "192.168.255.22", "192.168.255.101"
DEVICES = {CC1: "CC1", CC2: "CC2", ACCESS: "1F1"}


def nx(source, text, minute, second):
    return {"source_ip": source, "received_at": f"2026-11-26T{minute // 60:02d}:{minute % 60:02d}:{second:02d}.100000+09:00",
            "device_time_text": "", "raw": f"<189>: 2026 Nov 26 {minute // 60 - 9:02d}:{minute % 60:02d}:{second:02d} UTC: {text}"}


class NxosLinkVariantsTest(unittest.TestCase):
    def test_real_initializing_none_and_suspended_lines(self):
        cases = [(CC1, "%ETHPORT-5-IF_DOWN_INITIALIZING: Interface Ethernet1/5 is down (Initializing)", "Ethernet1/5", "Initializing"),
                 (CC2, "%ETHPORT-5-IF_DOWN_NONE: Interface Ethernet1/4 is down (None)", "Ethernet1/4", "None")]
        for source, text, interface, reason in cases:
            event = builder.classify(nx(source, text, 13 * 60 + 15, 43), DEVICES)
            self.assertEqual((event["kind"], event["state"], event["interface"], event["down_reason"]),
                             ("interface_link_failure", "active", interface, reason), text)
        suspended = builder.classify(nx(CC1, "%ETH_PORT_CHANNEL-5-PORT_SUSPENDED: Ethernet1/5: Ethernet1/5 is suspended", 13 * 60 + 15, 54), DEVICES)
        self.assertEqual((suspended["kind"], suspended["state"], suspended["interface"], suspended["bundle_suspended"]),
                         ("interface_link_failure", "active", "Ethernet1/5", "suspended (LACP)"))

    def test_port_channel_none_and_config_shapes_are_not_new_failures(self):
        # the Po itself is covered by IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN; admin / config downs stay config signals
        po = builder.classify(nx(CC1, "%ETHPORT-5-IF_DOWN_NONE: Interface port-channel11 is down (None)", 15 * 60 + 12, 13), DEVICES)
        self.assertIsNone(po)
        cfg = builder.classify(nx(CC1, "%ETHPORT-5-IF_DOWN_CFG_CHANGE: Interface Ethernet1/5 is down(Config change)", 15 * 60 + 12, 15), DEVICES)
        self.assertNotEqual((cfg or {}).get("kind"), "interface_link_failure")
        old = builder.classify(nx(CC1, "%ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface Ethernet1/4 is down (Link failure)", 15 * 60, 1), DEVICES)
        self.assertNotIn("down_reason", old)  # the existing shape keeps its output

    def test_real_sequence_joins_the_access_side_and_recovers_on_if_up(self):
        topology = builder.load_topology(ROOT / "config/topology-links.csv")  # CC1 E1/5 <-> 1F1 e0/1 (Po11)
        rows = [nx(CC1, "%ETH_PORT_CHANNEL-5-PORT_DOWN: port-channel11: Ethernet1/5 is down", 13 * 60 + 15, 43),
                nx(CC1, "%ETHPORT-5-IF_DOWN_INITIALIZING: Interface Ethernet1/5 is down (Initializing)", 13 * 60 + 15, 43),
                nx(CC1, "%ETH_PORT_CHANNEL-5-PORT_SUSPENDED: Ethernet1/5: Ethernet1/5 is suspended", 13 * 60 + 15, 54),
                {"source_ip": ACCESS, "received_at": "2026-11-26T13:15:42.963000+09:00", "device_time_text": "",
                 "raw": "<187>: *Nov 26 2026 04:15:42 UTC: %LINK-3-UPDOWN: Interface Ethernet0/1, changed state to down"}]
        found = builder.analyze(rows, DEVICES, {}, None, None, topology)[0]
        link = [i for i in found if {t["device"] for t in i["targets"]} >= {"CC1", "1F1"}]
        self.assertEqual(len(link), 1, [(i["kind"], [(t["device"], t.get("interface")) for t in i["targets"]]) for i in found])
        self.assertEqual(link[0]["status"], "open")
        rows.append(nx(CC1, "%ETHPORT-5-IF_UP: Interface Ethernet1/5 is up in mode trunk", 14 * 60 + 55, 55))
        rows.append({"source_ip": ACCESS, "received_at": "2026-11-26T14:55:51.668000+09:00", "device_time_text": "",
                     "raw": "<187>: *Nov 26 2026 05:55:51 UTC: %LINK-3-UPDOWN: Interface Ethernet0/1, changed state to up"})
        after = builder.analyze(rows, DEVICES, {}, None, None, topology)[0]
        same = [i for i in after if i["incident_id"] == link[0]["incident_id"]]
        self.assertEqual(same[0]["status"], "recovered")


if __name__ == "__main__":
    unittest.main()
