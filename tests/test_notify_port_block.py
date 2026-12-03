"""2026-12-02 Discord wording for BPDU Guard port blocks, loops and detector automation results."""
import importlib.util
import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
spec = importlib.util.spec_from_file_location("notify_discord", ROOT / "scripts" / "notify_discord.py")
notify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(notify)
state = notify.state

NOW = datetime(2026, 12, 2, 5, 0, tzinfo=timezone.utc)


def incident(status="open", remediation=None, loop=False):
    row = {"incident_id": "abc", "kind": "interface_link_failure", "device": "1F1", "interface": "Ethernet2/1",
           "scope": "Ethernet2/1", "status": status, "time": "2026-12-02T04:58:39Z", "targets": [], "evidence": [],
           "port_block": {"cause": "bpduguard", "loop": loop, "loop_ports": ["Ethernet2/2", "Ethernet2/3"] if loop else []}}
    if remediation:
        row["remediation"] = {"event_id": "rem-1", "job": "recover", "mode": "auto", "ended_at": "2026-12-02T13:59:00+09:00",
                              **remediation}
    return row


ROW = {"incident_id": "abc", "analysis_version": 1, "ai_status": None}


def embed(inc, notify_state="detected"):
    return notify.build_payload(ROW, inc, notify_state, {}, False, NOW)["embeds"][0]


class Hook:
    def __init__(self, fail=False):
        self.created, self.fail = [], fail

    def create(self, payload):
        if self.fail:
            raise notify.SendError("boom")
        self.created.append(payload)
        return f"m{len(self.created)}"


class PortBlockWordingTest(unittest.TestCase):
    def test_detected_block_title_and_footer(self):
        e = embed(incident())
        self.assertEqual(e["title"], "감지: 포트 차단(BPDU Guard) — 1F1 Ethernet2/1")
        self.assertIn("자동 복구: BPDU Guard 사용자 포트만", e["footer"]["text"])
        self.assertNotIn("자동 복구 없음", e["footer"]["text"])

    def test_running_then_recovered(self):
        e = embed(incident(remediation={"status": "running"}))
        self.assertTrue(e["title"].startswith("자동 복구 중: 포트 차단"))
        self.assertEqual(e["color"], notify.COLORS["yellow"])
        e = embed(incident("recovered", {"status": "recovered", "duration_sec": 59.1}), "recovered")
        self.assertTrue(e["title"].startswith("자동 복구 완료: 포트 차단(BPDU Guard)"))
        self.assertEqual(e["color"], notify.COLORS["green"])
        field = next(f["value"] for f in e["fields"] if f["name"] == "자동 복구")
        self.assertIn("자동 · 포트 재가동 · 복구 완료 · 걸린 시간 59초 · `rem-1`", field)

    def test_reblocked_is_onsite_red(self):
        e = embed(incident("recovered", {"status": "reblocked"}), "recovered")
        self.assertTrue(e["title"].startswith("현장 확인 필요: 포트 차단"))
        self.assertEqual(e["color"], notify.COLORS["red"])
        self.assertIn("show interfaces status err-disabled", next(f["value"] for f in e["fields"] if f["name"] == "자동 복구"))

    def test_loop_and_approved_recovery(self):
        e = embed(incident(loop=True, remediation={"job": "loop", "status": "ok"}))
        self.assertEqual(e["title"], "관리자 확인 필요: L2 루프 의심 — BPDU Guard 포트 2개 — 1F1 Ethernet2/1")
        e = embed(incident("recovered", loop=True, remediation={"job": "loop", "status": "ok"}), "recovered")
        self.assertEqual(e["title"], "복구: L2 루프 의심 — BPDU Guard 포트 2개 — 1F1 Ethernet2/1")
        self.assertEqual(e["color"], notify.COLORS["green"])
        e = embed(incident("recovered", {"status": "recovered", "mode": "manual", "approved_by": "User"}, loop=True), "recovered")
        self.assertTrue(e["title"].startswith("승인 복구 완료: L2 루프 의심"))
        self.assertIn("관리자 승인(User)", next(f["value"] for f in e["fields"] if f["name"] == "자동 복구"))

    def test_plain_incident_unchanged(self):
        plain = {"incident_id": "abc", "kind": "interface_link_failure", "device": "CC1", "interface": "Ethernet1/4",
                 "status": "open", "time": "2026-12-02T04:58:39Z", "targets": [], "evidence": []}
        e = embed(plain)
        self.assertEqual(e["title"], "감지: 링크 장애 — CC1 Ethernet1/4")
        self.assertIn("자동 복구 없음 · 알림 전용", e["footer"]["text"])
        self.assertFalse(any(f["name"] == "자동 복구" for f in e["fields"]))


class OnsiteAlertTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.lock = Path(self.dir.name) / "s.lock"
        self.db = sqlite3.connect(Path(self.dir.name) / "s.sqlite")
        state.ensure_schema(self.db)

    def tearDown(self):
        self.db.close()
        self.dir.cleanup()

    def alert(self, inc, hook):
        payload = notify.build_payload(ROW, inc, "recovered", {}, False, NOW)
        return notify.onsite_alert({"incident_id": "abc"}, inc, payload, hook, self.db, self.lock, NOW)

    def test_new_message_once_per_job(self):
        hook = Hook()
        inc = incident("recovered", {"status": "reblocked"})
        self.assertEqual(self.alert(inc, hook), 1)
        self.assertIn("현장 확인 필요: 1F1 Ethernet2/1", hook.created[0]["content"])
        self.assertEqual(hook.created[0]["allowed_mentions"], {"parse": []})
        self.assertEqual(self.alert(inc, hook), 0)                       # same job: no second message
        inc["remediation"]["event_id"] = "rem-2"
        self.assertEqual(self.alert(inc, hook), 1)                       # a new job that also stopped
        inc["remediation"].update(event_id="rem-3", ended_at="2026-12-02T09:58:34+09:00")
        self.assertEqual(self.alert(inc, hook), 0)                       # stopped hours ago: edit only, no new alert

    def test_no_alert_for_success_loop_or_failure_to_post(self):
        hook = Hook()
        self.assertEqual(self.alert(incident("recovered", {"status": "recovered"}), hook), 0)
        self.assertEqual(self.alert(incident(loop=True, remediation={"job": "loop", "status": "ok"}), hook), 0)
        self.assertEqual(self.alert(incident("recovered", {"status": "reblocked"}), Hook(fail=True)), 0)
        logged = self.db.execute("SELECT COUNT(*) FROM incident_state_log WHERE action = 'onsite_sent'").fetchone()[0]
        self.assertEqual((hook.created, logged), ([], 0))


if __name__ == "__main__":
    unittest.main()
