"""Synthetic tests: counters whose increments are exact multiples of 2^32 are flagged counter_suspect.

Seen on PNET n9k-1 (NX-OS virtual) 2026-11-19: Ethernet ifHC*Octets keep the low 32 bits fixed (equal to
the stuck 32-bit ifIn/OutOctets) and grow only in the high 32 bits, e.g. E1/2 hcOut 0xea8fe00000188 ->
+307*2^32 per 30 s. A real counter hits an exact 2^32 multiple with probability ~2^-32 per poll, so such
deltas are treated as untrustworthy: no bps/error totals are reported for that field.
"""
import importlib.util
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = load("incident_builder")
sim = load("simulate")
INVENTORY_PATH = ROOT / "config/inventory.synthetic.csv"
INVENTORY = sim.load_inventory(INVENTORY_PATH)
TOPOLOGY = builder.load_topology(ROOT / "config/topology-links.csv")
DEVICES = builder.inventory(INVENTORY_PATH)
BASE = sim.parse_base_time("2026-11-17T08:00:00Z")
DOWN = [{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}}]
NO_BPS = {"in_before": None, "in_after": None, "out_before": None, "out_after": None}


def scenario(snmp=None):
    return {"name": "t", "events": DOWN, "expect": {"incidents": 0},
            "options": {"snmp": {"enabled": True, "poll_phase_sec": {"CC1": 10}, **(snmp or {})}}}


def build(lines):
    records = sim.generate(scenario(), INVENTORY, TOPOLOGY, BASE)
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "snmp.lp"
        path.write_text("\n".join(lines) + "\n")
        return builder.analyze(records, DEVICES, {}, None, None, TOPOLOGY,
                               {"source": builder.SnmpFileSource(path), "poll": timedelta(seconds=30)})[0]


def target(incidents, device="CC1", port="Ethernet1/4"):
    found = [i for i in incidents[0]["snmp_evidence"]["interfaces"]
             if i["device"] == device and i["ifName"] == port and i["role"] == "target"]
    assert len(found) == 1
    return found[0]


def hand_written(field_values):
    """Line protocol for CC1 E1/4, one poll every 30 s from -300 s; down from +10 s. field -> f(k)."""
    start = int(BASE.timestamp()) - 290
    return [f"snmp_interface,device=CC1,ifName=Ethernet1/4 ifOperStatus={1 if k < 10 else 2}i,"
            + ",".join(f"{name}={fn(k)}i" for name, fn in field_values.items()) + f" {(start + 30 * k) * 10**9}"
            for k in range(14)]


class CounterSuspectTest(unittest.TestCase):
    def test_production_shaped_high_word_counters(self):
        # Values read from PNET n9k-1 E1/2 (2026-11-19): low word stuck at 392, high word grows.
        lines = hand_written({"ifHCInOctets": lambda k: (0x230992 + 180 * k) << 32,
                              "ifHCOutOctets": lambda k: ((0xea8fe + 307 * k) << 32) | 392})
        evidence = target(build(lines))
        self.assertTrue(evidence["counter_suspect"])
        self.assertEqual(evidence["counter_suspect_fields"], ["ifHCInOctets", "ifHCOutOctets"])
        self.assertFalse(evidence["counter_invalid"])
        self.assertEqual(evidence["bps"], NO_BPS)
        self.assertIsNone(evidence["traffic_change"])
        self.assertEqual(evidence["status"], "partial")
        self.assertEqual(evidence["syslog_vs_snmp"], "consistent")  # state evidence is still usable

    def test_one_suspect_field_keeps_the_other(self):
        lines = hand_written({"ifHCInOctets": lambda k: 0,  # idle port: zero deltas are fine
                              "ifHCOutOctets": lambda k: (0x5ab001 + 1393 * k) << 32})
        evidence = target(build(lines))
        self.assertEqual(evidence["counter_suspect_fields"], ["ifHCOutOctets"])
        self.assertEqual((evidence["bps"]["in_before"], evidence["bps"]["out_before"]), (0.0, None))

    def test_normal_counters_not_suspect(self):
        lines = hand_written({"ifHCInOctets": lambda k: 10**12 + 3_750_001 * k,
                              "ifHCOutOctets": lambda k: 5 * 10**11 + 1_234_567 * k})
        evidence = target(build(lines))
        self.assertFalse(evidence["counter_suspect"])
        self.assertEqual(evidence["counter_suspect_fields"], [])
        self.assertEqual(evidence["bps"]["in_before"], round(3_750_001 * 8 / 30, 1))

    def test_saturated_counter_stays_invalid_not_suspect(self):
        lines = hand_written({"ifHCInOctets": lambda k: 2**63 - 1, "ifHCOutOctets": lambda k: 2**63 - 1})
        evidence = target(build(lines))
        self.assertTrue(evidence["counter_invalid"])
        self.assertFalse(evidence["counter_suspect"])

    def test_error_counter_suspect_is_not_a_number(self):
        lines = hand_written({"ifHCInOctets": lambda k: 10**9 + 1000 * k, "ifHCOutOctets": lambda k: 10**9 + 7 * k,
                              "ifInErrors": lambda k: (0xAD01 + k) << 32, "ifOutErrors": lambda k: 0,
                              "ifInDiscards": lambda k: 0, "ifOutDiscards": lambda k: 3 * k})
        evidence = target(build(lines))
        self.assertEqual(evidence["errors"], {"ifInErrors": "counter_suspect", "ifOutErrors": 0,
                                              "ifInDiscards": 0, "ifOutDiscards": 39})
        self.assertEqual(evidence["counter_suspect_fields"], ["ifInErrors"])

    def test_simulator_high_word_option(self):
        records, lines = sim.generate_all(scenario({"counter_hiword": ["CC1"]}), INVENTORY, TOPOLOGY, BASE, seed=3)
        cc1 = [line for line in lines if ",device=CC1," in line and "ifName=Ethernet1/4," in line]
        octets = [int(f.split("=")[1][:-1]) for line in cc1 for f in line.split(" ")[1].split(",")
                  if f.startswith("ifHCInOctets=")]
        self.assertEqual(len({v & 0xffffffff for v in octets}), 1)
        self.assertTrue(all(v < 2**63 for v in octets))
        self.assertGreater(len({v >> 32 for v in octets}), 1)
        cc2 = [int(f.split("=")[1][:-1]) for line in lines if ",device=CC2," in line and "ifName=Ethernet1/4," in line
               for f in line.split(" ")[1].split(",") if f.startswith("ifHCInOctets=")]
        self.assertGreater(len({v & 0xffffffff for v in cc2}), 1)  # only listed devices are altered
        self.assertTrue(target(build(lines))["counter_suspect"])

    def test_unknown_snmp_option_still_rejected(self):
        with self.assertRaises(ValueError):
            sim.validate_scenario({**scenario({"counter_highword": ["CC1"]}), "name": "x"}, "x.yaml")

    def test_scenario_file_expects_suspect(self):
        spec = yaml.safe_load((ROOT / "scenarios/snmp_counter_hiword.yaml").read_text())
        sim.validate_scenario(spec, "snmp_counter_hiword.yaml")
        self.assertEqual(spec["options"]["snmp"]["counter_hiword"], ["CC1"])
        self.assertTrue(any(row.get("counter_suspect") is True for row in spec["expect"]["snmp"]))


if __name__ == "__main__":
    unittest.main()
