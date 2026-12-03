"""One AI analysis per burst of incidents (2026-11-23, after the WAN2 reload gave 8 incidents and 7 AI calls).

Incidents detected close together share one AI call (the leader's, with the others as same_burst_incidents), and an
incident is never re-analysed once AI may start. Notifications stay per incident.
"""
import importlib.util
import json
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


builder, state, sim, ai, notify = (load(n) for n in ("incident_builder", "incident_state", "simulate", "ai_analyze",
                                                      "notify_discord"))
INVENTORY_PATH = ROOT / "config/inventory.synthetic.csv"
INVENTORY = sim.load_inventory(INVENTORY_PATH)
TOPOLOGY = builder.load_topology(ROOT / "config/topology-links.csv")
DEVICES = builder.inventory(INVENTORY_PATH)
BASE = sim.parse_base_time("2026-11-17T08:00:00Z")
NOW = datetime(2026, 11, 17, 9, 0, 0, tzinfo=timezone.utc)
PORTS = [("CC1", "E1/4"), ("CC2", "E1/5"), ("1F1", "E0/2"), ("CC1", "E1/6"), ("CC2", "E1/7"), ("1F1", "E0/3"),
         ("CC1", "E1/8"), ("CC2", "E1/8")]


def incidents(count):
    """`count` separate single-port incidents (no topology, so they never merge)."""
    rows = sim.generate({"name": "t", "expect": {"incidents": 0}, "events": [
        {"at": i, "port_down": {"device": d, "port": p}} for i, (d, p) in enumerate(PORTS[:count])]},
        INVENTORY, TOPOLOGY, BASE)
    found = builder.analyze(rows, DEVICES, {}, None, None, None)[0]
    assert len(found) == count, len(found)
    return found


class Worker:
    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        state.ensure_schema(self.db)
        self.db.executescript(ai.RESULTS_SCHEMA)
        self.calls = []

    def tick(self, found, seconds):
        now = NOW + timedelta(seconds=seconds)
        state.reconcile(self.db, found, now)
        for row in state.rows(self.db):
            if state.ai_due(row, now):
                version = state.ai_claim(self.db, row["incident_id"], now)
                self.calls.append((seconds, row["incident_id"]))
                current = state._get(self.db, row["incident_id"])
                self.db.execute("INSERT INTO ai_results (incident_id, analysis_version, analysis_hash, model, started_at, "
                                "finished_at, status, result, usage, error, payload_chars, truncated) "
                                "VALUES (?, ?, ?, 'm', ?, ?, 'ok', ?, '{}', NULL, 0, '{}')",
                                (row["incident_id"], version, current["analysis_hash"], now.isoformat(), now.isoformat(),
                                 json.dumps({"cause_candidates": [{"cause": "WAN2 재부팅", "confidence": "높음"}]})))
                state.ai_finish(self.db, row["incident_id"], version, True, now)

    def rows(self):
        return {r["incident_id"]: r for r in state.rows(self.db)}


class BurstTest(unittest.TestCase):
    def test_burst_gets_one_call_after_it_is_quiet(self):
        w = Worker()
        found = incidents(3)
        w.tick(found[:1], 0)
        w.tick(found[:2], 30)
        w.tick(found, 80)       # 50 s after the second: same burst
        w.tick(found, 160)      # 80 s quiet: not yet
        self.assertEqual(w.calls, [])
        w.tick(found, 171)      # 91 s quiet
        w.tick(found, 400)
        leader = found[0]["incident_id"]
        self.assertEqual(w.calls, [(171, leader)])
        rows = w.rows()
        self.assertEqual({r["ai_group"] for r in rows.values()}, {leader})
        self.assertEqual({r["ai_status"] for r in rows.values()}, {"success"})
        self.assertEqual(len({r["analyzed_hash"] for r in rows.values()}), 1)  # members find the leader's result
        member = rows[found[2]["incident_id"]]
        text = notify.ai_summary(w.db, member)
        self.assertIn(f"같은 시각 사건 3건을 묶어 한 번 분석(대표 사건 `{leader}` 기준)", text)
        self.assertIn("WAN2 재부팅", text)

    def test_late_incident_starts_a_new_burst_and_max_window(self):
        w = Worker()
        found = incidents(8)
        w.tick(found[:1], 0)
        w.tick(found[:2], 100)  # 100 s after the first: new burst
        self.assertEqual(w.rows()[found[1]["incident_id"]]["ai_group"], found[1]["incident_id"])
        # a chain every 60 s keeps the second burst open, up to AI_GROUP_MAX_SEC after its leader
        for n, second in ((3, 160), (4, 220), (5, 280), (6, 340), (7, 410)):
            w.tick(found[:n], second)
        groups = w.rows()
        self.assertEqual([groups[found[i]["incident_id"]]["ai_group"] for i in range(2, 6)], [found[1]["incident_id"]] * 4)
        self.assertEqual(groups[found[6]["incident_id"]]["ai_group"], found[6]["incident_id"])  # 410 - 100 > 300
        self.assertIn((410, found[1]["incident_id"]), w.calls)  # leader called at the max even while the chain went on
        self.assertEqual([c for c in w.calls if c[1] == found[0]["incident_id"]], [(100, found[0]["incident_id"])])

    def test_member_joining_after_the_call_shows_the_result(self):
        w = Worker()
        found = incidents(2)
        w.tick(found[:1], 0)
        w.tick(found[:1], 91)
        self.assertEqual(len(w.calls), 1)
        w.tick(found, 120)  # 120 s after the leader (more than AI_GROUP_GAP_SEC)
        rows = w.rows()
        second = rows[found[1]["incident_id"]]
        self.assertEqual(second["ai_group"], second["incident_id"])  # 120 s after the leader: its own burst

    def test_member_within_gap_after_the_call_gets_no_own_call(self):
        w = Worker()
        found = incidents(2)
        w.tick(found[:1], 0)
        state.AI_GROUP_GAP_SEC, old = 0, state.AI_GROUP_GAP_SEC
        try:
            w.tick(found[:1], 1)  # leader called at once (gap 0)
        finally:
            state.AI_GROUP_GAP_SEC = old
        w.tick(found, 60)  # 60 s after the leader: joins it, never called itself
        w.tick(found, 500)
        self.assertEqual(len(w.calls), 1)
        member = w.rows()[found[1]["incident_id"]]
        self.assertEqual((member["ai_group"], member["ai_status"]), (found[0]["incident_id"], "success"))

    def test_no_reanalysis_after_ready(self):
        w = Worker()
        rows = sim.generate({"name": "t", "expect": {"incidents": 0}, "events": [
            {"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}}, {"at": 60, "port_up": {"device": "CC1", "port": "E1/4"}},
            {"at": 90, "port_down": {"device": "CC1", "port": "E1/4"}}]}, INVENTORY, TOPOLOGY, BASE)
        cut = lambda s: builder.analyze([r for r in rows if builder.event_time(r) <= BASE + timedelta(seconds=s)],
                                        DEVICES, {}, None, None, TOPOLOGY)[0]
        self.assertEqual(len(cut(95)), 1)  # with the topology the flap stays one incident
        w.tick(cut(10), 0)
        w.tick(cut(10), 91)
        w.tick(cut(95), 200)  # flapped again: analysis input changed
        w.tick(cut(95), 400)
        self.assertEqual(len(w.calls), 1)
        self.assertEqual(list(w.rows().values())[0]["analysis_version"], 1)

    def test_leader_merged_away_members_follow_the_successor(self):
        rows = {"a": {"incident_id": "a", "lifecycle": "merged", "successor_id": "c", "ai_group": "a"},
                "b": {"incident_id": "b", "lifecycle": "active", "ai_group": "a", "ai_ready_at": None, "ai_attempts": 0,
                      "detected_at": NOW.isoformat(), "root_time": "", "successor_id": None},
                "c": {"incident_id": "c", "lifecycle": "active", "ai_group": "c", "ai_ready_at": None, "ai_attempts": 0,
                      "detected_at": NOW.isoformat(), "root_time": "", "successor_id": None}}
        state.assign_groups(rows, {}, NOW)
        self.assertEqual(rows["b"]["ai_group"], "c")
        rows["c"]["lifecycle"] = "orphaned"
        state.assign_groups(rows, {}, NOW)
        self.assertEqual(rows["b"]["ai_group"], "b")

    # ── 2026-12-02: BPDU Guard port blocks get their own burst (S1 rehearsal joined a CC2 Po30 burst) ──
    @staticmethod
    def blocked(incident, device=None):
        return dict(incident, device=device or incident["device"],
                    port_block={"cause": "bpduguard", "loop": True, "loop_ports": ["Ethernet2/2", "Ethernet2/3"]})

    def test_port_block_never_joins_another_burst(self):
        w = Worker()
        found = incidents(3)
        general, loop_a, loop_b = found[0], self.blocked(found[1], "1F1"), self.blocked(found[2], "1F1")
        w.tick([general], 0)
        w.tick([general, loop_a, loop_b], 5)
        rows = w.rows()
        self.assertEqual(rows[general["incident_id"]]["ai_group"], general["incident_id"])
        self.assertEqual(rows[loop_a["incident_id"]]["ai_group"], loop_a["incident_id"])       # leader of its own burst
        self.assertEqual(rows[loop_b["incident_id"]]["ai_group"], loop_a["incident_id"])       # the two loop ports share one
        w.tick([general, loop_a, loop_b], 21)                                                 # 16 s quiet, no SNMP wait
        self.assertEqual(w.calls, [(21, loop_a["incident_id"])])
        w.tick([general, loop_a, loop_b], 96)                                                 # the general burst: 90 s rule
        self.assertEqual(w.calls[-1], (96, general["incident_id"]))
        self.assertEqual(len(w.calls), 2)

    def test_general_incident_does_not_join_a_port_block_burst(self):
        w = Worker()
        found = incidents(2)
        loop_a, general = self.blocked(found[0], "1F1"), found[1]
        w.tick([loop_a], 0)
        w.tick([loop_a, general], 5)
        self.assertEqual(w.rows()[general["incident_id"]]["ai_group"], general["incident_id"])

    def test_port_blocks_of_different_devices_are_separate(self):
        w = Worker()
        found = incidents(2)
        a, b = self.blocked(found[0], "1F1"), self.blocked(found[1], "1F2")
        w.tick([a, b], 0)
        rows = w.rows()
        self.assertEqual((rows[a["incident_id"]]["ai_group"], rows[b["incident_id"]]["ai_group"]), (a["incident_id"], b["incident_id"]))

    def test_burst_key(self):
        self.assertEqual(state.burst_key({"device": "1F1", "port_block": {"cause": "bpduguard"}}), ("port_block", "1F1"))
        self.assertEqual(state.burst_key({"device": "CC2"}), ("general",))
        self.assertEqual(state.burst_key(None), ("general",))

    def test_payload_carries_the_burst_and_its_direct_evidence(self):
        found = incidents(2)
        restart = dict(found[1], evidence=[dict(found[1]["evidence"][0], raw="%SYS-5-RESTART: System restarted --")])
        payload = ai.build_payload(found[0], {}, {}, True, None, [restart])
        burst = payload["same_burst_incidents"]
        self.assertEqual([b["incident_id"] for b in burst], [found[1]["incident_id"]])
        self.assertTrue(ai.direct_evidence(payload))
        self.assertFalse(ai.direct_evidence(ai.build_payload(found[0], {}, {}, True, None, [found[1]])))
        small = ai.build_payload(found[0], {}, {"max_payload_chars": 1500}, True, None, [found[1]] * 20)
        self.assertIn("same_burst_incidents", small["truncated"])
        self.assertNotIn("same_burst_incidents", ai.build_payload(found[0], {}, {}, True))


if __name__ == "__main__":
    unittest.main()
