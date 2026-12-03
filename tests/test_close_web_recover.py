"""Approved port recovery page (close_web.py /recover, 2026-12-02): login, CSRF, targets from the snapshot only."""
import http.client
import importlib.util
import json
import re
import tempfile
import threading
import unittest
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("close_web", ROOT / "scripts/close_web.py")
web = importlib.util.module_from_spec(spec)
spec.loader.exec_module(web)
COOKIE = "grafana_session=" + "0123456789abcdef" * 2
LOOP, SINGLE, PLAIN = "1" * 20, "2" * 20, "3" * 20


def incident(iid, intf, loop=False, block=True):
    row = {"incident_id": iid, "status": "open", "kind": "interface_link_failure", "device": "1F1", "interface": intf,
           "time": "2026-12-02T01:01:55+00:00", "evidence": [],
           "targets": [{"device": "1F1", "kind": "link_down", "scope": intf, "interface": intf, "state": "down"}]}
    if block:
        row["port_block"] = {"cause": "bpduguard", "loop": loop, "loop_ports": ["Ethernet2/2", "Ethernet2/3"] if loop else []}
    return row


class RecoverPageTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        base = Path(self.dir.name)
        self.path, self.requests, self.automation = base / "incident-snapshot.jsonl", base / "req.jsonl", base / "auto.jsonl"
        self.path.write_text("".join(json.dumps(r) + "\n" for r in (
            incident(LOOP, "Ethernet2/2", loop=True), incident(SINGLE, "Ethernet2/1"), incident(PLAIN, "Ethernet1/4", block=False))))
        self.state = ("ok", "cisco")
        self.server = web.Server(("127.0.0.1", 0), BaseHTTPRequestHandler)
        self.host = f"127.0.0.1:{self.server.server_address[1]}"
        check = lambda base, cookie: self.state if cookie else ("anonymous", "")
        self.server.RequestHandlerClass = web.make_handler(web.Store(self.path), self.host, "http://grafana.test", check,
                                                           self.requests, self.automation)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.dir.cleanup()

    def call(self, method="GET", path="/recover", form=None, **headers):
        head = {"Cookie": COOKIE, "Host": self.host, **headers}
        if method == "POST":
            head.setdefault("Origin", f"http://{self.host}")
            head["Content-Type"] = "application/x-www-form-urlencoded"
        conn = http.client.HTTPConnection(self.host, timeout=5)
        conn.request(method, path, urllib.parse.urlencode(form) if form is not None else None,
                     {k: v for k, v in head.items() if v is not None})
        response = conn.getresponse()
        return response.status, dict(response.getheaders()), response.read().decode()

    def token(self):
        return re.search(r'name="token" value="(\w+)"', self.call()[2]).group(1)

    def rows(self):
        return [json.loads(x) for x in self.requests.read_text().splitlines()] if self.requests.exists() else []

    def finish(self, row, status):
        with self.automation.open("a") as f:
            f.write(json.dumps({"request_id": row["request_id"], "phase": "end", "status": status}) + "\n")

    def test_lists_only_open_port_blocks(self):
        status, _, body = self.call()
        self.assertEqual(status, 200)
        self.assertIn("차단된 포트 2개", body)
        self.assertIn("L2 루프 의심", body)
        self.assertNotIn(PLAIN, body)
        self.assertNotIn("승인 복구 실행", body)                       # no passing check yet

    def test_login_and_csrf(self):
        self.assertEqual(self.call(Cookie=None)[0], 401)
        self.state = ("forbidden", "viewer")
        self.assertEqual(self.call("POST", "/recover/check", {"id": LOOP, "token": "x"})[0], 403)
        self.state = ("ok", "cisco")
        token = self.token()
        self.assertEqual(self.call("POST", "/recover/check", {"id": LOOP, "token": "bad"})[0], 403)
        self.assertEqual(self.call("POST", "/recover/check", {"id": LOOP, "token": token}, Origin="http://evil.test")[0], 403)
        self.assertEqual(self.rows(), [])

    def test_check_then_recover_target_from_snapshot(self):
        token = self.token()
        status, headers, _ = self.call("POST", "/recover/check", {"id": LOOP, "token": token, "device": "CC1", "intf": "Po11"})
        self.assertEqual((status, headers["Location"]), (303, f"/recover?m=check&id={LOOP}"))
        row, = self.rows()
        self.assertEqual((row["device"], row["intf"], row["cause"], row["action"], row["by"]), ("1F1", "Et2/2", "l2_loop", "check", "cisco@127.0.0.1"))
        self.assertEqual(self.call("POST", "/recover/check", {"id": LOOP, "token": token})[1]["Location"], f"/recover?m=wait&id={LOOP}")
        self.assertEqual(self.call("POST", "/recover/run", {"id": LOOP, "token": token})[1]["Location"], f"/recover?m=wait&id={LOOP}")
        self.finish(row, "dry_run")
        self.assertIn("승인 복구 실행", self.call()[2])
        self.assertEqual(self.call("POST", "/recover/run", {"id": LOOP, "token": token})[1]["Location"], f"/recover?m=run&id={LOOP}")
        self.assertEqual([r["action"] for r in self.rows()], ["check", "recover"])
        self.assertIsNone(web.rr.validate(self.rows()[-1], datetime.now(timezone.utc), {"1F1"}))

    def test_recover_without_passing_check_is_refused(self):
        token = self.token()
        self.assertEqual(self.call("POST", "/recover/run", {"id": SINGLE, "token": token})[1]["Location"], f"/recover?m=nocheck&id={SINGLE}")
        self.call("POST", "/recover/check", {"id": SINGLE, "token": token})
        self.finish(self.rows()[0], "not_errdisabled")
        self.assertIn("이미 정상", self.call()[2])
        self.assertEqual(self.call("POST", "/recover/run", {"id": SINGLE, "token": token})[1]["Location"], f"/recover?m=nocheck&id={SINGLE}")
        self.assertEqual(self.call("POST", "/recover/check", {"id": PLAIN, "token": token})[1]["Location"], f"/recover?m=gone&id={PLAIN}")
        self.assertEqual(len(self.rows()), 1)


if __name__ == "__main__":
    unittest.main()
