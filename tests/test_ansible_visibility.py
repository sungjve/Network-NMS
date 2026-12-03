"""2026-12-03: Ansible command output in Grafana (record=collected), <po> placeholder, Ansible matrix panel."""
import importlib.util
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


summary, ec, dash = load("incident_summary"), load("evidence_collect"), load("grafana_dashboards")
CONFIG = yaml.safe_load((ROOT / "config/collect.yaml").read_text(encoding="utf-8"))
EVIDENCE = {"incident_id": "inc1", "devices": [
    {"device": "CC2", "os": "nxos", "collected_at": "2026-12-03T00:00:38+00:00", "status": "partial",
     "outputs": [{"command": "show clock", "output": "00:00:38 UTC", "truncated": False},
                 {"command": "show logging last 50", "output": "line\nline2", "truncated": True}],
     "errors": [{"command": "show lacp counters interface port-channel30", "error": "timeout"}]}]}


class CollectedRecordTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.evidence = Path(self.dir.name)
        (self.evidence / "inc1").mkdir()
        (self.evidence / "inc1" / "evidence.json").write_text(json.dumps(EVIDENCE), encoding="utf-8")

    def tearDown(self):
        self.dir.cleanup()

    def lines(self, done):
        streams, keys = [], []
        add = lambda labels, ts, line, key: (streams.append((labels, ts, line)), keys.append(key))
        summary.collected_lines(add, keys, {"job": "nms", "incident_id": "inc1"}, "inc1", self.evidence, done)
        return streams, keys

    def test_every_command_and_error_once(self):
        streams, keys = self.lines(set())
        self.assertEqual([s[2]["command"] for s in streams],
                         ["show clock", "show logging last 50", "show lacp counters interface port-channel30"])
        self.assertTrue(all(s[0]["record"] == "collected" and s[0]["device"] == "CC2" for s in streams))
        self.assertEqual(streams[0][2]["collected_kst"], "12-03 09:00:38")
        self.assertIn("잘림", streams[1][2]["output"])
        self.assertEqual(streams[2][2]["output"], "(수집 실패: timeout)")
        self.assertEqual(len({s[1] for s in streams}), 3)                  # distinct timestamps keep the order
        self.assertTrue(keys[-1][1].startswith("colfile:"))
        again, more = self.lines(set(keys))
        self.assertEqual((again, more), ([], []))                          # same file version: nothing new

    def test_missing_or_bad_file(self):
        self.assertEqual(self.lines(set())[0] != [], True)
        (self.evidence / "inc1" / "evidence.json").write_text("{bad", encoding="utf-8")
        self.assertEqual(self.lines(set()), ([], []))
        streams, keys = [], []
        summary.collected_lines(lambda *a: streams.append(a), keys, {}, "nope", self.evidence, set())
        self.assertEqual((streams, keys), ([], []))


class PortChannelPlaceholderTest(unittest.TestCase):
    def test_po_only_expands_to_port_channels(self):
        inc = {"kind": "port_channel_down", "targets": [{"device": "CC2", "interface": "port-channel30"},
                                                         {"device": "CC2", "interface": "Ethernet1/18"}]}
        got = ec.commands_for(inc, "CC2", "nxos", CONFIG)
        self.assertIn("show lacp counters interface port-channel30", got)
        self.assertNotIn("show lacp counters interface Ethernet1/18", got)
        member_only = {"kind": "port_channel_down", "targets": [{"device": "CC2", "interface": "Ethernet1/18"}]}
        self.assertFalse(any("lacp" in c for c in ec.commands_for(member_only, "CC2", "nxos", CONFIG)))

    def test_all_configured_commands_are_allowed(self):
        for kind, by_os in CONFIG["commands"]["kinds"].items():
            for cmds in by_os.values():
                for c in cmds:
                    ec.check_command(c.replace("<if>", "Ethernet1/1").replace("<po>", "port-channel1"))


class DashboardTest(unittest.TestCase):
    def test_output_panel_and_matrix(self):
        board = json.loads((dash.OUT_DIR / "nms-incidents.json").read_text(encoding="utf-8"))
        panels = [p for p in board["panels"]] + [q for p in board["panels"] for q in p.get("panels", [])]
        out = next(p for p in panels if p["title"] == "Ansible 진단 — 실행한 명령과 출력")
        self.assertIn('record="collected"', out["targets"][0]["expr"])
        self.assertIn('incident_id="$incident_id"', out["targets"][0]["expr"])
        # 2026-12-03: Loki guesses detected_level=error from words like "input error" in show output; the panel must not
        # show those commands as ERROR
        self.assertIn('label_format detected_level="unknown"', out["targets"][0]["expr"])
        # 2026-12-03: an identical line pushed twice (manual resend of 66546e31) is not merged by Loki; show it once
        self.assertEqual(out["options"]["dedupStrategy"], "exact")
        matrix = next(p for p in panels if p["title"].startswith("Ansible 장애별 대응표"))
        self.assertEqual(matrix["options"]["content"], dash.ansible_matrix())   # provisioning matches collect.yaml
        text = dash.ansible_matrix()
        self.assertIn("`show lacp counters interface <po>`", text)
        self.assertIn("BPDU Guard + 사용자 포트만 자동 복구", text)
        self.assertIn("running-config", text)
        for kind, name, _ in dash.ANSIBLE_ROWS:
            self.assertIn(f"| {name} |", text)


if __name__ == "__main__":
    unittest.main()
