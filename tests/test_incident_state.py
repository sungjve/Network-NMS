"""Synthetic tests: incident state persisted between runs (design approved 2026-11-19).

Snapshots stay a pure function of records; only incident_state / incident_alias / incident_state_log
carry values between runs. analysis_hash decides AI re-analysis, notify_hash decides notification edits.
"""
import importlib.util
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, spec


builder, builder_spec = load("incident_builder")
state, _ = load("incident_state")
sim, _ = load("simulate")
INVENTORY_PATH = ROOT / "config/inventory.synthetic.csv"
INVENTORY = sim.load_inventory(INVENTORY_PATH)
TOPOLOGY = builder.load_topology(ROOT / "config/topology-links.csv")
DEVICES = builder.inventory(INVENTORY_PATH)
BASE = sim.parse_base_time("2026-11-17T08:00:00Z")
NOW = datetime(2026, 11, 17, 9, 0, 0, tzinfo=timezone.utc)


def records(events):
    return sim.generate({"name": "t", "events": events, "expect": {"incidents": 0}}, INVENTORY, TOPOLOGY, BASE)


def until(rows, second):
    return [r for r in rows if builder.event_time(r) <= BASE + timedelta(seconds=second)]


def incidents_of(rows, topology=TOPOLOGY, snmp=None, devices=DEVICES):
    return builder.analyze(rows, devices, {}, None, None, topology, snmp)[0]


def setUpModule():
    # These tests are about the per-incident AI lifecycle; burst timing is covered in test_ai_burst.py (2026-11-23).
    state.AI_GROUP_GAP_SEC = 0


class Worker:
    """Stand-in for the later AI/Discord worker: AI first, then notifications, counting calls."""

    def __init__(self, db):
        self.db, self.ai_calls, self.sent, self.ai_fail = db, [], [], False

    def tick(self, incidents, now=NOW):
        state.reconcile(self.db, incidents, now)
        for row in state.rows(self.db):
            if state.ai_due(row, now):
                version = state.ai_claim(self.db, row["incident_id"], now)
                self.ai_calls.append((row["incident_id"], version))
                state.ai_finish(self.db, row["incident_id"], version, not self.ai_fail, now, None if not self.ai_fail else "x")
        for row in state.rows(self.db):
            if state.notify_due(row):
                claim = state.notify_claim(self.db, row["incident_id"])
                self.sent.append((row["incident_id"], claim["state"]))
                state.notify_done(self.db, row["incident_id"], claim, True, now, message_id=f"m-{row['incident_id']}")


def fresh_db():
    db = sqlite3.connect(":memory:")
    state.ensure_schema(db)
    return db


def one(db, **match):
    found = [r for r in state.rows(db) if all(r[k] == v for k, v in match.items())]
    assert len(found) == 1, found
    return found[0]


PAIR = [{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}},
        {"at": 5, "port_down": {"device": "CC2", "port": "E1/4"}}]


class RecoveryAndRecurrenceTest(unittest.TestCase):
    def test_partial_then_full_recovery_no_reanalysis_two_notifications(self):
        rows = records(PAIR + [{"at": 60, "port_up": {"device": "CC1", "port": "E1/4"}},
                               {"at": 130, "port_up": {"device": "CC2", "port": "E1/4"}}])
        worker = Worker(fresh_db())
        worker.tick(incidents_of(until(rows, 10)))
        self.assertEqual(len(worker.ai_calls), 1)
        self.assertEqual([s for _, s in worker.sent], ["detected"])
        worker.ai_calls.clear(), worker.sent.clear()
        first = incidents_of(until(rows, 65))
        self.assertEqual(first[0]["status"], "partial_recovery")
        worker.tick(first)
        last = incidents_of(rows)
        self.assertEqual(last[0]["status"], "recovered")
        worker.tick(last)
        self.assertEqual(worker.ai_calls, [])  # AI re-analysis 0
        self.assertEqual([s for _, s in worker.sent], ["partial_recovery", "recovered"])  # notification updates 2
        row = one(worker.db, lifecycle="active")
        self.assertEqual((row["analysis_version"], row["notified_state"]), (1, "recovered"))

    def test_recurrence_after_recovery_does_not_reanalyze(self):
        rows = records(PAIR + [{"at": 60, "port_up": {"device": "CC1", "port": "E1/4"}},
                               {"at": 90, "port_down": {"device": "CC1", "port": "E1/4"}},
                               {"at": 120, "port_up": {"device": "CC1", "port": "E1/4"}}])
        worker = Worker(fresh_db())
        for second in (10, 65):
            worker.tick(incidents_of(until(rows, second)))
        worker.ai_calls.clear(), worker.sent.clear()
        again = incidents_of(until(rows, 95))
        self.assertEqual(len(again), 1)
        worker.tick(again)
        self.assertEqual(len(worker.ai_calls), 0)  # 2026-11-23: one analysis per incident (was: re-analysis 1)
        self.assertEqual([s for _, s in worker.sent], ["updated"])
        worker.ai_calls.clear(), worker.sent.clear()
        worker.tick(incidents_of(rows))  # recovers again: notification only
        self.assertEqual(worker.ai_calls, [])
        self.assertEqual([s for _, s in worker.sent], ["partial_recovery"])
        self.assertEqual(one(worker.db, lifecycle="active")["analysis_version"], 1)

    def test_status_and_target_state_only_in_notify_hash(self):
        rows = records(PAIR + [{"at": 60, "port_up": {"device": "CC1", "port": "E1/4"}}])
        before, after = incidents_of(until(rows, 10))[0], incidents_of(rows)[0]
        self.assertNotEqual(before["status"], after["status"])
        self.assertEqual(state.analysis_hash(before), state.analysis_hash(after))
        self.assertNotEqual(state.notify_hash(before, state.analysis_hash(before)),
                            state.notify_hash(after, state.analysis_hash(after)))

    def test_flapping_counts_in_analysis_hash(self):
        flap = [{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}}]
        for k in range(3):
            flap += [{"at": 20 + 20 * k, "port_up": {"device": "CC1", "port": "E1/4"}},
                     {"at": 30 + 20 * k, "port_down": {"device": "CC1", "port": "E1/4"}}]
        rows = records(flap)
        hashes = []
        for second in (5, 35, 55, 75):
            found = incidents_of(until(rows, second))
            self.assertEqual(len(found), 1)
            hashes.append(state.analysis_hash(found[0]))
        # single down -> recurred -> flapping (3 downs) -> unchanged after that
        self.assertEqual(len(set(hashes)), 3)
        self.assertEqual(hashes[2], hashes[3])


class IdChangeTest(unittest.TestCase):
    def test_late_earlier_event_moves_state_to_new_id(self):
        rows = records([{"at": 5, "port_down": {"device": "CC1", "port": "E1/4"}}])
        early = dict(rows[0], raw=rows[0]["raw"].replace("08:00:05", "08:00:00"),
                     device_time_text="2026 Nov 17 08:00:00 UTC")
        worker = Worker(fresh_db())
        worker.tick(incidents_of(rows))
        old = one(worker.db, lifecycle="active")
        worker.ai_calls.clear(), worker.sent.clear()
        moved = incidents_of(rows + [early])
        self.assertNotEqual(moved[0]["incident_id"], old["incident_id"])
        worker.tick(moved)
        new = one(worker.db, lifecycle="active")
        self.assertEqual(new["incident_id"], moved[0]["incident_id"])
        self.assertEqual(new["discord_message_id"], f"m-{old['incident_id']}")  # same message is edited
        self.assertEqual((new["analysis_version"], new["ai_status"]), (1, "success"))
        self.assertEqual(worker.ai_calls, [])
        self.assertEqual(worker.sent, [])  # nothing changed for the reader
        retired = one(worker.db, incident_id=old["incident_id"])
        self.assertEqual((retired["lifecycle"], retired["successor_id"], retired["discord_message_id"]),
                         ("superseded", new["incident_id"], None))
        self.assertEqual(state.resolve(worker.db, old["incident_id"]), new["incident_id"])

    def test_merge_of_two_notified_incidents(self):
        rows = records(PAIR)
        worker = Worker(fresh_db())
        separate = incidents_of(rows, topology=None)
        self.assertEqual(len(separate), 2)
        worker.tick(separate)
        self.assertEqual(len(worker.ai_calls), 1)  # 2026-11-23: same burst, one analysis for both
        worker.ai_calls.clear(), worker.sent.clear()
        merged = incidents_of(rows)  # topology file arrives: one incident
        self.assertEqual(len(merged), 1)
        worker.tick(merged)
        winner = one(worker.db, lifecycle="active")
        loser = one(worker.db, lifecycle="merged")
        self.assertEqual(winner["incident_id"], merged[0]["incident_id"])
        self.assertEqual((winner["analysis_version"], winner["ai_status"]), (1, "success"))  # no re-analysis
        self.assertEqual(loser["successor_id"], winner["incident_id"])
        self.assertEqual(loser["discord_message_id"], f"m-{loser['incident_id']}")  # kept for the "merged" edit
        self.assertEqual(sorted(s for _, s in worker.sent), ["merged", "updated"])
        self.assertEqual(len(worker.ai_calls), 0)
        self.assertEqual(state.resolve(worker.db, loser["incident_id"]), winner["incident_id"])

    def test_alias_chain_points_to_latest(self):
        db = fresh_db()
        rows = records([{"at": 10, "port_down": {"device": "CC1", "port": "E1/4"}}])
        shift = lambda second: dict(rows[0], raw=rows[0]["raw"].replace("08:00:10", f"08:00:0{second}"),
                                    device_time_text=f"2026 Nov 17 08:00:0{second} UTC")
        ids = []
        for extra in ([], [shift(5)], [shift(5), shift(1)]):
            found = incidents_of(rows + extra)
            state.reconcile(db, found, NOW)
            ids.append(found[0]["incident_id"])
        self.assertEqual(len(set(ids)), 3)
        self.assertEqual({state.resolve(db, i) for i in ids}, {ids[-1]})

    def test_orphaned_state_is_kept_and_reclassified(self):
        rows = records([{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}}])
        worker = Worker(fresh_db())
        worker.tick(incidents_of(rows))
        worker.sent.clear()
        without_cc1 = {ip: name for ip, name in DEVICES.items() if name != "CC1"}
        worker.tick(incidents_of(rows, devices=without_cc1))
        row = one(worker.db, lifecycle="orphaned")
        self.assertIsNotNone(row["discord_message_id"])
        self.assertEqual([s for _, s in worker.sent], ["reclassified"])
        worker.sent.clear()
        worker.tick(incidents_of(rows, devices=without_cc1))
        self.assertEqual(worker.sent, [])


class HashStabilityTest(unittest.TestCase):
    def test_processing_time_and_arrival_order_excluded(self):
        rows = records(PAIR)
        base = incidents_of(rows)[0]
        shuffled = [dict(r, _processed_at="2030-01-01T00:00:00+00:00") for r in reversed(rows)]
        other = incidents_of(shuffled)[0]
        self.assertEqual(state.analysis_hash(base), state.analysis_hash(other))
        self.assertEqual(state.notify_hash(base, state.analysis_hash(base)),
                         state.notify_hash(other, state.analysis_hash(other)))

    def test_snmp_unavailable_keeps_previous_snmp_part(self):
        rows = records([{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}}])
        spec = {"name": "t", "events": [{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}}],
                "expect": {"incidents": 0}, "options": {"snmp": {"enabled": True, "poll_phase_sec": {"CC1": 10}}}}
        _, lines = sim.generate_all(spec, INVENTORY, TOPOLOGY, BASE, seed=3)

        class Down:
            label = "down"

            def query(self, *args):
                raise builder.SnmpUnavailable("influx down")
        db = fresh_db()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "snmp.lp"
            path.write_text("\n".join(lines) + "\n")
            ok = {"source": builder.SnmpFileSource(path)}
            state.reconcile(db, incidents_of(rows, snmp=dict(ok)), NOW)
            first = one(db, lifecycle="active")
            state.reconcile(db, incidents_of(rows, snmp={"source": Down()}), NOW)
            self.assertEqual(one(db, lifecycle="active")["analysis_hash"], first["analysis_hash"])
            state.reconcile(db, incidents_of(rows, snmp=dict(ok)), NOW)
        self.assertEqual(one(db, lifecycle="active")["analysis_version"], 1)

    def test_snmp_judgement_change_after_ready_does_not_reanalyze(self):
        rows = records([{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}}])
        db = fresh_db()
        state.reconcile(db, incidents_of(rows), NOW)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "snmp.lp"
            path.write_text("")
            state.reconcile(db, incidents_of(rows, snmp={"source": builder.SnmpFileSource(path)}), NOW)
        row = one(db, lifecycle="active")
        self.assertEqual((row["analysis_version"], row["ai_status"]), (1, "pending"))


class AiLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.db = fresh_db()
        state.reconcile(self.db, incidents_of(records([{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}}])), NOW)
        self.id = one(self.db, lifecycle="active")["incident_id"]

    def test_retry_backoff_and_limit(self):
        now = NOW
        for attempt, wait in enumerate(state.AI_BACKOFF_SEC, start=1):
            row = one(self.db, incident_id=self.id)
            self.assertTrue(state.ai_due(row, now))
            version = state.ai_claim(self.db, self.id, now)
            state.ai_finish(self.db, self.id, version, False, now, "timeout")
            row = one(self.db, incident_id=self.id)
            self.assertEqual(row["ai_attempts"], attempt)
            if attempt < state.AI_MAX_ATTEMPTS:
                self.assertEqual(row["ai_status"], "pending")
                self.assertFalse(state.ai_due(row, now + timedelta(seconds=wait - 1)))
                now += timedelta(seconds=wait)
        row = one(self.db, incident_id=self.id)
        self.assertEqual(row["ai_status"], "failed")
        self.assertFalse(state.ai_due(row, now + timedelta(days=1)))

    def test_change_while_running_keeps_the_single_analysis(self):
        # 2026-11-23: no re-analysis once AI may start (before: the result went stale and AI was called again)
        version = state.ai_claim(self.db, self.id, NOW)
        rows = records([{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}},
                        {"at": 3, "port_down": {"device": "CC1", "port": "E1/5"}}])
        state.reconcile(self.db, incidents_of(rows), NOW)
        self.assertTrue(state.ai_finish(self.db, self.id, version, True, NOW))
        row = one(self.db, incident_id=self.id)
        self.assertEqual((row["ai_status"], row["analysis_version"], row["ai_attempts"]), ("success", 1, 1))

    def test_running_too_long_counts_as_failure(self):
        state.ai_claim(self.db, self.id, NOW)
        row = one(self.db, incident_id=self.id)
        self.assertFalse(state.ai_due(row, NOW + timedelta(seconds=state.AI_RUNNING_TIMEOUT_SEC - 1)))
        self.assertTrue(state.ai_due(row, NOW + timedelta(seconds=state.AI_RUNNING_TIMEOUT_SEC + 1)))
        version = state.ai_claim(self.db, self.id, NOW + timedelta(seconds=state.AI_RUNNING_TIMEOUT_SEC + 1))
        self.assertEqual((version, one(self.db, incident_id=self.id)["ai_attempts"]), (1, 2))

    def test_ai_result_after_detection_edits_same_message(self):
        claim = state.notify_claim(self.db, self.id)
        self.assertEqual(claim["state"], "detected")
        state.notify_done(self.db, self.id, claim, True, NOW, message_id="m1")
        self.assertIsNone(state.notify_due(one(self.db, incident_id=self.id)))
        version = state.ai_claim(self.db, self.id, NOW)
        state.ai_finish(self.db, self.id, version, True, NOW)
        self.assertEqual(state.notify_due(one(self.db, incident_id=self.id)), "updated")
        claim = state.notify_claim(self.db, self.id)
        self.assertEqual(claim["message_id"], "m1")
        state.notify_done(self.db, self.id, claim, True, NOW)
        self.assertIsNone(state.notify_due(one(self.db, incident_id=self.id)))


class CliStateTest(unittest.TestCase):
    def test_rerun_and_cursor_rewind_keep_snapshot_and_state(self):
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            source, output = tmp / "input.jsonl", tmp / "result.jsonl"
            (tmp / "n.csv").write_text("device,interface,vrf,process,neighbor,verified_at,source\n")
            source.write_text("".join(json.dumps(r) + "\n" for r in records(PAIR)))
            command = [sys.executable, builder_spec.origin, "--input", str(source), "--output", str(output),
                       "--inventory", str(INVENTORY_PATH), "--neighbors", str(tmp / "n.csv")]
            outputs = [output, *(output.with_suffix(s) for s in (".diagnostics.jsonl", ".events.jsonl", ".unclassified.jsonl"))]
            db_path = output.with_suffix(".sqlite")

            def dump():
                with sqlite3.connect(db_path) as db:
                    return [db.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall()
                            for t in ("incident_state", "incident_alias", "incident_state_log")]
            first = subprocess.check_output(command, text=True)
            # 2026-11-19: CC1 is an EEM marker device, so diagnostics are pending right after detection and the
            # first AI analysis waits (ai_due=0); the detection notification does not wait (notify_due=1).
            self.assertIn("state=ok state_changes=1 ai_due=0 notify_due=1", first)
            snapshot, saved = [p.read_bytes() for p in outputs], dump()
            again = subprocess.check_output(command, text=True)
            self.assertIn("state=ok state_changes=0", again)
            self.assertEqual((snapshot, saved), ([p.read_bytes() for p in outputs], dump()))
            with sqlite3.connect(db_path) as db:
                db.execute("UPDATE cursors SET offset=0, anchor=X''")
            rewound = subprocess.check_output(command, text=True)
            self.assertIn("new_records=0", rewound)
            self.assertIn("state_changes=0", rewound)
            self.assertEqual((snapshot, saved), ([p.read_bytes() for p in outputs], dump()))

    def test_state_failure_does_not_block_snapshot(self):
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            source, output = tmp / "input.jsonl", tmp / "result.jsonl"
            (tmp / "n.csv").write_text("device,interface,vrf,process,neighbor,verified_at,source\n")
            source.write_text("".join(json.dumps(r) + "\n" for r in records(PAIR)))
            with sqlite3.connect(output.with_suffix(".sqlite")) as db:
                db.execute("CREATE TABLE incident_state (wrong TEXT)")  # incompatible table
            done = subprocess.run([sys.executable, builder_spec.origin, "--input", str(source), "--output", str(output),
                                   "--inventory", str(INVENTORY_PATH), "--neighbors", str(tmp / "n.csv")],
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("state=error", done.stdout)
            self.assertIn("incidents=1", done.stdout)
            self.assertEqual(len(output.read_text().splitlines()), 1)


if __name__ == "__main__":
    unittest.main()
