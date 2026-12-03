"""Manual close (scripts/incident_close.py, 2026-11-30): append-only, undoable, and a later failure is a new incident."""
import importlib.util
import json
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
    return module


builder, close, notify = load("incident_builder"), load("incident_close"), load("notify_discord")
T0 = datetime(2026, 11, 30, 1, 0, tzinfo=timezone.utc)
DEVICES = {"192.0.2.1": "CC1"}


def line(text, seconds):
    at = T0 + timedelta(seconds=seconds)
    return {"source_ip": "192.0.2.1", "received_at": at.isoformat(), "device_time_text": at.strftime("%Y %b %d %H:%M:%S UTC"),
            "raw": f"<189>: {at:%Y %b %d %H:%M:%S} UTC: {text}"}


def down(port, seconds):
    return line(f"%ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface Ethernet1/{port} is down (Link failure)", seconds)


def up(port, seconds):
    return line(f"%ETHPORT-5-IF_UP: Interface Ethernet1/{port} is up in mode trunk", seconds)


def build(items, rows=()):
    events = [dict(builder.classify_record(i, DEVICES, {})[0]) for i in items]
    incidents = builder.assemble(events + close.events(list(rows)), [], T0 + timedelta(hours=2), {})[0]
    close.mark(incidents)
    return incidents


class CloseTest(unittest.TestCase):
    def test_close_recovers_and_keeps_the_evidence(self):
        before = build([down(4, 0)])
        self.assertEqual(before[0]["status"], "open")
        row = close.make_close(before[0], T0 + timedelta(minutes=10), "tester", "포트 확인함")
        after = build([down(4, 0)], [row])
        self.assertEqual([(i["incident_id"], i["status"]) for i in after], [(before[0]["incident_id"], "recovered")])
        self.assertEqual(len(after[0]["evidence"]), 2)
        self.assertEqual(after[0]["closed_by"]["reason"], "manual")
        self.assertIn("포트 확인함", after[0]["closed_by"]["note"])

    def test_later_failure_is_a_new_incident(self):
        row = close.make_close(build([down(4, 0)])[0], T0 + timedelta(minutes=10), "t", "n")
        after = build([down(4, 0), down(4, 1800)], [row])
        self.assertEqual([i["status"] for i in after], ["recovered", "open"])

    def test_only_targets_open_at_the_close_are_touched_and_others_stay(self):
        first = build([down(4, 0), down(5, 600)])
        row = close.make_close(first[0], T0 + timedelta(minutes=20), "t", "n")
        after = build([down(4, 0), down(5, 600)], [row])
        self.assertEqual(sorted(i["status"] for i in after), ["open", "recovered"])

    def test_undo_opens_it_again_and_no_close_changes_nothing(self):
        plain = build([down(4, 0)])
        row = close.make_close(plain[0], T0 + timedelta(minutes=10), "t", "n")
        undo = {"action": "undo", "close_id": row["close_id"], "incident_id": row["incident_id"], "at": row["at"], "by": "t", "note": ""}
        self.assertEqual(build([down(4, 0)], [row, undo]), plain)
        real = build([down(4, 0), up(4, 60)])
        self.assertNotIn("closed_by", real[0])

    def test_device_clock_ahead_of_the_server(self):
        incident = build([down(4, 600)])[0]
        row = close.make_close(incident, T0, "t", "n")  # server clock 10 minutes behind the device
        self.assertEqual(build([down(4, 600)], [row])[0]["status"], "recovered")

    def test_bad_lines_are_counted_not_fatal(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / close.FILE_NAME
            good = close.make_close(build([down(4, 0)])[0], T0 + timedelta(minutes=10), "t", "n")
            path.write_text("not json\n" + json.dumps({"action": "close", "close_id": "x", "at": "2026"}) + "\n" + json.dumps(good) + "\n")
            rows, bad = close.load(path)
            self.assertEqual((len(rows), bad), (1, 2))
            self.assertEqual(close.load(Path(temp) / "none.jsonl"), ([], 0))

    def test_discord_text_names_the_manual_close(self):
        row = close.make_close(build([down(4, 0)])[0], T0 + timedelta(minutes=10), "t", "케이블 확인")
        incident = build([down(4, 0)], [row])[0]
        state_row = {"incident_id": incident["incident_id"], "lifecycle": "active", "kind": incident["kind"], "analysis_version": 1,
                     "ai_status": "pending", "ai_group": None, "ai_ready_at": None, "successor_id": None}
        payload = notify.build_payload(state_row, incident, "recovered", {"grafana_url": ""}, False, T0, ai_value="-")
        self.assertIn("수동 완료", json.dumps(payload, ensure_ascii=False))
        self.assertIn("케이블 확인", json.dumps(payload, ensure_ascii=False))

    def test_cli(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "incident-snapshot.jsonl"
            incident = build([down(4, 0)])[0]
            path.write_text(json.dumps(incident) + "\n")
            run = lambda *a: subprocess.run([sys.executable, str(ROOT / "scripts/incident_close.py"), *a, "--incidents", str(path),
                                             "--by", "t"], capture_output=True, text=True)
            short = incident["incident_id"][:8]
            self.assertIn(short, run("list").stdout)
            for bad in (("close", short), ("close", "zzzzzzzz", "--note", "n"), ("close", short[:3], "--note", "n"), ("close", "--note", "n")):
                self.assertEqual(run(*bad).returncode, 2, bad)
            self.assertFalse((Path(temp) / close.FILE_NAME).exists())
            self.assertEqual(run("close", short, "--note", "확인").returncode, 0)
            self.assertEqual(len(close.effective(close.load(Path(temp) / close.FILE_NAME)[0])), 1)
            self.assertEqual(run("undo", short).returncode, 0)
            self.assertEqual(close.effective(close.load(Path(temp) / close.FILE_NAME)[0]), [])
            self.assertIn("취소됨", run("history").stdout)

    def test_builder_reads_the_file_next_to_its_state(self):
        text = (ROOT / "scripts/incident_builder.py").read_text()
        self.assertIn("state.parent / closes.FILE_NAME", text)


if __name__ == "__main__":
    unittest.main()
