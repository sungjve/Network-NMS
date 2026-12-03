"""Synthetic tests: GPT analysis worker (scripts/ai_analyze.py). Dry-run by default; fake OpenAI / Loki servers."""
import importlib.util
import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, spec


builder, builder_spec = load("incident_builder")
state, _ = load("incident_state")
sim, _ = load("simulate")
ai, ai_spec = load("ai_analyze")
notify, notify_spec = load("notify_discord")
INVENTORY_PATH = ROOT / "config/inventory.synthetic.csv"
INVENTORY = sim.load_inventory(INVENTORY_PATH)
TOPOLOGY = builder.load_topology(ROOT / "config/topology-links.csv")
DEVICES = builder.inventory(INVENTORY_PATH)
BASE = sim.parse_base_time("2026-11-17T08:00:00Z")
NOW = BASE
SECRET = "sk-test-SECRET-DO-NOT-LEAK-123"
SINGLE = [{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}}]
GOOD = {"confirmed_facts": ["CC1 Ethernet1/4 링크 down 로그 1건"],
        "cause_candidates": [{"cause": "CC1 Ethernet1/4 ↔ 상대 장비 1F1 e0/0 물리 링크 끊김", "confidence": "중간",
                              "basis": "CC1 링크 실패 로그 1건, 같은 묶음의 다른 멤버는 정상", "evidence": ["IF_DOWN_LINK_FAILURE"],
                              "undetermined": "케이블·광모듈·상대 포트 중 어느 쪽인지 미확정"}],
        "derived_events": [],
        "impact": "1F1은 남은 업링크 3개로 통신 유지(이중화 저하). 서비스 중단 근거 없음.",
        "caution": "토폴로지 연결 미검증",
        "missing_data": ["SNMP 근거 없음"],
        "first_actions": [{"device": "CC1", "action": "포트 상태와 down 사유 확인", "command": "show interface ethernet1/4"},
                          {"device": "1F1", "action": "상대 포트 상태 확인", "command": "show interfaces e0/0"},
                          {"device": "CC1", "action": "설정 모드(제안 아님)", "command": "configure terminal"}],
        "check_commands": [{"os": "NX-OS", "device": "CC1", "command": "show interface ethernet1/4", "purpose": "상태 확인"},
                           {"os": "NX-OS", "device": "CC1", "command": "show port-channel summary", "purpose": "멤버 상태"},
                           {"os": "IOS", "device": "1F1", "command": "show interfaces e0/0", "purpose": "상대 포트"}],
        "recovery_suggestions": [{"action": "상대 포트 상태 확인 후 케이블 점검", "changes_config": False, "note": "읽기 전용 확인 우선"}]}


class FakeServer:
    def __init__(self, replies=None):
        self.requests, self.replies = [], list(replies or [])
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                outer.requests.append((self.path, dict(self.headers), body))
                status, payload = outer.replies.pop(0) if outer.replies else (204, None)
                data = json.dumps(payload).encode() if payload is not None else b""
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()


def completion(content):
    return {"choices": [{"message": {"content": json.dumps(content, ensure_ascii=False) if not isinstance(content, str) else content}}],
            "usage": {"prompt_tokens": 1200, "completion_tokens": 300}, "model": "test-model-2026-01-01"}


class Pipe:
    def __init__(self, folder: Path, openai_url="", loki_url="", model="test-model", daily=50, max_chars=12000):
        self.folder = folder
        self.source, self.output = folder / "input.jsonl", folder / "result.jsonl"
        self.state = self.output.with_suffix(".sqlite")
        (folder / "n.csv").write_text("device,interface,vrf,process,neighbor,verified_at,source\n")
        self.config = folder / "ai.yaml"
        self.config.write_text(json.dumps({"model": model, "api_url": openai_url + "/v1/chat/completions" if openai_url else "",
                                           "timeout_sec": 5, "max_output_tokens": 1500, "daily_max_calls": daily,
                                           "max_payload_chars": max_chars, "max_log_lines": 40, "loki_push_url": loki_url}))
        self.dryrun = folder / "ai" / "dryrun"

    def build(self, events, eem=True, upto=None, settle=True):
        rows = sim.generate({"name": "t", "events": events, "expect": {"incidents": 0}, "options": {"eem": eem}},
                            INVENTORY, TOPOLOGY, BASE)
        if upto is not None:
            rows = [r for r in rows if builder.event_time(r) <= BASE + timedelta(seconds=upto)]
        self.source.write_text("".join(json.dumps(r) + "\n" for r in rows))
        subprocess.run([sys.executable, builder_spec.origin, "--input", str(self.source), "--output", str(self.output),
                        "--inventory", str(INVENTORY_PATH), "--neighbors", str(self.folder / "n.csv")],
                       check=True, capture_output=True)
        if settle:
            self.settle()

    def settle(self):
        """The builder ran just now; let the AI burst be quiet (detection AI_GROUP_GAP_SEC + 1 s ago, 2026-11-23)."""
        now = datetime.now(timezone.utc)
        with sqlite3.connect(self.state) as db:
            db.execute("UPDATE incident_state SET detected_at = ? WHERE ai_ready_at IS NULL",
                       ((now - timedelta(seconds=state.AI_GROUP_GAP_SEC + 1)).isoformat(),))
            state.reconcile(db, [json.loads(line) for line in self.output.read_text().splitlines() if line], now)

    def ai(self, *extra, key=SECRET, check=True):
        env = {"PATH": "/usr/bin:/bin", "OPENAI_API_KEY": key}
        done = subprocess.run([sys.executable, ai_spec.origin, "--state", str(self.state), "--incidents", str(self.output),
                               "--events", str(self.output.with_suffix(".events.jsonl")), "--inventory", str(INVENTORY_PATH),
                               "--config", str(self.config), "--dryrun-dir", str(self.dryrun), *extra],
                              capture_output=True, text=True, env=env)
        if check:
            assert done.returncode == 0, done.stdout + done.stderr
        return done

    def rows(self):
        with sqlite3.connect(self.state) as db:
            return state.rows(db)

    def results(self):
        with sqlite3.connect(self.state) as db:
            return [dict(zip([c[0] for c in cur.description], r)) for cur in [db.execute("SELECT * FROM ai_results ORDER BY id")]
                    for r in cur]


def incident_payload(events, eem=True, **kwargs):
    rows = sim.generate({"name": "t", "events": events, "expect": {"incidents": 0}, "options": {"eem": eem}}, INVENTORY, TOPOLOGY, BASE)
    incidents, _, evs, _ = builder.analyze(rows, DEVICES, {}, builder.eem_modes(INVENTORY_PATH), builder.diag_formats(INVENTORY_PATH), TOPOLOGY)
    return ai.build_payload(incidents[0], {e["event_id"]: e for e in evs}, {"max_payload_chars": 12000, "max_log_lines": 40, **kwargs},
                            synthetic=True)


class PayloadTest(unittest.TestCase):
    def test_payload_sections(self):
        payload = incident_payload(SINGLE)
        for key in ("incident", "targets", "logs", "eem_diagnostics", "snmp", "topology", "missing", "truncated"):
            self.assertIn(key, payload)
        self.assertTrue(payload["incident"]["synthetic"])
        self.assertTrue(any("IF_DOWN_LINK_FAILURE" in line["raw"] for line in payload["logs"]))
        self.assertIn("verified", payload["topology"]["links"][0])
        self.assertTrue(payload["topology"]["unverified_links_used"])
        self.assertTrue(any("SNMP" in m for m in payload["missing"]))

    def test_counter_suspect_values_are_withheld(self):
        incident = {"incident_id": "x", "kind": "redundancy_degraded", "status": "open", "time": "2026-11-17T08:00:00Z",
                    "device": "CC1", "interface": "Ethernet1/4", "targets": [], "evidence": [], "diagnostics": {},
                    "snmp_evidence": {"status": "partial", "source": "influx:network-snmp", "interfaces": [
                        {"device": "CC1", "ifName": "Ethernet1/4", "role": "target", "status": "partial",
                         "syslog_vs_snmp": "consistent", "counter_suspect": True, "counter_suspect_fields": ["ifHCInOctets"],
                         "counter_invalid": False, "bps": {"in_before": 9e12, "in_after": None, "out_before": 1.0, "out_after": 2.0},
                         "traffic_change": None, "errors": {"ifInErrors": "counter_suspect"}}]}}
        payload = ai.build_payload(incident, {}, {"max_payload_chars": 12000, "max_log_lines": 40}, synthetic=False)
        row = payload["snmp"]["interfaces"][0]
        self.assertTrue(row["counter_suspect"])
        self.assertNotIn("bps", row)  # untrusted counters: no numbers for the model to reason from
        self.assertTrue(any("counter_suspect" in m for m in payload["missing"]), payload["missing"])

    def test_size_cap_truncates_and_marks(self):
        events = [{"at": 0, "device_down": {"device": "CC1"}}]
        payload = incident_payload(events, max_payload_chars=5000, max_log_lines=200)
        self.assertLessEqual(len(json.dumps(payload, ensure_ascii=False)), 5000)
        self.assertIn("logs", payload["truncated"])
        self.assertNotIn("over_limit", payload["truncated"])
        roomy = incident_payload(events, max_payload_chars=8000, max_log_lines=200)
        self.assertLessEqual(len(json.dumps(roomy, ensure_ascii=False)), 8000)
        self.assertGreaterEqual(len(roomy["logs"]), 10)  # raw logs are cut last (topology / EEM detail first)
        self.assertIn("topology.links", roomy["truncated"])
        tiny = incident_payload(events, max_payload_chars=500)
        self.assertIn("over_limit", tiny["truncated"])  # essential parts are never dropped silently

    def test_system_prompt_principles(self):
        prompt = ai.SYSTEM_PROMPT
        for phrase in ("사실", "추정", "근거", "멤버", "verified=false", "unverified_format", "미검증", "counter_suspect", "읽기 전용"):
            self.assertIn(phrase, prompt)

    def test_schema_validation(self):
        self.assertEqual(ai.validate(GOOD), [])
        bad = dict(GOOD, cause_candidates=[dict(GOOD["cause_candidates"][0], confidence="확실")])
        self.assertTrue(ai.validate(bad))
        self.assertTrue(ai.validate({k: v for k, v in GOOD.items() if k != "impact"}))


class DryRunTest(unittest.TestCase):
    def test_dry_run_files_no_state_change_no_secret(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Pipe(Path(temp))
            p.build(SINGLE)
            before = p.rows()
            out = p.ai().stdout
            self.assertIn("mode=dry-run due=1 written=1", out)
            self.assertEqual(before, p.rows())
            files = sorted(p.dryrun.glob("*.json"))
            self.assertEqual(len(files), 1)
            saved = json.loads(files[0].read_text())
            self.assertEqual(set(saved), {"incident_id", "analysis_version", "model", "max_output_tokens", "system_prompt",
                                          "payload", "response_schema", "estimated_input_tokens", "written_at"})
            self.assertGreater(saved["estimated_input_tokens"], 100)
            text = "".join(f.read_text() for f in files) + out
            self.assertNotIn(SECRET, text)
            self.assertIn("mode=dry-run due=1 written=0", p.ai().stdout)  # same version written once

    def test_not_ready_incident_is_skipped(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Pipe(Path(temp))
            p.build(SINGLE, eem=False, upto=5, settle=False)  # marker device, diagnostics still pending -> AI not ready yet
            self.assertIsNone(p.rows()[0]["ai_ready_at"])
            self.assertIn("due=0", p.ai().stdout)


class CallTest(unittest.TestCase):
    def setUp(self):
        self.openai, self.loki = FakeServer(), FakeServer()
        self.temp = tempfile.TemporaryDirectory()
        self.p = Pipe(Path(self.temp.name), self.openai.url, self.loki.url + "/loki/api/v1/push")

    def tearDown(self):
        self.openai.close()
        self.loki.close()
        self.temp.cleanup()

    def test_successful_analysis_is_stored_logged_and_summarised(self):
        self.openai.replies = [(200, completion(GOOD))]
        self.p.build(SINGLE)
        out = self.p.ai("--call").stdout
        self.assertIn("mode=call analyzed=1 failed=0", out)
        path, headers, body = self.openai.requests[0]
        self.assertEqual(headers.get("Authorization"), f"Bearer {SECRET}")
        request = json.loads(body)
        self.assertEqual(request["response_format"]["type"], "json_schema")
        self.assertTrue(request["response_format"]["json_schema"]["strict"])
        self.assertNotIn(SECRET, json.dumps(request))
        row = self.p.rows()[0]
        self.assertEqual(row["ai_status"], "success")
        result = self.p.results()[0]
        self.assertEqual((result["status"], json.loads(result["result"])["impact"]), ("ok", GOOD["impact"]))
        self.assertNotIn(SECRET, json.dumps(self.p.results()))
        loki = json.loads(self.loki.requests[0][2])
        self.assertEqual(loki["streams"][0]["stream"]["source_kind"], "incident_summary")
        self.assertNotIn(SECRET, self.loki.requests[0][2].decode())
        with sqlite3.connect(self.p.state) as db:
            summary = notify.ai_summary(db, row)
        self.assertIn("상대 장비 1F1", summary)
        self.assertIn("`show interface ethernet1/4`", summary)
        self.assertNotIn("configure terminal", summary)  # only read-only commands are shown
        self.assertEqual(state.notify_due(row), "detected")

    def test_reasoning_effort_and_answering_model_recorded(self):
        config = json.loads(self.p.config.read_text())
        config["reasoning_effort"] = "low"
        self.p.config.write_text(json.dumps(config))
        self.openai.replies = [(200, completion(GOOD))]
        self.p.build(SINGLE)
        self.p.ai("--call")
        request = json.loads(self.openai.requests[0][2])
        self.assertEqual(request["reasoning_effort"], "low")
        usage = json.loads(self.p.results()[0]["usage"])
        self.assertEqual(usage["model"], "test-model-2026-01-01")
        self.assertEqual(usage["prompt_tokens"], 1200)

    def test_reasoning_effort_omitted_by_default(self):
        self.openai.replies = [(200, completion(GOOD))]
        self.p.build(SINGLE)
        self.p.ai("--call")
        self.assertNotIn("reasoning_effort", json.loads(self.openai.requests[0][2]))

    def test_failure_marks_discord_text_and_keeps_notifications(self):
        self.openai.replies = [(500, {"error": "x"})] * 3 + [(200, completion("not json"))]
        self.p.build(SINGLE)
        now = datetime.now(timezone.utc)
        for _ in range(3):  # three failed attempts (retry waits are skipped by rewinding next_retry_at)
            self.p.ai("--call")
            with sqlite3.connect(self.p.state) as db:
                db.execute("UPDATE incident_state SET ai_next_retry_at = NULL")
        row = self.p.rows()[0]
        self.assertEqual(row["ai_status"], "failed")
        with sqlite3.connect(self.p.state) as db:
            self.assertEqual(notify.ai_summary(db, row), "AI 분석 실패 — 기본 정보로 판단")
        self.assertEqual(state.notify_due(row), "detected")  # detection still goes out
        self.assertNotIn(SECRET, json.dumps(self.p.results()))

    def test_invalid_json_counts_as_failure(self):
        self.openai.replies = [(200, completion({"impact": "x"}))]
        self.p.build(SINGLE)
        self.assertIn("failed=1", self.p.ai("--call").stdout)
        self.assertEqual(self.p.results()[0]["status"], "invalid")

    def test_daily_cap(self):
        self.p = Pipe(Path(self.temp.name), self.openai.url, "", daily=0)
        self.p.build(SINGLE)
        out = self.p.ai("--call").stdout
        self.assertIn("daily_cap_reached", out)
        self.assertEqual(self.openai.requests, [])
        self.assertEqual(self.p.rows()[0]["ai_status"], "pending")

    def test_daily_cap_shows_limit_text_in_discord_and_retries_next_day(self):
        self.p = Pipe(Path(self.temp.name), self.openai.url, "", daily=0)
        self.p.build(SINGLE)
        out = self.p.ai("--call").stdout
        self.assertIn("daily_cap_reached", out)
        self.assertIn("deferred=1", out)
        self.assertEqual(self.openai.requests, [])
        row = self.p.rows()[0]
        self.assertEqual((row["ai_status"], row["ai_attempts"], row["ai_last_error"]), ("pending", 0, "daily_cap"))
        retry = datetime.fromisoformat(row["ai_next_retry_at"]).astimezone(ai.SEOUL)
        self.assertEqual((retry.hour, retry.minute), (0, 0))  # next KST midnight
        self.assertGreater(retry, datetime.now(timezone.utc))
        with sqlite3.connect(self.p.state) as db:
            self.assertEqual(notify.ai_summary(db, row), "오늘 AI 분석 한도 초과 — 기본 정보로 판단")
        # the message is edited once for the cap, not again on every run
        self.assertEqual(state.notify_due(row | {"notified_state": "detected", "notified_hash": row["notify_hash"],
                                                 "notified_ai_status": None}), "updated")
        capped_sent = row | {"notified_state": "updated", "notified_hash": row["notify_hash"], "notified_ai_status": "capped",
                             "notified_ai_version": row["analysis_version"]}
        self.assertIsNone(state.notify_due(capped_sent))
        self.assertFalse(state.ai_due(row, datetime.now(timezone.utc)))
        self.assertTrue(state.ai_due(row, retry + timedelta(seconds=1)))
        second = self.p.ai("--call").stdout  # same day: nothing due, no second deferral
        self.assertIn("due=0", second)

    def test_daily_cap_text_reaches_the_discord_request(self):
        self.p = Pipe(Path(self.temp.name), self.openai.url, "", daily=0)
        self.p.build(SINGLE)
        self.p.ai("--call")
        ledger = Path(self.temp.name) / "notify-ledger.jsonl"
        config = Path(self.temp.name) / "notify.yaml"  # not the production file: its start_after depends on the date
        config.write_text("grafana_url: ''\n")
        done = subprocess.run([sys.executable, str(ROOT / "scripts/notify_discord.py"), "--state", str(self.p.state),
                               "--config", str(config),
                               "--incidents", str(self.p.output), "--inventory", str(INVENTORY_PATH), "--ledger", str(ledger)],
                              capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "DISCORD_WEBHOOK": ""})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        entry = json.loads(ledger.read_text().splitlines()[-1])
        fields = {f["name"]: f["value"] for f in entry["payload"]["embeds"][0]["fields"]}
        self.assertEqual(fields["AI 분석"], "오늘 AI 분석 한도 초과 — 기본 정보로 판단")
        self.assertNotIn("AI 분석은 추정", entry["payload"]["embeds"][0]["footer"]["text"])

    def test_capped_then_success_edits_again(self):
        row = {"lifecycle": "active", "status": "open", "notified_state": "updated", "notify_hash": "n", "notified_hash": "n",
               "analysis_version": 1, "notified_ai_version": 1, "notified_ai_status": "capped", "ai_status": "success",
               "ai_last_error": None}
        self.assertEqual(state.notify_due(row), "updated")

    def test_refuses_without_model_or_key(self):
        self.p.build(SINGLE)
        no_key = self.p.ai("--call", key="", check=False)
        self.assertNotEqual(no_key.returncode, 0)
        self.assertIn("OPENAI_API_KEY", no_key.stdout + no_key.stderr)
        (Path(self.temp.name) / "m").mkdir(exist_ok=True)
        p2 = Pipe(Path(self.temp.name) / "m", self.openai.url, "", model="")
        p2.build(SINGLE)
        no_model = p2.ai("--call", check=False)
        self.assertNotEqual(no_model.returncode, 0)
        self.assertIn("model", no_model.stdout + no_model.stderr)
        self.assertEqual(self.openai.requests, [])

    def test_loki_failure_is_not_fatal(self):
        self.p = Pipe(Path(self.temp.name), self.openai.url, "http://127.0.0.1:9/loki/api/v1/push")
        self.openai.replies = [(200, completion(GOOD))]
        self.p.build(SINGLE)
        out = self.p.ai("--call").stdout
        self.assertIn("analyzed=1", out)
        self.assertIn("loki_failed=1", out)


class UnitFileTest(unittest.TestCase):
    def test_ai_unit_calls_and_is_started_after_builder(self):
        unit = (ROOT / "config/systemd/network-nms-ai.service").read_text()
        exec_line = next(l for l in unit.splitlines() if l.startswith("ExecStart="))
        self.assertIn("ai_analyze.py", exec_line)
        self.assertIn("--call", exec_line)  # real calls turned on by the user 2026-11-19 (after the synthetic trials)
        self.assertIn("LogLevelMax=notice", unit)
        builder_unit = (ROOT / "config/systemd/network-nms-incident.service").read_text()
        self.assertIn("ExecStartPost=-/usr/bin/systemctl start --no-block network-nms-ai.service", builder_unit)
        self.assertNotIn("sk-", (ROOT / "config/ai.yaml").read_text())


class TrialFixTest(unittest.TestCase):
    """Fixes from the 2026-11-19 real-call trial: timeout, answer length, one command per item, impact in Discord."""

    def test_prompt_limits_answer_length_and_one_command_per_item(self):
        prompt = ai.SYSTEM_PROMPT
        for phrase in ("confirmed_facts 8개 이하", "cause_candidates 2개 이하", "check_commands 6개 이하", "명령 하나만"):
            self.assertIn(phrase, prompt)

    def test_timeout_fits_large_incidents(self):
        config = ai.load_config(ROOT / "config/ai.yaml")
        self.assertGreaterEqual(float(config["timeout_sec"]), 90)
        unit = (ROOT / "config/systemd/network-nms-ai.service").read_text()
        timeout = int(next(l for l in unit.splitlines() if l.startswith("TimeoutStartSec=")).split("=")[1])
        self.assertGreaterEqual(timeout, float(config["timeout_sec"]) * int(config["max_per_run"]) + 30)

    def summary_for(self, result):
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE ai_results (id INTEGER PRIMARY KEY, analysis_hash TEXT, status TEXT, result TEXT)")
        db.execute("INSERT INTO ai_results (analysis_hash, status, result) VALUES ('h', 'ok', ?)", (json.dumps(result, ensure_ascii=False),))
        return notify.ai_summary(db, {"ai_status": "success", "analyzed_hash": "h"})

    def test_chained_commands_are_split_in_discord(self):
        result = dict(GOOD, first_actions=[
            {"device": "CC1", "action": "포트 확인", "command": "show interface ethernet1/4 status ; show interface ethernet1/5 status ; configure terminal"},
            {"device": "CC2", "action": "묶음 확인", "command": "show port-channel summary\nshow vpc brief"}])
        text = self.summary_for(result)
        self.assertIn("CC1: 포트 확인 `show interface ethernet1/4 status` `show interface ethernet1/5 status`", text)
        self.assertIn("CC2: 묶음 확인 `show port-channel summary` `show vpc brief`", text)
        self.assertNotIn(";", text)
        self.assertNotIn("configure", text)
        self.assertNotIn("…", text)

    def test_impact_is_shown_with_causes(self):
        text = self.summary_for(GOOD)
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith("원인: "))
        self.assertIn("영향: " + GOOD["impact"], text)
        self.assertLessEqual(len(text), notify.FIELD_VALUE_MAX)
        self.assertTrue(lines[-1].startswith("먼저 할 일: 1) "))


EXPECT = json.loads((ROOT / "tests/ai_expectations.json").read_text(encoding="utf-8"))


def scenario_payload(name):
    import yaml
    spec = yaml.safe_load((ROOT / f"scenarios/{name}.yaml").read_text(encoding="utf-8"))
    rows = sim.generate(spec, INVENTORY, TOPOLOGY, BASE)
    incidents, _, evs, _ = builder.analyze(rows, DEVICES, {}, builder.eem_modes(INVENTORY_PATH), builder.diag_formats(INVENTORY_PATH), TOPOLOGY)
    return ai.build_payload(incidents[0], {e["event_id"]: e for e in evs}, {"max_payload_chars": 12000, "max_log_lines": 40},
                            synthetic=True, inventory=ai.inventory_rows(INVENTORY_PATH))


def answer(**overrides):
    base = {"confirmed_facts": [], "cause_candidates": [], "derived_events": [], "impact": "", "caution": "토폴로지 연결 미검증",
            "missing_data": [], "first_actions": [], "check_commands": [], "recovery_suggestions": []}
    return base | overrides


def cause(text, confidence, basis="", undetermined=""):
    return {"cause": text, "confidence": confidence, "basis": basis, "evidence": [], "undetermined": undetermined}


# What the operator should read for each scenario (hand-written reference answers) ...
EXPECTED_ANSWERS = {
    "cc1_total_down": answer(
        cause_candidates=[cause("CC1 장비 단위 장애", "높음", "CC1 링크 19/19 동시 Down, 이웃 11대가 모두 CC1 쪽 링크를 잃음",
                                "세부 원인(재부팅·전원·크래시)은 미확정")],
        derived_events=[{"event": "CC2 port-channel1(vPC peer-link) Down", "explained_by": "CC1 장애로 peer-link 상대가 사라짐"}],
        impact="Access 6대와 서버 스위치 2대는 CC2 경로로 통신 유지(이중화 저하). vPC는 CC2 단독 운영 중이며 단일 장애점 상태다.",
        first_actions=[{"device": "CC1", "action": "PNET 콘솔에서 전원·부팅 상태 확인", "command": ""},
                       {"device": "CC2", "action": "vPC 단독 운영 상태 확인", "command": "show vpc brief"},
                       {"device": "1F1", "action": "업링크 묶음 상태 확인", "command": "show etherchannel summary"}],
        check_commands=[{"os": "NX-OS", "device": "CC2", "command": "show vpc peer-keepalive", "purpose": "keepalive 확인"}]),
    "cc1_e1_4_single": answer(
        cause_candidates=[cause("CC1 Ethernet1/4 물리 링크 장애", "중간", "CC1 링크 실패 로그 1건, 다른 멤버 정상",
                                "케이블·광모듈·상대 포트 중 어느 쪽인지 미확정")],
        impact="1F1은 남은 업링크 3개로 통신 유지(이중화 저하). 서비스 영향 없음.",
        first_actions=[{"device": "CC1", "action": "포트 down 사유 확인", "command": "show interface ethernet1/4"},
                       {"device": "1F1", "action": "상대 포트 확인", "command": "show interfaces e0/0"}]),
    "1f1_uplinks_all_down": answer(
        cause_candidates=[cause("1F1 장비 단위 장애", "높음", "1F1 업링크 4/4 동시 Down, CC1·CC2 모두 1F1 쪽 링크를 잃음",
                                "세부 원인(재부팅·전원·크래시)은 미확정")],
        derived_events=[{"event": "CC1·CC2 port-channel11 Down", "explained_by": "1F1 쪽 멤버가 모두 사라진 결과"}],
        impact="1F1 아래 단말은 통신 단절. 다른 Access는 영향 없음.",
        first_actions=[{"device": "1F1", "action": "PNET 콘솔에서 전원·부팅 상태 확인", "command": ""},
                       {"device": "CC1", "action": "Po11 멤버 상태 확인", "command": "show port-channel summary"}]),
}
# ... and the kind of answer the 2026-11-19 trial produced (too cautious, consequences as causes, field names).
WEAK_ANSWERS = {
    "cc1_total_down": answer(
        cause_candidates=[cause("CC1 장비 또는 CC1 측 다수 링크 장애 후보(추정)", "낮음"),
                          cause("vPC peer-link 또는 CC1/CC2 간 연동 경로 장애", "낮음"), cause("케이블", "낮음")],
        impact="미검증 토폴로지 기준 Po11~Po14는 members_total 4개 중 2개 down인 redundancy_degraded 상태로 보인다. 단절 가능성이 있다.",
        first_actions=[{"device": "CC1", "action": "uptime 확인", "command": "show system uptime"}]),
    "cc1_e1_4_single": answer(
        cause_candidates=[cause("CC1 장비 단위 장애(추정)", "높음")],
        impact="Po11 전체 장애로 1F1 통신 단절 가능성이 있다."),
    "1f1_uplinks_all_down": answer(
        cause_candidates=[cause("Po11 번들의 전체 멤버 비운영에 따른 port-channel11 down", "중간"), cause("1F1 장비 장애 후보", "낮음")],
        impact="access_uplink 멤버 4개 중 4개 down",
        first_actions=[{"device": "1F1", "action": "인터페이스 확인", "command": "show port-channel summary"}]),
}


class JudgmentTest(unittest.TestCase):
    """2026-11-19 operator feedback: confidence criteria, cause vs. consequence, operator language, runnable commands."""

    def test_prompt_states_the_criteria(self):
        prompt = ai.SYSTEM_PROMPT
        for phrase in ("확정: 직접 증거", "독립된 근거 여러 개", "출처가 하나뿐", "시간이 맞는 것 외에는", "derived_events",
                       "가장 유력한 원인 1개", "운영자 언어", "단일 장애점", "콘솔/PNET", "살아 있는 이웃", "show etherchannel summary",
                       "show vpc peer-keepalive", "단정형", "caution에 한 번만", "꼬리말"):
            self.assertIn(phrase, prompt)
        self.assertEqual(ai.RESPONSE_SCHEMA["properties"]["cause_candidates"]["items"]["properties"]["confidence"]["enum"],
                         ["확정", "높음", "중간", "낮음"])

    def test_payload_gives_device_os_role_and_lost_links(self):
        devices = {d["device"]: d for d in scenario_payload("cc1_total_down")["devices"]}
        self.assertTrue(devices["CC1"]["failure_candidate"])
        self.assertFalse(devices["CC1"]["reporting"])
        self.assertEqual((devices["CC1"]["os"], devices["CC1"]["role"]), ("NX-OS", "core"))
        self.assertEqual((devices["1F1"]["os"], devices["1F1"]["role"]), ("IOS", "access"))
        self.assertTrue(devices["CC2"]["reporting"])
        losing = [name for name, d in devices.items() if d.get("lost_links_toward", {}).get("CC1")]
        self.assertGreaterEqual(len(losing), 8)  # many independent neighbors lost links toward CC1
        single = {d["device"]: d for d in scenario_payload("cc1_e1_4_single")["devices"]}
        self.assertTrue(single["CC1"]["reporting"])
        self.assertFalse(any(d["failure_candidate"] for d in single.values()))

    def test_expected_answers_meet_expectations(self):
        for name, result in EXPECTED_ANSWERS.items():
            with self.subTest(name):
                self.assertEqual(ai.validate(result), [])
                self.assertEqual(ai.judge_problems(result, EXPECT[name], scenario_payload(name)), [])

    def test_trial_style_answers_are_flagged(self):
        expected_flags = {"cc1_total_down": ("확신 낮음", "내부 필드명", "'추정' 반복", "모호한 표현", "원인 후보 3개", "결과 이벤트",
                                             "peer-link", "콘솔 확인이 아님", "장애 후보 CC1에서 명령"),
                          "cc1_e1_4_single": ("확신 높음", "장비 단위", "영향에 '단절'"),
                          "1f1_uplinks_all_down": ("주 원인에 '1F1' 없음", "port-channel11", "내부 필드명", "IOS에 NX-OS 문법")}
        for name, result in WEAK_ANSWERS.items():
            with self.subTest(name):
                problems = " | ".join(ai.judge_problems(result, EXPECT[name], scenario_payload(name)))
                for flag in expected_flags[name]:
                    self.assertIn(flag, problems)

    def test_confirmed_needs_direct_evidence(self):
        payload = scenario_payload("cc1_total_down")
        result = EXPECTED_ANSWERS["cc1_total_down"] | {"cause_candidates": [cause("CC1 재부팅", "확정")]}
        fixed = ai.enforce(result, payload)
        self.assertEqual(fixed["cause_candidates"][0]["confidence"], "높음")
        self.assertEqual(fixed["cause_candidates"][0]["undetermined"], "")  # the note is not shown to operators
        self.assertIn("직접 증거", fixed["adjustments"][0])
        payload["logs"].append({"raw": "%SYSMGR-2-SERVICE_CRASHED: Service restart", "device": "CC1"})
        self.assertEqual(ai.enforce(result, payload)["cause_candidates"][0]["confidence"], "확정")
        many = result | {"cause_candidates": [cause(str(i), "낮음") for i in range(4)], "first_actions": [{}] * 5}
        trimmed = ai.enforce(many, payload)
        self.assertEqual((len(trimmed["cause_candidates"]), len(trimmed["first_actions"])), (2, 3))

    def test_prompt_separates_event_from_cause(self):
        for phrase in ("사건 자체를 증명할 뿐 원인", "장비 한 대의 로그만", "운영자에게 중요한 순서", "40자 이내", "80자 이내"):
            self.assertIn(phrase, ai.SYSTEM_PROMPT)

    def test_negated_sentence_is_not_a_violation(self):
        expect = {"impact_not_contains": ["단절"]}
        ok = answer(impact="1F1은 남은 업링크 3개로 통신 유지(이중화 저하). 전체 업링크 단절은 확인되지 않았다.")
        bad = answer(impact="1F1 하단 통신이 단절됐다.")
        self.assertEqual(ai.judge_problems(ok, expect), [])
        self.assertTrue(ai.judge_problems(bad, expect))

    def summary(self, result):
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE ai_results (id INTEGER PRIMARY KEY, analysis_hash TEXT, status TEXT, result TEXT)")
        db.execute("INSERT INTO ai_results (analysis_hash, status, result) VALUES ('h', 'ok', ?)", (json.dumps(result, ensure_ascii=False),))
        return notify.ai_summary(db, {"ai_status": "success", "analyzed_hash": "h"})

    def test_discord_field_format(self):
        text = self.summary(EXPECTED_ANSWERS["cc1_total_down"])
        lines = text.splitlines()
        self.assertEqual(lines[0], "원인: CC1 장비 단위 장애 (확신 높음) — CC1 링크 19/19 동시 Down, 이웃 11대가 모두 CC1 쪽 링크를 잃음")
        self.assertIn("미확정: 세부 원인(재부팅·전원·크래시)은 미확정", lines[1])
        self.assertTrue(any(l.startswith("영향: Access 6대") for l in lines))
        self.assertIn("CC2 port-channel1(vPC peer-link) Down ← CC1 장애로", text)
        self.assertIn("먼저 할 일: 1) CC1: PNET 콘솔에서 전원·부팅 상태 확인 2) CC2: vPC 단독 운영 상태 확인 `show vpc brief` "
                      "3) 1F1: 업링크 묶음 상태 확인 `show etherchannel summary`", text)
        self.assertNotIn("추정", text)
        self.assertNotIn("미검증", text)  # the warning lives in the 주의 field only

    def test_footer_and_warning_appear_once(self):
        import yaml
        spec = yaml.safe_load((ROOT / "scenarios/cc1_total_down.yaml").read_text(encoding="utf-8"))
        incidents = builder.analyze(sim.generate(spec, INVENTORY, TOPOLOGY, BASE), DEVICES, {}, None, None, TOPOLOGY)[0]
        row = {"incident_id": "x", "analysis_version": 1}
        with_ai = notify.build_payload(row, incidents[0], "updated", {}, True, NOW, ai_value=self.summary(EXPECTED_ANSWERS["cc1_total_down"]))
        embed = with_ai["embeds"][0]
        whole = json.dumps(embed, ensure_ascii=False)
        self.assertEqual(whole.count(notify.AI_FOOTER), 1)
        self.assertIn(notify.AI_FOOTER, embed["footer"]["text"])
        self.assertEqual(whole.count("미검증"), 1)
        self.assertNotIn("verified=false", whole)
        waiting = notify.build_payload(row, incidents[0], "detected", {}, True, NOW, ai_value="분석 대기")
        self.assertNotIn(notify.AI_FOOTER, waiting["embeds"][0]["footer"]["text"])


if __name__ == "__main__":
    unittest.main()
