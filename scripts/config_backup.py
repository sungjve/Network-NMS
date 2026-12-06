#!/usr/bin/env python3
"""Daily configuration backup with Ansible (2026-12-06, user approved for CC1·CC2·SRV1·SRV2·1F1).

  python3 scripts/config_backup.py plan               devices, commands and the last saved files; nothing is contacted
  python3 scripts/config_backup.py run [--dry-run]    read and save (--dry-run: every check, no login)
  python3 scripts/config_backup.py show CC1 [--cat running|startup|version]

Read only. Exactly three commands are allowed (check_backup_command(), and the same list in the playbooks' assert):
show running-config, show startup-config, show version. The incident collection (evidence_collect.py, collect.yml) keeps
refusing running-config. Secrets are masked before anything is written (evidence_collect.mask() plus a configuration-line
rule, because a config line keeps its hash after the type digit). Only the masked text is stored, in
data/configs/<device>/<KST time>-<kind>.txt (0600, folders 0700), and only when it differs from the last saved file
(lines in config/backup.yaml ignore_lines are left out of that comparison). Nothing is sent anywhere else.
A failed or missing read is recorded as such (changed: null), never as "unchanged".
"""
import argparse
import difflib
import fcntl
import importlib.util
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config/backup.yaml"
COLLECT_CONFIG = ROOT / "config/collect.yaml"
REMEDIATION = ROOT / "config/remediation.yaml"
STOP_FILE = Path(os.environ.get("NMS_DIAG_DISABLE", str(ROOT / "data/remediation/STOP")))  # the detector's stop switch
OUT_DIR = ROOT / "data/configs"
KINDS = {"show running-config": "running", "show startup-config": "startup", "show version": "version"}
ALLOWED = tuple(KINDS)
FROM_COLLECT = ("image", "user_env", "password_env", "enable_env", "telnet_devices")
FILE_NAME = re.compile(r"\d{8}-\d{6}(?:-\d+)?-(running|startup|version)\.txt")
INVALID = re.compile(r"^\s*%\s*Invalid|^ERROR: % |Invalid (input|command)", re.M)
UNREACHABLE = {"unreachable", "timeout", "refused", "host_key", "auth_failed", "image_missing"}
# A configuration line with a secret: everything after the first secret keyword goes (type digit, hash, trailing words).
CONFIG_SECRET = re.compile(r"(?i)^(.*?(?<![\w-])(?:key-string|password|passwd|secret|community|localizedkey|md5|sha\d*|priv|"
                           r"authentication text|authentication-key|pre-shared-key|passphrase|encrypted-password|shared-secret|key))"
                           r"(?![\w-]).*$")
HASHES = (re.compile(r"\$\d+\$\S+"), re.compile(r"\b0x[0-9a-fA-F]{16,}\b"))
# Secrets without a keyword in front: the community of a trap host or an RMON trap event, an HSRP plain-text key on IOS.
POSITIONAL = (re.compile(r"(?i)^(\s*snmp-server host \S+(?: \S+)*? version \S+) \S+(.*)$"),
              re.compile(r"(?i)^(\s*standby \d+ authentication) \S+(.*)$"),
              re.compile(r"(?i)^(\s*rmon event \d+(?: \S+)*? trap) \S+(.*)$"))   # NX-OS default "public" (2026-12-06 PNET)


def _sibling(name: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ec = _sibling("evidence_collect")


def load_config(path: Path = CONFIG, collect_path: Path = COLLECT_CONFIG) -> dict:
    """backup.yaml, with the login names, image and telnet devices taken from collect.yaml (one place for them)."""
    collect = ec.load_config(collect_path)
    return {k: collect[k] for k in FROM_COLLECT if k in collect} | ec.load_config(path)


def check_backup_command(command: str) -> str:
    if command not in ALLOWED:
        raise ValueError(f"not an allowed backup command: {command!r}")
    return command


def check_job_command(command: str) -> str:
    """A backup job may also carry the state commands of change_verify.py (2026-12-06): those are plain show commands
    and pass evidence_collect.check_command(), which still refuses running-config / startup-config."""
    return command if command in ALLOWED else ec.check_command(command)


def stop_reason(remediation: Path = REMEDIATION, stop_file: Path = STOP_FILE) -> str | None:
    """The detector's switches: the STOP file, or remediation.yaml enabled: false (2026-12-06 user: respect it here too)."""
    if stop_file.exists():
        return "STOP file"
    if ec.load_config(remediation).get("enabled") is False:
        return "remediation.yaml enabled: false"
    return None


def mask_config(text: str, literals=()) -> str:
    lines = []
    for line in text.replace("\r", "").splitlines():
        for pattern in POSITIONAL:
            line = pattern.sub(lambda m: f"{m.group(1)} ***{m.group(2)}", line)
        line = CONFIG_SECRET.sub(lambda m: f"{m.group(1)} ***", line)
        for pattern in HASHES:
            line = pattern.sub("***", line)
        lines.append(line)
    return ec.mask("\n".join(lines), literals) + "\n"


def normalized(text: str, ignore: list) -> list[str]:
    patterns = [re.compile(p) for p in ignore]
    return [line.rstrip() for line in text.splitlines() if line.strip() and not any(p.search(line) for p in patterns)]


def diff_count(old: list[str], new: list[str]) -> int:
    return sum(1 for line in difflib.ndiff(old, new) if line[:2] in ("+ ", "- "))


# ---------------------------------------------------------------- storage

def private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def saved(folder: Path, kind: str) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.is_file() and not p.is_symlink() and FILE_NAME.fullmatch(p.name)
                  and FILE_NAME.fullmatch(p.name).group(1) == kind) if folder.exists() else []


def write_private(folder: Path, stamp: str, kind: str, text: str) -> Path:
    path, n = folder / f"{stamp}-{kind}.txt", 1
    while path.exists():   # two runs in one second
        path, n = folder / f"{stamp}-{n}-{kind}.txt", n + 1
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(text)
    temp.replace(path)
    return path


def prune(folder: Path, keep: int) -> int:
    removed = 0
    for kind in set(KINDS.values()):
        for path in saved(folder, kind)[:-keep] if keep > 0 else []:
            path.unlink()
            removed += 1
    return removed


# ---------------------------------------------------------------- run

def run_backup(jobs: dict, inventory: dict, config: dict, known_hosts: Path, credentials: dict, work_dir, run=None) -> dict:
    """SSH devices through backup.yml, telnet devices (collect.yaml telnet_devices) through backup_telnet.yml."""
    run = run or ec.run_ansible
    telnet = {d: c for d, c in jobs.items() if d in ec.telnet_devices(config)}
    ssh = {d: c for d, c in jobs.items() if d not in telnet}
    out = {}
    for part, playbook in ((ssh, "backup.yml"), (telnet, "backup_telnet.yml")):
        if part:
            out.update(run(part, inventory, config, known_hosts, credentials, work_dir, playbook=playbook, checker=check_job_command))
    return out


def read_state(raw: dict, commands: list[str], literals) -> dict:
    """{command: {"text": masked} or {"error": ...}} for the state commands of change_verify.py."""
    got = {}
    for item in raw.get("results") or []:
        command = item.get("item")
        if command not in commands or command in got:
            continue
        if item.get("unreachable"):
            got[command] = {"error": "unreachable"}
        elif item.get("failed") or not isinstance(item.get("stdout"), str):
            got[command] = {"error": ec.reason(str(item.get("msg") or ""))}
        elif INVALID.search(item["stdout"]):
            got[command] = {"error": "invalid_command"}
        else:
            got[command] = {"text": ec.mask(item["stdout"], literals)}
    return {c: got.get(c) or {"error": raw.get("error") or "missing"} for c in commands}


def read_results(raw: dict, commands: list[str], literals) -> dict:
    """{kind: {"text": masked} or {"error": ...}} for every asked command."""
    got = {}
    for item in raw.get("results") or []:
        command = item.get("item")
        if command not in commands or command in got:
            continue
        if item.get("unreachable"):
            got[command] = {"error": "unreachable"}
        elif item.get("failed") or not isinstance(item.get("stdout"), str):
            got[command] = {"error": ec.reason(str(item.get("msg") or ""))}
        elif not item["stdout"].strip():
            got[command] = {"error": "missing"}
        elif INVALID.search(item["stdout"]):
            got[command] = {"error": "invalid_command"}
        else:
            got[command] = {"text": mask_config(item["stdout"], literals)}
    return {KINDS[c]: got.get(c) or {"error": raw.get("error") or "missing"} for c in commands if c in KINDS}


def backup(inventory: dict, config: dict, out_dir: Path, now: datetime, runner, literals=(), disk=None, stopped=None,
           state=None, on_state=None, summary_name: str = "last_run.json") -> dict:
    """One backup run. runner(jobs) -> {device: raw}. Returns the summary that is also written to summary_name.
    state: {os: [show commands]} read in the same container run (change_verify.py); on_state(device, os, outputs)."""
    commands = {os_name: [check_backup_command(c) for c in lines] for os_name, lines in (config.get("commands") or {}).items()}
    disk = disk or (lambda: disk_percent(out_dir))
    summary = {"started_at": now.isoformat(), "devices": {}}
    private_dir(out_dir)
    reason = stopped() if stopped else None
    if not reason and disk() >= float(config.get("stop_disk_percent") or 95):
        reason = "disk_full"
    if reason:
        summary |= {"status": "stopped", "reason": reason, "finished_at": datetime.now(timezone.utc).isoformat()}
        ec.write_json(out_dir / summary_name, summary)
        return summary
    jobs = {}
    for device in config.get("devices") or []:
        row = inventory.get(device)
        if row is None or not commands.get(row.get("os")):
            summary["devices"][device] = {"status": "missing", "error": "not_in_inventory" if row is None else "no_commands"}
        else:
            jobs[device] = commands[row["os"]] + [ec.check_command(c) for c in (state or {}).get(row["os"]) or []]
    raw = runner(jobs) if jobs else {}
    stamp = now.astimezone(ec.KST).strftime("%Y%m%d-%H%M%S")
    ignore = config.get("ignore_lines") or []
    for device, asked in jobs.items():
        got = raw.get(device) or {"error": "no_output"}
        extra = [c for c in asked if c not in KINDS]
        if extra and on_state:
            on_state(device, inventory[device]["os"], read_state(got, extra, literals))
        asked = [c for c in asked if c in KINDS]
        if got.get("error") and not got.get("results"):
            error = got["error"]
            summary["devices"][device] = {"status": "unreachable" if error in UNREACHABLE else "failed", "error": error,
                                          "files": {KINDS[c]: {"changed": None, "error": error} for c in asked}}
            continue
        results, files, folder = read_results(got, asked, literals), {}, private_dir(out_dir / device)
        for kind, result in results.items():
            if "error" in result:
                files[kind] = {"changed": None, "error": result["error"]}
                continue
            if disk() >= float(config.get("stop_disk_percent") or 95):
                files[kind] = {"changed": None, "error": "disk_full"}
                continue
            previous = saved(folder, kind)
            old = normalized(previous[-1].read_text(encoding="utf-8"), ignore) if previous else None
            new = normalized(result["text"], ignore)
            if old == new:
                files[kind] = {"changed": False, "path": str(previous[-1]), "lines": len(new)}
            else:
                path = write_private(folder, stamp, kind, result["text"])
                files[kind] = {"changed": True, "path": str(path), "lines": len(new), "first": old is None,
                               "diff_lines": None if old is None else diff_count(old, new)}
        prune(folder, int(config.get("keep_per_kind") or 30))
        good = [k for k, f in files.items() if f.get("changed") is not None]
        run_text, start_text = (results.get(k, {}).get("text") for k in ("running", "startup"))
        summary["devices"][device] = {
            "status": "ok" if len(good) == len(files) else "partial" if good else
            "unreachable" if all(f.get("error") in UNREACHABLE for f in files.values()) else "failed", "files": files,
            # informational: unsaved changes on the device (masked, ignored lines left out)
            "startup_differs_lines": diff_count(normalized(start_text, ignore), normalized(run_text, ignore))
            if run_text and start_text else None}
    states = [d["status"] for d in summary["devices"].values()]
    summary["status"] = "ok" if states and all(s == "ok" for s in states) else \
        "failed" if not states or all(s in ("failed", "unreachable", "missing") for s in states) else "partial"
    summary["finished_at"] = datetime.now(timezone.utc).isoformat()
    ec.write_json(out_dir / summary_name, summary)
    return summary


def disk_percent(path: Path) -> float:
    usage = shutil.disk_usage(path if path.exists() else ROOT)
    return usage.used * 100 / usage.total


# ---------------------------------------------------------------- main

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["plan", "run", "show"])
    parser.add_argument("device", nargs="?")
    parser.add_argument("--dry-run", action="store_true", help="run: every check and the Ansible inventory, no login")
    parser.add_argument("--cat", choices=sorted(set(KINDS.values())), help="show: print the newest saved file of this kind")
    parser.add_argument("--inventory", type=Path, default=ROOT / "inventory.csv")
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR)
    parser.add_argument("--known-hosts", type=Path, default=ROOT / "data/ansible/known_hosts")
    args = parser.parse_args()
    config, now = load_config(args.config), datetime.now(timezone.utc)
    inventory = ec.read_inventory(args.inventory)
    commands = {o: [check_backup_command(c) for c in lines] for o, lines in (config.get("commands") or {}).items()}

    if args.action == "show":
        folder = args.out_dir / (args.device or "")
        if not args.device or not re.fullmatch(r"[A-Za-z0-9_-]+", args.device) or not folder.is_dir():
            print("저장된 백업이 없습니다.")
            return 1
        last = (ec.read_json(args.out_dir / "last_run.json") or {})
        print(f"마지막 실행 {last.get('started_at', '-')} {last.get('status', '-')}: {json.dumps((last.get('devices') or {}).get(args.device), ensure_ascii=False)}")
        for kind in ("running", "startup", "version"):
            for path in saved(folder, kind):
                print(f"   {path}  {len(path.read_text(encoding='utf-8').splitlines())}줄")
        if args.cat:
            files = saved(folder, args.cat)
            print(files[-1].read_text(encoding="utf-8") if files else f"{args.cat} 저장본 없음")
        return 0

    if args.action == "plan":
        for device in config.get("devices") or []:
            row = inventory.get(device)
            if row is None:
                print(f"   {device}: inventory에 없음")
                continue
            how = "telnet" if device in ec.telnet_devices(config) else "ssh"
            last = {k: (saved(args.out_dir / device, k) or [None])[-1] for k in ("running", "startup", "version")}
            print(f"   {device} ({row['source_ip']}, {row['os']}, {how}): " + "; ".join(commands.get(row["os"]) or ["명령 없음"])
                  + "".join(f"\n      최근 {k}: {p.name if p else '-'}" for k, p in last.items()))
        print("아무 장비에도 접속하지 않았습니다.")
        return 0

    if not config.get("enabled"):
        print("disabled (config/backup.yaml enabled: false)")
        return 0
    values = ec.env_values([config.get("user_env"), config.get("password_env"), config.get("enable_env")])
    credentials = {"user": values.get(config.get("user_env")), "password": values.get(config.get("password_env")),
                   "enable": values.get(config.get("enable_env"), "")}
    if not credentials["user"] or not credentials["password"]:
        print(f"<3>refused: {config.get('user_env')} / {config.get('password_env')} are not set in .env")
        return 2
    if not args.known_hosts.exists():
        print(f"<3>refused: {args.known_hosts} is missing (device host keys)")
        return 2
    if args.dry_run:
        jobs = {d: commands[inventory[d]["os"]] for d in config.get("devices") or [] if d in inventory and commands.get(inventory[d]["os"])}
        for device, lines in jobs.items():
            ec.ansible_inventory({device: lines}, inventory, check_backup_command)
            print(f"   {device}: {'backup_telnet.yml' if device in ec.telnet_devices(config) else 'backup.yml'} {lines}")
        print(f"정지 스위치: {stop_reason() or '꺼짐'}, 디스크 {disk_percent(args.out_dir):.0f}% "
              f"(상한 {config.get('stop_disk_percent')}%). 아무 장비에도 접속하지 않았습니다.")
        return 0
    private_dir(args.out_dir)
    with (args.out_dir / ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("busy")
            return 0
        literals = ec.secret_values() + [v for v in credentials.values() if v and len(v) >= 4 and v != credentials["user"]]
        cv = _sibling("change_verify")   # 2026-12-06: the same run stores each device's state snapshot = the day's baseline
        verify = cv.load_config()
        states = {}
        summary = backup(inventory, config, args.out_dir, now,
                         lambda jobs: run_backup(jobs, inventory, config, args.known_hosts, credentials, args.out_dir / ".work"),
                         literals, stopped=stop_reason, state=(verify.get("state_commands") if verify.get("enabled") else None),
                         on_state=lambda d, o, outputs: states.update({d: outputs}))
        if states:
            cv.daily_baselines(cv.VERIFY_DIR, {d: inventory[d]["os"] for d in states}, states, now, verify)
    print(f"<5>config_backup status={summary['status']}" + (f" reason={summary['reason']}" if summary.get("reason") else "") + " "
          + " ".join(f"{d}={r['status']}" + "".join(f",{k}={'new' if f.get('changed') else 'same' if f.get('changed') is False else f.get('error')}"
                                                   for k, f in (r.get("files") or {}).items())
                     for d, r in summary["devices"].items()))
    return 0 if summary["status"] in ("ok", "stopped") else 1


if __name__ == "__main__":
    sys.exit(main())
