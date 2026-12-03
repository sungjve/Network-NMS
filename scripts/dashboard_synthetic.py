#!/usr/bin/env python3
"""Feed synthetic scenarios through one pipeline (like production) so the Grafana dashboards show environment=synthetic
data: Loki source_kind=synthetic raw logs, InfluxDB nms_synthetic SNMP and incident_summary history (2026-11-20).

  python3 scripts/dashboard_synthetic.py --loki-url http://<loki container IP>:3100
  python3 scripts/dashboard_synthetic.py --loki-url ... --ai-replay cc1_total_down=<result.json> ...

Default scenarios, 10 minutes apart and ending about 6 minutes before now:
  A  CC1 E1/4 단일 Down -> 60 s 뒤 복구   (built twice, so the history shows 감지 then 복구)
  B  1F1 업링크 전체 Down
  C  CC1 전체 Down
All three go into ONE input / SQLite (data/validation/<date>/dashboards/), so open-incident counts add up as in
production. A's recovery is appended before B and C arrive (arrival in time order; a recovery that arrives after later
incidents makes the builder recompute and can give those incidents new ids).

AI: no OpenAI call is ever made here. Without --ai-replay the incidents stay "분석 대기" (the AI panels show no data).
--ai-replay NAME=FILE stores an earlier real result (a JSON file with "result", or an ai_results SQLite) for that
scenario, marked usage.replayed_from. Production paths (data/incidents, data/ai) and buckets are never used.
"""
import argparse
import json
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import incident_builder as builder  # noqa: E402
import incident_state as state  # noqa: E402
import simulate as sim  # noqa: E402

INVENTORY_PATH = ROOT / "config/inventory.synthetic.csv"
PRODUCTION = (ROOT / "data/incidents", ROOT / "data/ai")
DOWN_UP = {"name": "cc1_e1_4_down_recover", "description": "CC1 E1/4 단일 Down 후 60초 뒤 복구",
           "events": [{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}},
                      {"at": 60, "port_up": {"device": "CC1", "port": "E1/4"}}],
           "expect": {"incidents": 1}}


def scenarios() -> list[dict]:
    return [DOWN_UP] + [yaml.safe_load((ROOT / f"scenarios/{n}.yaml").read_text(encoding="utf-8"))
                        for n in ("1f1_uplinks_all_down", "cc1_total_down")]


def refuse_production(out: Path) -> None:
    resolved = out.resolve()
    if any(str(resolved).startswith(str(p.resolve())) for p in PRODUCTION):
        raise SystemExit(f"refused: {out} is a production path")


def split_late(records: list[dict], base: datetime, seconds: float) -> tuple[list[dict], list[dict]]:
    """(arrives in the first build, arrives in the second build)."""
    cut = base + timedelta(seconds=seconds)
    first = [r for r in records if datetime.fromisoformat(r["received_at"]) <= cut]
    return first, [r for r in records if datetime.fromisoformat(r["received_at"]) > cut]


def replay_result(path: Path) -> dict:
    if path.suffix == ".json":
        return json.loads(path.read_text(encoding="utf-8"))["result"]
    with sqlite3.connect(path) as db:
        return json.loads(db.execute("SELECT result FROM ai_results WHERE status = 'ok' ORDER BY id DESC").fetchone()[0])


def run(cmd: list) -> str:
    done = subprocess.run(cmd, capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit(f"failed: {cmd[1]}\n{done.stdout[-600:]}{done.stderr[-600:]}")
    return done.stdout.strip().splitlines()[-1] if done.stdout.strip() else ""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--loki-url", required=True, help="Loki base URL (container IP; Loki is not published on the host)")
    parser.add_argument("--influx-url", default="http://127.0.0.1:8086")
    parser.add_argument("--out", type=Path, default=ROOT / "data/validation" / datetime.now(sim.SEOUL).strftime("%Y-%m-%d") / "dashboards")
    parser.add_argument("--ai-replay", action="append", default=[], metavar="SCENARIO=FILE")
    parser.add_argument("--gate-wait", type=float, default=61.0, help="seconds to wait for the AI start gate (60 s after detection)")
    args = parser.parse_args()
    refuse_production(args.out)
    replay = dict(item.split("=", 1) for item in args.ai_replay)
    inventory = sim.load_inventory(INVENTORY_PATH)
    topology = builder.load_topology(ROOT / "config/topology-links.csv")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    plan = [(s, now - timedelta(minutes=30 - 10 * i)) for i, s in enumerate(scenarios())]
    run_tag = "dash-" + datetime.now(sim.SEOUL).strftime("%Y%m%d%H%M%S")
    args.out.mkdir(parents=True, exist_ok=True)
    for old in args.out.glob("result*"):
        old.unlink()
    source, output = args.out / "input.jsonl", args.out / "result.jsonl"
    batches, lines_all = [[], []], []
    for scenario, base in plan:
        records, lines = sim.generate_all(scenario, inventory, topology, base, 0, {"snmp": {"enabled": True}, "eem": True})
        print(f"{scenario['name']}: records={len(records)} snmp={len(lines)} loki={sim.push_loki(args.loki_url, scenario['name'], records, inventory)}")
        lines_all += lines
        if scenario is DOWN_UP:
            first, late = split_late(records, base, 30)
            batches[0] += first
            batches[1] += late
        else:
            batches[1] += records
    print("influx:", sim.write_influx(args.influx_url, "network-nms", sim.SYNTHETIC_BUCKET, builder.influx_token() or "",
                                      sim.tag_lines(lines_all, "sim_run", run_tag)))
    config = yaml.safe_load((ROOT / "config/ai.yaml").read_text(encoding="utf-8"))
    config["loki_push_url"] = args.loki_url.rstrip("/") + "/loki/api/v1/push"
    (args.out / "ai.yaml").write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
    build = [sys.executable, str(ROOT / "scripts/incident_builder.py"), "--input", str(source), "--output", str(output),
             "--inventory", str(INVENTORY_PATH), "--neighbors", str(ROOT / "config/incident-neighbors.csv"),
             "--snmp-source", "influx", "--snmp-bucket", sim.SYNTHETIC_BUCKET, "--snmp-tag", f"sim_run={run_tag}"]
    sync = [sys.executable, str(ROOT / "scripts/ai_analyze.py"), "--state", str(output.with_suffix(".sqlite")),
            "--incidents", str(output), "--events", str(output.with_suffix(".events.jsonl")), "--inventory", str(INVENTORY_PATH),
            "--config", str(args.out / "ai.yaml"), "--dryrun-dir", str(args.out / "ai-dryrun")]  # dry-run: history only
    key = lambda r: r["received_at"]
    for number, batch in enumerate(batches, 1):
        with source.open("a", encoding="utf-8") as stream:
            stream.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in sorted(batch, key=key))
        print(f"build {number}:", run(build))
        print(f"sync {number} :", run(sync))
    if replay:
        print(f"waiting {args.gate_wait:.0f} s for the AI start gate ...")
        time.sleep(args.gate_wait)
        print("build 3:", run(build))
        incidents = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines() if line]
        name_of = {}
        for incident in incidents:
            when = datetime.fromisoformat(incident["time"].replace("Z", "+00:00"))
            name_of[incident["incident_id"]] = min(plan, key=lambda p: abs((when - p[1]).total_seconds()))[0]["name"]
        db = sqlite3.connect(output.with_suffix(".sqlite"))
        db.row_factory = sqlite3.Row
        for row in state.rows(db):
            name = name_of.get(row["incident_id"])
            if name not in replay or not state.ai_due(row, datetime.now(timezone.utc)):
                continue
            at = datetime.now(timezone.utc)
            with db:
                version = state.ai_claim(db, row["incident_id"], at)
                state.ai_finish(db, row["incident_id"], version, True, at)
                current = dict(db.execute("SELECT * FROM incident_state WHERE incident_id = ?", (row["incident_id"],)).fetchone())
                db.execute("INSERT INTO ai_results (incident_id, analysis_version, analysis_hash, model, started_at, finished_at, "
                           "status, result, usage, error, payload_chars, truncated) VALUES (?, ?, ?, ?, ?, ?, 'ok', ?, ?, NULL, 0, '{}')",
                           (row["incident_id"], version, current["analysis_hash"], config.get("model") or "", at.isoformat(), at.isoformat(),
                            json.dumps(replay_result(Path(replay[name])), ensure_ascii=False),
                            json.dumps({"model": config.get("model"), "replayed_from": replay[name]})))
            print(f"AI replay: {row['incident_id']} ({name})")
        db.close()
        print("sync 3 :", run(sync))
    for incident in [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines() if line]:
        print(f"  {incident['incident_id']} {incident['kind']:26} {incident['status']}")
    print(f"out={args.out} sim_run={run_tag}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
