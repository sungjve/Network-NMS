"""Incident builder speed, stage 2 (2026-12-03): snapshot lines of cached events are reused, snapshots compare bytes,
the one-shot process runs without the cyclic garbage collector.

Stage 1 (2026-12-03 09:25) pruned the per-entity incident lists. Stage 2 removes repeated work around the snapshot:
an event read from the classification cache (record_events, written with ensure_ascii=False) already holds its snapshot
line except for "_datetime", so it is not serialized again unless the run changed it; write_snapshot compares bytes and
skips reading the old file when the sizes differ. Output files must stay byte-identical.
"""
import importlib.util
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("incident_builder", ROOT / "scripts/incident_builder.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)

CC1, WAN1 = "192.168.255.21", "192.168.255.1"
DEVICES = {CC1: "CC1", WAN1: "WAN1"}


def plain(rows):
    return "".join(json.dumps(dict(r), ensure_ascii=False) + "\n" for r in rows).encode("utf-8")


def record(source, message, second):
    return {"source_ip": source, "received_at": f"2026-11-23T10:00:{second:02d}+09:00", "device_time_text": "",
            "raw": f"<186>: 2026 Nov 23 01:00:{second:02d} UTC: {message}"}


class CachedLineTest(unittest.TestCase):
    def test_line_equals_serialization_wherever_datetime_sits(self):
        cases = [{"a": 1, "_datetime": "2026-11-23T01:00:00+00:00", "b": "한글 \"따옴표\" \\ 끝", "c": [1.5, None, {"x": "y"}]},
                 {"_datetime": "2026-11-23T01:00:00+00:00", "a": "first"},
                 {"a": "last", "msg": "_datetime: 2026", "_datetime": "2026-11-23T01:00:00.123456+00:00"}]
        for stored in cases:
            text = json.dumps(stored, ensure_ascii=False)
            event = builder.cached_event(text)
            self.assertIsInstance(event["_datetime"], datetime)
            public = builder.snapshot_event(event)
            self.assertNotIn("_datetime", public)
            self.assertEqual(public.line, json.dumps({k: v for k, v in stored.items() if k != "_datetime"}, ensure_ascii=False))

    def test_nested_datetime_key_is_not_trusted(self):
        text = json.dumps({"a": 1, "_datetime": "2026-11-23T01:00:00+00:00", "n": {"_datetime": "x"}}, ensure_ascii=False)
        self.assertIsNone(builder.cached_event(text).line)
        self.assertEqual(plain([builder.snapshot_event(builder.cached_event(text))]),
                         (json.dumps({"a": 1, "n": {"_datetime": "x"}}, ensure_ascii=False) + "\n").encode())

    def test_changed_or_new_events_are_serialized(self):
        event = builder.cached_event(json.dumps({"a": 1, "_datetime": "2026-11-23T01:00:00+00:00"}))
        event["a"] = 2                      # changed in place after loading: the stored line no longer applies
        self.assertEqual(plain([builder.snapshot_event(event)]), b'{"a": 2}\n')
        copied = dict(builder.cached_event(json.dumps({"a": 1, "_datetime": "2026-11-23T01:00:00+00:00"})), a=3)
        self.assertEqual(plain([builder.snapshot_event(copied)]), b'{"a": 3}\n')   # dict(e, ...) like the restart pass

    def test_cached_events_through_assemble_match_full_analysis(self):
        """Lone restart -> second integrate pass rewrites events as new dicts; output equals pure analysis bytes."""
        rows = [record(WAN1, "%SYS-5-RESTART: System restarted --", 0),
                record(WAN1, "%LINK-3-UPDOWN: Interface Ethernet0/1, changed state to down", 20),
                record(CC1, "%ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface Ethernet1/4 is down (Link failure)", 30),
                record(CC1, "%ETHPORT-5-IF_UP: Interface Ethernet1/4 is up in mode trunk", 40),
                record(CC1, "%ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface Ethernet1/4 is down (Link failure) 한글", 50)]
        with tempfile.TemporaryDirectory() as temp, sqlite3.connect(Path(temp) / "s.sqlite") as db:
            db.executescript("CREATE TABLE records (seq INTEGER PRIMARY KEY, record_id TEXT, payload TEXT);" + builder.CLASSIFY_SCHEMA)
            for row in rows:
                db.execute("INSERT INTO records(record_id, payload) VALUES (?, ?)", (row["received_at"], json.dumps(row)))
            builder.update_classification(db, DEVICES, {}, "fp")
            events, unclassified, as_of = builder.load_classified(db)
            self.assertTrue(all(e.line is not None for e in events))
            incidents, _, out, diagnostics = builder.assemble(events, unclassified, as_of, {})
            expected = builder.analyze(rows, DEVICES, {})
        self.assertTrue(any(builder.cached_line(e) is not None for e in out))
        for mine, full in zip((incidents, out, diagnostics), (expected[0], expected[2], expected[3])):
            self.assertEqual(builder.snapshot_text(mine).encode("utf-8"), plain(full))


class GarbageCollectorTest(unittest.TestCase):
    def test_one_shot_run_disables_cyclic_gc(self):
        import gc, io, sys
        from contextlib import redirect_stdout
        calls = []
        original = builder.gc
        builder.gc = type("G", (), {"disable": staticmethod(lambda: calls.append("off"))})
        argv = sys.argv
        try:
            with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
                sys.argv = ["incident_builder.py", "--output", str(Path(temp) / "x.jsonl"), "--run-stats"]
                builder.main()
        finally:
            builder.gc, sys.argv = original, argv
        self.assertEqual(calls, ["off"])
        self.assertTrue(gc.isenabled())   # only the builder process, never the test runner


class WriteSnapshotTest(unittest.TestCase):
    def test_unchanged_same_size_and_changed(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "s.jsonl"
            rows = [{"a": "한글", "n": 1}]
            self.assertTrue(builder.write_snapshot(path, rows))
            mtime = path.stat().st_mtime_ns
            self.assertFalse(builder.write_snapshot(path, rows))
            self.assertEqual(path.stat().st_mtime_ns, mtime)
            same_size = [{"a": "한글", "n": 2}]          # same byte length, different content
            self.assertTrue(builder.write_snapshot(path, same_size))
            self.assertEqual(path.read_bytes(), plain(same_size))
            self.assertTrue(builder.write_snapshot(path, rows + rows))
            self.assertEqual(path.read_bytes(), plain(rows + rows))

    def test_cached_lines_are_written_verbatim(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "e.jsonl"
            stored = {"event_id": "x", "_datetime": "2026-11-23T01:00:00+00:00", "raw": "한글 \\ \""}
            row = builder.snapshot_event(builder.cached_event(json.dumps(stored, ensure_ascii=False)))
            builder.write_snapshot(path, [row])
            self.assertEqual(path.read_bytes(), plain([{"event_id": "x", "raw": "한글 \\ \""}]))


if __name__ == "__main__":
    unittest.main()
