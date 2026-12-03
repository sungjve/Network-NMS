"""SNMP_CONFIGS.md and config/telegraf/telegraf.conf.candidate from scripts/snmp_configs.py (2026-11-21).

Telegraf must poll every inventory device at its management IP with the inventory name as the device tag (S-1),
leave the rest of telegraf.conf untouched, and the documents must never carry the community value.
"""
import importlib.util
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
spec = importlib.util.spec_from_file_location("snmp_configs", ROOT / "scripts/snmp_configs.py")
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)
TEXT = gen.OUTPUT.read_text(encoding="utf-8")
CANDIDATE = gen.CANDIDATE.read_text(encoding="utf-8")


class SnmpConfigsTest(unittest.TestCase):
    def test_files_match_generator(self):
        rows = gen.read_inventory(ROOT / "inventory.csv")
        self.assertEqual(gen.render(rows), TEXT, "run python3 scripts/snmp_configs.py")
        self.assertEqual(gen.candidate(rows, gen.TELEGRAF.read_text(encoding="utf-8")), CANDIDATE)
        self.assertEqual(gen.candidate(rows, CANDIDATE), CANDIDATE)  # idempotent once applied

    def test_one_block_per_device_with_inventory_tag(self):
        rows = gen.read_inventory(ROOT / "inventory.csv")
        blocks = CANDIDATE.split("[[inputs.snmp]]")[1:]
        self.assertEqual([r["device"] for r in rows if r not in gen.polled(rows)], ["WAN1", "WAN2"])  # out of the topology since 2026-11-30
        self.assertEqual(len(blocks), len(gen.polled(rows)))
        self.assertNotIn("192.168.255.11:", CANDIDATE)
        for row, block in zip(gen.polled(rows), blocks):
            self.assertIn(f'agents = ["udp://{row["source_ip"]}:161"]', block)
            # every device at the agent's 30 s since 2026-11-30 (Nexus 60 s from 2026-11-28 to 11-30)
            self.assertNotIn("  interval = ", block, row["device"])
            self.assertEqual(block.count("  max_repetitions = 40\n"), 1, row["device"])  # 2026-12-01: fewer requests
            self.assertIn(f'device = "{row["device"]}"', block)
            self.assertIn('community = "${SNMP_COMMUNITY}"', block)
            self.assertIn('name = "ifHCInOctets"', block)
        self.assertNotIn("n9k-1", CANDIDATE)

    def test_cpu_memory_per_os(self):
        # 2026-11-23 telegraf --test on PNET: NX-OS/ASA answer CISCO-PROCESS-MIB, ASA memory via CEMP, IOL only OLD-CISCO-CPU
        rows = {r["device"]: r for r in gen.polled(gen.read_inventory(ROOT / "inventory.csv"))}
        blocks = dict(zip(rows, CANDIDATE.split("[[inputs.snmp]]")[1:]))
        for device, row in rows.items():
            block = blocks[device]
            self.assertEqual(block.count("## BEGIN cpu/memory"), 1, device)
            self.assertIn('name = "cpu_1min"', block)
            if row["os"] == "nxos":
                self.assertIn('name = "snmp_resource"', block)
                self.assertIn('oid = "1.3.6.1.4.1.9.9.109.1.1.1.1.12"', block)  # cpmCPUMemoryUsed
            elif row["os"] == "asa":
                self.assertIn('name = "snmp_mempool"', block)
                self.assertNotIn("1.3.6.1.4.1.9.9.109.1.1.1.1.12", block)
            else:
                self.assertIn('oid = "1.3.6.1.4.1.9.2.1.57.0"', block)  # avgBusy1, scalar in snmp_system
                self.assertNotIn("snmp_resource", block)
        # the template is the first live block (WAN1, IOS); its extras must not leak into other devices
        self.assertEqual(gen.candidate(list(rows.values()), CANDIDATE), CANDIDATE)

    def test_rest_of_telegraf_conf_unchanged(self):
        current = gen.TELEGRAF.read_text(encoding="utf-8")
        head = gen.GENERATED.sub("", current).split("[[inputs.snmp]]")[0]
        self.assertTrue(CANDIDATE.startswith(head))
        self.assertIn("[[outputs.influxdb_v2]]", head)
        self.assertIn("[[inputs.internal]]", head)
        self.assertIn('  collection_jitter = "10s"\n', head)  # 2026-12-01: devices spread inside the 30 s interval

    def test_documents_keep_the_placeholder_only(self):
        for line in re.findall(r"snmp-server community (\S+)", TEXT) + re.findall(r"poll community (\S+)", TEXT):
            self.assertEqual(line, "<SNMP_COMMUNITY>")
        for line in re.findall(r'community = (.*)', CANDIDATE):
            self.assertEqual(line, '"${SNMP_COMMUNITY}"')

    def test_device_blocks_only_snmp_lines(self):
        allowed = re.compile(r"(configure terminal|end|exit|write memory|copy running-config startup-config|"
                             r"(no )?snmp-server .*|(no )?ip access-list (standard )?NMS-SNMP|"
                             r"\s+(10 permit udp|permit host) 192\.168\.255\.254.*)$")
        blocks = [b for lang, b in re.findall(r"^```(\w*)\n(.*?)^```", TEXT, re.S | re.M) if not lang]  # device blocks
        self.assertTrue(blocks)
        for block in blocks:
            for line in block.splitlines():
                self.assertRegex(line, allowed, line)
                self.assertNotRegex(line, r"\bRW\b|\bshutdown\b|^interface ")


if __name__ == "__main__":
    unittest.main()
