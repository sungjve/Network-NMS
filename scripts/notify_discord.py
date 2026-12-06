#!/usr/bin/env python3
"""Discord notification worker for Network_NMS incidents (dry-run unless --send).

Reads incident_state (which notifications are due) and the incident snapshot written by incident_builder.py,
then creates one Discord webhook message per incident and edits that same message afterwards
(detected -> updated / partial_recovery / recovered, merged, reclassified).

- dry-run (default): nothing is sent and incident_state is not changed; the would-be requests are appended
  once per (incident, state, notify_hash) to data/notify/dry-run.jsonl.
- --send: real webhook calls. The webhook URL comes only from DISCORD_WEBHOOK (environment, else .env) and is
  never printed. Every request carries allowed_mentions {"parse": []} so @everyone / @here / roles never ping.
- Failures never affect the builder: this runs as its own oneshot unit started after each builder run.
"""

import argparse
import csv
import fcntl
import importlib.util
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode  # noqa: F401 - parse_qs / unquote are used by tests to read links back
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATE = ROOT / "data/incidents/incident-snapshot.sqlite"
DEFAULT_INCIDENTS = ROOT / "data/incidents/incident-snapshot.jsonl"
DEFAULT_CONFIG = ROOT / "config/notify.yaml"
DEFAULT_LEDGER = ROOT / "data/notify/dry-run.jsonl"
SEOUL = ZoneInfo("Asia/Seoul")
COLORS = {"red": 0xE74C3C, "orange": 0xE67E22, "yellow": 0xF1C40F, "green": 0x2ECC71, "gray": 0x95A5A6}
STATE_LABEL = {"detected": "감지", "updated": "갱신", "partial_recovery": "부분 복구", "recovered": "복구",
               "merged": "병합됨", "reclassified": "재분류됨"}
STATUS_LABEL = {"open": "장애 중", "partial_recovery": "부분 복구", "recovered": "복구"}
KIND_LABEL = {"interface_link_failure": "링크 장애", "port_channel_down": "Port-channel 장애",
              "redundancy_degraded": "이중화 저하", "vpc_peer_link_down": "vPC Peer-link 장애", "vpc_keepalive_down": "vPC Keepalive 장애", "mac_flapping": "MAC flapping(L2 루프 의심)", "asa_failover": "ASA Failover", "cpu_high": "CPU 과부하", "memory_high": "메모리 과다 사용", "device_restart": "장비 재부팅", "address_conflict": "주소 충돌(ARP)", "eem_test": "EEM 모의 시험", "change_verification": "변경 작업 확인", "collection_path_lost": "수집 경로 끊김",
              "device_failure_candidate": "장비 장애 후보", "ospf_neighbor_down": "OSPF 이웃 끊김",
              "bgp_neighbor_down": "BGP 이웃 끊김", "hsrp_role_change": "HSRP 역할 변경"}
ALIVE_ISOLATED = "연결 링크 대부분 장애(장비는 응답 중)"
PRIORITY = {"detected": 0, "recovered": 1, "partial_recovery": 2, "updated": 3, "merged": 4, "reclassified": 5}
# Discord embed limits (https://discord.com/developers/docs/resources/message#embed-object-embed-limits)
TITLE_MAX, FIELD_NAME_MAX, FIELD_VALUE_MAX, FIELDS_MAX, EMBED_TOTAL_MAX, CONTENT_MAX = 256, 256, 1024, 25, 6000, 2000
TARGET_LINES = 8
RATE_LIMIT_SLEEP_MAX = 5.0  # wait for Retry-After up to this long inside one run; longer counts as a failure
PRODUCTION_PATHS = (ROOT / "data/incidents",)


def load_module(name: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


state = load_module("incident_state")
builder = load_module("incident_builder")


# ---------------------------------------------------------------- config / inputs

def load_config(path: Path) -> dict:
    config = {"grafana_url": "", "loki_datasource_uid": "network-loki", "max_per_run": 5, "username": "Network_NMS",
              "timeout_sec": 5}
    if path.exists():
        import yaml
        config.update(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    return config


def webhook_url() -> str | None:
    """DISCORD_WEBHOOK from the environment when set (even empty: then no .env fallback), else from .env."""
    if "DISCORD_WEBHOOK" in os.environ:
        return os.environ["DISCORD_WEBHOOK"].strip() or None
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith("DISCORD_WEBHOOK="):
                return line.split("=", 1)[1].strip().strip('"').strip("'") or None
    return None


def environments(path: Path) -> tuple[dict, bool]:
    """device -> environment from the inventory; and whether the inventory is synthetic."""
    with path.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    return {r["device"]: r.get("environment", "") for r in rows}, any(r.get("environment") == "synthetic" for r in rows)


def load_incidents(path: Path) -> dict:
    if not path.exists():
        return {}
    return {i["incident_id"]: i for i in (json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l)}


# ---------------------------------------------------------------- message

def kst(text: str | None) -> str:
    if not text:
        return "-"
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(SEOUL).strftime("%Y-%m-%d %H:%M:%S KST")


def clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def lines_with_more(lines: list[str], limit: int, keep: int = TARGET_LINES) -> str:
    """First `keep` lines and "외 N개", shortened further until it fits `limit` characters."""
    keep = min(keep, len(lines))
    while True:
        shown, rest = lines[:keep], len(lines) - keep
        text = "\n".join(shown + ([f"외 {rest}개"] if rest else []))
        if len(text) <= limit or keep <= 1:
            return clip(text, limit)
        keep -= 1


def color_for(notify_state: str, incident: dict | None) -> int:
    if notify_state in {"merged", "reclassified"}:
        return COLORS["gray"]
    if found := remediation_state(incident):
        return COLORS[found[1]]
    status = (incident or {}).get("status")
    if notify_state == "recovered" or status == "recovered":
        return COLORS["green"]
    if notify_state == "partial_recovery" or status == "partial_recovery":
        return COLORS["yellow"]
    if (incident or {}).get("kind") == "redundancy_degraded":
        return COLORS["orange"]
    return COLORS["red"]


CAUSE_LABEL = {"bpduguard": "BPDU Guard"}
ONSITE = {"reblocked", "failed", "timeout", "unreachable", "no_login"}   # automation stopped: a person must look
ONSITE_FRESH = timedelta(minutes=30)


def port_block_kind(incident: dict) -> str | None:
    """2026-12-02: kind text for an err-disabled port (remediation_view.py). None = not a port block."""
    block = incident.get("port_block")
    if not block:
        return None
    if block.get("loop"):
        return f"L2 루프 의심 — {CAUSE_LABEL.get(block.get('cause'), block.get('cause'))} 포트 {len(block.get('loop_ports') or [])}개"
    return f"포트 차단({CAUSE_LABEL.get(block.get('cause'), block.get('cause'))})"


def remediation_state(incident: dict | None) -> tuple[str, str] | None:
    """(title label, color) from the detector job attached to the incident, or None."""
    job = (incident or {}).get("remediation")
    if not job:
        return None
    manual = job.get("mode") == "manual"
    status = job.get("status")
    if job.get("job") == "loop":
        if (incident or {}).get("status") == "recovered":
            return None                     # ports came back (approved recovery not logged, or by hand): plain 복구
        return ("관리자 확인 필요", "orange") if status != "running" else ("루프 진단 중", "orange")
    if status == "running":
        return ("승인 복구 중" if manual else "자동 복구 중"), "yellow"
    if status in ("recovered", "not_errdisabled"):
        return ("승인 복구 완료" if manual else "자동 복구 완료"), "green"
    if status in ONSITE:
        return "현장 확인 필요", "red"
    return None


def remediation_text(incident: dict) -> str | None:
    job = incident.get("remediation")
    if not job:
        return None
    labels = {"recovered": "복구 완료", "reblocked": "다시 차단됨(장비가 아직 연결된 듯)", "running": "진행 중", "ok": "진단 완료",
              "failed": "실패", "timeout": "시간 초과", "dry_run": "점검만(변경 없음)", "not_errdisabled": "이미 정상"}
    who = f"관리자 승인({job['approved_by']})" if job.get("mode") == "manual" else "자동"
    what = "루프 추적 진단(자동 복구 안 함)" if job.get("job") == "loop" else "포트 재가동"
    parts = [f"{who} · {what} · {labels.get(job.get('status'), job.get('status'))}"]
    if job.get("duration_sec") is not None:
        parts.append(f"걸린 시간 {round(job['duration_sec'])}초")
    parts.append(f"`{job.get('event_id')}`")
    text = " · ".join(parts)
    if job.get("status") in ONSITE or job.get("job") == "loop":
        text += "\n확인: `show interfaces status err-disabled`, `show spanning-tree interface <포트> detail`"
    return text


def incident_devices(incident: dict) -> list[str]:
    """Target devices, the root device and device-failure candidates (the failed device may send nothing)."""
    candidates = {c["device"] for c in (incident.get("topology") or {}).get("device_failure_candidates", [])}
    return sorted(({t["device"] for t in incident.get("targets", [])} | {incident.get("device")} | candidates) - {None})


def logql_device_selector(devices: list[str]) -> str:
    """{device=~"a|b"}; characters other than letters, digits, _ and - are regex-escaped as LogQL needs (\\\\.)."""
    escaped = ["".join(ch if ch.isalnum() or ch in "_-" else "\\\\" + ch for ch in d) for d in devices]
    return '{device=~"' + "|".join(escaped) + '"}'


def grafana_link(config: dict, incident: dict, synthetic: bool = False) -> str | None:
    """사건 이력 dashboard for this incident (incident_dashboard_uid set), else Explore on Loki for the incident
    devices; both from 5 minutes before the failure until now."""
    base = (config.get("grafana_url") or "").rstrip("/")
    if not base:
        return None
    start = datetime.fromisoformat(incident["time"].replace("Z", "+00:00")) - timedelta(minutes=5)
    if uid := config.get("incident_dashboard_uid"):
        query = urlencode({"orgId": 1, "var-environment": "synthetic" if synthetic else "network",
                           "var-incident_id": incident["incident_id"], "from": int(start.timestamp() * 1000), "to": "now"})
        return f"{base}/d/{quote(uid)}/?{query}"
    devices = incident_devices(incident)
    uid = config.get("loki_datasource_uid") or "network-loki"
    expr = logql_device_selector(devices)
    panes = {"a": {"datasource": uid, "queries": [{"refId": "A", "expr": expr, "datasource": {"type": "loki", "uid": uid}}],
                   "range": {"from": str(int(start.timestamp() * 1000)), "to": "now"}}}
    return f"{base}/explore?schemaVersion=1&panes={quote(json.dumps(panes, separators=(',', ':')))}&orgId=1"


def target_lines(incident: dict) -> list[str]:
    out = []
    for t in incident.get("targets", []):
        what = t.get("interface") or t.get("neighbor") or t.get("scope") or "-"
        now = {"active": "down", "recovered": "복구"}.get(t.get("state"), t.get("state"))
        note = (" (부팅 직후 장비가 보고, 미사용 포트일 수 있음 · 상태 계산 제외)" if t.get("boot_report")
                else "" if t.get("counts_for_status", True) else " (상태 계산 제외)")
        out.append(f"{t['device']} {what} — {now}{note}")
    return out


def change_text(incident: dict) -> str | None:
    """change_verification (2026-12-06): what differs from the state before the work, the masked change log lines it
    followed and how many configuration lines changed. Nothing is rolled back."""
    rows = [e for e in incident.get("evidence", []) if e.get("kind") == "change_verification"]
    if not rows:
        return None
    last = rows[-1]
    lines = [f"• {d}" for d in last.get("differences") or []]
    if last.get("uncompared"):
        lines.append("비교 못 함: " + ", ".join(last["uncompared"]))
    if last.get("backup_diff_lines") is not None:
        lines.append(f"설정 diff {last['backup_diff_lines']}줄(내용은 서버에만)")
    base = last.get("baseline_at")
    lines.append(f"기준: {kst(base)} ({last.get('baseline_reason') or '-'}) · 변경 로그 {len(last.get('config_change_event_ids') or [])}줄")
    for line in (last.get("config_changes") or [])[-3:]:
        lines.append(f"`{clip(line, 160)}`")
    return "\n".join(lines)


def topology_text(incident: dict) -> str | None:
    topo = incident.get("topology")
    if not topo:
        return None
    lines = []
    if topo.get("assessment"):
        lines.append("판정: " + ", ".join(KIND_LABEL.get(a, a) for a in topo["assessment"]))
    for b in topo.get("bundles", [])[:4]:
        lines.append(f"{b['bundle']}{' vPC' + b['vpc_id'] if b.get('vpc_id') else ''}: 최대 down "
                     f"{b['members_down_peak']}/{b['members_total']}, 현재 down {b['members_down_now']}/{b['members_total']}")
    for c in topo.get("device_failure_candidates", [])[:3]:
        alive = " · 장비가 직접 로그를 보냄(장비는 살아 있음)" if c.get("device_reported_events") else ""
        snmp_only = all(n.get("message_code", "").startswith("SNMP-5-UPTIME") for n in c.get("restart_evidence", []))
        state = ("미확정" if not c.get("confirmed") else "재부팅 확인(SNMP 가동시간 초기화)" if snmp_only
                 else "재부팅 로그 확인")
        lines.append(f"장비 장애 후보 {c['device']}: 링크 {c['links_down']}/{c['links_total']} down, "
                     f"현재 {c['links_still_down']} ({state}){alive}")
    return "\n".join(lines) or None


def snmp_text(incident: dict) -> str | None:
    evidence = incident.get("snmp_evidence")
    if not evidence:
        return None
    if evidence.get("status") == "unavailable":
        return "SNMP 조회 실패(근거 없음, 장비 고장 판단에 쓰지 않음)"
    lines = []
    for row in evidence.get("interfaces", [])[:4]:
        flags = [f for f in ("counter_invalid", "counter_suspect", "counter_reset") if row.get(f)]
        lines.append(f"{row['device']} {row['ifName']} ({row['role']}): {row.get('syslog_vs_snmp') or row.get('status')}"
                     f", 트래픽 {row.get('traffic_change') or '-'}" + (f", {'/'.join(flags)}" if flags else ""))
    return "\n".join(lines) or None


def warnings_text(incident: dict) -> str | None:
    notes = []
    if (incident.get("topology") or {}).get("unverified_links_used"):
        notes.append("토폴로지 연결 미검증 — 임시 연결표 기준으로 묶음")
    if any(e.get("unverified_format") for e in incident.get("evidence", [])):
        notes.append("실기 확인 전 로그 형식 포함")
    if activity := incident.get("config_activity"):
        first = activity["nearest"][0]
        when = f"{abs(first['offset_sec'])}초 {'전' if first['offset_sec'] < 0 else '후'}" if first["offset_sec"] else "같은 시각"
        what = first["message_code"].split("-", 2)[-1]
        notes.append(f"설정 작업과 시간이 겹침 — {first['device']} {what} 로그가 장애 {when}"
                     + (f" 외 {activity['count'] - 1}건" if activity["count"] > 1 else "") + ". 설정 변경 때문일 수 있음")
    return "\n".join(notes) or None


READ_ONLY_PREFIXES = ("show ", "ping ", "traceroute ", "display ", "dir ", "more ")
AI_FAILED_TEXT = "AI 분석 실패 — 기본 정보로 판단"
AI_CAPPED_TEXT = "오늘 AI 분석 한도 초과 — 기본 정보로 판단"
AI_SKIPPED_TEXT = "AI 분석 안 함(EEM 모의 시험·수집 경로·변경 작업 확인 알림)"


def ai_text(row: dict) -> str:
    if row.get("ai_status") == "failed":
        return AI_FAILED_TEXT
    if row.get("ai_status") == "pending" and row.get("ai_last_error") == "daily_cap":  # incident_state.AI_CAP_ERROR
        return AI_CAPPED_TEXT
    if row.get("ai_status") == "success":
        return f"분석 완료(v{row['analysis_version']})"
    if row.get("ai_status") == "skipped":  # 2026-11-27: EEM lab simulation / collection path, Discord only
        return AI_SKIPPED_TEXT
    return "분석 대기"


AI_FOOTER = "AI 분석은 추정이며 확정이 아님"
AI_RESULT_PREFIX = "원인: "


def split_commands(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"\s*(?:;|\n)\s*", text or "") if part.strip()]


def read_only(command: str) -> bool:
    return command.lower().startswith(READ_ONLY_PREFIXES)


def ai_summary(db, row: dict) -> str:
    """Discord AI field from the stored result:
    원인 (확신) — 근거 / 미확정 부분 / 대안 / 영향(결과 이벤트 연결) / 먼저 할 일 2~3개(실행 장비).
    "추정" is not repeated here; the embed footer says it once. Unverified-topology warnings stay in the 주의 field."""
    if row.get("ai_status") == "failed":
        return AI_FAILED_TEXT
    if row.get("ai_status") != "success" or not row.get("analyzed_hash"):
        return ai_text(row)
    try:
        found = db.execute("SELECT result FROM ai_results WHERE analysis_hash = ? AND status = 'ok' ORDER BY id DESC LIMIT 1",
                           (row["analyzed_hash"],)).fetchone()
    except Exception:  # noqa: BLE001 - no ai_results table yet
        found = None
    if not found:
        return ai_text(row)
    result = json.loads(found[0])
    causes = result.get("cause_candidates", [])
    lines = []
    if causes:
        top = causes[0]
        basis = top.get("basis") or "; ".join(top.get("evidence", [])[:1])
        lines.append(f"{AI_RESULT_PREFIX}{clip(top['cause'], 120)} (확신 {top['confidence']})" + (f" — {clip(basis, 160)}" if basis else ""))
        if top.get("undetermined"):
            lines.append(f"　미확정: {clip(top['undetermined'], 120)}")
        if len(causes) > 1:
            lines.append(f"대안: {clip(causes[1]['cause'], 100)} (확신 {causes[1]['confidence']})")
    if result.get("impact"):
        lines.append("영향: " + clip(result["impact"], 300))
    for derived in result.get("derived_events", [])[:2]:
        lines.append(f"　· {clip(derived.get('event'), 80)} ← {clip(derived.get('explained_by'), 80)}")
    actions = []
    for item in result.get("first_actions", []):
        commands = [c for c in split_commands(item.get("command")) if read_only(c)][:2]
        text = f"{item.get('device')}: {clip(item.get('action'), 80)}"
        if commands:
            text += " " + " ".join(f"`{clip(c, 60)}`" for c in commands)
        actions.append(text)
    if not actions:  # results stored before first_actions existed
        commands = [(c, item.get("device")) for item in result.get("check_commands", [])
                    for c in split_commands(item.get("command")) if item.get("os") == "server" or read_only(c)]
        actions = [f"{device}: `{clip(c, 80)}`" for c, device in list(dict.fromkeys(commands))]
    if actions:
        lines.append("먼저 할 일: " + " ".join(f"{i}) {a}" for i, a in enumerate(actions[:3], 1)))
    if lines and (note := burst_note(db, row)):
        lines.insert(0, note)
    return clip("\n".join(lines), FIELD_VALUE_MAX) if lines else ai_text(row)


def burst_note(db, row: dict) -> str | None:
    """2026-11-23: incidents of one AI burst share a single analysis (incident_state.AI_GROUP_GAP_SEC)."""
    leader = row.get("ai_group")
    if not leader:
        return None
    try:
        count = db.execute("SELECT COUNT(*) FROM incident_state WHERE lifecycle = 'active' AND (ai_group = ? OR incident_id = ?)",
                           (leader, leader)).fetchone()[0]
    except Exception:  # noqa: BLE001 - state table without ai_group
        return None
    if count <= 1:
        return None
    where = "이 사건 기준" if leader == row["incident_id"] else f"대표 사건 `{leader}` 기준"
    return f"같은 시각 사건 {count}건을 묶어 한 번 분석({where})"


def build_payload(row: dict, incident: dict | None, notify_state: str, config: dict, synthetic: bool, now: datetime,
                  note: str | None = None, ai_value: str | None = None) -> dict:
    """Webhook body. Always carries allowed_mentions {"parse": []}."""
    prefix = "[SYNTHETIC] " if synthetic else ""
    label = STATE_LABEL.get(notify_state, notify_state)
    fields = []

    def field(name, value, inline=False):
        if value:
            fields.append({"name": clip(name, FIELD_NAME_MAX), "value": clip(str(value), FIELD_VALUE_MAX), "inline": inline})

    if notify_state in {"merged", "reclassified"} or incident is None:
        if notify_state == "merged":
            title = f"{prefix}{label}: 사건 {row.get('successor_id')}로 합쳐짐"
            description = "재계산 결과 이 사건은 다른 사건과 같은 장애로 묶였습니다. 이후 소식은 합쳐진 사건 메시지에서 이어집니다."
        else:
            title = f"{prefix}{label}: 재계산 결과 사건이 사라짐"
            description = "분류 규칙·토폴로지·inventory 변경 등으로 이 사건의 근거가 더 이상 사건을 만들지 않습니다."
        field("사건 ID", f"`{row['incident_id']}`", True)
    else:
        change = incident.get("kind") == "change_verification"  # 2026-12-06: no port; "config_verify — down" misleads
        what = "" if change else incident.get("interface") or incident.get("neighbor") or incident.get("scope") or ""
        kind = port_block_kind(incident) or KIND_LABEL.get(incident.get("kind"), incident.get("kind"))
        if (found := remediation_state(incident)) and notify_state in {"detected", "updated", "recovered", "partial_recovery"}:
            label = found[0]
        found = (incident.get("topology") or {}).get("device_failure_candidates", [])
        candidates = [c["device"] for c in found]
        if incident.get("kind") == "device_failure_candidate" and candidates and all(c.get("device_reported_events") for c in found):
            # 2026-11-21: the candidate logged these failures itself (1F1 LACP suspended), so it is alive and cut off.
            title = f"{prefix}{label}: {ALIVE_ISOLATED} — {', '.join(candidates)}"
        elif incident.get("kind") == "device_failure_candidate" and candidates:
            # The failed device itself often sends nothing; its neighbors' first log is only the root event.
            confirmed = all(c.get("confirmed") for c in found)
            title = f"{prefix}{label}: {kind} — {', '.join(candidates)} ({'재부팅 확인' if confirmed else '미확정'})"
        elif incident.get("kind") == "device_restart":
            # 2026-11-23: a restart no device-failure candidate took. SNMP-only: an agent restart looks the same.
            snmp_only = all(e.get("message_code", "").startswith("SNMP-5-UPTIME") for e in incident.get("evidence", []))
            title = f"{prefix}{label}: {kind} — {incident.get('device')}" + (" (SNMP 가동시간 초기화만 확인)" if snmp_only else "")
        else:
            title = f"{prefix}{label}: {kind} — {incident.get('device')} {what}".strip()
        description = f"상태 **{STATUS_LABEL.get(incident.get('status'), incident.get('status'))}** · 장애 시각 {kst(incident.get('time'))}"
        closed = incident.get("closed_by")
        if closed and closed.get("reason") == "manual":
            description += f"\n{clip(closed['note'], 300)} · {kst(closed['at'])}"
        elif closed:
            # point events (ASA failover, MAC flapping) have no recovery log; closed after a quiet period
            description += f"\n복구 로그가 없는 종류라 {closed['quiet_sec'] // 60}분간 새 로그가 없어 자동 종료(마지막 로그 {kst(closed['last_event_at'])})"
        field("작업 전후 차이", change_text(incident))
        field("영향 대상", None if change else lines_with_more(target_lines(incident), FIELD_VALUE_MAX))
        field("자동 복구", remediation_text(incident))
        field("토폴로지", topology_text(incident))
        field("SNMP", snmp_text(incident))
        field("주의", warnings_text(incident))
        ai_value = ai_value or ai_text(row)
        field("AI 분석", ai_value, "\n" not in ai_value)
        field("사건 ID", f"`{row['incident_id']}` (분석 v{row.get('analysis_version')})", True)
        if link := grafana_link(config, incident, synthetic):
            label = "사건 이력 대시보드 열기" if config.get("incident_dashboard_uid") else "Explore에서 로그 보기"
            field("Grafana", f"[{label}]({link})")
    embed = {"title": clip(title, TITLE_MAX), "description": clip(description, 4096), "color": color_for(notify_state, incident),
             "fields": fields[:FIELDS_MAX], "footer": {"text": "Network_NMS · " + (AI_FOOTER + " · " if (ai_value or "").startswith(AI_RESULT_PREFIX) else "") + ("자동 복구: BPDU Guard 사용자 포트만" if (incident or {}).get("port_block") else "자동 복구 없음 · 알림 전용")},
             "timestamp": now.astimezone(timezone.utc).isoformat()}
    while embed_size(embed) > EMBED_TOTAL_MAX and embed["fields"]:
        embed["fields"].pop()  # least important fields are last
    payload = {"username": config.get("username") or "Network_NMS", "allowed_mentions": {"parse": []}, "embeds": [embed]}
    if note:
        payload["content"] = clip(note, CONTENT_MAX)
    return payload


def embed_size(embed: dict) -> int:
    return (len(embed["title"]) + len(embed.get("description", "")) + len(embed["footer"]["text"])
            + sum(len(f["name"]) + len(f["value"]) for f in embed["fields"]))


# ---------------------------------------------------------------- webhook

class SendError(Exception):
    """Webhook failure; the message never contains the webhook URL."""


class NotFound(SendError):
    pass


class Webhook:
    def __init__(self, url: str, timeout: float):
        self.url, self.timeout = url.rstrip("/"), timeout

    def _request(self, method: str, url: str, payload: dict) -> dict:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        for attempt in range(2):
            request = urllib.request.Request(url, data=data, method=method,
                                             headers={"Content-Type": "application/json", "User-Agent": "Network_NMS-notify"})
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    body = response.read()
                    return json.loads(body) if body else {}
            except urllib.error.HTTPError as error:
                if error.code == 404:
                    raise NotFound("HTTP 404") from None
                if error.code == 429 and attempt == 0:
                    wait = retry_after(error)
                    if wait is not None and wait <= RATE_LIMIT_SLEEP_MAX:
                        time.sleep(wait)
                        continue
                raise SendError(f"HTTP {error.code}") from None
            except (urllib.error.URLError, OSError, ValueError) as error:
                raise SendError(type(error).__name__) from None  # no URL in the message
        raise SendError("rate limited")

    def create(self, payload: dict) -> str:
        return str(self._request("POST", f"{self.url}?wait=true", payload)["id"])

    def edit(self, message_id: str, payload: dict) -> None:
        self._request("PATCH", f"{self.url}/messages/{quote(message_id)}", payload)


def retry_after(error: urllib.error.HTTPError) -> float | None:
    try:
        return float(error.headers.get("Retry-After"))
    except (TypeError, ValueError):
        try:
            return float(json.loads(error.read() or b"{}").get("retry_after"))
        except (TypeError, ValueError):
            return None


# ---------------------------------------------------------------- run

def due_items(db, now: datetime, limit: int, start_after: datetime | None = None) -> list[tuple[dict, str]]:
    items = [(row, s) for row in state.rows(db) if state.started(row, start_after) and (s := state.notify_ready(row, now))]
    items.sort(key=lambda item: (PRIORITY.get(item[1], 9), item[0]["root_time"], item[0]["incident_id"]))
    return items[:limit]


def dry_run(items, incidents, config, synthetic_for, ledger: Path, now: datetime, db=None) -> int:
    seen = set()
    if ledger.exists():
        for line in ledger.read_text(encoding="utf-8").splitlines():
            entry = json.loads(line)
            seen.add((entry["incident_id"], entry["state"], entry["notify_hash"]))
    ledger.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with ledger.open("a", encoding="utf-8") as stream:
        for row, notify_state in items:
            key = (row["incident_id"], notify_state, row["notify_hash"])
            if key in seen:
                continue
            incident = incidents.get(row["incident_id"])
            entry = {"at": now.isoformat(), "incident_id": row["incident_id"], "state": notify_state,
                     "notify_hash": row["notify_hash"], "method": "PATCH" if row["discord_message_id"] else "POST",
                     "message_id": row["discord_message_id"],
                     "payload": build_payload(row, incident, notify_state, config, synthetic_for(incident), now,
                                             ai_value=ai_summary(db, row))}
            stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
            written += 1
    return written


def send(items, incidents, config, synthetic_for, hook: Webhook, db, lock_path: Path, now: datetime) -> dict:
    counts = {"sent": 0, "failed": 0, "gave_up": 0}
    for row, notify_state in items:
        incident = incidents.get(row["incident_id"])
        if row["lifecycle"] == "active" and incident is None:
            continue  # snapshot not written yet for this id; next run
        claim = state.notify_claim(db, row["incident_id"])
        if claim is None or claim["state"] != notify_state:
            continue
        payload = build_payload(row, incident, notify_state, config, synthetic_for(incident), now, ai_value=ai_summary(db, row))
        message_id, error = claim["message_id"], None
        try:
            if message_id:
                try:
                    hook.edit(message_id, payload)
                except NotFound:  # message deleted in Discord: post a new one and keep its id
                    payload["content"] = clip(f"이전 메시지가 삭제되어 새로 보냅니다 · 사건 ID {row['incident_id']}", CONTENT_MAX)
                    message_id = hook.create(payload)
            else:
                message_id = hook.create(payload)
        except SendError as failure:
            error = str(failure)
        with lock_path.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with db:
                if error is None:
                    state.notify_done(db, row["incident_id"], claim, True, now, message_id=message_id)
                    counts["sent"] += 1
                else:
                    result = state.notify_done(db, row["incident_id"], claim, False, now,
                                               message_id=message_id if message_id != claim["message_id"] else None,
                                               error=error)
                    counts["failed"] += 1
                    counts["gave_up"] += result["gave_up"]
                    print(f"<4>notify_failed incident={row['incident_id']} state={notify_state} error={error}")
        if error is None:
            counts["onsite"] = counts.get("onsite", 0) + onsite_alert(row, incident, payload, hook, db, lock_path, now)
    return counts


def onsite_alert(row: dict, incident: dict | None, payload: dict, hook, db, lock_path: Path, now: datetime) -> int:
    """2026-12-02: automation stopped on a port ('현장 확인 필요'). Editing a message makes no sound, so this posts
    one NEW message per automation job (logged as onsite_sent). A failed post is retried on the next edit only."""
    job = (incident or {}).get("remediation") or {}
    if job.get("job") != "recover" or job.get("status") not in ONSITE or not job.get("event_id"):
        return 0
    try:  # an old stopped job (e.g. first seen after an upgrade) only edits the message, no new alert
        if now - datetime.fromisoformat(job.get("ended_at") or "") > ONSITE_FRESH:
            return 0
    except ValueError:
        return 0
    done = db.execute("SELECT 1 FROM incident_state_log WHERE incident_id = ? AND action = 'onsite_sent' AND detail LIKE ?",
                      (row["incident_id"], f'%"{job["event_id"]}"%')).fetchone()
    if done:
        return 0
    alert = json.loads(json.dumps(payload))
    alert["content"] = clip(f"현장 확인 필요: {incident.get('device')} {incident.get('interface') or ''} 자동 복구를 멈췄습니다 "
                            f"({job.get('status')}). 연결된 개인 장비를 확인해 주세요 · 사건 ID {row['incident_id']}", CONTENT_MAX)
    try:
        hook.create(alert)
    except SendError as failure:
        print(f"<4>onsite_alert_failed incident={row['incident_id']} error={failure}")
        return 0
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with db:
            state._log(db, state._stamp(now), row["incident_id"], "onsite_sent", event_id=job["event_id"])
    return 1


def guard(args, synthetic: bool) -> str | None:
    if not synthetic:
        return None
    paths = [args.state.resolve(), args.incidents.resolve(), args.ledger.resolve()]
    if any(str(p).startswith(str(prod.resolve())) for p in paths for prod in PRODUCTION_PATHS):
        return "synthetic inventory must not use production incident paths"
    if args.send and not args.allow_synthetic_send:
        return "sending synthetic incidents needs --allow-synthetic-send"
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--incidents", type=Path, default=DEFAULT_INCIDENTS)
    parser.add_argument("--inventory", type=Path, default=ROOT / "inventory.csv")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER, help="dry-run output (JSONL)")
    parser.add_argument("--send", action="store_true", help="really call the Discord webhook (default: dry-run)")
    parser.add_argument("--allow-synthetic-send", action="store_true",
                        help="permit --send with a synthetic inventory (for an explicit test only)")
    args = parser.parse_args()
    envs, synthetic = environments(args.inventory)
    if problem := guard(args, synthetic):
        print(f"<3>refused: {problem}")
        return 2
    config = load_config(args.config)
    try:
        start_after = state.parse_start_after(config.get("start_after"))
    except ValueError as problem:  # never fall back to "send everything"
        print(f"<3>refused: {problem}")
        return 2
    now = datetime.now(timezone.utc)
    if not args.state.exists():
        print(f"mode={'send' if args.send else 'dry-run'} no_state")
        return 0
    hook = None
    if args.send:
        url = webhook_url()
        if not url:
            print("<3>refused: DISCORD_WEBHOOK is not set")
            return 2
        hook = Webhook(url, float(config.get("timeout_sec") or 5))
    lock_path = args.state.with_suffix(args.state.suffix + ".lock")
    db = sqlite3.connect(args.state, timeout=10)
    try:
        with lock_path.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            state.ensure_schema(db)
            items = due_items(db, now, int(config.get("max_per_run") or 5), start_after)
            incidents = load_incidents(args.incidents)

        def synthetic_for(incident):
            return bool(incident) and any(envs.get(d) == "synthetic" for d in incident_devices(incident))
        if not args.send:
            written = dry_run(items, incidents, config, synthetic_for, args.ledger, now, db)
            print(f"{'<5>' if written else ''}mode=dry-run would_send={len(items)} logged_new={written} ledger={args.ledger}")
            return 0
        counts = send(items, incidents, config, synthetic_for, hook, db, lock_path, now)
        if any(counts.values()):
            with lock_path.open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                with db:
                    builder.record_notify(db, now, counts["sent"], counts["failed"], counts["gave_up"])
        print(f"{'<5>' if any(counts.values()) else ''}mode=send sent={counts['sent']} failed={counts['failed']} "
              f"gave_up={counts['gave_up']} due={len(items)}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
