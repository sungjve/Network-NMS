"""Incident history to Loki (source_kind=incident_summary) for the Grafana 사건 이력 dashboard (2026-11-20).

Called by ai_analyze.py on every run (dry-run and --call), after the AI step. Only what changed is pushed:

  record=state        one line per change of (notify_hash, lifecycle, AI state, analysis_version): kind, status, root
                      device, target counts, AI confidence / cause summary, first and last times
  record=ai           the full stored AI result (ai_results row, status ok), once per row
  record=evidence     the incident's raw log lines (event time as timestamp), once per event
  record=unclassified unclassified group / record counts
  record=open         open (active, not recovered) incident counts by status and kind
                      (open / unclassified are re-sent every hour even when unchanged, so a 24-hour dashboard
                      always has a current value and "no line" means the worker is not running, not zero)

Stream labels: job=nms, source_kind=incident_summary, environment=network|synthetic, record, incident_id (state / ai /
evidence), device (root device). What was pushed is kept in the same SQLite file (table loki_sync), so a failed push
is retried on the next run and a successful one is never repeated. A push failure never stops the AI worker.
No secrets are written: lines carry incident data only.
"""

import hashlib
import json
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

SYNC_SCHEMA = """
CREATE TABLE IF NOT EXISTS loki_sync (
  incident_id TEXT NOT NULL, item TEXT NOT NULL, pushed_at TEXT NOT NULL, PRIMARY KEY (incident_id, item)
);
"""
STATUS_LABEL = {"open": "감지", "partial_recovery": "부분 복구", "recovered": "복구"}
LIFECYCLE_LABEL = {"active": "진행", "merged": "병합됨", "orphaned": "재분류됨", "superseded": "대체됨"}
KIND_LABEL = {"interface_link_failure": "링크 장애", "port_channel_down": "Port-channel 장애",
              "redundancy_degraded": "이중화 저하", "vpc_peer_link_down": "vPC Peer-link 장애", "vpc_keepalive_down": "vPC Keepalive 장애", "mac_flapping": "MAC flapping(L2 루프 의심)",
              "device_failure_candidate": "장비 장애 후보", "ospf_neighbor_down": "OSPF 이웃 끊김",
              "bgp_neighbor_down": "BGP 이웃 끊김", "hsrp_role_change": "HSRP 역할 변경", "asa_failover": "ASA Failover",
              "stp_loopguard_block": "STP Loop Guard", "stp_rootguard_block": "STP Root Guard",
              "system_memory_alert": "메모리 경보", "cpu_high": "CPU 과부하", "memory_high": "메모리 과다 사용", "device_restart": "장비 재부팅", "address_conflict": "주소 충돌(ARP)", "eem_test": "EEM 모의 시험", "change_verification": "변경 작업 확인", "collection_path_lost": "수집 경로 끊김"}
AI_LABEL = {"pending": "분석 대기", "running": "분석 중", "success": "분석 완료", "failed": "분석 실패",
            "capped": "한도 초과", "skipped": "생략"}
MAX_LINES_PER_PUSH = 2000
EVIDENCE_IN_STATE = 8  # raw lines carried by a decision line (Grafana shows them when the line is clicked, 2026-11-26)
KST = timezone(timedelta(hours=9))
MESSAGE = re.compile(r"^.*?(%[A-Z][A-Z0-9_]*-[0-7]-.*)$")


def _ns(when: datetime) -> str:
    return str(int(when.timestamp() * 1_000_000_000))


def _parse(text: str | None) -> datetime | None:
    if not text:
        return None
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def environment_of(incident: dict, envs: dict) -> str:
    devices = {incident.get("device")} | {t.get("device") for t in incident.get("targets", [])}
    return "synthetic" if any(envs.get(d) == "synthetic" for d in devices) else "network"


def latest_ai(db, row: dict) -> tuple[int | None, dict | None]:
    """(ai_results id, result) for the analysis the incident currently shows, or (None, None)."""
    if not row.get("analyzed_hash"):
        return None, None
    found = db.execute("SELECT id, result FROM ai_results WHERE analysis_hash = ? AND status = 'ok' ORDER BY id DESC LIMIT 1",
                       (row["analyzed_hash"],)).fetchone()
    return (found[0], json.loads(found[1])) if found and found[1] else (None, None)


CAUSE_LABEL = {"bpduguard": "BPDU Guard"}


def kind_label(incident: dict, kind: str | None) -> str | None:
    """Kind shown in Grafana. 2026-12-02: an err-disabled port (remediation_view.py port_block) reads as a port block or loop,
    the same words as the Discord title; the stored kind stays interface_link_failure."""
    block = (incident or {}).get("port_block")
    if block:
        cause = CAUSE_LABEL.get(block.get("cause"), block.get("cause"))
        return f"L2 루프 의심({cause})" if block.get("loop") else f"포트 차단({cause})"
    return KIND_LABEL.get(kind, kind)


def root_device(incident: dict) -> str | None:
    """The failed device for a device-failure candidate (it often sends nothing, so its neighbours' first log would
    otherwise name a neighbour), else the device of the first event."""
    candidates = [c["device"] for c in (incident.get("topology") or {}).get("device_failure_candidates", [])]
    if incident.get("kind") == "device_failure_candidate" and candidates:
        return candidates[0]
    return incident.get("device")


def evidence_lines(incident: dict, events: dict) -> list[str]:
    """The incident's newest raw lines, oldest first: "MM/DD HH:MM:SS DEVICE %FAC-SEV-...: message" (KST)."""
    found = []
    for evidence in incident.get("evidence", []):
        raw = evidence.get("raw") or (events.get(evidence.get("event_id")) or {}).get("raw")
        when = _parse(evidence.get("time"))
        if raw and when:
            m = MESSAGE.match(raw.strip())
            found.append((when, f"{when.astimezone(KST):%m/%d %H:%M:%S} {evidence.get('device') or '?'} {m.group(1) if m else raw.strip()}"))
    found.sort(key=lambda item: item[0])
    return [text for _, text in found[-EVIDENCE_IN_STATE:]]


def state_line(row: dict, incident: dict | None, ai_status: str, ai_result: dict | None, environment: str,
               events: dict | None = None) -> dict:
    incident = incident or {}
    targets = incident.get("targets", [])
    counted = [t for t in targets if t.get("counts_for_status", True)]
    top = ((ai_result or {}).get("cause_candidates") or [{}])[0]
    times = [t.get("last_at") for t in targets if t.get("last_at")]
    status = incident.get("status") or row.get("status")
    candidates = [c["device"] for c in (incident.get("topology") or {}).get("device_failure_candidates", [])]
    return {
        "record": "state", "incident_id": row["incident_id"], "environment": environment,
        "kind": incident.get("kind") or row.get("kind"), "kind_label": kind_label(incident, incident.get("kind") or row.get("kind")),
        "status": status, "status_label": STATUS_LABEL.get(status, status),
        "lifecycle": row["lifecycle"], "lifecycle_label": LIFECYCLE_LABEL.get(row["lifecycle"], row["lifecycle"]),
        "successor_id": row.get("successor_id"),
        "root_device": root_device(incident), "first_log_device": incident.get("device"),
        "root_interface": incident.get("interface") or incident.get("neighbor"),
        "failure_candidates": candidates,
        "targets_total": len(counted), "targets_down": sum(1 for t in counted if t.get("state") == "active"),
        "targets": [f"{t.get('device')} {t.get('interface') or t.get('neighbor') or t.get('scope') or '-'}" for t in targets[:12]],
        "ai_status": ai_status, "ai_status_label": AI_LABEL.get(ai_status, ai_status),
        "confidence": top.get("confidence"), "ai_cause": top.get("cause"), "ai_basis": top.get("basis"),
        "ai_impact": (ai_result or {}).get("impact"),
        "analysis_version": row.get("analysis_version"),
        "first_at": incident.get("time") or row.get("root_time"), "detected_at": row.get("detected_at"),
        "last_event_at": max(times) if times else incident.get("time"),
        "evidence_lines": evidence_lines(incident, events or {}),
        "evidence_total": sum(1 for e in incident.get("evidence", []) if e.get("event_id")),
    }


def build_streams(db, rows: list[dict], incidents: dict, events: dict, envs: dict, unclassified: list[dict] | None,
                  now: datetime, effective_status, evidence_dir: Path | None = None,
                  automation: Path | None = None, result_dirs: dict | None = None) -> tuple[list[dict], list[tuple[str, str]]]:
    """(Loki streams, loki_sync keys) for everything not yet pushed."""
    done = {(i, item) for i, item in db.execute("SELECT incident_id, item FROM loki_sync")}
    jobs = load_jobs(automation) if automation is not None else None
    streams, keys = {}, []

    def add(labels: dict, ts: str, line: dict, key: tuple[str, str]):
        stream = streams.setdefault(tuple(sorted(labels.items())), {"stream": labels, "values": []})
        stream["values"].append([ts, json.dumps(line, ensure_ascii=False, sort_keys=True)])
        keys.append(key)

    env_of_row = {}
    for row in rows:
        incident = incidents.get(row["incident_id"])
        if incident is None and row["lifecycle"] == "active":
            continue  # snapshot not written yet
        environment = environment_of(incident or {}, envs) if incident else env_of_row.get(row.get("successor_id"), "network")
        if incident is None:  # merged / orphaned: environment from its devices is unknown here; use the stored one
            prior = db.execute("SELECT item FROM loki_sync WHERE incident_id = ? AND item LIKE 'env:%'", (row["incident_id"],)).fetchone()
            environment = prior[0][4:] if prior else environment
        env_of_row[row["incident_id"]] = environment
        base = {"job": "nms", "source_kind": "incident_summary", "environment": environment,
                "incident_id": row["incident_id"], "device": root_device(incident or {}) or "unknown"}
        ai_id, ai_result = latest_ai(db, row)
        ai_status = effective_status(row)
        state_key = hashlib.sha1(json.dumps([row.get("notify_hash"), row["lifecycle"], ai_status, row.get("analysis_version"),
                                             ai_id], default=str).encode()).hexdigest()[:16]
        # 2026-12-01: the builder commits the state table just before it swaps the snapshot file. A sync in between paired the
        # new row with the old incident, wrote the old status and marked the new key as done. Wait for the next run instead.
        behind = incident is not None and row["lifecycle"] == "active" and incident.get("status") != row.get("status")
        if not behind and (row["incident_id"], f"state:{state_key}") not in done:
            add(base | {"record": "state"}, _ns(now), state_line(row, incident, ai_status, ai_result, environment, events),
                (row["incident_id"], f"state:{state_key}"))
            if (row["incident_id"], f"env:{environment}") not in done:
                keys.append((row["incident_id"], f"env:{environment}"))
        for result_id, result_text, version, model, finished, usage in db.execute(
                "SELECT id, result, analysis_version, model, finished_at, usage FROM ai_results "
                "WHERE incident_id = ? AND status = 'ok' ORDER BY id", (row["incident_id"],)):
            if (row["incident_id"], f"ai:{result_id}") in done or not result_text:
                continue
            used = json.loads(usage or "{}")
            add(base | {"record": "ai"}, _ns(_parse(finished) or now),
                {"record": "ai", "incident_id": row["incident_id"], "analysis_version": version, "model": used.get("model") or model,
                 "finished_at": finished, "prompt_tokens": used.get("prompt_tokens"), "completion_tokens": used.get("completion_tokens"),
                 "result": json.loads(result_text)}, (row["incident_id"], f"ai:{result_id}"))
        if evidence_dir is not None and incident is not None:
            collected_lines(add, keys, base, row["incident_id"], evidence_dir, done)
        if jobs and incident is not None:
            job_lines(add, keys, base, incident, jobs, result_dirs or {}, done)
        for evidence in (incident or {}).get("evidence", []):
            event_id = evidence.get("event_id")
            raw = evidence.get("raw") or (events.get(event_id) or {}).get("raw")
            when = _parse(evidence.get("time"))
            if not event_id or not raw or when is None or (row["incident_id"], f"ev:{event_id}") in done:
                continue
            add(base | {"record": "evidence", "device": evidence.get("device") or "unknown"}, _ns(when),
                {"record": "evidence", "incident_id": row["incident_id"], "device": evidence.get("device"),
                 "kind": evidence.get("kind"), "state": evidence.get("state"), "event_id": event_id,
                 "unverified_format": bool(evidence.get("unverified_format")), "raw": raw},
                (row["incident_id"], f"ev:{event_id}"))
    hour = now.astimezone(timezone.utc).strftime("%Y%m%d%H")
    by_env = {}
    for row in rows:
        incident = incidents.get(row["incident_id"])
        if row["lifecycle"] == "active" and incident is not None:
            by_env.setdefault(env_of_row.get(row["incident_id"], "network"), []).append(incident)
    if not by_env:
        by_env = {("synthetic" if envs and all(v == "synthetic" for v in envs.values()) else "network"): []}
    for environment, open_incidents in sorted(by_env.items()):
        still = [i for i in open_incidents if i.get("status") != "recovered"]
        summary = {"record": "open", "environment": environment, "open_total": len(still),
                   "open_detected": sum(1 for i in still if i.get("status") == "open"),
                   "open_partial": sum(1 for i in still if i.get("status") == "partial_recovery"),
                   "recovered_active": sum(1 for i in open_incidents if i.get("status") == "recovered"),
                   "by_kind": {KIND_LABEL.get(k, k): sum(1 for i in still if i.get("kind") == k)
                               for k in sorted({i.get("kind") for i in still})}}
        key = hashlib.sha1(json.dumps([summary, hour], sort_keys=True).encode()).hexdigest()[:16]
        if ("-", f"open:{environment}:{key}") not in done:
            add({"job": "nms", "source_kind": "incident_summary", "environment": environment, "record": "open"},
                _ns(now), summary, ("-", f"open:{environment}:{key}"))
    if unclassified is not None:
        groups = [g for g in unclassified if g.get("device")]
        environment = "synthetic" if groups and all(envs.get(g["device"]) == "synthetic" for g in groups) else \
            ("synthetic" if envs and all(v == "synthetic" for v in envs.values()) else "network")
        summary = {"record": "unclassified", "environment": environment, "groups": len(groups),
                   "records": sum(int(g.get("count") or 0) for g in groups),
                   "by_device": {d: sum(int(g.get("count") or 0) for g in groups if g["device"] == d)
                                 for d in sorted({g["device"] for g in groups})},
                   "by_reason": {r: sum(int(g.get("count") or 0) for g in groups if g.get("reason") == r)
                                 for r in sorted({g.get("reason") or "-" for g in groups})}}
        key = hashlib.sha1(json.dumps([summary, hour], sort_keys=True).encode()).hexdigest()[:16]
        if ("-", f"unclassified:{key}") not in done:
            add({"job": "nms", "source_kind": "incident_summary", "environment": environment, "record": "unclassified"},
                _ns(now), summary, ("-", f"unclassified:{key}"))
    return list(streams.values()), keys


def push(url: str, streams: list[dict], timeout: float = 5) -> bool:
    body = json.dumps({"streams": streams}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def prepare(db, rows: list[dict], incidents: dict, events: dict, envs: dict, unclassified: list[dict] | None,
            now: datetime, effective_status, evidence_dir: Path | None = None,
            automation: Path | None = None, result_dirs: dict | None = None) -> tuple[list[dict], list[tuple[str, str]]]:
    """Under the state lock: what to push (streams) and what to record afterwards (keys)."""
    db.executescript(SYNC_SCHEMA)
    return build_streams(db, rows, incidents, events, envs, unclassified, now, effective_status, evidence_dir,
                         automation, result_dirs)


KST = timezone(timedelta(hours=9))


def collected_lines(add, keys: list, base: dict, incident_id: str, evidence_dir: Path, done: set) -> None:
    """record=collected (2026-12-03): every show command Ansible ran for the incident and its output, so Grafana can show
    them next to the AI analysis. Outputs were masked when collected (evidence_collect.py). One push per file version."""
    path = evidence_dir / incident_id / "evidence.json"
    try:
        version = path.stat().st_mtime_ns
    except OSError:
        return
    marker = (incident_id, f"colfile:{version}")
    if marker in done:
        return
    try:
        evidence = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    for device in evidence.get("devices") or []:
        name = device.get("device") or "unknown"
        when = _parse(device.get("collected_at"))
        if when is None:
            continue
        kst = when.astimezone(KST).strftime("%m-%d %H:%M:%S")
        items = [(o.get("command"), o.get("output") or "", bool(o.get("truncated"))) for o in device.get("outputs") or []]
        items += [(e.get("command") or "(접속)", f"(수집 실패: {e.get('error')})", False) for e in device.get("errors") or []]
        for i, (command, output, truncated) in enumerate(items):
            # newest-first panels: the first command gets the latest stamp so a collection reads top to bottom in order
            add(base | {"record": "collected", "device": name}, str(int(when.timestamp() * 1e9) + len(items) - 1 - i),
                {"record": "collected", "incident_id": incident_id, "device": name, "os": device.get("os"),
                 "command": command, "output": output + ("\n…(출력이 길어 잘림)" if truncated else ""),
                 "collected_at": device.get("collected_at"), "collected_kst": kst, "status": device.get("status")},
                (incident_id, f"col:{version}:{name}:{i}"))
    keys.append(marker)   # recorded only after a successful push, like every other key


def load_jobs(path: Path) -> dict:
    """Detector jobs from data/automation/automation-events.jsonl: {"jobs": {job id: {"start", "end"}}, "by_trigger":
    {builder event id: [job ids]}}. Only jobs written after 2026-12-03 carry trigger_event_ids."""
    jobs, by_trigger = {}, {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {"jobs": jobs, "by_trigger": by_trigger}
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        job_id = row.get("event_id")
        if not isinstance(row, dict) or not job_id or row.get("phase") not in ("start", "end"):
            continue
        jobs.setdefault(job_id, {})[row["phase"]] = row
        for trigger in row.get("trigger_event_ids") or []:
            if job_id not in by_trigger.setdefault(trigger, []):
                by_trigger[trigger].append(job_id)
    return {"jobs": jobs, "by_trigger": by_trigger}


JOB_FIELDS = ("device", "job", "event_type", "intf", "ports", "vlan", "mode", "status", "rc", "duration_sec", "dry_run",
              "reason", "request_id")


def job_lines(add, keys: list, base: dict, incident: dict, jobs: dict, result_dirs: dict, done: set) -> None:
    """record=ansible_job / ansible_output (2026-12-03, NMS 6): the detector jobs of this incident. A job belongs to the
    incident only when a line that started it is in the incident's evidence (link "trigger") or the port-block view
    named it (link "remediation"); never by time alone. One push per finished job; its show outputs go with it."""
    incident_id = incident["incident_id"]
    evidence = {e.get("event_id"): e for e in incident.get("evidence") or [] if e.get("event_id")}
    linked = {}
    for event_id in evidence:
        for job_id in jobs["by_trigger"].get(event_id, []):
            linked.setdefault(job_id, "trigger")
    remediation = (incident.get("remediation") or {}).get("event_id")
    if remediation:
        linked.setdefault(remediation, "remediation")
    for job_id, link in linked.items():
        job = jobs["jobs"].get(job_id) or {}
        end, start = job.get("end"), job.get("start") or {}
        if end is None or (incident_id, f"job:{job_id}") in done:
            continue                                    # running jobs wait for their end line
        first = start or end
        when = _parse(first.get("ts"))
        if when is None:
            continue
        line = {"record": "ansible_job", "incident_id": incident_id, "job_id": job_id, "link": link,
                "started_at": first.get("ts"), "ended_at": end.get("ts"),
                "started_kst": when.astimezone(KST).strftime("%m-%d %H:%M:%S"),
                **{k: end.get(k, first.get(k)) for k in JOB_FIELDS if end.get(k, first.get(k)) not in (None, "", [])},
                "trigger": [{"event_id": t, "time": evidence[t].get("time"), "raw": evidence[t].get("raw")}
                            for t in (first.get("trigger_event_ids") or end.get("trigger_event_ids") or []) if t in evidence]}
        if end.get("approved_by"):
            line["approved_by"] = str(end["approved_by"]).split("@")[0]   # login only; the address stays on the server
        device = line.get("device") or "unknown"
        add(base | {"record": "ansible_job", "device": device}, str(int(when.timestamp() * 1e9)), line,
            (incident_id, f"job:{job_id}"))
        result = read_result(result_dirs.get(line.get("job")), job_id, device)
        if result:
            items = [(o.get("command"), o.get("output") or "", bool(o.get("truncated"))) for o in result.get("outputs") or []]
            items += [(e.get("command") or "(접속)", f"(수집 실패: {e.get('error')})", False) for e in result.get("errors") or []]
            at = _parse(result.get("collected_at")) or when
            kst = at.astimezone(KST).strftime("%m-%d %H:%M:%S")
            for i, (command, output, truncated) in enumerate(items):
                add(base | {"record": "ansible_output", "device": device}, str(int(at.timestamp() * 1e9) + len(items) - 1 - i),
                    {"record": "ansible_output", "incident_id": incident_id, "job_id": job_id, "job": line.get("job"),
                     "device": device, "command": command, "output": output + ("\n…(출력이 길어 잘림)" if truncated else ""),
                     "collected_at": result.get("collected_at"), "collected_kst": kst, "status": result.get("status")},
                    (incident_id, f"jobout:{job_id}:{i}"))


def read_result(folder: Path | None, job_id: str, device: str) -> dict | None:
    if folder is None or not re.fullmatch(r"[A-Za-z0-9_.-]+", f"{job_id}_{device}"):
        return None
    try:
        return json.loads((folder / f"{job_id}_{device}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def send(url: str, streams: list[dict]) -> bool:
    """Outside the lock (network). Large first pushes go one stream at a time."""
    if not streams:
        return True
    if sum(len(s["values"]) for s in streams) > MAX_LINES_PER_PUSH:
        return all(push(url, [s]) for s in streams)
    return push(url, streams)


def record(db, keys: list[tuple[str, str]], now: datetime) -> None:
    """Under the lock again, only after a successful push: these items are never sent twice."""
    with db:
        db.executemany("INSERT OR IGNORE INTO loki_sync VALUES (?, ?, ?)", [(i, k, now.isoformat()) for i, k in keys])
