"""Synthetic tests: Discord notification worker (scripts/notify_discord.py), dry-run by default.

A local HTTP server stands in for the Discord webhook; nothing is sent to Discord.
"""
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
notify, notify_spec = load("notify_discord")
INVENTORY_PATH = ROOT / "config/inventory.synthetic.csv"
INVENTORY = sim.load_inventory(INVENTORY_PATH)
TOPOLOGY = builder.load_topology(ROOT / "config/topology-links.csv")
BASE = sim.parse_base_time("2026-11-17T08:00:00Z")
NOW = datetime(2026, 11, 17, 8, 1, 0, tzinfo=timezone.utc)


class FakeDiscord:
    """Records requests; answers from a queue of (status, body, headers), default 200 with a new id."""

    def __init__(self):
        self.requests, self.replies, self.counter = [], [], 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _reply(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                outer.requests.append((self.command, self.path, body))
                status, payload, headers = outer.replies.pop(0) if outer.replies else (200, None, {})
                if payload is None:
                    outer.counter += 1
                    payload = {"id": f"msg{outer.counter}"}
                data = json.dumps(payload).encode()
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_POST = do_PATCH = _reply

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/api/webhooks/123/secret-token-xyz"

    def close(self):
        self.server.shutdown()


class Pipeline:
    """Synthetic builder run + worker run on separate temp paths (never production)."""

    def __init__(self, folder: Path, grafana_url="http://grafana.example:3000"):
        self.folder = folder
        self.source, self.output = folder / "input.jsonl", folder / "result.jsonl"
        (folder / "n.csv").write_text("device,interface,vrf,process,neighbor,verified_at,source\n")
        self.source.write_text("")
        self.config = folder / "notify.yaml"
        self.config.write_text(f"grafana_url: {json.dumps(grafana_url)}\nloki_datasource_uid: network-loki\n"
                               "max_per_run: 5\nusername: Network_NMS\n")
        self.ledger = folder / "notify" / "dry-run.jsonl"

    def records(self, events, upto=None):
        rows = sim.generate({"name": "t", "events": events, "expect": {"incidents": 0}}, INVENTORY, TOPOLOGY, BASE)
        if upto is not None:
            rows = [r for r in rows if builder.event_time(r) <= BASE + timedelta(seconds=upto)]
        self.source.write_text("".join(json.dumps(r) + "\n" for r in rows))

    def build(self):
        subprocess.run([sys.executable, builder_spec.origin, "--input", str(self.source), "--output", str(self.output),
                        "--inventory", str(INVENTORY_PATH), "--neighbors", str(self.folder / "n.csv")],
                       check=True, capture_output=True)

    def notify(self, *extra, webhook=None, check=True, allow_synthetic=True):
        # DISCORD_WEBHOOK is always set (possibly empty) so the worker never falls back to the repository .env.
        env = {"PATH": "/usr/bin:/bin", "DISCORD_WEBHOOK": webhook or ""}
        if "--send" in extra and allow_synthetic:
            extra = (*extra, "--allow-synthetic-send")
        done = subprocess.run([sys.executable, notify_spec.origin, "--state", str(self.output.with_suffix(".sqlite")),
                               "--incidents", str(self.output), "--inventory", str(INVENTORY_PATH),
                               "--config", str(self.config), "--ledger", str(self.ledger), *extra],
                              capture_output=True, text=True, env=env)
        if check:
            assert done.returncode == 0, done.stdout + done.stderr
        return done

    def rows(self):
        with sqlite3.connect(self.output.with_suffix(".sqlite")) as db:
            return state.rows(db)


SINGLE = [{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}}]
SINGLE_RECOVER = SINGLE + [{"at": 30, "port_up": {"device": "CC1", "port": "E1/4"}}]


class DryRunTest(unittest.TestCase):
    def test_dry_run_sends_nothing_and_keeps_state(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Pipeline(Path(temp))
            p.records(SINGLE)
            p.build()
            before = p.rows()
            out = p.notify(webhook="http://127.0.0.1:9/api/webhooks/1/should-not-be-used").stdout
            self.assertIn("mode=dry-run would_send=1", out)
            self.assertNotIn("should-not-be-used", out)
            self.assertEqual(before, p.rows())  # state untouched
            entries = [json.loads(l) for l in p.ledger.read_text().splitlines()]
            self.assertEqual([(e["state"], e["method"]) for e in entries], [("detected", "POST")])
            self.assertEqual(entries[0]["payload"]["allowed_mentions"], {"parse": []})
            p.notify()
            self.assertEqual(len(p.ledger.read_text().splitlines()), 1)  # same notification logged once


class PayloadTest(unittest.TestCase):
    def incident_and_row(self, events, upto=None):
        rows = sim.generate({"name": "t", "events": events, "expect": {"incidents": 0}}, INVENTORY, TOPOLOGY, BASE)
        if upto is not None:
            rows = [r for r in rows if builder.event_time(r) <= BASE + timedelta(seconds=upto)]
        incidents = builder.analyze(rows, builder.inventory(INVENTORY_PATH), {}, None, None, TOPOLOGY)[0]
        db = sqlite3.connect(":memory:")
        state.ensure_schema(db)
        state.reconcile(db, incidents, NOW)
        return incidents[0], state.rows(db)[0]

    def payload(self, incident, row, notify_state, config=None, synthetic=True):
        config = config or {"grafana_url": "http://grafana.example:3000", "loki_datasource_uid": "network-loki",
                            "username": "Network_NMS"}
        return notify.build_payload(row, incident, notify_state, config, synthetic, NOW)

    def test_mentions_blocked_and_synthetic_prefix(self):
        incident, row = self.incident_and_row(SINGLE)
        payload = self.payload(incident, row, "detected")
        self.assertEqual(payload["allowed_mentions"], {"parse": []})
        self.assertTrue(payload["embeds"][0]["title"].startswith("[SYNTHETIC] "))
        self.assertFalse(self.payload(incident, row, "detected", synthetic=False)["embeds"][0]["title"].startswith("["))

    def test_colors(self):
        degraded, row = self.incident_and_row(SINGLE)  # one member of Po11 -> redundancy_degraded
        self.assertEqual(degraded["kind"], "redundancy_degraded")
        self.assertEqual(self.payload(degraded, row, "detected")["embeds"][0]["color"], notify.COLORS["orange"])
        down, row2 = self.incident_and_row([{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}},
                                            {"at": 0, "port_down": {"device": "CC1", "port": "E1/5"}},
                                            {"at": 0, "port_down": {"device": "CC2", "port": "E1/4"}},
                                            {"at": 0, "port_down": {"device": "CC2", "port": "E1/5"}}])
        self.assertNotEqual(down["kind"], "redundancy_degraded")
        self.assertEqual(self.payload(down, row2, "detected")["embeds"][0]["color"], notify.COLORS["red"])
        self.assertEqual(self.payload(down, row2, "partial_recovery")["embeds"][0]["color"], notify.COLORS["yellow"])
        self.assertEqual(self.payload(down, row2, "recovered")["embeds"][0]["color"], notify.COLORS["green"])
        for gray in ("merged", "reclassified"):
            self.assertEqual(self.payload(down, row2, gray)["embeds"][0]["color"], notify.COLORS["gray"])

    def test_device_candidate_title_names_the_candidate(self):
        incident, row = self.incident_and_row([{"at": 0, "device_down": {"device": "CC1"}}])
        self.assertEqual(incident["kind"], "device_failure_candidate")
        title = self.payload(incident, row, "detected")["embeds"][0]["title"]
        self.assertEqual(title, "[SYNTHETIC] 감지: 장비 장애 후보 — CC1 (미확정)")

    def test_grafana_link_includes_candidate_and_valid_logql(self):
        incident, row = self.incident_and_row([{"at": 0, "device_down": {"device": "CC1"}}])
        link = next(f["value"] for f in self.payload(incident, row, "detected")["embeds"][0]["fields"] if f["name"] == "Grafana")
        expr = json.loads(notify.unquote(link.split("panes=")[1].split("&")[0]))["a"]["queries"][0]["expr"]
        self.assertIn("CC1", expr.split('"')[1].split("|"))
        self.assertEqual(notify.logql_device_selector(["n9k-1", "SW.13"]), '{device=~"n9k-1|SW\\\\.13"}')

    def test_grafana_link_and_omission(self):
        incident, row = self.incident_and_row(SINGLE)
        fields = {f["name"]: f["value"] for f in self.payload(incident, row, "detected")["embeds"][0]["fields"]}
        link = fields["Grafana"]
        self.assertIn("http://grafana.example:3000/explore?", link)
        start_ms = int((BASE - timedelta(minutes=5)).timestamp() * 1000)
        decoded = json.loads(notify.unquote(link.split("panes=")[1].split("&")[0].strip(")>")))
        pane = decoded["a"]
        self.assertEqual((pane["range"]["from"], pane["range"]["to"]), (str(start_ms), "now"))
        self.assertIn('device=~"CC1"', pane["queries"][0]["expr"])
        self.assertEqual(pane["datasource"], "network-loki")
        empty = self.payload(incident, row, "detected", {"grafana_url": "", "loki_datasource_uid": "network-loki"})
        self.assertNotIn("Grafana", {f["name"] for f in empty["embeds"][0]["fields"]})

    def test_grafana_link_opens_incident_dashboard(self):
        incident, row = self.incident_and_row(SINGLE)
        config = {"grafana_url": "http://grafana.example:3000", "loki_datasource_uid": "network-loki",
                  "incident_dashboard_uid": "nms-incidents"}
        fields = {f["name"]: f["value"] for f in self.payload(incident, row, "detected", config)["embeds"][0]["fields"]}
        self.assertTrue(fields["Grafana"].startswith("[사건 이력 대시보드 열기](http://grafana.example:3000/d/nms-incidents/?"))
        query = notify.parse_qs(fields["Grafana"].split("?", 1)[1].rstrip(")"))
        self.assertEqual(query["var-incident_id"], [incident["incident_id"]])
        self.assertEqual(query["var-environment"], ["synthetic"])  # synthetic inventory
        self.assertEqual(query["from"], [str(int((BASE - timedelta(minutes=5)).timestamp() * 1000))])
        self.assertEqual(query["to"], ["now"])

    def test_many_targets_are_truncated_within_limits(self):
        events = [{"at": 0, "device_down": {"device": "CC1"}}]
        incident, row = self.incident_and_row(events)
        incident = dict(incident, targets=incident["targets"] * 6)  # > 100 targets
        embed = self.payload(incident, row, "detected")["embeds"][0]
        targets = next(f for f in embed["fields"] if f["name"] == "영향 대상")
        self.assertLessEqual(len(targets["value"]), 1024)
        self.assertRegex(targets["value"], r"외 \d+개")
        total = len(embed["title"]) + len(embed.get("description", "")) + sum(
            len(f["name"]) + len(f["value"]) for f in embed["fields"]) + len(embed["footer"]["text"])
        self.assertLessEqual(total, 6000)
        self.assertLessEqual(len(embed["fields"]), 25)
        self.assertTrue(all(len(f["value"]) <= 1024 and len(f["name"]) <= 256 for f in embed["fields"]))


class SendTest(unittest.TestCase):
    def setUp(self):
        self.discord = FakeDiscord()
        self.temp = tempfile.TemporaryDirectory()
        self.p = Pipeline(Path(self.temp.name))

    def tearDown(self):
        self.discord.close()
        self.temp.cleanup()

    def test_create_then_edit_same_message(self):
        self.p.records(SINGLE_RECOVER, upto=5)
        self.p.build()
        out = self.p.notify("--send", webhook=self.discord.url).stdout
        self.assertIn("mode=send sent=1 failed=0", out)
        self.assertNotIn("secret-token-xyz", out)
        self.p.records(SINGLE_RECOVER)
        self.p.build()
        self.p.notify("--send", webhook=self.discord.url)
        (m1, path1, body1), (m2, path2, body2) = self.discord.requests
        self.assertEqual((m1, m2), ("POST", "PATCH"))
        self.assertTrue(path1.endswith("?wait=true"))
        self.assertTrue(path2.endswith("/messages/msg1"))
        for body in (body1, body2):
            self.assertEqual(body["allowed_mentions"], {"parse": []})
        self.assertEqual(body2["embeds"][0]["color"], notify.COLORS["green"])
        row = self.p.rows()[0]
        self.assertEqual((row["notified_state"], row["discord_message_id"]), ("recovered", "msg1"))
        self.assertEqual(self.p.notify("--send", webhook=self.discord.url).stdout.split()[1], "sent=0")

    def test_deleted_message_is_recreated(self):
        self.p.records(SINGLE_RECOVER, upto=5)
        self.p.build()
        self.p.notify("--send", webhook=self.discord.url)
        self.p.records(SINGLE_RECOVER)
        self.p.build()
        self.discord.replies = [(404, {"message": "Unknown Message", "code": 10008}, {}), (200, {"id": "msg9"}, {})]
        self.p.notify("--send", webhook=self.discord.url)
        methods = [(m, b.get("content", "")) for m, _, b in self.discord.requests[1:]]
        self.assertEqual([m for m, _ in methods], ["PATCH", "POST"])
        incident_id = self.p.rows()[0]["incident_id"]
        self.assertIn(incident_id, methods[1][1])
        self.assertEqual(self.p.rows()[0]["discord_message_id"], "msg9")

    def test_rate_limit_retry_after(self):
        self.p.records(SINGLE)
        self.p.build()
        self.discord.replies = [(429, {"retry_after": 0.2}, {"Retry-After": "0.2"})]
        out = self.p.notify("--send", webhook=self.discord.url).stdout
        self.assertIn("sent=1 failed=0", out)
        self.assertEqual([m for m, _, _ in self.discord.requests], ["POST", "POST"])

    def test_failure_is_counted_and_secret_not_logged(self):
        self.p.records(SINGLE)
        self.p.build()
        self.discord.replies = [(500, {"message": "boom"}, {})]
        out = self.p.notify("--send", webhook=self.discord.url)
        self.assertIn("sent=0 failed=1", out.stdout)
        self.assertNotIn("secret-token-xyz", out.stdout + out.stderr)
        row = self.p.rows()[0]
        self.assertEqual((row["notify_attempts"], row["notified_state"]), (1, None))
        stats = json.loads(subprocess.run([sys.executable, builder_spec.origin, "--state",
                                           str(self.p.output.with_suffix(".sqlite")), "--run-stats"],
                                          capture_output=True, text=True, check=True).stdout)
        self.assertEqual(stats["hour"]["notify_failed"], 1)

    def test_synthetic_send_needs_explicit_flag(self):
        self.p.records(SINGLE)
        self.p.build()
        done = self.p.notify("--send", webhook=self.discord.url, check=False, allow_synthetic=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("--allow-synthetic-send", done.stdout + done.stderr)
        self.assertEqual(self.discord.requests, [])

    def test_refuses_production_paths_with_synthetic_inventory(self):
        done = subprocess.run([sys.executable, notify_spec.origin, "--inventory", str(INVENTORY_PATH)],
                              capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "DISCORD_WEBHOOK": ""})
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("synthetic", done.stdout + done.stderr)

    def test_missing_webhook_fails_without_touching_state(self):
        self.p.records(SINGLE)
        self.p.build()
        done = self.p.notify("--send", webhook="", check=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("DISCORD_WEBHOOK", done.stdout + done.stderr)
        self.assertIsNone(self.p.rows()[0]["notified_state"])


class RetryPolicyTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        state.ensure_schema(self.db)
        rows = sim.generate({"name": "t", "events": SINGLE, "expect": {"incidents": 0}}, INVENTORY, TOPOLOGY, BASE)
        state.reconcile(self.db, builder.analyze(rows, builder.inventory(INVENTORY_PATH), {}, None, None, TOPOLOGY)[0], NOW)
        self.id = state.rows(self.db)[0]["incident_id"]

    def fail(self, now):
        claim = state.notify_claim(self.db, self.id)
        return state.notify_done(self.db, self.id, claim, False, now, error="500")

    def test_detected_never_gives_up(self):
        now = NOW
        for attempt, wait in enumerate((60, 300, 900, 900, 900), start=1):
            row = state.rows(self.db)[0]
            self.assertEqual(state.notify_ready(row, now), "detected", attempt)
            result = self.fail(now)
            self.assertFalse(result["gave_up"])
            row = state.rows(self.db)[0]
            self.assertIsNone(state.notify_ready(row, now + timedelta(seconds=wait - 1)))
            now += timedelta(seconds=wait)
        self.assertEqual(state.rows(self.db)[0]["notify_attempts"], 5)

    def test_update_gives_up_after_three_and_new_state_resets(self):
        claim = state.notify_claim(self.db, self.id)
        state.notify_done(self.db, self.id, claim, True, NOW, message_id="m1")
        later = sim.generate({"name": "t", "events": SINGLE + [{"at": 3, "port_down": {"device": "CC1", "port": "E1/5"}}],
                              "expect": {"incidents": 0}}, INVENTORY, TOPOLOGY, BASE)
        state.reconcile(self.db, builder.analyze(later, builder.inventory(INVENTORY_PATH), {}, None, None, TOPOLOGY)[0], NOW)
        self.assertEqual(state.notify_due(state.rows(self.db)[0]), "updated")
        now, results = NOW, []
        for wait in (60, 300, 900):
            self.assertEqual(state.notify_ready(state.rows(self.db)[0], now), "updated")
            results.append(self.fail(now)["gave_up"])
            now += timedelta(seconds=wait)
        self.assertEqual(results, [False, False, True])
        self.assertIsNone(state.notify_ready(state.rows(self.db)[0], now + timedelta(days=1)))
        recovered = sim.generate({"name": "t", "events": SINGLE + [{"at": 3, "port_down": {"device": "CC1", "port": "E1/5"}},
                                                                   {"at": 30, "port_up": {"device": "CC1", "port": "E1/4"}},
                                                                   {"at": 31, "port_up": {"device": "CC1", "port": "E1/5"}}],
                                  "expect": {"incidents": 0}}, INVENTORY, TOPOLOGY, BASE)
        state.reconcile(self.db, builder.analyze(recovered, builder.inventory(INVENTORY_PATH), {}, None, None, TOPOLOGY)[0], now)
        self.assertEqual(state.notify_ready(state.rows(self.db)[0], now), "recovered")  # new notification, fresh attempts

    def test_hourly_summary_counts_notifications(self):
        db = sqlite3.connect(":memory:")
        db.executescript(builder.CLASSIFY_SCHEMA)
        builder.record_notify(db, NOW, sent=2, failed=1, gave_up=1)
        builder.record_run(db, NOW + timedelta(hours=1), 0.01, False, 3600, 5, False)
        row = db.execute("SELECT notify_sent, notify_failed, notify_gave_up FROM run_hourly").fetchone()
        self.assertEqual(row, (2, 1, 1))


class UnitFilesTest(unittest.TestCase):
    def test_worker_is_started_after_builder_without_blocking_it(self):
        builder_unit = (ROOT / "config/systemd/network-nms-incident.service").read_text()
        worker_unit = (ROOT / "config/systemd/network-nms-notify.service").read_text()
        self.assertIn("ExecStartPost=-/usr/bin/systemctl start --no-block network-nms-notify.service", builder_unit)
        self.assertIn("notify_discord.py", worker_unit)
        exec_line = next(l for l in worker_unit.splitlines() if l.startswith("ExecStart="))
        # 2026-11-19: real sending approved after the dry-run install; synthetic sending is never enabled here.
        self.assertIn("--send", exec_line)
        self.assertNotIn("--allow-synthetic-send", exec_line)
        self.assertNotIn("--inventory", exec_line)  # production inventory.csv
        self.assertIn("LogLevelMax=notice", worker_unit)


if __name__ == "__main__":
    unittest.main()
