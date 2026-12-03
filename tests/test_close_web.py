"""Manual close page (scripts/close_web.py, 2026-11-30): Grafana login only, CSRF safe, append only."""
import http.client
import importlib.util
import json
import re
import tempfile
import threading
import unittest
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("close_web", ROOT / "scripts/close_web.py")
web = importlib.util.module_from_spec(spec)
spec.loader.exec_module(web)
OPEN = "a" * 64
DONE = "b" * 64
COOKIE = "grafana_session=" + "0123456789abcdef" * 2


def incident(iid, status="open", note="Ethernet1/4"):
    state = "recovered" if status == "recovered" else "down"
    return {"incident_id": iid, "status": status, "kind": "interface_link_failure", "time": "2026-11-30T01:00:00+00:00", "evidence": [],
            "targets": [{"device": "CC1", "kind": "link_down", "scope": "interface", "interface": note, "state": state,
                         "last_at": "2026-11-30T01:00:00+00:00"}]}


class PageTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "incident-snapshot.jsonl"
        self.write([incident(OPEN, note="<script>x"), incident(DONE, "recovered")])
        self.state = ("ok", "cisco")
        self.seen = []
        self.server = web.Server(("127.0.0.1", 0), BaseHTTPRequestHandler)
        self.host = f"127.0.0.1:{self.server.server_address[1]}"

        def check(base, cookie):
            self.seen.append(cookie)
            return self.state if cookie else ("anonymous", "")
        self.server.RequestHandlerClass = web.make_handler(web.Store(self.path), self.host, "http://grafana.test", check)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.dir.cleanup()

    def write(self, rows):
        self.path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    def call(self, method="GET", path="/", form=None, **headers):
        head = {"Cookie": COOKIE, "Host": self.host, **headers}
        if method == "POST":
            head.setdefault("Origin", f"http://{self.host}")
            head["Content-Type"] = "application/x-www-form-urlencoded"
        conn = http.client.HTTPConnection(self.host, timeout=5)
        conn.request(method, path, urllib.parse.urlencode(form) if form is not None else None,
                     {k: v for k, v in head.items() if v is not None})
        response = conn.getresponse()
        return response.status, response.getheaders(), response.read().decode()

    def token(self):
        return re.search(r'name="token" value="(\w+)"', self.call()[2]).group(1)

    def lines(self):
        path = self.path.parent / "manual-closes.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def test_login_is_required(self):
        self.assertEqual(self.call(Cookie=None)[0], 401)
        for state, code in ((("anonymous", ""), 401), (("forbidden", "v"), 403), (("unavailable", ""), 503)):
            self.state = state
            self.assertEqual(self.call()[0], code)
            self.assertEqual(self.call("POST", "/close", {"id": OPEN, "note": "n", "token": "x"})[0], code)
        self.assertEqual(self.lines(), [])

    def test_only_open_incidents_and_escaped(self):
        status, headers, body = self.call(path=f"/?id={OPEN}")
        self.assertEqual(status, 200)
        self.assertIn("열린 사건 1건", body)
        self.assertIn("링크 장애", body)
        self.assertNotIn(DONE, body)
        self.assertNotIn("<script>", body)
        self.assertIn("DENY", dict(headers)["X-Frame-Options"])
        self.assertNotIn("<b>", self.call(path="/?id=%3Cb%3E")[2].split("열린 사건")[0])

    def test_close_and_double_click_and_undo(self):
        token = self.token()
        status, headers, _ = self.call("POST", "/close", {"id": OPEN, "note": " 포트 \n 확인 ", "token": token})
        self.assertEqual((status, dict(headers)["Location"]), (303, "/?m=closed"))
        self.assertEqual(dict(self.call("POST", "/close", {"id": OPEN, "note": "n", "token": token})[1])["Location"], "/?m=wait")
        row, = self.lines()
        self.assertEqual((row["incident_id"], row["note"], row["by"]), (OPEN, "포트 확인", "cisco@127.0.0.1"))
        self.assertEqual(row["targets"][0]["interface"], "<script>x")
        self.assertIn("반영을 기다리는 중", self.call()[2])
        self.call("POST", "/undo", {"close_id": row["close_id"], "token": token})
        self.assertEqual([r["action"] for r in self.lines()], ["close", "undo"])
        self.assertEqual(web.closes.effective(self.lines()), [])
        self.assertEqual(dict(self.call("POST", "/undo", {"close_id": row["close_id"], "token": token})[1])["Location"], "/?m=gone")

    def test_refused_requests_write_nothing(self):
        token, good = self.token(), {"id": OPEN, "note": "n"}
        for form, headers in (({**good, "token": "bad"}, {}), (good, {}), ({**good, "token": token}, {"Origin": "http://evil.test"}),
                              ({**good, "token": token}, {"Origin": None, }), ({**good, "token": token}, {"Host": "evil.test"})):
            if "Origin" in headers and headers["Origin"] is None:
                headers = {"Origin": ""}
            self.assertEqual(self.call("POST", "/close", form, **headers)[0], 403)
        self.assertEqual(self.call("POST", "/close", {**good, "note": "x" * 9000, "token": token})[0], 413)
        self.assertEqual(self.call("POST", "/other", {**good, "token": token})[0], 404)
        self.assertEqual(self.call("GET", "/close")[0], 404)
        for form, result in (({"id": DONE, "note": "n"}, "gone"), ({"id": OPEN, "note": "  "}, "note")):
            self.assertEqual(dict(self.call("POST", "/close", {**form, "token": token})[1])["Location"], f"/?m={result}")
        self.assertEqual(self.lines(), [])

    def test_snapshot_change_is_seen_and_pending_expires(self):
        self.call()
        self.write([incident(DONE, "recovered")])
        self.assertIn("열린 사건 0건", self.call()[2])
        now = datetime.now(timezone.utc)
        row = web.closes.make_close(incident(OPEN), now - timedelta(minutes=6), "t", "n")
        self.assertEqual(web.Store.pending([row], now), set())

    def test_missing_snapshot_is_an_error_not_zero(self):
        self.path.unlink()
        self.assertEqual(self.call()[0], 503)


class LoginTest(unittest.TestCase):
    def serve(self, code, user, orgs):
        test = self

        class Fake(BaseHTTPRequestHandler):
            def do_GET(self):
                test.cookie = self.headers["Cookie"]
                body = json.dumps(orgs if self.path.endswith("orgs") else user).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass
        server = HTTPServer(("127.0.0.1", 0), Fake)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{server.server_address[1]}"

    def test_roles(self):
        user = {"login": "cisco", "orgId": 1}
        for role, expected in (("Admin", "ok"), ("Editor", "ok"), ("Viewer", "forbidden"), (None, "forbidden")):
            self.assertEqual(web.grafana_login(self.serve(200, user, [{"orgId": 1, "role": role}]), "c" * 32)[0], expected)
        self.assertEqual(web.grafana_login(self.serve(200, user, [{"orgId": 2, "role": "Admin"}]), "c" * 32)[0], "forbidden")
        self.assertEqual(self.cookie, "grafana_session=" + "c" * 32)
        self.assertEqual(web.grafana_login(self.serve(401, {}, []), "c" * 32)[0], "anonymous")
        self.assertEqual(web.grafana_login(self.serve(500, {}, []), "c" * 32)[0], "unavailable")
        self.assertEqual(web.grafana_login("http://127.0.0.1:1", "c" * 32)[0], "unavailable")
        self.assertEqual(web.grafana_login(self.serve(200, [], {}), "c" * 32)[0], "unavailable")

    def test_only_the_session_cookie_is_forwarded(self):
        self.assertEqual(web.session_cookie("a=b; grafana_session=" + "d" * 32 + "; x=y"), "d" * 32)
        for bad in ("", None, "grafana_session=short", "grafana_session=\"" + "d" * 20 + "\\015\\012X: y\""):
            self.assertEqual(web.session_cookie(bad), "")


class DeployTest(unittest.TestCase):
    def test_unit_is_narrow(self):
        unit = (ROOT / "config/systemd/network-nms-close-web.service").read_text(encoding="utf-8")
        self.assertIn("ProtectSystem=strict", unit)
        self.assertIn("ProtectHome=read-only", unit)  # strict alone leaves /root writable
        # 2026-12-02: plus the approved-recovery request file (the page writes requests; the detector runs them, no credentials here)
        self.assertEqual(re.findall(r"^ReadWritePaths=(.*)$", unit, re.M),
                         ["/root/Network_NMS/data/incidents/manual-closes.jsonl /root/Network_NMS/data/remediation/approval-requests.jsonl"])
        self.assertIn("-/root/Network_NMS/.env", unit)
        self.assertNotIn("--bind 0.0.0.0", unit)

    def test_dashboards_link_to_the_page(self):
        unit = (ROOT / "config/systemd/network-nms-close-web.service").read_text(encoding="utf-8")
        bind, port = re.search(r"--bind (\S+) --port (\d+)", unit).groups()
        for name in ("nms-overview.json", "nms-incidents.json"):
            text = (ROOT / "config/grafana/provisioning/dashboards" / name).read_text(encoding="utf-8")
            self.assertIn(f"http://{bind}:{port}/?id=${{__data.fields[\\\"사건 ID\\\"]}}", text)


if __name__ == "__main__":
    unittest.main()
