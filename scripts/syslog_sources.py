#!/usr/bin/env python3
"""Which inventory devices are sending Syslog, read-only (2026-11-21; INTEGRATION_CHECKLIST R-1, R-3, R-5).

Reads /var/log/remote/network-events.jsonl (rsyslog, UDP 514 network path) and inventory.csv and prints one line per
device: last received time (KST), lines in the window, whether the device time was read (device_time_text, R-5) and
the last message. Sources in the file that are not in the inventory are listed after the devices.
  python3 scripts/syslog_sources.py               (last 24 hours)
  python3 scripts/syslog_sources.py --hours 1
"""
import argparse
import csv
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVENTS = Path("/var/log/remote/network-events.jsonl")
KST = timezone(timedelta(hours=9))


def read_inventory(path: Path) -> list[tuple[str, str]]:
    """[(source_ip, device)] for network devices with an IP (test rows included: 127.0.0.1 server-test)."""
    with path.open(newline="", encoding="utf-8") as stream:
        return [(r["source_ip"], r["device"]) for r in csv.DictReader(stream)
                if r.get("source_kind") == "network" and r.get("source_ip")]


def summarize(lines, since: datetime) -> dict:
    """source_ip -> {"count", "last_at", "last_raw", "with_device_time"} for lines received at or after since."""
    out = {}
    for line in lines:
        try:
            row = json.loads(line)
            received = datetime.fromisoformat(row["received_at"])
        except (ValueError, KeyError, TypeError):
            continue
        if received < since:
            continue
        entry = out.setdefault(row.get("source_ip", ""), {"count": 0, "last_at": None, "last_raw": "", "with_device_time": 0})
        entry["count"] += 1
        entry["with_device_time"] += bool(row.get("device_time_text"))
        if entry["last_at"] is None or received >= entry["last_at"]:
            entry["last_at"], entry["last_raw"] = received, row.get("raw", "")
    return out


def report(inventory: list[tuple[str, str]], seen: dict, hours: float) -> list[str]:
    out = [f"최근 {hours:g}시간 수신 (network-events.jsonl)", "",
           f"{'장비':<12} {'IP':<16} {'상태':<6} {'줄 수':>5}  {'장비 시각':<8} {'마지막 수신(KST)':<19}  마지막 메시지"]
    for ip, device in inventory:
        entry = seen.get(ip)
        if not entry:
            out.append(f"{device:<12} {ip:<16} {'없음':<6} {0:>5}  {'-':<8} {'-':<19}  -")
            continue
        clock = "읽음" if entry["with_device_time"] == entry["count"] else f"{entry['with_device_time']}/{entry['count']}"
        last = entry["last_at"].astimezone(KST).strftime("%Y-%m-%d %H:%M:%S")
        message = entry["last_raw"].split(": ", 2)[-1][:70]
        out.append(f"{device:<12} {ip:<16} {'수신':<6} {entry['count']:>5}  {clock:<8} {last:<19}  {message}")
    known = {ip for ip, _ in inventory}
    extra = sorted(ip for ip in seen if ip not in known)
    if extra:
        out += ["", "inventory에 없는 출발지(빌더는 source_not_in_network_inventory로 둠):"]
        out += [f"  {ip}: {seen[ip]['count']}줄, 마지막 {seen[ip]['last_at'].astimezone(KST):%H:%M:%S}" for ip in extra]
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--hours", type=float, default=24)
    parser.add_argument("--events", type=Path, default=EVENTS)
    parser.add_argument("--inventory", type=Path, default=ROOT / "inventory.csv")
    args = parser.parse_args()
    since = datetime.now(timezone.utc) - timedelta(hours=args.hours)
    try:
        with args.events.open(encoding="utf-8", errors="replace") as stream:
            seen = summarize(stream, since)
    except FileNotFoundError:
        seen = {}
    print("\n".join(report(read_inventory(args.inventory), seen, args.hours)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
