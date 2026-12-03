"""Synthetic checks for config/topology-links.csv and config/inventory.synthetic.csv.

Connection data comes from the topology diagram / user confirmation; every row is verified=false.
"""
import csv
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, spec


topo, topo_spec = load("topology_check")
builder, builder_spec = load("incident_builder")
LINKS = ROOT / "config/topology-links.csv"
SYNTHETIC = ROOT / "config/inventory.synthetic.csv"
TOPOLOGY_DEVICES = {"WAN1", "WAN2", "ASAv11", "ASAv12", "CC1", "CC2", "1F1", "1F2", "2F1", "2F2",
                    "3F1", "3F2", "SRV1", "SRV2"}


def codes(links, devices=None):
    errors, warnings = topo.check(links, devices or topo.inventory_devices(SYNTHETIC))
    return [e["code"] for e in errors], [w["code"] for w in warnings]


def row(a, ai, b, bi, bundle="", vpc="", role="test", line=999):
    return {"a_device": a, "a_if": ai, "b_device": b, "b_if": bi, "bundle": bundle, "vpc_id": vpc,
            "link_role": role, "source": "synthetic", "verified": "false", "note": "", "_line": line}


class TopologyFileTest(unittest.TestCase):
    def setUp(self):
        self.links = topo.load_links(LINKS)

    def test_file_is_clean_and_unverified(self):
        errors, warnings = codes(self.links)
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])  # WAN1-WAN2 Po1 from WAN1 show run (2026-11-26)
        self.assertEqual(len(self.links), 53)  # 2026-11-28 PNET diagram: ASA Po2 to WAN, Po1 to CC (2 links), NMS on SRV1
        self.assertEqual({r["verified"] for r in self.links}, {"false"})
        self.assertEqual({r["source"] for r in self.links}, {"topology_diagram", "user_confirmed", "pnet_diagram_2026-11-28"})

    def test_link_counts_per_device(self):
        table = topo.summary(self.links)
        physical = lambda d: sum(n for role, n in table[d].items() if role != "vpc_peer_keepalive")
        for cc in ("CC1", "CC2"):
            self.assertEqual((table[cc]["access_uplink"], table[cc]["vpc_peer_link"], table[cc]["dc_vpc"],
                              table[cc]["fw_core"], physical(cc)), (12, 3, 2, 2, 19))
        for access in ("1F1", "1F2", "2F1", "2F2", "3F1", "3F2"):
            self.assertEqual((table[access]["access_uplink"], physical(access)), (4, 4))
        for srv, total in (("SRV1", 6), ("SRV2", 5)):  # SRV1 E1/7 = NMS server
            self.assertEqual((table[srv]["dc_vpc"], table[srv]["vpc_peer_link"], physical(srv)), (2, 3, total))
            self.assertEqual(table[srv]["vpc_peer_keepalive"], 1)

    def test_raw_names_kept_and_normalized_for_comparison(self):
        first = self.links[0]
        self.assertEqual((first["a_if"], first["b_if"]), ("e0/0", "E1/4"))
        self.assertEqual(topo.port_key("e0/0"), "Ethernet0/0")
        self.assertEqual(topo.port_key("E1/4"), builder.normalize_interface("Ethernet1/4"))
        # 2026-11-19 simulate/ASA: GigabitEthernet is normalized so ASA logs match topology rows (was "gi0/0").
        self.assertEqual(topo.port_key("Gi0/0"), "GigabitEthernet0/0")
        self.assertEqual(topo.port_key("GigabitEthernet0/0"), topo.port_key("Gi0/0"))
        self.assertIsNone(topo.port_key("unknown"))

    def test_isp_only_as_link_peer(self):
        devices = topo.inventory_devices(SYNTHETIC)
        self.assertEqual({r["a_device"] for r in self.links if r["link_role"] == "isp_uplink"}, {"ISP1", "ISP2"})
        self.assertFalse(devices & {"ISP1", "ISP2"})


class TopologyCheckDetectsMistakesTest(unittest.TestCase):
    def setUp(self):
        self.links = topo.load_links(LINKS)

    def test_duplicate_link_after_normalization(self):
        errors, _ = codes(self.links + [row("CC1", "Ethernet1/4", "1F1", "Eth0/0", "Po11", "11", "access_uplink")])
        self.assertIn("duplicate_link", errors)
        self.assertIn("port_reused", errors)

    def test_port_reused_by_different_peer(self):
        errors, _ = codes(self.links + [row("CC1", "E1/18", "WAN1", "e1/3")])
        self.assertEqual(errors, ["port_reused"])

    def test_one_sided_and_single_member_bundles(self):
        errors, _ = codes(self.links + [row("WAN1", "e1/3", "WAN2", "e1/3", "Po99")])
        self.assertEqual(errors, ["bundle_single_link"])
        errors, _ = codes(self.links + [row("WAN1", "unknown", "WAN2", "e1/3", "Po98"),
                                        row("WAN1", "e1/3", "WAN2", "e1/4", "Po98")])
        self.assertIn("bundle_member_port_unknown", errors)
        errors, _ = codes(self.links + [row("ASAv11", "Gi0/6", "ASAv12", "Gi0/6", "Po1"),
                                        row("ASAv11", "Gi0/7", "ASAv12", "Gi0/7", "Po1"),
                                        row("ASAv11", "Gi0/8", "CC1", "E1/20", "Po1")])
        self.assertIn("bundle_one_sided", errors)

    def test_device_not_in_inventory(self):
        errors, _ = codes(self.links + [row("CC9", "E1/1", "CC1", "E1/30")])
        self.assertEqual(errors, ["device_not_in_inventory"])
        errors, _ = codes(self.links + [row("ESXi1", "vmnic0", "SRV1", "E1/30")])
        self.assertEqual(errors, ["device_not_in_inventory"])

    def test_vpc_pair_mismatch(self):
        no_cc2 = [r for r in self.links if not (r["vpc_id"] == "11" and r["b_device"] == "CC2")]
        self.assertIn("vpc_pair_mismatch", codes(no_cc2)[0])
        uneven = [r for r in self.links if not (r["vpc_id"] == "12" and r["b_if"] == "E1/7" and r["b_device"] == "CC2")]
        self.assertIn("vpc_member_count_mismatch", codes(uneven)[0])
        two_downstream = self.links + [row("2F1", "e0/4", "CC1", "E1/20", "Po11", "11", "access_uplink"),
                                       row("2F1", "e0/5", "CC2", "E1/20", "Po11", "11", "access_uplink")]
        self.assertIn("vpc_pair_mismatch", codes(two_downstream)[0])
        no_keepalive = [r for r in self.links if not (r["link_role"] == "vpc_peer_keepalive" and r["a_device"] == "SRV1")]
        self.assertEqual(codes(no_keepalive)[0], ["vpc_keepalive_missing"])

    def test_cli_exit_codes(self):
        ok = subprocess.run([sys.executable, topo_spec.origin], capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0, ok.stdout)
        self.assertIn("CC1 | 12 | 2 | 2 |", ok.stdout)
        with tempfile.TemporaryDirectory() as temp:
            bad = Path(temp) / "links.csv"
            bad.write_text(LINKS.read_text() + "CC1,E1/4,3F2,e0/0,,,test,synthetic,false,\n")
            failed = subprocess.run([sys.executable, topo_spec.origin, "--links", str(bad)], capture_output=True, text=True)
            self.assertEqual(failed.returncode, 1)
            self.assertIn("ERROR port_reused", failed.stdout)


class SyntheticInventoryTest(unittest.TestCase):
    def test_synthetic_inventory_contents(self):
        with SYNTHETIC.open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual({r["device"] for r in rows}, TOPOLOGY_DEVICES)
        self.assertEqual(len(rows), 14)
        self.assertTrue(all(r["source_ip"].startswith("192.0.2.") for r in rows))
        self.assertEqual(len({r["source_ip"] for r in rows}), 14)
        self.assertEqual({r["environment"] for r in rows}, {"synthetic"})
        expected = {"WAN": ("ios", "full", "wan"), "ASAv": ("asa", "none", "firewall"), "CC": ("nxos", "marker", "core"),
                    "SRV": ("nxos", "marker", "server-sw")}
        for r in rows:
            prefix = next((p for p in expected if r["device"].startswith(p)), None)
            self.assertEqual((r["os"], r["eem_mode"], r["role"]),
                             expected[prefix] if prefix else ("ios", "full", "access"), r["device"])

    def test_production_inventory_has_no_synthetic_rows(self):
        with (ROOT / "inventory.csv").open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertNotIn("synthetic", {r["environment"] for r in rows})
        self.assertFalse({r["source_ip"] for r in rows if r["source_ip"].startswith("192.0.2.")})

    def test_guard_refuses_synthetic_inventory_on_production_paths(self):
        default_state = builder.DEFAULT_OUTPUT.with_suffix(".sqlite")
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            self.assertIn("synthetic", builder.synthetic_guard(SYNTHETIC, tmp / "i.jsonl", builder.DEFAULT_OUTPUT, default_state))
            self.assertIn("synthetic", builder.synthetic_guard(SYNTHETIC, builder.DEFAULT_INPUT, tmp / "o.jsonl", tmp / "o.sqlite"))
            self.assertIn("synthetic", builder.synthetic_guard(SYNTHETIC, tmp / "i.jsonl", tmp / "o.jsonl", default_state))
            self.assertIsNone(builder.synthetic_guard(SYNTHETIC, tmp / "i.jsonl", tmp / "o.jsonl", tmp / "o.sqlite"))
            self.assertIsNone(builder.synthetic_guard(ROOT / "inventory.csv", builder.DEFAULT_INPUT,
                                                      builder.DEFAULT_OUTPUT, default_state))
            mixed = tmp / "mixed.csv"
            mixed.write_text(SYNTHETIC.read_text() + "10.0.0.1,X,virtual,network,,nxos,marker,core,v1\n")
            self.assertIn("mixed", builder.synthetic_guard(mixed, tmp / "i.jsonl", tmp / "o.jsonl", tmp / "o.sqlite"))

    def test_cli_uses_synthetic_inventory_on_separate_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            source, output = tmp / "input.jsonl", tmp / "result.jsonl"
            source.write_text(json.dumps({
                "source_ip": "192.0.2.21", "received_at": "2026-11-17T08:00:00+00:00",
                "raw": "%LINK-3-UPDOWN: Interface Ethernet0/0, changed state to down"}) + "\n")
            (tmp / "n.csv").write_text("device,interface,vrf,process,neighbor,verified_at,source\n")
            out = subprocess.check_output([sys.executable, builder_spec.origin, "--input", str(source), "--output", str(output),
                                           "--inventory", str(SYNTHETIC), "--neighbors", str(tmp / "n.csv")], text=True)
            self.assertIn("incidents=1", out)
            incident = json.loads(output.read_text())
            self.assertEqual((incident["device"], incident["interface"]), ("1F1", "Ethernet0/0"))


if __name__ == "__main__":
    unittest.main()
