#!/usr/bin/env python3
"""Run every panel and variable query of the NMS Grafana dashboards through Grafana /api/ds/query (2026-11-20).

  python3 scripts/verify_dashboards.py network
  python3 scripts/verify_dashboards.py synthetic --device CC1 --incident <ID> --from now-1h --json out.json

Variables are filled the way the dashboard would: environment, device (the given one, else "All" for Loki
multi-select or the first SNMP device), interface (All = .*), incident_id (the given one, else the first), event (empty).
Each panel: 정상 (rows returned) / No data / 오류 (HTTP or datasource error); text panels are listed as 텍스트.
Transformations run in the browser and are not executed here (GRAFANA_CHECKLIST.md G-8).

Read only: queries only, nothing is written to Grafana, Loki or InfluxDB. The Grafana admin password is read from .env
(GRAFANA_ADMIN_PASSWORD, or the environment variable of the same name) and never printed.
"""
import argparse
import base64
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASHBOARDS = ROOT / "config/grafana/provisioning/dashboards"
REGEX_SPECIAL = re.compile(r"([\\^$*+?.()|\[\]{}/])")


def env_value(name: str) -> str:
    if name in os.environ:
        return os.environ[name]
    env = ROOT / ".env"
    for line in env.read_text(encoding="utf-8").splitlines() if env.exists() else []:
        if line.startswith(name + "="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


class Grafana:
    def __init__(self, base: str, user: str, password: str):
        self.base, self.auth = base.rstrip("/"), "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()

    def api(self, path: str, body=None):
        request = urllib.request.Request(self.base + path, data=json.dumps(body).encode() if body is not None else None,
                                         method="POST" if body is not None else "GET",
                                         headers={"Authorization": self.auth, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.status, json.loads(response.read() or b"null")
        except urllib.error.HTTPError as error:
            try:
                return error.code, json.loads(error.read() or b"null")
            except ValueError:
                return error.code, None
        except (urllib.error.URLError, OSError) as error:
            return 0, {"error": str(getattr(error, "reason", error))}

    def query(self, queries: list, frm: str, to: str = "now"):
        return self.api("/api/ds/query", {"queries": queries, "from": frm, "to": to})


def fill(text: str, values: dict) -> str:
    """Grafana-style interpolation for the variables these dashboards use."""
    def as_json(m):
        value = values.get(m.group(1))
        return json.dumps(value if isinstance(value, list) else [value])

    def as_regex(m):
        value = values.get(m.group(1))
        if value in (None, "$__all", ".*", ".+") or isinstance(value, list):
            return ".*"
        return REGEX_SPECIAL.sub(r"\\\1", value)

    text = re.sub(r"\$\{(\w+):json\}", as_json, text)
    text = re.sub(r"\$\{(\w+):regex\}", as_regex, text)
    for name, value in sorted(values.items(), key=lambda kv: -len(kv[0])):
        flat = "|".join(value) if isinstance(value, list) else str(value)
        text = text.replace("${" + name + "}", flat).replace("$" + name, flat)
    return text


def row_count(frames) -> int:
    return sum(max((len(v) for v in (f.get("data") or {}).get("values") or []), default=0) for f in frames or [])


def classify(status: int, body, ref: str) -> tuple[str, str, int]:
    if status != 200:
        return "오류", f"HTTP {status}: {json.dumps(body, ensure_ascii=False)[:300]}", 0
    result = ((body or {}).get("results") or {}).get(ref) or {}
    if result.get("error"):
        return "오류", str(result["error"])[:300], 0
    rows = row_count(result.get("frames"))
    return ("정상" if rows else "No data"), "", rows


def variable_values(grafana: Grafana, var: dict, values: dict, frm: str) -> list[str]:
    if var["datasource"]["type"] == "loki":
        m = re.fullmatch(r"label_values\((.*), (\w+)\)", var["query"])
        query = urllib.parse.urlencode({"query": fill(m.group(1), values)})
        status, body = grafana.api(f"/api/datasources/uid/{var['datasource']['uid']}/resources/label/{m.group(2)}/values?{query}")
        return sorted((body or {}).get("data") or []) if status == 200 else []
    status, body = grafana.query([{"refId": "V", "datasource": var["datasource"], "query": fill(var["query"], values)}], frm)
    out = set()
    for frame in (((body or {}).get("results") or {}).get("V") or {}).get("frames") or []:
        names = [field["name"] for field in frame["schema"]["fields"]]
        if "_value" in names:
            out.update(frame["data"]["values"][names.index("_value")])
    return sorted(out)


def verify(grafana: Grafana, boards: list[dict], environment: str, device: str | None, incident: str | None,
           frm: str) -> list[dict]:
    report = []
    for board in boards:
        values = {"environment": environment, "event": ""}
        window = "now-7d" if board["uid"] == "nms-incidents" else frm
        for var in board["templating"]["list"]:
            if var["type"] == "custom":  # role / level / status / lifecycle: their default (2026-11-26)
                values[var["name"]] = (var.get("current") or {}).get("value", ".*")
            if var["type"] != "query":
                continue
            got = variable_values(grafana, var, values, window)
            report.append({"dashboard": board["title"], "panel": f"변수 {var['name']}", "status": "정상" if got else "No data",
                           "rows": len(got), "detail": ", ".join(map(str, got[:8])) + (" …" if len(got) > 8 else "")})
            if var["name"] == "device":
                if device and device in got:
                    values["device"] = device
                else:
                    values["device"] = ".+" if var.get("includeAll") else (got[0] if got else "none")
            elif var["name"] == "interface":
                values["interface"] = "$__all"
            elif var["name"] == "incident_id":
                values["incident_id"] = incident if incident in got else (got[0] if got else "none")
        # panels inside collapsed rows too (2026-11-26: NMS 3·5 fold their admin panels)
        for panel in [q for p in board["panels"] for q in [p] + p.get("panels", [])]:
            if panel["type"] == "row":
                continue
            if panel["type"] == "text":
                report.append({"dashboard": board["title"], "panel": panel["title"], "status": "텍스트", "rows": 0,
                               "detail": "수집 미구성 안내"})
                continue
            results = []
            for target in panel.get("targets", []):
                t = json.loads(json.dumps(target))
                for key in ("expr", "query"):
                    if key in t:
                        t[key] = fill(t[key], values)
                t.setdefault("intervalMs", 60000)
                t.setdefault("maxDataPoints", 1000)
                results.append(classify(*grafana.query([t], window), t["refId"]))
            status = "오류" if any(r[0] == "오류" for r in results) else "정상" if any(r[0] == "정상" for r in results) else "No data"
            report.append({"dashboard": board["title"], "panel": panel["title"], "status": status,
                           "rows": sum(r[2] for r in results), "detail": " / ".join(r[1] for r in results if r[1])})
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("environment", choices=["network", "synthetic"])
    parser.add_argument("--device")
    parser.add_argument("--incident")
    parser.add_argument("--from", dest="frm", default="now-24h")
    parser.add_argument("--dir", type=Path, default=DASHBOARDS)
    parser.add_argument("--grafana-url", default=os.environ.get("NMS_GRAFANA_URL", "http://192.168.0.8:3000"))
    parser.add_argument("--user", default=None, help="Grafana login (default: GRAFANA_ADMIN_USER from .env, else admin)")
    parser.add_argument("--json", type=Path, help="also write the report as JSON")
    args = parser.parse_args()
    args.user = args.user or env_value("GRAFANA_ADMIN_USER") or "admin"
    password = env_value("GRAFANA_ADMIN_PASSWORD")
    if not password:
        print("refused: GRAFANA_ADMIN_PASSWORD is not set (.env)", file=sys.stderr)
        return 2
    boards = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(args.dir.glob("nms-*.json"))]
    report = verify(Grafana(args.grafana_url, args.user, password), boards, args.environment, args.device, args.incident, args.frm)
    for item in report:
        print(f"{item['status']:7} | {item['dashboard'][:16]:16} | {item['panel'][:36]:36} | rows={item['rows']} {item['detail'][:160]}")
    counts = {s: sum(1 for i in report if i["status"] == s) for s in ("정상", "No data", "오류", "텍스트")}
    print("summary: " + " ".join(f"{k}={v}" for k, v in counts.items()))
    if args.json:
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 1 if counts["오류"] else 0


if __name__ == "__main__":
    sys.exit(main())
