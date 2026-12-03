"""Synthetic tests: Alloy device-label rules generated from inventory.csv (R-6). Writes a candidate file only."""
import csv
import importlib.util
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("alloy_device_labels", ROOT / "scripts/alloy_device_labels.py")
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)
CONFIG = ROOT / "config/alloy/config.alloy"
FIELDS = ["source_ip", "device", "environment", "source_kind", "notes", "os", "eem_mode", "role", "diag_format"]


def inventory(rows):
    temp = tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, newline="")
    writer = csv.DictWriter(temp, fieldnames=FIELDS)
    writer.writeheader()
    for row in rows:
        writer.writerow({k: row.get(k, "") for k in FIELDS})
    temp.close()
    return Path(temp.name)


def outside_network_block(text):
    start, end = gen.find_block(text, 'loki.relabel "network"')
    return text[:start] + text[end:]


class AlloyLabelsTest(unittest.TestCase):
    def test_current_inventory_keeps_rest_of_config_identical(self):
        original = CONFIG.read_text()
        candidate, report = gen.generate(original, gen.load_inventory(ROOT / "inventory.csv"))
        self.assertEqual(outside_network_block(candidate), outside_network_block(original))  # virtualization etc.
        self.assertIn('loki.source.syslog "virtualization"', candidate)
        # in-band Vlan255 address plan since 2026-11-28 (CC1 .2, WAN1 .11, ASAv11 .21; .1 is no device)
        self.assertIn('regex = "192\\\\.168\\\\.255\\\\.11"\n    replacement = "WAN1"\n    target_label = "device"', candidate)
        self.assertIn('regex = "192\\\\.168\\\\.255\\\\.2"\n    replacement = "CC1"\n    target_label = "device"', candidate)
        self.assertNotIn('regex = "192\\\\.168\\\\.255\\\\.1"', candidate)
        self.assertIn('replacement = "server-test"', candidate)
        self.assertNotIn('replacement = "n9k-1"', candidate)
        self.assertEqual(report["missing_ip"], [])
        self.assertEqual(CONFIG.read_text(), original)  # never modified
        again, _ = gen.generate(candidate, gen.load_inventory(ROOT / "inventory.csv"))
        self.assertEqual(again, candidate)  # idempotent

    def test_new_devices_get_device_and_environment_rules(self):
        path = inventory([{"source_ip": "192.168.255.11", "device": "CC1", "environment": "virtual", "source_kind": "network"},
                          {"source_ip": "192.168.255.12", "device": "CC1", "environment": "virtual", "source_kind": "network"},
                          {"source_ip": "", "device": "CC2", "environment": "virtual", "source_kind": "network"},
                          {"source_ip": "10.0.0.5", "device": "esx1", "environment": "virtual", "source_kind": "virtualization"}])
        candidate, report = gen.generate(CONFIG.read_text(), gen.load_inventory(path))
        block = candidate[slice(*gen.find_block(candidate, 'loki.relabel "network"'))]
        self.assertIn('regex = "192\\\\.168\\\\.255\\\\.11|192\\\\.168\\\\.255\\\\.12"', block)
        self.assertEqual(block.count('replacement = "CC1"'), 1)
        self.assertEqual(block.count('replacement = "virtual"'), 1)
        self.assertNotIn("esx1", block)  # only source_kind=network
        self.assertNotIn("n9k-1", block)  # rules come from the given inventory only
        self.assertEqual(report["missing_ip"], ["CC2"])
        for generic in ('target_label = "source_ip"', 'target_label = "severity"'):
            self.assertIn(generic, block)  # generic rules kept

    def test_invalid_ip_is_rejected(self):
        path = inventory([{"source_ip": "192.168.255.300", "device": "CC1", "environment": "virtual", "source_kind": "network"}])
        with self.assertRaises(ValueError):
            gen.load_inventory(path)

    def test_cli_writes_candidate_only(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "config.alloy.candidate"
            done = subprocess.run([sys.executable, spec.origin, "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertTrue(out.exists())
            self.assertIn("missing_ip=", done.stdout)
            refused = subprocess.run([sys.executable, spec.origin, "--output", str(CONFIG)], capture_output=True, text=True)
            self.assertNotEqual(refused.returncode, 0)  # never overwrite the live config


if __name__ == "__main__":
    unittest.main()
