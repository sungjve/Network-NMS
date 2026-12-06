#!/usr/bin/env python3
"""Check a person's change: compare the device state after a configuration change with the state before it (2026-12-06).

The detector (scripts/detector.py) sees a configuration change log (CONFIG_CHANGE, not the Ansible account's own) and
  1. right away takes a reference snapshot (reason "start", never a baseline),
  2. once nothing changed for remediation.yaml limits.recent_config_change_sec (10 min; a new change restarts the wait)
     reads the state again together with a backup (config_backup.py, the same container run) and compares it with the
     baseline. Differences are written to data/verify/results.jsonl; the incident builder turns a result with
     differences into one change_verification incident (Discord: one message). No difference: recorded only, and the
     new snapshot becomes the baseline.
The daily backup (config_backup.py run) also stores a snapshot per device, which becomes that day's baseline.

A snapshot keeps structured values only (vPC, port-channel members, HSRP roles, MAC count, CDP neighbors). The raw show
output is masked (evidence_collect.mask) and kept next to it. A section that could not be read is {"error": ...}: it is
compared with nothing and listed as not compared, never as "no change". Nothing is changed or rolled back on a device.

  python3 scripts/change_verify.py show CC1      baseline, last snapshots and results of one device
"""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config/verify.yaml"
REMEDIATION = ROOT / "config/remediation.yaml"
VERIFY_DIR = ROOT / "data/verify"
SECTIONS = {"show vpc brief": "vpc", "show port-channel summary": "port_channel", "show etherchannel summary": "port_channel",
            "show hsrp brief": "hsrp", "show standby brief": "hsrp", "show mac address-table count": "mac_count",
            "show cdp neighbors": "cdp"}
HSRP_STATES = r"Active|Standby|Speak|Listen|Init|Initial|Learn|Disabled"


def _sibling(name: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ec = _sibling("evidence_collect")


def load_config(path: Path = CONFIG) -> dict:
    return ec.load_config(path)


def settle_seconds(path: Path = REMEDIATION) -> int:
    """The same wait as the detector's "admin at work" rule (remediation.yaml limits.recent_config_change_sec)."""
    return int(((ec.load_config(path).get("limits") or {}).get("recent_config_change_sec")) or 600)


def state_commands(config: dict, os_name: str) -> list[str]:
    return [ec.check_command(c) for c in ((config.get("state_commands") or {}).get(os_name) or [])]


# ---------------------------------------------------------------- parsers (structured values only)

def short_port(name: str) -> str:
    """Eth1/4, Ethernet1/4, Et0/0, "Eth 0/0" -> Eth1/4 / Eth0/0; port-channel11 -> Po11."""
    text = re.sub(r"\s+", "", name or "")
    if m := re.fullmatch(r"(?i)(?:ethernet|eth|et)(\d+(?:/\d+)*)", text):
        return f"Eth{m.group(1)}"
    if m := re.fullmatch(r"(?i)(?:port-channel|po)(\d+)", text):
        return f"Po{m.group(1)}"
    if m := re.fullmatch(r"(?i)(?:gigabitethernet|gig|gi)(\d+(?:/\d+)*)", text):
        return f"Gi{m.group(1)}"
    return text


def parse_port_channel(text: str) -> dict:
    """NX-OS show port-channel summary / IOS show etherchannel summary -> {Po11: {flags, members: {Eth1/4: P}}}."""
    out, last = {}, None
    for line in text.splitlines():
        if m := re.match(r"^\s*\d+\s+(Po\d+)\((\w+)\)\s+(.*)$", line):
            last = short_port(m.group(1))
            out[last] = {"flags": m.group(2), "members": {}}
            rest = m.group(3)
        elif last and re.match(r"^\s+\S+\(\w+\)", line):
            rest = line                       # members continued on the next line
        else:
            if line.strip() and not line.startswith(" "):
                last = None
            continue
        for port, flag in re.findall(r"(\S+?)\((\w+)\)", rest):
            out[last]["members"][short_port(port)] = flag
    return out


def parse_vpc(text: str) -> dict:
    out = {"peer_status": None, "keepalive": None, "peer_link": {}, "vpcs": {}}
    part = None
    for line in text.splitlines():
        if m := re.match(r"^\s*Peer status\s*:\s*(.+?)\s*$", line):
            out["peer_status"] = m.group(1)
        elif m := re.match(r"^\s*vPC keep-alive status\s*:\s*(.+?)\s*$", line):
            out["keepalive"] = m.group(1)
        elif re.match(r"^\s*vPC Peer-link status", line):
            part = "peer_link"
        elif re.match(r"^\s*vPC status", line):
            part = "vpcs"
        elif part and (m := re.match(r"^\s*(\d+)\s+(Po\d+)\s+(\S+)", line)):
            if part == "peer_link":
                out["peer_link"][m.group(2)] = m.group(3)
            else:
                out["vpcs"][m.group(1)] = {"port": m.group(2), "status": m.group(3)}
    if out["peer_status"] is None and not out["vpcs"]:
        raise ValueError("no vPC lines")
    return out


def parse_hsrp(text: str) -> dict:
    """NX-OS show hsrp brief / IOS show standby brief -> {"Vlan110 110": "Active"}."""
    out = {}
    for line in text.splitlines():
        if m := re.match(rf"^\s*(\S+)\s+(\d+)\s+\d+\s+(?:P\s+)?({HSRP_STATES})\b", line, re.I):
            intf = re.sub(r"(?i)^vl(?:an)?(\d+)$", r"Vlan\1", m.group(1))
            out[f"{intf} {m.group(2)}"] = m.group(3).capitalize()
    return out


def parse_mac_count(text: str) -> dict:
    """PNET 실기 확인 필요: NX-OS "Total MAC Addresses in Use: N", IOS "Total Mac Addresses for this criterion: N"."""
    m = re.search(r"(?i)Total Mac Addresses (?:in Use|for this criterion)\s*:\s*(\d+)", text)
    if not m:
        raise ValueError("no total line")
    return {"total": int(m.group(1))}


def parse_cdp(text: str) -> dict:
    """show cdp neighbors (NX-OS and IOS) -> {local port: neighbor name}. A long Device-ID wraps onto its own line."""
    out, started, pending = {}, False, None
    for line in text.splitlines():
        if re.match(r"^\s*Device[- ]ID", line):
            started = True
            continue
        if not started or not line.strip() or line.startswith("Total"):
            continue
        tokens = line.split()
        if not line.startswith(" ") and len(tokens) == 1:
            pending = tokens[0]
            continue
        if line.startswith(" ") and pending:
            name, rest = pending, tokens
        else:
            name, rest = tokens[0], tokens[1:]
        pending = None
        if not rest:
            continue
        # IOS writes "Eth 0/0" (name and number apart); NX-OS "Eth1/4" followed by the hold time
        port = rest[0] + (rest[1] if len(rest) > 1 and re.fullmatch(r"[A-Za-z-]+", rest[0]) and re.fullmatch(r"\d+(/\d+)+", rest[1]) else "")
        out[short_port(port)] = re.sub(r"\(.*\)$", "", name).split(".")[0]
    return out


PARSERS = {"vpc": parse_vpc, "port_channel": parse_port_channel, "hsrp": parse_hsrp, "mac_count": parse_mac_count, "cdp": parse_cdp}


def snapshot(device: str, os_name: str, outputs: dict, at: datetime, reason: str) -> dict:
    """outputs: {command: {"text": ...} or {"error": ...}} -> structured snapshot."""
    sections = {}
    for command, got in outputs.items():
        name = SECTIONS.get(command)
        if not name:
            continue
        if "error" in got:
            sections[name] = {"error": got["error"]}
            continue
        try:
            sections[name] = {"value": PARSERS[name](got["text"])}
        except ValueError as problem:
            sections[name] = {"error": f"unparsed: {problem}"}
    return {"device": device, "os": os_name, "at": at.isoformat(), "reason": reason, "sections": sections}


# ---------------------------------------------------------------- comparison

def compare(base: dict, post: dict, config: dict) -> tuple[list[str], list[str]]:
    """(differences in plain words, sections not compared)."""
    diffs, uncompared = [], []
    names = list(dict.fromkeys(list(base["sections"]) + list(post["sections"])))
    for name in names:
        a, b = base["sections"].get(name), post["sections"].get(name)
        if not a or not b or "error" in a or "error" in b:
            why = (b or {}).get("error") or (a or {}).get("error") or "없음"
            uncompared.append(f"{name}: {why}")
            continue
        diffs += COMPARERS[name](a["value"], b["value"], config)
    return diffs, uncompared


def _pc(a, b, _):
    out = []
    for po in sorted(set(a) | set(b), key=_natural):
        if po not in b:
            out.append(f"{po} 사라짐")
        elif po not in a:
            out.append(f"{po} 새로 생김 (멤버 {', '.join(b[po]['members']) or '없음'})")
        else:
            if a[po]["flags"] != b[po]["flags"]:
                out.append(f"{po} 상태 {a[po]['flags']}→{b[po]['flags']}")
            am, bm = a[po]["members"], b[po]["members"]
            for port in sorted(set(am) | set(bm), key=_natural):
                if port not in bm:
                    out.append(f"{po} 멤버 {port} 사라짐")
                elif port not in am:
                    out.append(f"{po} 멤버 {port} 추가")
                elif am[port] != bm[port]:
                    out.append(f"{po} 멤버 {port} {am[port]}→{bm[port]}")
    return out


def _vpc(a, b, _):
    out = []
    if a["peer_status"] != b["peer_status"]:
        out.append(f"vPC peer 상태 '{a['peer_status']}'→'{b['peer_status']}'")
    if a["keepalive"] != b["keepalive"]:
        out.append(f"vPC keep-alive '{a['keepalive']}'→'{b['keepalive']}'")
    for po in sorted(set(a["peer_link"]) | set(b["peer_link"]), key=_natural):
        if a["peer_link"].get(po) != b["peer_link"].get(po):
            out.append(f"vPC peer-link {po} {a['peer_link'].get(po, '없음')}→{b['peer_link'].get(po, '없음')}")
    for vid in sorted(set(a["vpcs"]) | set(b["vpcs"]), key=_natural):
        x, y = a["vpcs"].get(vid), b["vpcs"].get(vid)
        if not y:
            out.append(f"vPC {vid} 사라짐")
        elif not x:
            out.append(f"vPC {vid}({y['port']}) 새로 생김")
        elif x["status"] != y["status"]:
            out.append(f"vPC {vid}({y['port']}) {x['status']}→{y['status']}")
    return out


def _hsrp(a, b, _):
    out = []
    for key in sorted(set(a) | set(b), key=_natural):
        intf, group = key.rsplit(" ", 1)
        if key not in b:
            out.append(f"HSRP {group}({intf}) 사라짐")
        elif key not in a:
            out.append(f"HSRP {group}({intf}) 새로 생김 ({b[key]})")
        elif a[key] != b[key]:
            out.append(f"HSRP {group}({intf}) {a[key]}→{b[key]}")
    return out


def _mac(a, b, config):
    rule = config.get("mac_change") or {}
    before, after = a["total"], b["total"]
    if abs(after - before) >= max(int(rule.get("min", 10)), float(rule.get("ratio", 0.5)) * before):
        return [f"MAC 수 {before}→{after}"]
    return []   # MAC tables move all the time: only a large change is a difference


def _cdp(a, b, _):
    out = []
    for port in sorted(set(a) | set(b), key=_natural):
        if port not in b:
            out.append(f"CDP 이웃 {a[port]}({port}) 사라짐")
        elif port not in a:
            out.append(f"CDP 새 이웃 {b[port]}({port})")
        elif a[port] != b[port]:
            out.append(f"CDP {port} 이웃 {a[port]}→{b[port]}")
    return out


COMPARERS = {"port_channel": _pc, "vpc": _vpc, "hsrp": _hsrp, "mac_count": _mac, "cdp": _cdp}


def _natural(text):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", str(text))]


# ---------------------------------------------------------------- storage

def device_dir(base: Path, device: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", device):
        raise ValueError(f"bad device name {device!r}")
    folder = base / device
    for path in (base, folder, folder / "snapshots", folder / "raw"):
        path.mkdir(parents=True, exist_ok=True)
        os.chmod(path, 0o700)
    return folder


def save_snapshot(base: Path, snap: dict, raw: dict, keep: int = 60) -> Path:
    folder = device_dir(base, snap["device"])
    stamp = datetime.fromisoformat(snap["at"]).astimezone(ec.KST).strftime("%Y%m%d-%H%M%S")
    path = folder / "snapshots" / f"{stamp}-{snap['reason']}.json"
    ec.write_json(path, snap)
    ec.write_json(folder / "raw" / f"{stamp}-{snap['reason']}.json", raw)
    for sub in ("snapshots", "raw"):
        for old in sorted((folder / sub).glob("*.json"))[:-keep] if keep > 0 else []:
            old.unlink()
    return path


def baseline(base: Path, device: str) -> dict | None:
    return ec.read_json(base / device / "baseline.json") if re.fullmatch(r"[A-Za-z0-9_-]+", device) else None


def set_baseline(base: Path, snap: dict) -> None:
    ec.write_json(device_dir(base, snap["device"]) / "baseline.json", snap)


def append_result(base: Path, result: dict) -> None:
    path = base / "results.jsonl"
    base.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as stream:
        stream.write(json.dumps(result, ensure_ascii=False) + "\n")


def record_id(device: str, job_id: str) -> str:
    """The result's id, known before the job runs: the job lists it in trigger_event_ids, so NMS 6 links the job."""
    return hashlib.sha256(f"change_verification:{device}:{job_id}".encode()).hexdigest()[:20]


def judge(base_dir: Path, post: dict, config: dict, extra: dict, backup_diff_lines) -> dict:
    """Compare a post-change snapshot with the baseline, store the result, move the baseline when nothing differs."""
    device = post["device"]
    base = baseline(base_dir, device)
    result = {"record_id": record_id(device, extra.get("event_id", "")), "device": device, "at": post["at"],
              "job_id": extra.get("event_id"), "config_change_event_ids": list(extra.get("change_event_ids") or []),
              "config_changes": list(extra.get("changes") or []), "backup_diff_lines": backup_diff_lines,
              "baseline_at": base["at"] if base else None, "baseline_reason": base["reason"] if base else None}
    readable = [s for s in post["sections"].values() if "error" not in s]
    if not readable:
        result |= {"status": "missing", "differences": [], "uncompared": [f"{n}: {s['error']}" for n, s in post["sections"].items()]}
    elif base is None:
        result |= {"status": "no_baseline", "differences": [], "uncompared": []}
        set_baseline(base_dir, post)
    else:
        diffs, uncompared = compare(base, post, config)
        result |= {"status": "changed" if diffs else "no_change", "differences": diffs, "uncompared": uncompared}
        if not diffs and not uncompared:
            set_baseline(base_dir, post)          # checked and equal: this is the new "before"
    append_result(base_dir, result)
    return result


# ---------------------------------------------------------------- waiting for the end of a change

class ChangeWatcher:
    """Per device: the first change log asks for a reference snapshot, the last one starts the settle timer."""

    def __init__(self, devices, settle_sec: float):
        self.devices, self.settle, self.pending = set(devices), float(settle_sec), {}

    def note_change(self, device: str, now: float, event_id: str | None = None, line: str = "") -> str | None:
        if device not in self.devices:
            return None
        new = device not in self.pending
        p = self.pending.setdefault(device, {"first": now, "events": [], "lines": [], "start": "wanted", "running": None})
        p["last"] = now
        if event_id and event_id not in p["events"]:
            p["events"] = (p["events"] + [event_id])[-50:]
        if line:
            p["lines"] = (p["lines"] + [line])[-20:]
        return "start" if new else "extend"

    def due(self, now: float, busy=()) -> list[tuple[str, str]]:
        out = []
        for device, p in self.pending.items():
            if device in busy or p["running"]:
                continue
            if p["start"] == "wanted":
                out.append((device, "start"))
            elif now - p["last"] >= self.settle:
                out.append((device, "post"))
        return out

    def begin(self, device: str, phase: str) -> dict:
        p = self.pending[device]
        p["running"] = phase
        if phase == "start":
            p["start"] = "running"
        return {"phase": phase, "change_event_ids": list(p["events"]), "changes": list(p["lines"]), "last_seen": p["last"]}

    def finished(self, device: str, phase: str, last_seen: float) -> None:
        p = self.pending.get(device)
        if not p:
            return
        p["running"] = None
        if phase == "start":
            p["start"] = "done"
        elif p["last"] <= last_seen:
            del self.pending[device]          # no new change while checking
        # else: a change came in during the check, the settle timer runs again from that change


# ---------------------------------------------------------------- one job (called by the detector's runner)

def run_check(device: str, os_name: str, extra: dict, inventory: dict, config: dict, backup_config: dict, runner, literals,
              base_dir: Path = VERIFY_DIR, configs_dir: Path | None = None, now: datetime | None = None) -> dict:
    """phase start: state only (reference). phase post: state + backup in one container run, then judge.
    runner(jobs) -> {device: raw}. Returns a result dict with "status"."""
    cb = _sibling("config_backup")
    now = now or datetime.now(timezone.utc)
    commands = state_commands(config, os_name)
    if extra["phase"] == "start":
        raw = runner({device: commands}).get(device) or {"error": "no_output"}
        outputs = cb.read_state(raw, commands, literals)
        snap = snapshot(device, os_name, {c: {k: v for k, v in o.items() if k != "raw"} for c, o in outputs.items()}, now, "start")
        save_snapshot(base_dir, snap, {c: o.get("text") or o.get("error") for c, o in outputs.items()}, int(config.get("keep_snapshots") or 60))
        ok = any("error" not in s for s in snap["sections"].values())
        return {"status": "ok" if ok else "missing", "phase": "start", "device": device}
    captured = {}
    summary = cb.backup({device: inventory[device]}, backup_config | {"devices": [device]}, configs_dir or cb.OUT_DIR, now, runner, literals,
                        stopped=lambda: None, state={os_name: commands},
                        on_state=lambda d, o, outputs: captured.update({d: outputs}), summary_name="last_verify_backup.json")
    outputs = captured.get(device) or {c: {"error": (summary["devices"].get(device) or {}).get("error") or "missing"} for c in commands}
    snap = snapshot(device, os_name, outputs, now, "post")
    save_snapshot(base_dir, snap, {c: o.get("text") or o.get("error") for c, o in outputs.items()}, int(config.get("keep_snapshots") or 60))
    running = ((summary["devices"].get(device) or {}).get("files") or {}).get("running") or {}
    diff_lines = None if running.get("changed") is None else (running.get("diff_lines") or 0)
    result = judge(base_dir, snap, config, extra, diff_lines)
    return result | {"phase": "post"}


def daily_baselines(base_dir: Path, os_of: dict, state_outputs: dict, now: datetime, config: dict) -> None:
    """The daily backup's snapshot of every device becomes that day's baseline (unreadable devices keep the old one)."""
    for device, outputs in state_outputs.items():
        snap = snapshot(device, os_of[device], outputs, now, "daily")
        save_snapshot(base_dir, snap, {c: o.get("text") or o.get("error") for c, o in outputs.items()}, int(config.get("keep_snapshots") or 60))
        if any("error" not in s for s in snap["sections"].values()):
            set_baseline(base_dir, snap)


# ---------------------------------------------------------------- incident builder input

def load_events(path: Path, devices: dict) -> list[dict]:
    """Results with differences -> events shaped like incident_builder.classify() output (kind change_verification)."""
    ips = {name: ip for ip, name in devices.items()}
    out = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for text in lines:
        try:
            rec = json.loads(text)
        except ValueError:
            continue
        if rec.get("status") != "changed" or rec.get("device") not in ips:
            continue
        moment = datetime.fromisoformat(rec["at"])
        backup_note = "" if rec.get("backup_diff_lines") is None else f" · 설정 diff {rec['backup_diff_lines']}줄"
        out.append({
            "event_id": rec["record_id"], "message_code": "NMS-5-CHANGE_VERIFY", "kind": "change_verification",
            "device": rec["device"], "source_ip": ips[rec["device"]], "interface": None, "neighbor": None, "scope": "config_verify",
            "state": "active", "severity": 5, "time": rec["at"], "received_at": rec["at"], "device_time_text": "",
            "raw": f"변경 작업 확인 {rec['device']}: " + "; ".join(rec["differences"]) + backup_note,
            "source_ref": {"change_verification": rec["record_id"]}, "processed_at": rec["at"], "_datetime": moment,
            "differences": rec["differences"], "uncompared": rec.get("uncompared") or [], "backup_diff_lines": rec.get("backup_diff_lines"),
            "config_change_event_ids": rec.get("config_change_event_ids") or [], "config_changes": rec.get("config_changes") or [],
            "baseline_at": rec.get("baseline_at"), "baseline_reason": rec.get("baseline_reason"), "verify_job_id": rec.get("job_id")})
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["show"])
    parser.add_argument("device")
    parser.add_argument("--dir", type=Path, default=VERIFY_DIR)
    args = parser.parse_args()
    base = baseline(args.dir, args.device)
    print(f"기준점: {base['at'] + ' (' + base['reason'] + ')' if base else '없음'}")
    if base:
        for name, section in base["sections"].items():
            print(f"   {name}: {json.dumps(section, ensure_ascii=False)[:200]}")
    folder = args.dir / args.device / "snapshots"
    for path in sorted(folder.glob("*.json"))[-10:] if folder.exists() else []:
        print(f"   스냅샷 {path.name}")
    for text in (args.dir / "results.jsonl").read_text(encoding="utf-8").splitlines()[-200:] if (args.dir / "results.jsonl").exists() else []:
        rec = json.loads(text)
        if rec.get("device") == args.device:
            print(f"   결과 {rec['at']} {rec['status']}: {'; '.join(rec['differences']) or '-'}"
                  + (f" (비교 못 함: {'; '.join(rec['uncompared'])})" if rec.get("uncompared") else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
