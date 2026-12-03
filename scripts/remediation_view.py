#!/usr/bin/env python3
"""Port-block view for incidents (2026-12-02): BPDU Guard err-disable, L2 loop suspicion, and automation results.

The incident kind stays interface_link_failure (link kinds drive topology decisions in many places).
This module only adds two keys, after the incidents are assembled:

  port_block   {"cause": "bpduguard", "loop": bool, "loop_ports": [...]}  - from the incident's own err-disable evidence;
               loop = two or more bpduguard ports on the same device within LOOP_WINDOW_SEC (detector.py uses the same rule)
  remediation  the latest detector job for this device/port (data/automation/automation-events.jsonl):
               {"event_id", "job", "mode", "approved_by", "status", "started_at", "ended_at", "duration_sec"}
               status "running" while only the start line exists.

Nothing here changes grouping, status or recovery. A missing or unreadable automation file means no remediation key.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

FILE_NAME = "automation-events.jsonl"     # data/automation/, next to data/incidents/
LOOP_WINDOW_SEC = 10
MATCH_BEFORE = timedelta(seconds=10)      # a job that started just before the incident time (clock skew) still belongs to it
MATCH_AFTER = timedelta(minutes=30)       # approved recovery after the loop cause is removed can come much later
JOBS = {"recover", "loop"}


def port_key(name: str | None) -> str:
    """Ethernet2/1, Et2/1, Eth2/1 -> et2/1 (two-letter type + numbers)."""
    match = re.match(r"\s*([A-Za-z]{2})[A-Za-z-]*\s*([0-9/.:]+)\s*$", name or "")
    return f"{match[1].lower()}{match[2]}" if match else (name or "").strip().lower()


def _time(text: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None


def load(path: Path) -> list[dict]:
    """Automation lines (start and end) for port jobs. Bad lines are skipped."""
    rows = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return rows
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("job") in JOBS and _time(row.get("ts")):
            rows.append(row)
    return rows


def _block(incident: dict) -> dict | None:
    for event in incident.get("evidence", []):
        if event.get("err_disabled") and event.get("device") == incident.get("device"):
            return event
    return None


def jobs(rows: list[dict]) -> list[dict]:
    """One entry per event_id: start time from the start line, result from the end line."""
    out: dict[str, dict] = {}
    for row in rows:
        job = out.setdefault(row.get("event_id") or "", {"event_id": row.get("event_id"), "job": row.get("job"),
                                                         "device": row.get("device"), "status": "running"})
        job["ports"] = sorted({port_key(p) for p in [row.get("intf"), *(row.get("ports") or [])] if p})
        job["mode"] = row.get("mode") or "auto"
        if row.get("approved_by"):
            job["approved_by"] = row["approved_by"]
        if row.get("phase") == "start":
            job["started_at"] = row["ts"]
        elif row.get("phase") == "end":
            job.update(status=row.get("status") or "failed", ended_at=row["ts"], duration_sec=row.get("duration_sec"))
            job.setdefault("started_at", row["ts"])
    return [j for j in out.values() if j["event_id"]]


def mark(incidents: list[dict], path: Path | None) -> int:
    """Add port_block / remediation to incidents. Returns how many incidents got a remediation entry."""
    blocks = []
    for incident in incidents:
        event = _block(incident)
        if event is None:
            continue
        at = _time(event.get("time")) or _time(incident.get("time"))
        incident["port_block"] = {"cause": event["err_disabled"], "loop": False, "loop_ports": []}
        if at:
            blocks.append((incident, at))
    for incident, at in blocks:
        if incident["port_block"]["cause"] != "bpduguard":
            continue
        near = sorted({other.get("interface") for other, t in blocks
                       if other.get("device") == incident.get("device") and other["port_block"]["cause"] == "bpduguard"
                       and abs((t - at).total_seconds()) <= LOOP_WINDOW_SEC})
        if len(near) >= 2:
            incident["port_block"].update(loop=True, loop_ports=near)
    if not blocks or path is None:
        return 0
    found = jobs(load(path))
    attached = 0
    for incident, at in blocks:
        key = port_key(incident.get("interface"))
        # a job belongs to this block only until the next block of the same port (2026-12-02 replay: an earlier
        # block took the later block's job). MATCH_BEFORE lets a job start up to 10 s before its block time.
        later = [t for other, t in blocks if other.get("device") == incident.get("device")
                 and port_key(other.get("interface")) == key and t > at]
        until = min([at + MATCH_AFTER, *[t - MATCH_BEFORE for t in later]])
        mine = [j for j in found if j["device"] == incident.get("device") and key in j["ports"]
                and (start := _time(j.get("started_at"))) and at - MATCH_BEFORE <= start <= until]
        recover = [j for j in mine if j["job"] == "recover"]
        pick = max(recover or mine, key=lambda j: j["started_at"], default=None)
        if pick:
            incident["remediation"] = {k: pick[k] for k in ("event_id", "job", "mode", "approved_by", "status",
                                                            "started_at", "ended_at", "duration_sec") if k in pick}
            attached += 1
    return attached
