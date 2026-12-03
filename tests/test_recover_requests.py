"""2026-12-02 approved port recovery from the web page: request rules and the detector worker."""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import detector  # noqa: E402
import recover_requests as rr  # noqa: E402

NOW = datetime.now(timezone.utc)
BY = "admin@192.168.0.10"


def req(action="check", **over):
    row = rr.make(action, "1F1", "Ethernet2/2", "l2_loop", BY, "abc", NOW)
    row.update(over)
    return row


class RequestRulesTest(unittest.TestCase):
    def test_make_and_validate(self):
        row = req()
        self.assertEqual(row["intf"], "Et2/2")
        self.assertIsNone(rr.validate(row, NOW, {"1F1"}))

    def test_rejects(self):
        cases = {"승인 복구 대상 장비 아님": req(device="CC1"), "포트 이름 오류": req(intf="Po11"),
                 "허용 원인 아님": req(cause="storm-control"), "승인자 없음": req(by=""),
                 "알 수 없는 작업": req(action="shutdown"), "요청 ID 오류": req(request_id="x"),
                 "오래된 요청": req(at=(NOW - timedelta(minutes=3)).isoformat())}
        for reason, row in cases.items():
            self.assertEqual(rr.validate(row, NOW, {"1F1"}), reason)
        self.assertEqual(rr.validate({**req(), "at": "2026-12-02T10:00:00"}, NOW, {"1F1"}), "오래된 요청")  # no timezone

    def test_eligible_open_port_blocks_only(self):
        incidents = [
            {"incident_id": "a", "device": "1F1", "interface": "Ethernet2/2", "status": "open",
             "port_block": {"cause": "bpduguard", "loop": True, "loop_ports": ["Ethernet2/2", "Ethernet2/3"]}},
            {"incident_id": "b", "device": "1F1", "interface": "Ethernet2/1", "status": "open",
             "port_block": {"cause": "bpduguard", "loop": False, "loop_ports": []}},
            {"incident_id": "c", "device": "1F1", "interface": "Ethernet2/1", "status": "recovered",
             "port_block": {"cause": "bpduguard", "loop": False}},
            {"incident_id": "d", "device": "1F1", "interface": "Ethernet2/0", "status": "open",
             "port_block": {"cause": "pagp-flap", "loop": False}},
            {"incident_id": "e", "device": "CC1", "interface": "Ethernet1/4", "status": "open"}]
        got = rr.eligible(incidents)
        self.assertEqual([(r["incident_id"], r["intf"], r["cause"]) for r in got], [("b", "Et2/1", "bpduguard"), ("a", "Et2/2", "l2_loop")])
        self.assertEqual(got[1]["loop_ports"], ["Et2/2", "Et2/3"])

    def test_dry_status(self):
        self.assertEqual(detector.dry_status({"status": "dry_run", "still_errdisabled": True}), "dry_run")
        self.assertEqual(detector.dry_status({"status": "dry_run", "still_errdisabled": False}), "not_errdisabled")
        self.assertEqual(detector.dry_status({"status": "dry_run", "still_errdisabled": "False"}), "not_errdisabled")
        self.assertEqual(detector.dry_status({}), "failed")


class WebApprovalsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.saved = (detector.AUTOMATION_LOG, detector.RESULT_DIRS, detector.KILL_SWITCH, detector.LOKI_URL)
        detector.AUTOMATION_LOG = self.tmp / "automation-events.jsonl"
        detector.RESULT_DIRS = {"diagnose.yml": self.tmp, "port_recover.yml": self.tmp}
        detector.KILL_SWITCH = self.tmp / "STOP"
        detector.LOKI_URL = ""
        self.calls, self.result = [], "dry_run"
        policy = detector.RemediationPolicy({"enabled": True, "user_ports": {}, "limits": {}, "loop": {}})
        self.d = detector.Detector({}, policy, runner=self.runner, threaded=False)
        self.web = detector.WebApprovals(self.d, self.runner, {"1F1"})

    def tearDown(self):
        detector.AUTOMATION_LOG, detector.RESULT_DIRS, detector.KILL_SWITCH, detector.LOKI_URL = self.saved

    def runner(self, playbook, device, extra):
        self.calls.append((playbook, device, dict(extra)))
        status = self.result if extra.get("dry_run") else "recovered"
        (self.tmp / f"{extra['event_id']}_{device}.json").write_text(json.dumps({"status": status}))
        return 0, ""

    def lines(self):
        return [json.loads(l) for l in detector.AUTOMATION_LOG.read_text(encoding="utf-8").splitlines()]

    def test_recover_needs_passing_check_first(self):
        self.assertEqual(self.web.handle(req("recover")), "rejected")
        self.assertEqual(self.calls, [])
        end = self.lines()[-1]
        self.assertEqual((end["status"], end["approved_by"], end["mode"]), ("rejected", BY, "manual"))
        self.assertIn("점검", end["reason"])

    def test_check_then_recover(self):
        check = req("check")
        self.assertEqual(self.web.handle(check), "dry_run")
        self.assertTrue(self.calls[0][2]["dry_run"])
        self.assertEqual(self.web.handle(req("recover")), "recovered")
        pb, device, extra = self.calls[1]
        self.assertEqual((pb, device, extra["intf"], extra["cause"], extra["approved_by"]), ("port_recover.yml", "1F1", "Et2/2", "l2_loop", BY))
        self.assertNotIn("dry_run", extra)
        ends = [l for l in self.lines() if l["phase"] == "end"]
        self.assertEqual(ends[0]["request_id"], check["request_id"])
        self.assertTrue(ends[0]["dry_run"])
        self.assertEqual(self.web.handle(req("recover")), "rejected")      # one recover per check
        self.assertNotIn("1F1", self.d.busy)

    def test_port_already_up_blocks_recover(self):
        self.result = "not_errdisabled"
        self.assertEqual(self.web.handle(req("check")), "not_errdisabled")
        self.assertEqual(self.web.handle(req("recover")), "rejected")

    def test_invalid_and_duplicate_touch_nothing(self):
        self.assertEqual(self.web.handle(req(device="CC1")), "invalid")
        self.assertEqual(self.web.handle(req(at=(NOW - timedelta(minutes=5)).isoformat())), "invalid")
        self.assertEqual(self.web.handle("not a dict"), "duplicate")
        self.assertFalse(detector.AUTOMATION_LOG.exists())
        row = req()
        self.web.handle(row)
        self.assertEqual(self.web.handle(row), "duplicate")
        self.assertEqual(len(self.calls), 1)

    def test_kill_switch(self):
        detector.KILL_SWITCH.write_text("")
        self.assertEqual(self.web.handle(req()), "rejected")
        self.assertEqual(self.calls, [])

    def test_busy_device_waits_then_gives_up(self):
        self.d.busy.add("1F1")
        self.assertEqual(self.web.handle(req(), wait_busy=0), "rejected")
        self.assertIn("다른 작업", self.lines()[-1]["reason"])
        self.assertIn("1F1", self.d.busy)                                  # the other job's lock is untouched


if __name__ == "__main__":
    unittest.main()
