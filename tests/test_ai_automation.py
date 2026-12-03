"""2026-12-02 B. AI suggestions for BPDU Guard port blocks and loops (ai_analyze AUTOMATION_PROMPT)."""
import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ai_analyze", ROOT / "scripts/ai_analyze.py")
ai = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ai)


def incident(**extra):
    row = {"incident_id": "i1", "kind": "interface_link_failure", "device": "1F1", "interface": "Ethernet2/2", "status": "open",
           "time": "2026-12-02T01:01:55Z", "targets": [], "evidence": [
               {"event_id": "e1", "device": "1F1", "kind": "interface_link_failure", "state": "active", "time": "2026-12-02T01:01:55Z",
                "raw": "%PM-4-ERR_DISABLE: bpduguard error detected on Et2/2, putting Et2/2 in err-disable state"}]}
    row.update(extra)
    return row


LOOP = {"port_block": {"cause": "bpduguard", "loop": True, "loop_ports": ["Ethernet2/2", "Ethernet2/3"]},
        "remediation": {"event_id": "rem-manual-1", "job": "recover", "mode": "manual", "approved_by": "admin@192.168.0.10",
                        "status": "recovered", "started_at": "x", "ended_at": "y", "duration_sec": 60.1}}


class AutomationPromptTest(unittest.TestCase):
    def test_plain_incident_prompt_and_payload_unchanged(self):
        payload = ai.build_payload(incident(), {}, {}, False)
        self.assertNotIn("automation", payload)
        self.assertEqual(ai.system_prompt(payload), ai.SYSTEM_PROMPT)

    def test_port_block_adds_facts_and_rules(self):
        payload = ai.build_payload(incident(**LOOP), {}, {}, False)
        self.assertEqual(payload["automation"], {
            "port_block": {"cause": "bpduguard", "loop": True, "loop_ports": ["Ethernet2/2", "Ethernet2/3"]},
            "remediation": {"job": "recover", "mode": "manual", "status": "recovered", "duration_sec": 60.1}})
        text = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn("admin@", text)                 # approver login/IP never goes to the external API
        self.assertNotIn("192.168.0.10", text)
        prompt = ai.system_prompt(payload)
        self.assertTrue(prompt.startswith(ai.SYSTEM_PROMPT))
        self.assertIn("[포트 차단·자동화]", prompt)
        self.assertIn("Grafana '포트 승인 복구'", prompt)
        self.assertIn("shutdown / no shutdown 하는 명령을 쓰지 않는다", prompt)

    def test_block_without_job_and_with_collected(self):
        payload = ai.build_payload(incident(port_block={"cause": "bpduguard", "loop": False, "loop_ports": []}), {}, {}, False,
                                   collected={"devices": []})
        self.assertEqual(payload["automation"], {"port_block": {"cause": "bpduguard", "loop": False, "loop_ports": []}})
        prompt = ai.system_prompt(payload)
        self.assertLess(prompt.index("[수집 출력]"), prompt.index("[포트 차단·자동화]"))
        self.assertIn("24.", prompt)

    def test_rule_numbers_continue(self):
        self.assertIn("23. ", ai.COLLECTED_PROMPT)
        for n in range(24, 30):
            self.assertIn(f"{n}. ", ai.AUTOMATION_PROMPT)


if __name__ == "__main__":
    unittest.main()
