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
              "system_memory_alert": "메모리 경보", "cpu_high": "CPU 과부하", "memory_high": "메모리 과다 사용", "device_restart": "장비 재부팅", "address_conflict": "주소 충돌(ARP)", "eem_test": "EEM 모의 시험", "collection_path_lost": "수집 경로 끊김"}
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
        "kind": incident.get("kind") or row.get("kind"), "kind_label": KIND_LABEL.get(incident.get("kind") or row.get("kind"), incident.get("kind") or row.get("kind")),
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
                  now: datetime, effective_status) -> tuple[list[dict], list[tuple[str, str]]]:
    """(Loki streams, loki_sync keys) for everything not yet pushed."""
    done = {(i, item) for i, item in db.execute("SELECT incident_id, item FROM loki_sync")}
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
        if (row["incident_id"], f"state:{state_key}") not in done:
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
            now: datetime, effective_status) -> tuple[list[dict], list[tuple[str, str]]]:
    """Under the state lock: what to push (streams) and what to record afterwards (keys)."""
    db.executescript(SYNC_SCHEMA)
    return build_streams(db, rows, incidents, events, envs, unclassified, now, effective_status)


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
