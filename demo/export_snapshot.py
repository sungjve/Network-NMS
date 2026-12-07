#!/usr/bin/env python3
"""운영 NMS 의 최근 N일 데이터를 공개 데모용 스냅샷으로 뽑는다 (읽기 전용).

결과: demo/build/
  loki/*.jsonl.gz        Loki 스트림 (network syslog · incident_summary · automation 만)
  influx/snmp.lp.gz      InfluxDB network-snmp 버킷 line protocol
  grafana/provisioning/  데모용 대시보드·데이터소스 (시간 범위를 스냅샷 기간으로 고정)
  snapshot.json          기간·건수

빼는 것: 가상화 파트 로그(source_kind=virtualization), probe, environment=test,
        .env 비밀값. 추출 결과에서 .env 값이 하나라도 발견되면 실패로 끝낸다.
운영 데이터·설정은 바꾸지 않는다 (Loki 는 query_range 만, InfluxDB 는 export-lp 만).
"""
import argparse
import copy
import datetime as dt
import glob
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BUILD = os.path.join(HERE, "build")
KEEP_KINDS = ["network", "incident_summary", "automation"]
DEMO_INFLUX_TOKEN = "nms-demo-public-token"  # 데모 전용 공개값 (운영 토큰 아님)
SECRET_KEYS = ["GRAFANA_ADMIN_PASSWORD", "INFLUX_ADMIN_PASSWORD", "INFLUX_TOKEN", "SNMP_COMMUNITY",
               "OPENAI_API_KEY", "DISCORD_WEBHOOK", "NMS_SSH_PASSWORD"]
SECRET_PATTERNS = [re.compile(r"discord(?:app)?\.com/api/webhooks/\d+/[\w-]+"),
                   re.compile(r"\bsk-[A-Za-z0-9_-]{20,}")]


def read_env():
    env = {}
    for line in open(os.path.join(ROOT, ".env"), encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def loki_url():
    ip = subprocess.check_output(["docker", "inspect", "-f",
                                  "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",
                                  "network-nms-loki-1"], text=True).strip()
    return f"http://{ip}:3100"


def loki_get(base, path, params):
    req = urllib.request.Request(base + path + "?" + urllib.parse.urlencode(params),
                                 headers={"X-Loki-Response-Encoding-Flags": "categorize-labels"})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.load(r)
        except Exception as e:  # 운영 Loki 에 부담 주지 않게 천천히 재시도
            if attempt == 4:
                raise
            print(f"    재시도 ({e})", flush=True)
            time.sleep(5 * (attempt + 1))


def export_loki(base, start_ns, end_ns, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    counts = {}
    step = 3600 * 10**9  # 1시간 단위로 끊어서 읽는다
    for kind in KEEP_KINDS:
        query = f'{{source_kind="{kind}", environment!="test"}}'
        path = os.path.join(out_dir, f"{kind}.jsonl.gz")
        n = 0
        with gzip.open(path, "wt", encoding="utf-8") as f:
            win = start_ns
            while win < end_ns:
                win_end = min(win + step, end_ns)
                cursor, seen_at_cursor = win, set()
                while True:
                    res = loki_get(base, "/loki/api/v1/query_range", {
                        "query": query, "start": cursor, "end": win_end,
                        "limit": 5000, "direction": "forward"})["data"]["result"]
                    got, last_ts = 0, None
                    for s in res:
                        labels = s["stream"]
                        vals = []
                        for v in s["values"]:
                            ts, line = v[0], v[1]
                            meta = (v[2] if len(v) > 2 else {}) or {}
                            key = (json.dumps(labels, sort_keys=True), ts, line)
                            if int(ts) == cursor and key in seen_at_cursor:
                                continue
                            got += 1
                            last_ts = max(last_ts or 0, int(ts))
                            sm = meta.get("structuredMetadata") or {}
                            vals.append([ts, line, sm] if sm else [ts, line])
                        if vals:
                            f.write(json.dumps({"stream": labels, "values": vals}, ensure_ascii=False) + "\n")
                    n += got
                    total = sum(len(s["values"]) for s in res)
                    if total < 5000 or last_ts is None:
                        break
                    # 같은 시각에 걸린 줄은 다음 페이지에서 중복 제거
                    cursor = last_ts
                    seen_at_cursor = {(json.dumps(s["stream"], sort_keys=True), v[0], v[1])
                                      for s in res for v in s["values"] if int(v[0]) == last_ts}
                win = win_end
        counts[kind] = n
        print(f"  Loki {kind}: {n}줄", flush=True)
    return counts


def export_influx(start, end, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    c = "network-nms-influxdb-1"
    buckets = subprocess.check_output(["docker", "exec", c, "influx", "bucket", "list", "--name",
                                       "network-snmp", "--hide-headers"], text=True)
    bucket_id = buckets.split()[0]
    tmp = "/tmp/nms-demo-snmp.lp.gz"
    subprocess.check_call(["docker", "exec", c, "influxd", "inspect", "export-lp",
                           "--bucket-id", bucket_id, "--engine-path", "/var/lib/influxdb2/engine",
                           "--start", start, "--end", end, "--compress",
                           "--output-path", tmp], stdout=subprocess.DEVNULL)
    out = os.path.join(out_dir, "snmp.lp.gz")
    subprocess.check_call(["docker", "cp", f"{c}:{tmp}", out], stdout=subprocess.DEVNULL)
    subprocess.call(["docker", "exec", c, "rm", "-f", tmp])
    n = sum(1 for _ in gzip.open(out, "rt", encoding="utf-8"))
    print(f"  InfluxDB network-snmp: {n}점", flush=True)
    return n


RANGE_FIXED = re.compile(r"range\(start: *-\d+[smhd]\)")


def demo_dashboard(d, start_iso, end_iso):
    d = copy.deepcopy(d)
    d["time"] = {"from": start_iso, "to": end_iso}
    d["refresh"] = ""
    d["title"] = d.get("title", "") + " (demo snapshot)"

    def walk(o):
        if isinstance(o, dict):
            o.pop("timeFrom", None)
            o.pop("timeShift", None)
            for k in ("links",):
                if isinstance(o.get(k), list):  # 운영 승인 웹(3001) 링크는 데모에 없다
                    o[k] = [x for x in o[k] if ":3001" not in json.dumps(x)]
            if o.get("id") == "links" and isinstance(o.get("value"), list):  # 필드 override 링크
                o["value"] = [x for x in o["value"] if ":3001" not in json.dumps(x)]
            for k, v in list(o.items()):
                if isinstance(v, str) and "range(start: -" in v:
                    o[k] = RANGE_FIXED.sub("range(start: v.timeRangeStart, stop: v.timeRangeStop)", v)
                else:
                    walk(v)
        elif isinstance(o, list):
            for x in o:
                walk(x)
    walk(d)
    return d


def build_grafana(out_dir, start_iso, end_iso):
    src = os.path.join(ROOT, "config", "grafana", "provisioning")
    dash_dir = os.path.join(out_dir, "dashboards")
    ds_dir = os.path.join(out_dir, "datasources")
    os.makedirs(dash_dir, exist_ok=True)
    os.makedirs(ds_dir, exist_ok=True)
    for f in sorted(glob.glob(os.path.join(src, "dashboards", "nms-*.json"))):
        d = demo_dashboard(json.load(open(f, encoding="utf-8")), start_iso, end_iso)
        json.dump(d, open(os.path.join(dash_dir, os.path.basename(f)), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
    prov = open(os.path.join(src, "dashboards", "network.yaml"), encoding="utf-8").read()
    open(os.path.join(dash_dir, "network.yaml"), "w").write(prov)
    shutil.copy(os.path.join(src, "datasources", "loki.yaml"), ds_dir)
    infl = open(os.path.join(src, "datasources", "influxdb.yaml"), encoding="utf-8").read()
    infl = re.sub(r"(token:\s*).*", r"\g<1>" + DEMO_INFLUX_TOKEN, infl)
    open(os.path.join(ds_dir, "influxdb.yaml"), "w").write(infl)


def secret_scan(env):
    values = {k: env[k] for k in SECRET_KEYS if len(env.get(k, "")) >= 6}
    hits = {}
    paths = [os.path.join(BUILD, "snapshot.json")]
    for sub in ("loki", "influx", "grafana"):  # 추출 결과만 (빌드용 ctx-* 는 제외)
        paths += glob.glob(os.path.join(BUILD, sub, "**", "*"), recursive=True)
    for path in paths:
        if os.path.isdir(path):
            continue
        opener = gzip.open if path.endswith(".gz") else open
        with opener(path, "rt", encoding="utf-8", errors="replace") as f:
            for line in f:
                for k, v in values.items():
                    if v in line:
                        hits[(k, os.path.relpath(path, BUILD))] = hits.get((k, os.path.relpath(path, BUILD)), 0) + 1
                for p in SECRET_PATTERNS:
                    if p.search(line):
                        hits[(p.pattern[:20], os.path.relpath(path, BUILD))] = 1
    return hits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    a = ap.parse_args()
    env = read_env()
    end = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    start = end - dt.timedelta(days=a.days)
    s_iso, e_iso = start.strftime("%Y-%m-%dT%H:%M:%SZ"), end.strftime("%Y-%m-%dT%H:%M:%SZ")
    if os.path.exists(BUILD):
        shutil.rmtree(BUILD)
    os.makedirs(BUILD)
    print(f"스냅샷 기간 {s_iso} ~ {e_iso}")
    counts = export_loki(loki_url(), int(start.timestamp()) * 10**9, int(end.timestamp()) * 10**9,
                         os.path.join(BUILD, "loki"))
    points = export_influx(s_iso, e_iso, os.path.join(BUILD, "influx"))
    build_grafana(os.path.join(BUILD, "grafana", "provisioning"), s_iso, e_iso)
    json.dump({"start": s_iso, "end": e_iso, "loki_lines": counts, "influx_points": points,
               "excluded": ["source_kind=virtualization", "source_kind=probe", "environment=test"]},
              open(os.path.join(BUILD, "snapshot.json"), "w"), indent=1)
    hits = secret_scan(env)
    if hits:
        for (k, p), n in sorted(hits.items()):
            print(f"  !! 비밀값 발견 {k} in {p}: {n}줄")
        sys.exit("비밀값이 들어 있어 중단합니다. build/ 를 공개하지 마세요.")
    print("비밀값 검사 통과 (.env 값·Webhook·API 키 패턴 0건)")


if __name__ == "__main__":
    main()
