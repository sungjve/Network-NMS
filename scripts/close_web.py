#!/usr/bin/env python3
"""Small web page for the manual close button (2026-11-30). Opened from the Grafana incident tables.

Who may use it: anyone signed in to Grafana as Admin or Editor. The browser sends its grafana_session cookie to this
port too (cookies are not bound to a port), and every request is checked with Grafana (/api/user, /api/user/orgs). No password is
read, stored or asked for here, and the cookie is never logged. Only manual-closes.jsonl is written
(incident_close.py), so nothing is deleted and no device is touched; every close can be undone.

  python3 scripts/close_web.py --bind 192.168.0.8 --port 3001 --grafana http://192.168.0.8:3000
"""
import argparse
import hashlib
import hmac
import html
import importlib.util
import json
import re
import secrets
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path



def _sibling(name: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


closes = _sibling("incident_close")
rr = _sibling("recover_requests")   # 2026-12-02 approved port recovery: this page only writes requests (no credentials here)
KIND_LABEL = _sibling("incident_summary").KIND_LABEL

MAX_BODY = 4096
NOTE_MAX = 200
PENDING_FOR = timedelta(minutes=5)  # a close is picked up by the next build; later than this the button comes back
ROLES = ("Admin", "Editor")
STATUS = {"open": "감지", "partial_recovery": "부분 복구"}
MESSAGES = {"closed": "완료 처리했습니다. 1분쯤 뒤 Grafana에 반영됩니다.", "undone": "완료를 취소했습니다. 1분쯤 뒤 다시 열립니다.",
            "gone": "이미 닫혔거나 없는 사건입니다.", "wait": "이미 완료 처리되어 반영을 기다리는 사건입니다.",
            "note": "완료 이유를 적어 주세요."}
STYLE = """
:root{--bg:#f4f5f7;--card:#fff;--ink:#1f2430;--dim:#5d6472;--line:#d9dce3;--go:#1a7f4b;--bad:#b3261e}
@media(prefers-color-scheme:dark){:root{--bg:#111217;--card:#1b1d24;--ink:#e4e6eb;--dim:#9aa1b0;--line:#30333d;--go:#2f9e62;--bad:#ff8a80}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,sans-serif}
main{max-width:920px;margin:0 auto;padding:20px 16px}h1{font-size:20px;margin:0}h2{font-size:16px;margin:28px 0 8px}
.card{background:var(--card);border:1px solid var(--line);border-radius:6px;padding:12px 14px;margin:8px 0}
.card.sel{border:2px solid var(--go)}.dim{color:var(--dim);font-size:13px;overflow-wrap:anywhere}
form{display:flex;gap:8px;flex-wrap:wrap;margin:8px 0 0}input[type=text]{flex:1 1 220px;min-width:0;padding:8px;border:1px solid var(--line);border-radius:4px;background:var(--bg);color:var(--ink);font:inherit}
button{padding:8px 18px;border:0;border-radius:4px;background:var(--go);color:#fff;font:inherit;font-weight:600;cursor:pointer}
button.sub{background:transparent;color:var(--ink);border:1px solid var(--line)}.msg{border-left:4px solid var(--go)}a{color:inherit}
"""


class Store:
    """Open incidents from the snapshot, re-read only when the builder replaced the file."""

    def __init__(self, incidents: Path):
        self.path, self.closes_path = incidents, incidents.parent / closes.FILE_NAME
        self.lock, self.key, self.cache = threading.Lock(), None, {}

    def opened(self) -> dict:
        with self.lock:
            stat = self.path.stat()
            key = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
            if key != self.key:
                found = {}
                with self.path.open(encoding="utf-8") as stream:
                    for text in stream:
                        row = json.loads(text)
                        if row["status"] != "recovered":
                            found[row["incident_id"]] = row
                self.key, self.cache = key, found
            return self.cache

    def rows(self) -> list[dict]:
        return closes.load(self.closes_path)[0]

    @staticmethod
    def pending(rows: list[dict], now: datetime) -> set:
        return {r["incident_id"] for r in closes.effective(rows) if now - closes.parse(r["at"]) < PENDING_FOR}


class Close:
    """The two actions, serialized so a double click writes one line."""

    def __init__(self, store: Store):
        self.store, self.lock = store, threading.Lock()

    def close(self, incident_id: str, note: str, by: str, now: datetime) -> str:
        note = " ".join(note.split())[:NOTE_MAX]
        if not note:
            return "note"
        with self.lock:
            incident = self.store.opened().get(incident_id)
            if not incident:
                return "gone"
            if incident_id in self.store.pending(self.store.rows(), now):
                return "wait"
            closes.append(self.store.closes_path, [closes.make_close(incident, now, by, note)])
            return "closed"

    def undo(self, close_id: str, by: str, now: datetime) -> str:
        with self.lock:
            row = next((r for r in closes.effective(self.store.rows()) if r["close_id"] == close_id), None)
            if not row:
                return "gone"
            closes.append(self.store.closes_path, [{"action": "undo", "close_id": close_id, "incident_id": row["incident_id"],
                                                    "at": now.isoformat(), "by": by, "note": "화면에서 취소"}])
            return "undone"


def session_cookie(header: str) -> str:
    """grafana_session only, and only if it looks like a token (it is forwarded in a header)."""
    try:
        morsel = SimpleCookie(header or "").get("grafana_session")
    except CookieError:
        return ""
    return morsel.value if morsel and re.fullmatch(r"[A-Za-z0-9_\-=.%]{16,256}", morsel.value) else ""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def grafana_login(base: str, cookie: str) -> tuple[str, str]:
    """(state, login). state: ok | anonymous | forbidden | unavailable."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)

    def get(path):
        request = urllib.request.Request(base + path, headers={"Cookie": f"grafana_session={cookie}"})
        with opener.open(request, timeout=5) as response:
            return json.loads(response.read(65536))

    if not cookie:
        return "anonymous", ""
    try:
        user = get("/api/user")
        orgs = get("/api/user/orgs")
        login = str(user["login"])[:60]
        role = next((o.get("role") for o in orgs if o.get("orgId") == user.get("orgId")), None)
        return ("ok", login) if role in ROLES else ("forbidden", login)
    except urllib.error.HTTPError as error:
        return ("anonymous" if error.code in (401, 403) else "unavailable"), ""
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return "unavailable", ""


def e(value) -> str:
    return html.escape(str(value), quote=True)


def page(body: str, title: str = "사건 완료 처리") -> bytes:
    return (f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{e(title)}</title><style>{STYLE}</style></head><body><main>{body}</main></body></html>").encode()


RECOVER_MESSAGES = {"check": "점검(변경 없음)을 요청했습니다. 20초쯤 뒤 새로고침하면 결과가 보입니다.",
                    "run": "승인 복구를 요청했습니다. 약 1분 뒤 새로고침하면 결과가 보입니다.",
                    "gone": "이미 복구됐거나 승인 복구 대상이 아닌 사건입니다.",
                    "wait": "이 포트에 처리 중인 요청이 있습니다. 결과를 기다려 주세요.",
                    "nocheck": "먼저 점검(변경 없음)을 해서 아직 차단된 상태인지 확인해 주세요."}
RESULT_TEXT = {"running": "진행 중", "dry_run": "점검 완료 — 아직 차단됨, 승인 복구 가능", "not_errdisabled": "이미 정상 — 복구할 필요 없음",
               "recovered": "복구 완료", "reblocked": "다시 차단됨 — 원인이 아직 연결돼 있음", "rejected": "거절", "failed": "실패",
               "timeout": "시간 초과"}


class Recover:
    """Approved port recovery requests. Targets come from the incident snapshot, never from the form."""

    def __init__(self, store: Store, requests: Path, automation: Path):
        self.store, self.requests, self.automation, self.lock = store, requests, automation, threading.Lock()

    def targets(self) -> dict:
        return {t["incident_id"]: t for t in rr.eligible(list(self.store.opened().values()))}

    def history(self, now: datetime) -> dict:
        """(device, intf) -> list of (request, result or None), oldest first, last 24 h."""
        found, results = {}, rr.results(self.automation)
        for row in rr.load(self.requests):
            at = rr.parse(row.get("at"))
            if at is None or now - at > timedelta(hours=24):
                continue
            found.setdefault((row.get("device"), row.get("intf")), []).append((row, results.get(row.get("request_id"))))
        return found

    @staticmethod
    def state(items: list, now: datetime) -> tuple[bool, bool]:
        """(a request is still waiting, a passing check allows recover now)."""
        waiting = any((res is None or res.get("phase") == "start") and now - rr.parse(r["at"]) < rr.FRESH for r, res in items)
        can = False
        for r, res in items:
            done = res and res.get("phase") == "end"
            if r["action"] == "check" and done and res.get("status") == "dry_run" and now - rr.parse(r["at"]) < rr.CHECK_VALID:
                can = True
            elif r["action"] == "recover":
                can = False
        return waiting, can

    def ask(self, incident_id: str, action: str, by: str, now: datetime) -> str:
        with self.lock:
            target = self.targets().get(incident_id)
            if not target:
                return "gone"
            waiting, can = self.state(self.history(now).get((target["device"], target["intf"]), []), now)
            if waiting:
                return "wait"
            if action == "recover" and not can:
                return "nocheck"
            rr.append(self.requests, rr.make(action, target["device"], target["intf"], target["cause"], by, incident_id, now))
            return "check" if action == "check" else "run"


def render_recover(recover: Recover, token: str, login: str, selected: str, message: str, grafana: str, now: datetime) -> bytes:
    targets, history = recover.targets(), recover.history(now)
    hidden = f'<input type="hidden" name="token" value="{e(token)}">'
    out = [f'<h1>승인 복구</h1><p class="dim">{e(login)} 로 로그인됨 · 승인자로 기록됩니다 · 원인(허브·개인 장비)을 먼저 없앤 뒤 진행하세요 · '
           f'<a href="/">사건 완료 처리</a> · <a href="{e(grafana)}/d/nms-incidents/">사건 이력으로</a></p>']
    if message in RECOVER_MESSAGES:
        out.append(f'<div class="card msg">{e(RECOVER_MESSAGES[message])}</div>')
    out.append(f"<h2>차단된 포트 {len(targets)}개</h2>")
    if not targets:
        out.append('<div class="card dim">지금 승인 복구할 포트가 없습니다.</div>')
    for t in sorted(targets.values(), key=lambda t: (t["incident_id"] != selected, t["device"], t["intf"])):
        items = history.get((t["device"], t["intf"]), [])
        waiting, can = recover.state(items, now)
        what = (f'L2 루프 의심 — 함께 막힌 포트 {", ".join(t["loop_ports"])}' if t["cause"] == "l2_loop" else "BPDU Guard 차단 (개인 스위치 의심)")
        lines = []
        for r, res in items[-4:]:
            status = (res or {}).get("status") if (res or {}).get("phase") == "end" else "running"
            text = RESULT_TEXT.get(status, status) + (f' ({res["reason"]})' if res and res.get("reason") and status == "rejected" else "")
            lines.append(f'<div class="dim">{e(closes.kst(r["at"]))} · {"점검" if r["action"] == "check" else "승인 복구"} · {e(r["by"])} · {e(text)}</div>')
        idf = f'<input type="hidden" name="id" value="{e(t["incident_id"])}">'
        if waiting:
            action = '<p class="dim">처리 중 — 잠시 뒤 새로고침해 주세요</p>'
        else:
            action = (f'<form method="post" action="/recover/check">{hidden}{idf}<button class="sub">점검 (변경 없음)</button></form>'
                      + (f'<form method="post" action="/recover/run">{hidden}{idf}<button>승인 복구 실행</button></form>' if can else
                         '<p class="dim">승인 복구는 점검에서 "아직 차단됨"이 나온 뒤 10분 안에만 할 수 있습니다.</p>'))
        out.append(f'<div class="card{" sel" if t["incident_id"] == selected else ""}"><b>{e(t["device"])} {e(t["intf"])}</b> · {e(what)} · '
                   f'차단 {e(closes.kst(t["time"]))}{"".join(lines)}<div class="dim">{e(t["incident_id"])}</div>{action}</div>')
    return page("".join(out), "승인 복구")


def names(incident: dict) -> str:
    out = [f"{t['device']} {t.get('interface') or t.get('neighbor') or t['scope']}" for t in closes.open_targets(incident)]
    return ", ".join(out[:6]) + (f" 외 {len(out) - 6}" if len(out) > 6 else "")


def render(store: Store, token: str, login: str, selected: str, message: str, grafana: str, now: datetime) -> bytes:
    opened, rows = store.opened(), store.rows()
    waiting = store.pending(rows, now)
    hidden = f'<input type="hidden" name="token" value="{e(token)}">'
    items = sorted(opened.values(), key=lambda i: (i["incident_id"] != selected, i["time"]))
    out = [f'<h1>사건 완료 처리</h1><p class="dim">{e(login)} 로 로그인됨 · 기록은 지우지 않습니다 · 같은 곳이 다시 고장 나면 새 사건이 됩니다 · '
           f'<a href="{e(grafana)}/d/nms-incidents/">사건 이력으로</a></p>']
    if message in MESSAGES:
        out.append(f'<div class="card msg">{e(MESSAGES[message])}</div>')
    if selected and selected not in opened and not message:
        out.append(f'<div class="card msg">{e(selected[:8])}: {e(MESSAGES["gone"])}</div>')
    out.append(f"<h2>열린 사건 {len(opened)}건</h2>")
    for i in items:
        iid = i["incident_id"]
        action = ('<p class="dim">완료 처리됨 — 반영을 기다리는 중</p>' if iid in waiting else
                  f'<form method="post" action="/close">{hidden}<input type="hidden" name="id" value="{e(iid)}">'
                  f'<input type="text" name="note" maxlength="{NOTE_MAX}" required value="확인 완료" aria-label="완료 이유"><button>완료</button></form>')
        out.append(f'<div class="card{" sel" if iid == selected else ""}"><b>{e(KIND_LABEL.get(i["kind"], i["kind"]))}</b> · {e(STATUS.get(i["status"], i["status"]))} · '
                   f'시작 {e(closes.kst(i["time"]))}<div>{e(names(i))}</div><div class="dim">{e(iid)}</div>{action}</div>')
    recent = [r for r in closes.effective(rows) if now - closes.parse(r["at"]) < timedelta(days=7)]
    recent.sort(key=lambda r: closes.parse(r["at"]), reverse=True)
    out.append(f"<h2>최근 7일 수동 완료 {len(recent)}건</h2>")
    for r in recent:
        out.append(f'<div class="card"><span>{e(closes.kst(r["at"]))} · {e(r["incident_id"][:8])} · {e(r["by"])}</span>'
                   f'<div class="dim">{e(r["note"])}</div><form method="post" action="/undo">{hidden}'
                   f'<input type="hidden" name="close_id" value="{e(r["close_id"])}"><button class="sub">완료 취소</button></form></div>')
    return page("".join(out))


def make_handler(store: Store, host: str, grafana: str, login_check=grafana_login, requests: Path = rr.FILE,
                 automation: Path = rr.AUTOMATION):
    secret, actions = secrets.token_bytes(32), Close(store)
    recover = Recover(store, requests, automation)

    class Handler(BaseHTTPRequestHandler):
        server_version, sys_version = "nms-close", ""
        timeout = 15

        def log_message(self, fmt, *args):  # no request lines: they would hold nothing useful and the cookie must never be near a log
            pass

        def reply(self, code: int, body: bytes, extra=()):
            self.send_response(code)
            for name, value in (("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(body))),
                                ("Cache-Control", "no-store"), ("X-Frame-Options", "DENY"), ("X-Content-Type-Options", "nosniff"),
                                ("Referrer-Policy", "same-origin"), ("Connection", "close"),
                                ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"),
                                *extra):
                self.send_header(name, value)
            self.end_headers()
            self.close_connection = True
            if self.command != "HEAD":
                self.wfile.write(body)

        def text(self, code: int, message: str):
            self.reply(code, page(f'<div class="card">{e(message)} <a href="{e(grafana)}/">Grafana 열기</a></div>'))

        def user(self) -> str | None:
            if self.headers.get("Host") != host:  # DNS rebinding
                self.text(403, "이 주소로는 열 수 없습니다.")
                return None
            state, login = login_check(grafana, session_cookie(self.headers.get("Cookie")))
            if state == "ok":
                return login
            code, message = {"anonymous": (401, "Grafana에 로그인한 뒤(이미 했다면 Grafana를 새로고침한 뒤) 다시 눌러 주세요."),
                             "forbidden": (403, "Grafana Admin·Editor 계정만 완료 처리할 수 있습니다.")}.get(
                                 state, (503, "Grafana에서 로그인을 확인하지 못했습니다. 잠시 뒤 다시 해 주세요."))
            self.text(code, message)
            return None

        def token(self, login: str) -> str:
            return hmac.new(secret, login.encode(), hashlib.sha256).hexdigest()

        def do_GET(self):
            url = urllib.parse.urlsplit(self.path)
            if url.path not in ("/", "/recover"):
                return self.text(404, "없는 주소입니다.")
            login = self.user()
            if login is None:
                return
            query = urllib.parse.parse_qs(url.query)
            draw = render if url.path == "/" else (lambda st, *rest: render_recover(recover, *rest))
            try:
                body = draw(store, self.token(login), login, query.get("id", [""])[0][:64], query.get("m", [""])[0], grafana,
                            datetime.now(timezone.utc))
            except (OSError, ValueError, KeyError):
                return self.text(503, "사건 목록을 읽지 못했습니다. 잠시 뒤 다시 해 주세요.")
            self.reply(200, body)

        do_HEAD = do_GET

        def do_POST(self):
            login = self.user()
            if login is None:
                return
            try:
                size = int(self.headers.get("Content-Length", ""))
            except ValueError:
                size = -1
            if not 0 < size <= MAX_BODY:
                return self.text(413, "요청이 너무 크거나 비어 있습니다.")
            form = urllib.parse.parse_qs(self.rfile.read(size).decode("utf-8", "replace"), keep_blank_values=True)
            field = lambda name: form.get(name, [""])[0]
            if self.headers.get("Origin") != f"http://{host}" or not hmac.compare_digest(field("token").encode(), self.token(login).encode()):
                return self.text(403, "화면이 오래됐거나 다른 곳에서 온 요청입니다. 화면을 다시 열어 주세요.")
            by, now = f"{login}@{self.client_address[0]}", datetime.now(timezone.utc)
            try:
                if self.path == "/close":
                    result = actions.close(field("id"), field("note"), by, now)
                elif self.path == "/undo":
                    result = actions.undo(field("close_id"), by, now)
                elif self.path in ("/recover/check", "/recover/run"):
                    result = recover.ask(field("id")[:64], "check" if self.path.endswith("check") else "recover", by, now)
                    return self.reply(303, b"", (("Location", f"/recover?m={result}&id={urllib.parse.quote(field('id')[:64])}"),))
                else:
                    return self.text(404, "없는 주소입니다.")
            except (OSError, ValueError, KeyError):
                return self.text(503, "저장하지 못했습니다(아무것도 바뀌지 않았을 수 있음). 다시 확인해 주세요.")
            self.reply(303, b"", (("Location", f"/?m={result}"),))

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):  # a dropped connection is not worth a traceback
        print(f"request failed: {type(sys.exc_info()[1]).__name__}", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bind", required=True)
    parser.add_argument("--port", type=int, default=3001)
    parser.add_argument("--grafana", required=True)
    parser.add_argument("--incidents", type=Path, default=closes.INCIDENTS)
    args = parser.parse_args()
    handler = make_handler(Store(args.incidents), f"{args.bind}:{args.port}", args.grafana.rstrip("/"))
    Server((args.bind, args.port), handler).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
