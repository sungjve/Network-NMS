"""Synthetic tests: hourly run summaries (run_hourly), kept 30 days; no per-run rows (2026-11-19)."""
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
spec = importlib.util.spec_from_file_location("incident_builder", ROOT / "scripts/incident_builder.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)
T0 = datetime(2026, 11, 19, 6, 0, 1, tzinfo=timezone.utc)


def fresh():
    db = sqlite3.connect(":memory:")
    db.executescript(builder.CLASSIFY_SCHEMA)
    return db


def run(db, now, seconds=0.02, failed=False, threshold=5):
    return builder.record_run(db, now, seconds, False, 3600, threshold, False, failed)


def hourly(db):
    return [dict(zip(("hour", "runs", "avg_ms", "max_ms", "failed", "slow"), row))
            for row in db.execute("SELECT hour, runs, avg_ms, max_ms, failed, slow FROM run_hourly ORDER BY hour")]


class RunHourlyTest(unittest.TestCase):
    def test_hour_rollover_writes_one_summary_row(self):
        db = fresh()
        for k, ms in enumerate((10, 30, 6000, 20)):
            run(db, T0 + timedelta(seconds=5 * k), ms / 1000)
        run(db, T0 + timedelta(seconds=20), 0.01, failed=True)
        self.assertEqual(hourly(db), [])  # current hour stays in run_stats only
        run(db, T0 + timedelta(hours=1), 0.01)
        self.assertEqual(hourly(db), [{"hour": "2026-11-19T06:00Z", "runs": 5, "avg_ms": 1214, "max_ms": 6000,
                                       "failed": 1, "slow": 1}])
        bucket = builder.meta_get(db, builder.RUN_STATS_KEY)["hour"]
        self.assertEqual((bucket["hour"], bucket["runs"]), ("2026-11-19T07:00Z", 1))

    def test_quiet_hours_and_gaps(self):
        db = fresh()
        run(db, T0)
        run(db, T0 + timedelta(hours=5))  # timer stopped for hours: only hours with runs are written
        self.assertEqual([r["hour"] for r in hourly(db)], ["2026-11-19T06:00Z"])

    def test_thirty_day_retention_bounds_rows(self):
        db = fresh()
        for h in range(40 * 24 + 1):
            run(db, T0 + timedelta(hours=h))
        rows = hourly(db)
        self.assertLessEqual(len(rows), 30 * 24)
        newest = datetime.fromisoformat(rows[-1]["hour"].replace("Z", "+00:00"))
        oldest = datetime.fromisoformat(rows[0]["hour"].replace("Z", "+00:00"))
        self.assertLess(newest - oldest, timedelta(days=30))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM builder_meta").fetchone()[0], 1)  # still one stats row

    def test_cli_failure_counted_and_reported(self):
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            source, output = tmp / "input.jsonl", tmp / "result.jsonl"
            (tmp / "n.csv").write_text("device,interface,vrf,process,neighbor,verified_at,source\n")
            source.write_text(json.dumps({"source_ip": "192.0.2.1", "received_at": "2026-11-17T08:00:00+00:00",
                                          "raw": "%VSHD-5-VSHD_SYSLOG_CONFIG_I: x"}) + "\n")
            command = [sys.executable, spec.origin, "--input", str(source), "--output", str(output), "--inventory",
                       str(ROOT / "config/inventory.synthetic.csv"), "--neighbors", str(tmp / "n.csv"), "--quiet-unchanged"]
            subprocess.run(command, check=True, capture_output=True)
            source.write_text("")  # truncated below the cursor: the run fails
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
            stats = json.loads(subprocess.run(command[:-1] + ["--run-stats"], capture_output=True, text=True,
                                              check=True).stdout)
            self.assertEqual(stats["hour"]["failed"], 1)
            self.assertEqual(stats["hour"]["runs"], 2)
            self.assertIn("hourly_recent", stats)


if __name__ == "__main__":
    unittest.main()
