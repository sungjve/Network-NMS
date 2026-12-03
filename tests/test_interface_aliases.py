"""Per-device interface aliases (config/interface-aliases.csv, 2026-11-21): ASA SNMP ifName is the nameif
(outside_a, FO) while the topology uses ports (Gi0/0); checklist S-9. ASAv11 `show nameif` 2026-11-21."""
import csv
import importlib.util
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("incident_builder", ROOT / "scripts/incident_builder.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)
ALIASES = ROOT / "config/interface-aliases.csv"


class InterfaceAliasTest(unittest.TestCase):
    def setUp(self):
        builder.INTERFACE_ALIASES.clear()
        builder.INTERFACE_ALIASES.update(builder.load_interface_aliases(ALIASES))

    def tearDown(self):
        builder.INTERFACE_ALIASES.clear()

    def test_show_nameif_mapping_and_device_scope(self):
        # ASA rebuilt 2026-11-28: outside_a = Port-channel2, INSIDE/DEV/GUEST/MGMT = Port-channel1 subinterfaces
        self.assertEqual(builder.snmp_ifname("ASAv11", "outside_a"), "port-channel2")
        self.assertEqual(builder.snmp_ifname("ASAv12", "inside"), "port-channel1")  # case-insensitive
        self.assertEqual(builder.snmp_ifname("ASAv11", "FO"), "Ethernet4")
        self.assertEqual(builder.snmp_ifname("ASAv11", "mgmt"), "port-channel1")
        self.assertEqual(builder.snmp_ifname("ASAv11", "Ethernet0"), "Ethernet0")  # one-number ASA port
        self.assertEqual(builder.snmp_ifname("ASAv11", "GigabitEthernet0/6"), "GigabitEthernet0/6")
        self.assertIsNone(builder.snmp_ifname("CC1", "outside_a"))  # aliases are per device
        self.assertEqual(builder.snmp_ifname("1F1", "Et0/0"), "Ethernet0/0")

    def test_aliases_point_at_inventory_devices_and_topology_ports(self):
        with (ROOT / "inventory.csv").open(newline="") as stream:
            devices = {r["device"] for r in csv.DictReader(stream)}
        topology = builder.load_topology(ROOT / "config/topology-links.csv")
        for device, table in builder.INTERFACE_ALIASES.items():
            self.assertIn(device, devices)
            for alias, interface in table.values():
                if interface.startswith("port-channel"):  # a bundle: Po2 is in the topology, the CC-side Po1 number is not
                    self.assertTrue(device.startswith("ASA"), f"{device} {alias}")
                    continue
                self.assertIn((device, builder.topology_port_key(interface)), topology["ports"], f"{device} {alias}")
        self.assertIn(("ASAv11", "port-channel2"), topology["po_index"])  # WAN1 <-> ASAv11 Po2 (outside_a)

    def test_influx_query_includes_alias_names(self):
        source = builder.SnmpInfluxSource("http://x", "org", "bucket", "token")
        now = datetime(2026, 11, 21, 7, 0, tzinfo=timezone.utc)
        flux = source.flux("ASAv11", now, now, ["port-channel2"])
        self.assertIn("r.ifName =~ /^\\s*(?i:outside_a)\\s*$/", flux)
        self.assertNotIn("inside_a", flux)
        self.assertNotIn("outside_a", source.flux("CC1", now, now, ["port-channel2"]))

    def test_file_source_filters_by_alias(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "snmp.lp"
            stamp = int(datetime(2026, 11, 21, 7, 0, tzinfo=timezone.utc).timestamp()) * 10**9
            path.write_text(f"snmp_interface,device=ASAv11,ifName=outside_a ifOperStatus=2i {stamp}\n"
                            f"snmp_interface,device=ASAv11,ifName=inside_a ifOperStatus=1i {stamp}\n")
            start = datetime(2026, 11, 21, 6, 59, tzinfo=timezone.utc)
            points = builder.SnmpFileSource(path).query("ASAv11", start, start + timedelta(minutes=2), ["port-channel2"])
            self.assertEqual([p["ifName"] for p in points], ["outside_a"])

    def test_asa_line_protocol_with_nameif(self):
        row = {"source_ip": "192.168.255.11", "received_at": "2026-11-21T16:00:00+09:00", "device_time_text": "",
               "raw": "<164>Nov 21 2026 07:00:00: %ASA-4-411002: Line protocol on Interface outside_a, changed state to down"}
        event = builder.classify(row, {"192.168.255.11": "ASAv11"})
        self.assertEqual((event["kind"], event["interface"], event["state"]), ("port_channel_down", "port-channel2", "active"))

    def test_alias_file_is_part_of_the_classification_fingerprint(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "aliases.csv"
            path.write_text("device,alias,interface,source,verified_at\n")
            before = builder.classification_fingerprint(path)
            path.write_text("device,alias,interface,source,verified_at\nASAv11,outside_a,Gi0/0,x,\n")
            self.assertNotEqual(builder.classification_fingerprint(path), before)


if __name__ == "__main__":
    unittest.main()
