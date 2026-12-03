"""Synthetic tests: the topology-merge representative is the incident with the earliest event time
(ties: smallest event_id), not the first-arrived one (changed 2026-11-19)."""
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
BASE = sim.parse_base_time("2026-11-17T08:00:00Z")
NOW = datetime(2026, 11, 17, 9, 0, 0, tzinfo=timezone.utc)


def records(events):
    return sim.generate({"name": "t", "events": events, "expect": {"incidents": 0}}, INVENTORY, TOPOLOGY, BASE)


def build(rows):
    return builder.analyze(rows, DEVICES, {}, None, None, TOPOLOGY)[0]


def down(device, port, at):
    return {"at": at, "port_down": {"device": device, "port": port}}


def identity(incident):
    return incident["incident_id"], incident["device"], incident["interface"], incident["kind"], incident["status"]


def setUpModule():
    state.AI_GROUP_GAP_SEC = 0  # AI right after detection here; burst timing is in test_ai_burst.py (2026-11-23)


class ArrivalOrderTest(unittest.TestCase):
    def test_reversed_arrival_gives_same_id_and_root(self):
        rows = records([down("CC1", "E1/4", 0), down("CC2", "E1/4", 5)])
        forward, backward = build(rows), build(list(reversed(rows)))
        self.assertEqual((len(forward), len(backward)), (1, 1))
        self.assertEqual(identity(forward[0]), identity(backward[0]))
        self.assertEqual(forward[0]["device"], "CC1")  # earliest event
        cc1_event = next(e for e in forward[0]["evidence"] if e["device"] == "CC1")
        self.assertEqual(forward[0]["incident_id"], cc1_event["event_id"])
        self.assertEqual(state.analysis_hash(forward[0]), state.analysis_hash(backward[0]))
        self.assertEqual(sorted(forward[0]["merged_incident_ids"]), sorted(backward[0]["merged_incident_ids"]))

    def test_every_arrival_order_of_partial_recovery(self):
        rows = records([down("CC1", "E1/4", 0), down("CC1", "E1/5", 1), down("CC2", "E1/4", 1), down("CC2", "E1/5", 2),
                        {"at": 30, "port_up": {"device": "CC1", "port": "E1/4"}},
                        {"at": 31, "port_up": {"device": "CC1", "port": "E1/5"}}])
        expected = identity(build(rows)[0])
        self.assertEqual(expected[1:], ("CC1", "Ethernet1/4", "device_failure_candidate", "partial_recovery"))
        downs = [r for r in rows if "down" in r["raw"].lower()]
        ups = [r for r in rows if r not in downs]
        for order in (list(reversed(downs)) + ups, downs[1:] + downs[:1] + ups, list(reversed(downs)) + list(reversed(ups))):
            found = build(order)
            self.assertEqual(len(found), 1)
            self.assertEqual(identity(found[0]), expected)

    def test_same_second_tie_uses_smallest_event_id(self):
        rows = records([down("CC1", "E1/4", 0), down("CC2", "E1/4", 0)])
        roots = {e["device"]: e["event_id"] for e in build(rows)[0]["evidence"] if e["kind"] == "interface_link_failure"}
        winner = min(roots.values())
        for order in (rows, list(reversed(rows))):
            found = build(order)
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]["incident_id"], winner)
            self.assertEqual(found[0]["device"], next(d for d, i in roots.items() if i == winner))


class IdChangeStateTest(unittest.TestCase):
    def test_late_earlier_incident_takes_over_id_and_state_moves(self):
        rows = records([down("CC1", "E1/4", 0), down("CC2", "E1/4", 5)])
        cc1 = [r for r in rows if r["source_ip"] == INVENTORY["CC1"]["source_ip"]]
        cc2 = [r for r in rows if r not in cc1]
        db = sqlite3.connect(":memory:")
        state.ensure_schema(db)
        first = build(cc2)  # CC2 arrives first, alone
        state.reconcile(db, first, NOW)
        old_id = first[0]["incident_id"]
        version = state.ai_claim(db, old_id, NOW)
        state.ai_finish(db, old_id, version, True, NOW)
        claim = state.notify_claim(db, old_id)
        state.notify_done(db, old_id, claim, True, NOW, message_id="m-cc2")

        merged = build(cc2 + cc1)  # earlier CC1 event arrives later
        self.assertEqual(len(merged), 1)
        new_id = merged[0]["incident_id"]
        self.assertNotEqual(new_id, old_id)
        self.assertEqual(merged[0]["device"], "CC1")
        self.assertIn(old_id, merged[0]["merged_incident_ids"])
        state.reconcile(db, merged, NOW + timedelta(minutes=1))
        rows_by_id = {r["incident_id"]: r for r in state.rows(db)}
        self.assertEqual((rows_by_id[old_id]["lifecycle"], rows_by_id[old_id]["successor_id"],
                          rows_by_id[old_id]["discord_message_id"]), ("superseded", new_id, None))
        current = rows_by_id[new_id]
        self.assertEqual((current["lifecycle"], current["discord_message_id"]), ("active", "m-cc2"))
        self.assertEqual((current["analysis_version"], current["ai_status"]), (1, "success"))  # analysed once (2026-11-23)
        self.assertEqual(state.notify_due(current), "updated")  # CC1 target added: same Discord message is edited
        self.assertEqual(state.resolve(db, old_id), new_id)
        # Re-running with the same records changes nothing.
        before = state.rows(db)
        self.assertEqual(state.reconcile(db, build(cc1 + cc2), NOW + timedelta(minutes=2))["changes"], 0)
        self.assertEqual(before, state.rows(db))


if __name__ == "__main__":
    unittest.main()
