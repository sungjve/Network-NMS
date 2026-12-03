"""config start_after (2026-11-30): incidents detected before it are neither sent to Discord nor analysed by AI; the
state database is not touched. Also the timer gap that lets the two workers run when a build takes longer than 5 s."""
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


state = load("incident_state")
notify = load("notify_discord")
NOW = datetime(2026, 11, 30, 3, 0, tzinfo=timezone.utc)


class StartAfterTest(unittest.TestCase):
    def test_parse(self):
        self.assertIsNone(state.parse_start_after(None))
        self.assertIsNone(state.parse_start_after(""))
        self.assertEqual(state.parse_start_after("2026-11-30T12:00:00+09:00"), NOW)
        self.assertEqual(state.parse_start_after(NOW), NOW)  # yaml turns an unquoted timestamp into a datetime
        for bad in ("2026-11-30T12:00:00", "soon", datetime(2026, 11, 30)):
            with self.assertRaises(ValueError):
                state.parse_start_after(bad)

    def test_only_incidents_detected_from_the_cutoff(self):
        before, at = (NOW - timedelta(seconds=1)).isoformat(), NOW.isoformat()
        self.assertTrue(state.started({"detected_at": None}, None))  # no cutoff = everything, as before
        self.assertFalse(state.started({"detected_at": before}, NOW))
        self.assertTrue(state.started({"detected_at": at}, NOW))
        self.assertFalse(state.started({"detected_at": None}, NOW))

    def test_discord_queue_skips_older_rows_without_writing(self):
        db = sqlite3.connect(":memory:")
        state.ensure_schema(db)
        columns = [r[1] for r in db.execute("PRAGMA table_info(incident_state)")]
        for name, detected in (("old", NOW - timedelta(hours=1)), ("new", NOW + timedelta(minutes=1))):
            row = dict.fromkeys(columns)
            row.update(incident_id=name, lifecycle="active", root_time=detected.isoformat(), kind="port_channel_down",
                       status="open", hash_schema=1, analysis_hash="a", analysis_snmp_part="", notify_hash="n", analysis_version=1,
                       ai_status="pending", ai_attempts=0, notify_attempts=0, updated_at=detected.isoformat(),
                       detected_at=detected.isoformat())
            db.execute(f"INSERT INTO incident_state ({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))
        dump = list(db.iterdump())
        later = NOW + timedelta(minutes=5)
        self.assertEqual({r["incident_id"] for r, _ in notify.due_items(db, later, 5)}, {"old", "new"})
        self.assertEqual([r["incident_id"] for r, _ in notify.due_items(db, later, 5, NOW)], ["new"])
        self.assertEqual(list(db.iterdump()), dump)

    def test_both_configs_use_the_same_cutoff(self):
        import yaml
        values = [state.parse_start_after(yaml.safe_load((ROOT / f"config/{n}.yaml").read_text())["start_after"])
                  for n in ("notify", "ai")]
        self.assertIsNotNone(values[0])
        self.assertEqual(values[0], values[1])

    def test_ai_worker_filters_due_rows(self):
        text = (ROOT / "scripts/ai_analyze.py").read_text()
        self.assertIn("state.started(row, start_after)", text)

    def test_timer_leaves_a_gap_after_each_build(self):
        timer = (ROOT / "config/systemd/network-nms-incident.timer").read_text()
        self.assertIn("OnUnitInactiveSec=5s", timer)
        self.assertNotIn("OnCalendar=", timer)  # 5 s grid + 20 s builds = the workers' After= never lets them start


if __name__ == "__main__":
    unittest.main()
