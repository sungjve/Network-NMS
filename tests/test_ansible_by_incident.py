"""Ansible work per incident (2026-12-03, NMS 6 "Ansible 작업").

The detector reads the same input file as the incident builder. It computes the builder's event_id for every line
(sha256 of file identity, byte offset and the line) and writes the ids of the lines that started a job into the
automation record (trigger_event_ids). incident_summary.py links a job to an incident only when one of those ids is in
the incident's evidence (or the port-block view already names the job): never by time alone.
"""
import json
import sqlite3
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

import yaml

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / "scripts"))
import detector  # noqa: E402
import importlib.util  # noqa: E402


def load(name):
    spec = importlib.util.spec_from_file_location(name, BASE / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder, summary, gd = load("incident_builder"), load("incident_summary"), load("grafana_dashboards")
detector.log = lambda *_: None
IP_1F1, IP_CC1 = "192.168.255.101", "192.168.255.2"
BPDU = "%PM-4-ERR_DISABLE: bpduguard error detected on Et2/1, putting Et2/1 in err-disable state"


def ev(ip, msg, at="2026-12-03T09:00:00+09:00"):
    return json.dumps({"source_ip": ip, "raw": msg, "received_at": at}, ensure_ascii=False)


class Clock:
    def __init__(self):
        self.t = time.mktime((2026, 12, 3, 9, 0, 0, 0, 0, -1))

    def __call__(self):
        return self.t


class EventIdTest(unittest.TestCase):
    def test_reader_ids_equal_builder_record_ids(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "events.jsonl"
            lines = [ev(IP_CC1, "%ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface Ethernet1/19 is down 한글"),
                     ev(IP_1F1, BPDU)]
            path.write_text(lines[0] + "\n" + lines[1][:20], encoding="utf-8")    # second line still being written
            reader = detector.LineReader(path, from_start=True)
            first = reader.read()
            self.assertEqual([t for t, _ in first], [lines[0] + "\n"])
            with path.open("a", encoding="utf-8") as stream:
                stream.write(lines[1][20:] + "\n")
            got = first + reader.read()
            with sqlite3.connect(Path(temp) / "s.sqlite") as db:
                db.execute("CREATE TABLE records (seq INTEGER PRIMARY KEY, record_id TEXT NOT NULL UNIQUE, payload TEXT NOT NULL)")
                db.execute("CREATE TABLE cursors (stream TEXT PRIMARY KEY, offset INTEGER NOT NULL, anchor BLOB NOT NULL)")
                builder.ingest(db, path)
                ids = [json.loads(p)["_record_id"] for (p,) in db.execute("SELECT payload FROM records ORDER BY seq")]
            self.assertEqual([i for _, i in got], ids)

    def test_rotation_starts_the_new_file_from_its_beginning(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "events.jsonl"
            path.write_text(ev(IP_CC1, "old") + "\n")
            reader = detector.LineReader(path)              # production start: only new lines
            self.assertEqual(reader.read(), [])
            path.rename(Path(temp) / "events.jsonl.1")
            path.write_text(ev(IP_CC1, "new") + "\n")
            self.assertEqual(reader.read(), [])             # rotation is noticed after the old file is drained
            reader.check_rotation()
            got = reader.read()
            self.assertEqual(len(got), 1)
            self.assertIn('"new"', got[0][0])


class TriggerTest(unittest.TestCase):
    def setUp(self):
        self.calls, self.clock = [], Clock()
        cfg = yaml.safe_load((BASE / "config/remediation.yaml").read_text(encoding="utf-8"))
        cfg["enabled"] = True
        cfg["loop"]["hold_sec"] = 5
        self.d = detector.Detector(detector.load_inventory(), detector.RemediationPolicy(cfg),
                                   runner=lambda p, v, x: (self.calls.append((p, v, dict(x))) or (0, "")),
                                   clock=self.clock, threaded=False)
        self.tmp = Path(tempfile.mkdtemp())
        detector.AUTOMATION_LOG = self.tmp / "automation-events.jsonl"
        detector.RESULT_DIRS = {"diagnose.yml": self.tmp, "port_recover.yml": self.tmp}
        detector.KILL_SWITCH = self.tmp / "STOP"

    def records(self):
        return [json.loads(l) for l in detector.AUTOMATION_LOG.read_text(encoding="utf-8").splitlines()]

    def test_diagnosis_carries_the_trigger_line_id(self):
        self.d.handle(ev(IP_CC1, "%ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface Ethernet1/19 is down"), "aaaaaaaaaaaaaaaaaaaa")
        self.assertEqual(self.calls[0][2]["trigger_event_ids"], ["aaaaaaaaaaaaaaaaaaaa"])
        self.assertTrue(all(r["trigger_event_ids"] == ["aaaaaaaaaaaaaaaaaaaa"] for r in self.records()))

    def test_single_block_and_loop_keep_their_trigger_lines(self):
        self.d.handle(ev(IP_1F1, BPDU), "b1")
        self.clock.t += 6
        self.d.flush_pending()
        recover = [c for c in self.calls if c[0] == "port_recover.yml"]
        self.assertEqual(recover[0][2]["trigger_event_ids"], ["b1"])
        self.calls.clear()
        self.clock.t += 4000
        self.d.handle(ev(IP_1F1, BPDU.replace("Et2/1", "Et2/2")), "l2")
        self.d.handle(ev(IP_1F1, BPDU.replace("Et2/1", "Et2/3")), "l3")
        self.d.flush_pending()
        loop = [c for c in self.calls if c[2].get("event_type") == "l2_loop"]
        self.assertEqual(sorted(loop[0][2]["trigger_event_ids"]), ["l2", "l3"])

    def test_without_an_id_nothing_is_invented(self):
        self.d.handle(ev(IP_CC1, "%ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface Ethernet1/19 is down"))
        self.assertNotIn("trigger_event_ids", self.calls[0][2])
        self.assertTrue(all("trigger_event_ids" not in r for r in self.records()))


class SummaryLinkTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.auto = self.tmp / "automation-events.jsonl"
        (self.tmp / "diag").mkdir()
        rows = [
            {"ts": "2026-12-03T09:00:05+09:00", "event_id": "diag-1", "device": "CC2", "job": "diagnose", "event_type": "port_channel",
             "intf": "Ethernet1/19", "ports": [], "mode": "auto", "phase": "start", "status": "running", "trigger_event_ids": ["t1"]},
            {"ts": "2026-12-03T09:00:20+09:00", "event_id": "diag-1", "device": "CC2", "job": "diagnose", "event_type": "port_channel",
             "intf": "Ethernet1/19", "ports": [], "mode": "auto", "phase": "end", "status": "ok", "rc": 0, "duration_sec": 14.6,
             "trigger_event_ids": ["t1"]},
            {"ts": "2026-12-03T09:00:06+09:00", "event_id": "diag-2", "device": "CC2", "job": "diagnose", "event_type": "link_down",
             "intf": "Ethernet1/5", "phase": "start", "status": "running", "trigger_event_ids": ["other"]},
            {"ts": "2026-12-03T09:00:21+09:00", "event_id": "diag-2", "device": "CC2", "job": "diagnose", "event_type": "link_down",
             "intf": "Ethernet1/5", "phase": "end", "status": "ok", "duration_sec": 15, "trigger_event_ids": ["other"]},
            {"ts": "2026-12-03T09:00:07+09:00", "event_id": "diag-3", "device": "CC2", "job": "diagnose", "event_type": "port_channel",
             "phase": "start", "status": "running", "trigger_event_ids": ["t1"]},          # still running: not pushed yet
            {"ts": "2026-12-03T09:00:08+09:00", "event_id": "rem-9", "device": "1F1", "job": "recover", "event_type": "port_err_disabled",
             "intf": "Et2/1", "phase": "end", "status": "recovered", "duration_sec": 59.5, "mode": "manual",
             "approved_by": "cisco@192.168.0.10"},                                         # older job without trigger ids
        ]
        self.auto.write_text("".join(json.dumps(r) + "\n" for r in rows))
        (self.tmp / "diag" / "diag-1_CC2.json").write_text(json.dumps({
            "event_id": "diag-1", "device": "CC2", "os": "nxos", "collected_at": "2026-12-03T00:00:19+00:00", "status": "ok",
            "outputs": [{"command": "show port-channel summary", "output": "30 Po30(SU) Eth1/18(P) Eth1/19(P)"}], "errors": []}))
        self.incident = {"incident_id": "inc1", "evidence": [{"event_id": "t1", "device": "CC2", "time": "2026-12-03T00:00:03Z",
                                                              "raw": "%ETH_PORT_CHANNEL-5-PORT_DOWN: port-channel30 is down"}]}

    def lines(self, incident, done=()):
        streams, keys = [], []
        jobs = summary.load_jobs(self.auto)
        summary.job_lines(lambda labels, ts, line, key: (streams.append((labels, ts, line)), keys.append(key)), keys,
                          {"job": "nms", "incident_id": incident["incident_id"]}, incident, jobs,
                          {"diagnose": self.tmp / "diag", "loop": self.tmp / "diag", "recover": self.tmp / "rem"}, set(done))
        return streams, keys

    def test_only_jobs_started_by_the_incident_evidence(self):
        streams, keys = self.lines(self.incident)
        job = [l for _, _, l in streams if l["record"] == "ansible_job"]
        self.assertEqual([j["job_id"] for j in job], ["diag-1"])
        self.assertEqual(job[0]["link"], "trigger")
        self.assertEqual(job[0]["started_at"], "2026-12-03T09:00:05+09:00")
        self.assertEqual(job[0]["duration_sec"], 14.6)
        self.assertEqual(job[0]["trigger"][0]["raw"], "%ETH_PORT_CHANNEL-5-PORT_DOWN: port-channel30 is down")
        out = [l for _, _, l in streams if l["record"] == "ansible_output"]
        self.assertEqual([(o["job_id"], o["command"]) for o in out], [("diag-1", "show port-channel summary")])
        self.assertTrue(all(labels["record"] in ("ansible_job", "ansible_output") for labels, _, _ in streams))
        # pushed once
        again, _ = self.lines(self.incident, done=keys)
        self.assertEqual(again, [])

    def test_port_block_view_link_and_no_personal_data(self):
        incident = dict(self.incident, evidence=[], remediation={"event_id": "rem-9"})
        streams, _ = self.lines(incident)
        job = [l for _, _, l in streams if l["record"] == "ansible_job"]
        self.assertEqual([(j["job_id"], j["link"]) for j in job], [("rem-9", "remediation")])
        self.assertNotIn("192.168.0.10", json.dumps(streams))
        self.assertEqual(job[0]["approved_by"], "cisco")

    def test_unrelated_incident_gets_nothing(self):
        streams, _ = self.lines({"incident_id": "x", "evidence": [{"event_id": "zzz"}]})
        self.assertEqual(streams, [])


class DashboardTest(unittest.TestCase):
    def test_ansible_board(self):
        board = json.loads((gd.OUT_DIR / "nms-ansible.json").read_text(encoding="utf-8"))
        self.assertEqual(board["uid"], "nms-ansible")
        names = [v["name"] for v in board["templating"]["list"]]
        self.assertEqual(names, ["environment", "incident_id"])
        exprs = " ".join(t["expr"] for p in board["panels"] for t in p.get("targets", []))
        for record in ("ansible_job", "ansible_output", "collected", "state"):
            self.assertIn(f'record="{record}"', exprs)
        self.assertIn('incident_id="$incident_id"', exprs)
        self.assertNotIn("virtualization", exprs)
        self.assertIn("job_extracted", exprs)   # label job="nms" would hide the job kind


if __name__ == "__main__":
    unittest.main()
