#!/usr/bin/env python3
"""Close an incident by hand ("수동 완료", 2026-11-30). Nothing is deleted and no device is touched.

A close is one line appended to manual-closes.jsonl next to the incident state. incident_builder.py turns it into a
recovery event for every target that was still open, so the incident becomes "recovered" on the next build, keeps all
its evidence, and a later failure of the same resource starts a NEW incident. undo appends a line too.

  python3 scripts/incident_close.py list                          open incidents (number, id, kind, open targets, last log)
  python3 scripts/incident_close.py close 12f02863 [더 많은 ID] --note "왜 완료인지"
  python3 scripts/incident_close.py undo 12f02863                 take a close back (the incident opens again)
  python3 scripts/incident_close.py history                       every close / undo so far
IDs may be shortened to their first 6 or more characters.
"""
import argparse
import fcntl
import getpass
import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INCIDENTS = ROOT / "data/incidents/incident-snapshot.jsonl"
FILE_NAME = "manual-closes.jsonl"
CODE = "NMS-5-MANUAL_CLOSE"
TARGET_FIELDS = ("device", "kind", "scope", "interface", "neighbor", "vrf", "process")
KST = timezone(timedelta(hours=9))


def parse(text: str) -> datetime:
    stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError(f"time without offset: {text}")
    return stamp.astimezone(timezone.utc)


def load(path: Path) -> tuple[list[dict], int]:
    """(lines in file order, number of unreadable lines). A bad line never stops the builder."""
    rows, bad = [], 0
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                parse(row["at"])
                if row["action"] not in ("close", "undo") or not row["close_id"]:
                    raise ValueError("action")
                if row["action"] == "close":
                    for target in row["targets"]:
                        parse(target["at"]), target["device"], target["kind"], target["scope"]
                rows.append(row)
            except (ValueError, KeyError, TypeError, AttributeError):
                bad += 1
    return rows, bad


def effective(rows: list[dict]) -> list[dict]:
    """Closes that were not taken back."""
    undone = {r["close_id"] for r in rows if r["action"] == "undo"}
    return [r for r in rows if r["action"] == "close" and r["close_id"] not in undone]


def events(rows: list[dict]) -> list[dict]:
    """One recovery event per closed target, shaped like incident_builder.classify() output."""
    out = []
    for row in effective(rows):
        for target in row["targets"]:
            key = "\0".join([row["close_id"], *(str(target.get(f)) for f in TARGET_FIELDS)])
            out.append({
                "event_id": hashlib.sha256(key.encode()).hexdigest()[:20], "message_code": CODE, "signal_source": "manual_close",
                **{f: target.get(f) for f in TARGET_FIELDS}, "source_ip": None, "state": "recovered", "observed_state": "",
                "severity": 5, "time": target["at"], "received_at": target["at"], "device_time_text": "",
                "raw": f"%{CODE}: 수동 완료({row['by']}): {row['note']}", "close_id": row["close_id"],
                "source_ref": {"manual_close": row["close_id"]}, "processed_at": row["at"], "_datetime": parse(target["at"])})
    return out


def mark(incidents: list[dict]) -> None:
    """closed_by for an incident whose last recovery is a manual close."""
    for incident in incidents:
        if incident["status"] != "recovered":
            continue
        ends = [e for e in incident["evidence"] if e.get("state") == "recovered"]
        if ends and ends[-1].get("message_code") == CODE:
            incident["closed_by"] = {"reason": "manual", "at": ends[-1]["time"], "close_id": ends[-1]["close_id"],
                                     "note": ends[-1]["raw"].split(": ", 1)[1]}


def open_targets(incident: dict) -> list[dict]:
    return [t for t in incident["targets"] if t["state"] != "recovered"]


def make_close(incident: dict, now: datetime, by: str, note: str) -> dict:
    targets = []
    for target in open_targets(incident):
        at = max(now, parse(target["last_at"]) + timedelta(seconds=1))  # a device clock may run ahead of the server
        targets.append({**{f: target.get(f) for f in TARGET_FIELDS}, "at": at.isoformat()})
    digest = hashlib.sha256(f"{incident['incident_id']}\0{now.isoformat()}".encode()).hexdigest()[:12]
    return {"action": "close", "close_id": digest, "incident_id": incident["incident_id"], "at": now.isoformat(), "by": by,
            "note": " ".join(note.split()), "targets": targets}


def append(path: Path, rows: list[dict]) -> None:
    with path.open("a", encoding="utf-8") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        stream.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


def pick(prefix: str, ids: list[str]) -> str:
    found = sorted({i for i in ids if i.startswith(prefix)}) if len(prefix) >= 6 else []
    if len(found) != 1:
        raise ValueError(f"{prefix}: " + ("6자 이상 적어 주세요" if len(prefix) < 6 else "해당하는 열린 사건 없음" if not found
                                         else f"여러 사건과 겹침 {', '.join(found)}"))
    return found[0]


def kst(text: str) -> str:
    return parse(text).astimezone(KST).strftime("%m-%d %H:%M")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["list", "close", "undo", "history"])
    parser.add_argument("ids", nargs="*")
    parser.add_argument("--note", default="", help="why it is done (required for close)")
    parser.add_argument("--by", default=getpass.getuser())
    parser.add_argument("--incidents", type=Path, default=INCIDENTS)
    args = parser.parse_args()
    path = args.incidents.parent / FILE_NAME
    rows, bad = load(path)
    if bad:
        print(f"경고: {path.name}에서 읽지 못한 줄 {bad}개", file=sys.stderr)
    if args.action == "history":
        undone = {r["close_id"] for r in rows if r["action"] == "undo"}
        for r in rows:
            state = "취소" if r["action"] == "undo" else "취소됨" if r["close_id"] in undone else "완료"
            print(f"{kst(r['at'])}  {state:<4}  {r['incident_id']}  {r['by']}  {r.get('note', '')}")
        return 0
    incidents = [json.loads(line) for line in args.incidents.read_text(encoding="utf-8").splitlines()]
    opened = {i["incident_id"]: i for i in incidents if i["status"] != "recovered"}
    if args.action == "list":
        pending = {r["incident_id"] for r in effective(rows)}
        for number, i in enumerate(sorted(opened.values(), key=lambda i: i["time"]), 1):
            names = [f"{t['device']} {t.get('interface') or t.get('neighbor') or t['scope']}" for t in open_targets(i)]
            more = f" 외 {len(names) - 3}" if len(names) > 3 else ""
            wait = "  (완료 처리됨, 다음 실행에서 반영)" if i["incident_id"] in pending else ""
            print(f"{number:>2}  {i['incident_id'][:8]}  {i['kind']:<24} {i['status']:<16} 시작 {kst(i['time'])}  "
                  f"{', '.join(names[:3])}{more}{wait}")
        print(f"열린 사건 {len(opened)}건")
        return 0
    now = datetime.now(timezone.utc)
    try:
        if not args.ids:
            raise ValueError("사건 ID를 적어 주세요")
        if args.action == "close":
            if not args.note.strip():
                raise ValueError("--note 에 완료 이유를 적어 주세요")
            chosen = [pick(p, list(opened)) for p in args.ids]
            new = [make_close(opened[i], now, args.by, args.note) for i in dict.fromkeys(chosen)]
        else:
            live = effective(rows)
            chosen = {pick(p, [r["incident_id"] for r in live]) for p in args.ids}
            new = [{"action": "undo", "close_id": r["close_id"], "incident_id": r["incident_id"], "at": now.isoformat(),
                    "by": args.by, "note": " ".join(args.note.split())} for r in live if r["incident_id"] in chosen]
    except ValueError as problem:
        print(f"중단(아무것도 바꾸지 않음): {problem}", file=sys.stderr)
        return 2
    append(path, new)
    for r in new:
        print(f"{'완료' if r['action'] == 'close' else '취소'} {r['incident_id']}  {r['note']}")
    print("다음 사건 처리(보통 1분 안)에 반영됩니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
