#!/usr/bin/env python3
"""Approved port recovery from the web page (2026-12-02): shared rules for close_web.py and detector.py.

The web page only appends a request line here; it holds no device credentials. detector.py follows this file,
re-checks every request with validate(), and runs the Ansible port recovery under its own credentials.

  data/remediation/approval-requests.jsonl  (append-only, one JSON object per line)
  {"request_id", "at", "by", "action": "check"|"recover", "device", "intf", "cause": "bpduguard"|"l2_loop", "incident_id"}

check   = dry_run (evidence only, no change). The result says whether the port is still err-disabled.
recover = shutdown / no shutdown + 30 s watch. Only after a passing check of the same port within CHECK_VALID.
"""
from __future__ import annotations

import fcntl
import json
import re
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / "data/remediation/approval-requests.jsonl"
AUTOMATION = ROOT / "data/automation/automation-events.jsonl"
ACTIONS = {"check", "recover"}
CAUSES = {"bpduguard", "l2_loop"}
FRESH = timedelta(minutes=2)          # a request older than this is ignored (no replay after a restart)
CHECK_VALID = timedelta(minutes=10)   # recover needs a passing check of the same port this recent
INTF = re.compile(r"Et\d+/\d+")
DEVICE = re.compile(r"[A-Za-z0-9_-]{1,32}")
BY = re.compile(r"[^\s@]{1,60}@[0-9a-fA-F.:]{1,45}")


def short_intf(name: str) -> str:
    match = re.fullmatch(r"\s*(?:Ethernet|Eth|Et)\s*(\d+/\d+)\s*", name or "", re.I)
    return f"Et{match[1]}" if match else ""


def parse(text: str) -> datetime | None:
    try:
        value = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    return value if value.tzinfo else None


def make(action: str, device: str, intf: str, cause: str, by: str, incident_id: str, now: datetime) -> dict:
    return {"request_id": secrets.token_hex(8), "at": now.astimezone(timezone.utc).isoformat(), "by": by,
            "action": action, "device": device, "intf": short_intf(intf), "cause": cause, "incident_id": incident_id}


def append(path: Path, row: dict) -> None:
    with path.open("a", encoding="utf-8") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def validate(row: dict, now: datetime, devices: set) -> str | None:
    """None if the request may run, else the reason. The detector calls this before anything touches a device."""
    if not isinstance(row, dict):
        return "형식 오류"
    if row.get("action") not in ACTIONS:
        return "알 수 없는 작업"
    if row.get("cause") not in CAUSES:
        return "허용 원인 아님"
    if not DEVICE.fullmatch(str(row.get("device") or "")) or row.get("device") not in devices:
        return "승인 복구 대상 장비 아님"
    if not INTF.fullmatch(str(row.get("intf") or "")):
        return "포트 이름 오류"
    if not BY.fullmatch(str(row.get("by") or "")):
        return "승인자 없음"
    if not re.fullmatch(r"[0-9a-f]{16}", str(row.get("request_id") or "")):
        return "요청 ID 오류"
    at = parse(row.get("at"))
    if at is None or not (now - FRESH <= at <= now + timedelta(seconds=30)):
        return "오래된 요청"
    return None


def eligible(incidents: list[dict]) -> list[dict]:
    """Ports the page offers: open incidents with an err-disabled port block (remediation_view.py)."""
    out = []
    for incident in incidents:
        block = incident.get("port_block") or {}
        intf = short_intf(incident.get("interface") or "")
        if incident.get("status") == "recovered" or not block or not intf:
            continue
        cause = "l2_loop" if block.get("loop") else block.get("cause")
        if cause not in CAUSES:
            continue
        out.append({"incident_id": incident["incident_id"], "device": incident.get("device"), "intf": intf, "cause": cause,
                    "loop_ports": [short_intf(p) for p in block.get("loop_ports") or []],
                    "remediation": incident.get("remediation") or {}, "time": incident.get("time")})
    return sorted(out, key=lambda r: (r["device"], r["intf"]))


def results(path: Path = AUTOMATION) -> dict:
    """request_id -> latest automation line (start or end) written for it by the detector."""
    found = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return found
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("request_id"):
            found[row["request_id"]] = row
    return found


def load(path: Path = FILE) -> list[dict]:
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
        if isinstance(row, dict):
            rows.append(row)
    return rows
