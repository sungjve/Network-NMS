"""Synthetic tests: AI start gate also waits for EEM diagnostics (2026-11-19).

First analysis = (SNMP no longer snmp_not_yet_updated AND diagnostics not pending) or 60 s after detection.
"""
import importlib.util
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = load("incident_builder")
state = load("incident_state")
sim = load("simulate")
INVENTORY_PATH = ROOT / "config/inventory.synthetic.csv"
INVENTORY = sim.load_inventory(INVENTORY_PATH)
TOPOLOGY = builder.load_topology(ROOT / "config/topology-links.csv")
DEVICES = builder.inventory(INVENTORY_PATH)
MODES = builder.eem_modes(INVENTORY_PATH)  # CC1 / CC2: marker -> diagnostics expected
FORMATS = builder.diag_formats(INVENTORY_PATH)
BASE = sim.parse_base_time("2026-11-17T08:00:00Z")
NOW = datetime(2026, 11, 17, 8, 0, 0, tzinfo=timezone.utc)
UPLINKS = [{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}}, {"at": 1, "port_down": {"device": "CC1", "port": "E1/5"}},
           {"at": 1, "port_down": {"device": "CC2", "port": "E1/4"}}, {"at": 2, "port_down": {"device": "CC2", "port": "E1/5"}},
           {"at": 30, "port_up": {"device": "CC1", "port": "E1/4"}}, {"at": 31, "port_up": {"device": "CC1", "port": "E1/5"}},
           {"at": 60, "port_up": {"device": "CC2", "port": "E1/4"}}, {"at": 61, "port_up": {"device": "CC2", "port": "E1/5"}}]


def incidents_until(events, second, eem=False):
    spec = {"name": "t", "events": events, "expect": {"incidents": 0}, "options": {"eem": eem}}
    rows = [r for r in sim.generate(spec, INVENTORY, TOPOLOGY, BASE)
            if builder.event_time(r) <= BASE + timedelta(seconds=second)]
    return builder.analyze(rows, DEVICES, {}, MODES, FORMATS, TOPOLOGY)[0]


def setUpModule():
    # These tests are about the per-incident AI lifecycle; burst timing is covered in test_ai_burst.py (2026-11-23).
    state.AI_GROUP_GAP_SEC = 0


class DiagGateTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        state.ensure_schema(self.db)

    def ai_calls(self, now):
        calls = 0
        for row in state.rows(self.db):
            if state.ai_due(row, now):
                version = state.ai_claim(self.db, row["incident_id"], now)
                state.ai_finish(self.db, row["incident_id"], version, True, now)
                calls += 1
        return calls

    def test_pending_diagnostics_delay_first_analysis(self):
        incidents = incidents_until(UPLINKS, 10)
        self.assertEqual(incidents[0]["diagnostics"]["status"], "pending")
        self.assertTrue(state.snmp_gate_open(incidents[0]))  # no SNMP evidence: nothing to wait for there
        self.assertFalse(state.ai_gate_open(incidents[0]))
        state.reconcile(self.db, incidents, NOW + timedelta(seconds=10))
        self.assertEqual(self.ai_calls(NOW + timedelta(seconds=10)), 0)
        state.reconcile(self.db, incidents, NOW + timedelta(seconds=69))
        self.assertEqual(self.ai_calls(NOW + timedelta(seconds=69)), 0)
        state.reconcile(self.db, incidents, NOW + timedelta(seconds=70))  # 60 s after detection at +10
        self.assertEqual(self.ai_calls(NOW + timedelta(seconds=70)), 1)

    def test_received_diagnostics_open_the_gate(self):
        incidents = incidents_until(UPLINKS, 10, eem=True)
        self.assertNotEqual(incidents[0]["diagnostics"]["status"], "pending")
        self.assertTrue(state.ai_gate_open(incidents[0]))
        state.reconcile(self.db, incidents, NOW + timedelta(seconds=10))
        self.assertEqual(self.ai_calls(NOW + timedelta(seconds=10)), 1)

    def test_uplink_scenario_needs_one_analysis(self):
        calls = []
        for second in (10, 40, 90, 120):  # detected, partial recovery, recovered (diag pending -> missing)
            now = NOW + timedelta(seconds=second)
            state.reconcile(self.db, incidents_until(UPLINKS, second), now)
            calls.append(self.ai_calls(now))
        self.assertEqual(sum(calls), 1, calls)

    def test_not_expected_diagnostics_do_not_wait(self):
        incidents = builder.analyze(
            [r for r in sim.generate({"name": "t", "events": UPLINKS, "expect": {"incidents": 0}}, INVENTORY, TOPOLOGY, BASE)
             if builder.event_time(r) <= BASE + timedelta(seconds=10)], DEVICES, {}, None, None, TOPOLOGY)[0]
        self.assertEqual(incidents[0]["diagnostics"]["status"], "not_supported")
        self.assertTrue(state.ai_gate_open(incidents[0]))


if __name__ == "__main__":
    unittest.main()
