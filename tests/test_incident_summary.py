"""Synthetic tests: incident history pushed to Loki as source_kind=incident_summary (2026-11-20).

The Grafana 사건 이력 / 전체 현황 dashboards read these lines, so each record kind, its labels and the
"push only what changed, retry what failed" behaviour are checked here.
"""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from test_ai_analyze import GOOD, SECRET, FakeServer, Pipe, completion

DOWN_UP = [{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}}, {"at": 60, "port_up": {"device": "CC1", "port": "E1/4"}}]


def lines(server, record=None):
    out = []
    for _, _, body in server.requests:
        for stream in json.loads(body)["streams"]:
            for ts, line in stream["values"]:
                item = json.loads(line)
                if record is None or stream["stream"].get("record") == record:
                    out.append((stream["stream"], int(ts), item))
    return out


class SummaryTest(unittest.TestCase):
    def setUp(self):
        self.openai, self.loki = FakeServer(), FakeServer()
        self.temp = tempfile.TemporaryDirectory()
        self.p = Pipe(Path(self.temp.name), self.openai.url, self.loki.url + "/loki/api/v1/push")

    def tearDown(self):
        self.openai.close()
        self.loki.close()
        self.temp.cleanup()

    def test_state_evidence_and_unclassified_are_pushed_with_labels(self):
        self.p.build(DOWN_UP, upto=10)
        out = self.p.ai().stdout  # dry-run also syncs the history
        self.assertIn("loki_lines=", out)
        states = lines(self.loki, "state")
        self.assertEqual(len(states), 1)
        labels, _, item = states[0]
        self.assertEqual({k: labels[k] for k in ("job", "source_kind", "environment", "record")},
                         {"job": "nms", "source_kind": "incident_summary", "environment": "synthetic", "record": "state"})
        self.assertEqual(labels["incident_id"], item["incident_id"])
        self.assertEqual((item["status"], item["status_label"], item["kind_label"]), ("open", "감지", "이중화 저하"))
        self.assertEqual((item["root_device"], item["targets_total"], item["targets_down"]), ("CC1", 1, 1))
        self.assertEqual(item["ai_status_label"], "분석 대기")
        self.assertIsNone(item["confidence"])
        evidence = lines(self.loki, "evidence")
        self.assertTrue(evidence)
        self.assertTrue(all(e[0]["incident_id"] == item["incident_id"] for e in evidence))
        self.assertTrue(any("Ethernet1/4" in e[2]["raw"] for e in evidence))
        self.assertTrue(any("NMSDIAG" in e[2]["raw"] for e in evidence))  # EEM diagnostics belong to the incident too
        self.assertTrue(all(e[1] < 10**19 and e[1] > 10**18 for e in evidence))  # original event times (ns)
        # 2026-11-26: the decision line carries the raw logs it was based on (Grafana shows them when the line is clicked)
        self.assertTrue(1 <= len(item["evidence_lines"]) <= 8)
        self.assertTrue(any("Ethernet1/4" in l and l.split()[2] == "CC1" for l in item["evidence_lines"]))
        self.assertRegex(item["evidence_lines"][0], r"^\d\d/\d\d \d\d:\d\d:\d\d CC1 ")  # KST time, device, message
        self.assertEqual(item["evidence_total"], len(evidence))
        unclassified = lines(self.loki, "unclassified")
        self.assertEqual(len(unclassified), 1)
        self.assertEqual(unclassified[0][0]["environment"], "synthetic")

    def test_nothing_is_pushed_twice_and_recovery_adds_one_state_line(self):
        self.p.build(DOWN_UP, upto=10)
        self.p.ai()
        first = len(lines(self.loki))
        out = self.p.ai().stdout
        self.assertIn("loki_lines=0", out)
        self.assertEqual(len(lines(self.loki)), first)
        self.p.build(DOWN_UP)  # recovery arrives
        self.p.ai()
        states = [item for _, _, item in lines(self.loki, "state")]
        self.assertEqual([s["status_label"] for s in states], ["감지", "복구"])
        self.assertEqual(states[1]["targets_down"], 0)

    def test_snapshot_older_than_the_state_table_is_not_recorded_as_done(self):
        # 2026-12-01: 5 of 597 production incidents stayed "감지" in Grafana after recovery
        self.p.build(DOWN_UP, upto=10)
        self.p.ai()
        old = self.p.output.read_bytes()
        self.p.build(DOWN_UP)
        new = self.p.output.read_bytes()
        self.p.output.write_bytes(old)  # the state table is already "recovered", the file is not swapped yet
        self.p.ai()
        self.assertEqual([i["status_label"] for _, _, i in lines(self.loki, "state")], ["감지"])
        self.p.output.write_bytes(new)
        self.p.ai()
        self.assertEqual([i["status_label"] for _, _, i in lines(self.loki, "state")], ["감지", "복구"])

    def test_ai_result_is_pushed_in_full_and_state_carries_the_summary(self):
        self.openai.replies = [(200, completion(GOOD))]
        self.p.build(DOWN_UP, upto=10)
        out = self.p.ai("--call").stdout
        self.assertIn("analyzed=1", out)
        ai_lines = lines(self.loki, "ai")
        self.assertEqual(len(ai_lines), 1)
        self.assertEqual(ai_lines[0][2]["result"], GOOD)
        self.assertEqual(ai_lines[0][2]["model"], "test-model-2026-01-01")  # the snapshot that answered
        latest = [item for _, _, item in lines(self.loki, "state")][-1]
        self.assertEqual((latest["confidence"], latest["ai_cause"], latest["ai_status_label"]),
                         ("중간", GOOD["cause_candidates"][0]["cause"], "분석 완료"))
        everything = b"".join(body for _, _, body in self.loki.requests).decode()
        self.assertNotIn(SECRET, everything)

    def test_failed_push_is_retried_next_run(self):
        self.loki.replies = [(500, {"error": "down"})]
        self.p.build(DOWN_UP, upto=10)
        out = self.p.ai().stdout
        self.assertIn("loki_summary_failed", out)
        with sqlite3.connect(self.p.state) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM loki_sync").fetchone()[0], 0)
        self.p.ai()
        self.assertEqual(len(lines(self.loki, "state")), 2)  # the failed request plus the retry
        with sqlite3.connect(self.p.state) as db:
            self.assertGreater(db.execute("SELECT COUNT(*) FROM loki_sync").fetchone()[0], 0)

    def test_open_counts_follow_recovery_and_are_refreshed_hourly(self):
        self.p.build(DOWN_UP, upto=10)
        self.p.ai()
        self.p.build(DOWN_UP)
        self.p.ai()
        opens = [item for _, _, item in lines(self.loki, "open")]
        self.assertEqual([(o["open_total"], o["open_detected"]) for o in opens], [(1, 1), (0, 0)])
        self.assertEqual(opens[0]["by_kind"], {"이중화 저하": 1})
        self.assertEqual(opens[-1]["environment"], "synthetic")
        with sqlite3.connect(self.p.state) as db:  # an hour later the same (unchanged) counts are sent again
            db.execute("DELETE FROM loki_sync WHERE item LIKE 'open:%' OR item LIKE 'unclassified:%'")
        self.p.ai()
        self.assertEqual(len(lines(self.loki, "open")), 3)
        self.assertEqual(len(lines(self.loki, "state")), 2)  # incident lines are not repeated

    def test_device_failure_root_is_the_failed_device(self):
        self.p.build([{"at": 0, "device_down": {"device": "CC1"}}])
        self.p.ai()
        labels, _, item = lines(self.loki, "state")[0]
        self.assertEqual(item["kind"], "device_failure_candidate")
        self.assertEqual((item["root_device"], labels["device"]), ("CC1", "CC1"))
        self.assertNotEqual(item["first_log_device"], "CC1")  # the failed device sent nothing

    def test_no_push_url_means_no_history(self):
        self.p = Pipe(Path(self.temp.name), self.openai.url, "")
        self.p.build(DOWN_UP, upto=10)
        self.assertIn("loki=off", self.p.ai().stdout)
        self.assertEqual(self.loki.requests, [])




import importlib.util as _ilu
_spec = _ilu.spec_from_file_location("incident_summary", Path(__file__).resolve().parents[1] / "scripts/incident_summary.py")
summary = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(summary)


class KindLabelTest(unittest.TestCase):
    """2026-12-02: Grafana 종류 for BPDU Guard port blocks (same words as Discord)."""

    def test_port_block_and_loop(self):
        self.assertEqual(summary.kind_label({"port_block": {"cause": "bpduguard", "loop": False}}, "interface_link_failure"),
                         "포트 차단(BPDU Guard)")
        self.assertEqual(summary.kind_label({"port_block": {"cause": "bpduguard", "loop": True}}, "interface_link_failure"),
                         "L2 루프 의심(BPDU Guard)")
        self.assertEqual(summary.kind_label({"port_block": {"cause": "pagp-flap", "loop": False}}, "interface_link_failure"),
                         "포트 차단(pagp-flap)")

    def test_other_incidents_unchanged(self):
        self.assertEqual(summary.kind_label({}, "interface_link_failure"), "링크 장애")
        self.assertEqual(summary.kind_label(None, "redundancy_degraded"), "이중화 저하")
        self.assertEqual(summary.kind_label({}, "new_kind"), "new_kind")


if __name__ == "__main__":
    unittest.main()
