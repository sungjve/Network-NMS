#!/usr/bin/env python3
"""Collect "show" output for a new incident with Ansible and keep it for the operator and the GPT analysis (2026-12-01).

  python3 scripts/evidence_collect.py plan [--incident ID]     what would be asked, nothing is contacted
  python3 scripts/evidence_collect.py run  [--incident ID]     collect (config/collect.yaml enabled: true, or --incident)
  python3 scripts/evidence_collect.py show ID                  what was collected

Read only. Commands come from config/collect.yaml and must pass check_command() (plain "show", no pipe, no
configuration). Secrets are masked before anything is written; the device password is only passed to the container as an
environment variable. The incident database is opened read only. A failed collection is stored as failed: it is never
read as a device fault. Output goes to data/evidence/<incident>/evidence.json (0600).
"""
import argparse
import csv
import fcntl
import importlib.util
import json
import os
import threading
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config/collect.yaml"
KST = timezone(timedelta(hours=9))
NETWORK_OS = {"nxos": "cisco.nxos.nxos", "ios": "cisco.ios.ios", "asa": "cisco.asa.asa"}
COMMAND = re.compile(r"show [A-Za-z0-9 ./_:-]+")
FORBIDDEN = re.compile(r"running-config|startup-config|tech-support|\brun\b|\bstart\b", re.I)
INTERFACE = re.compile(r"(Ethernet|GigabitEthernet|TenGigabitEthernet|port-channel|Port-channel|Vlan|Management)\d+(/\d+)*(\.\d+)?")
OUTPUT_MAX = 20000
SAFE_ID = re.compile(r"[0-9a-f]{6,64}")
SECRET_LINE = re.compile(r"(?i)\b(password|passwd|secret|community|key-string|authentication-key|pre-shared-key|auth(?:entication)? (?:md5|sha\d*)|"
                         r"priv (?:aes\S*|des)|md5|encrypted-password|shared-secret|radius-server key|tacacs-server key|key)"
                         r"(\s*[:=]?\s+)(\S+)(.*)")


def _sibling(name: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


state = _sibling("incident_state")


def load_config(path: Path = CONFIG) -> dict:
    import yaml
    return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}) if path.exists() else {}


def check_command(command: str) -> str:
    if not COMMAND.fullmatch(command) or FORBIDDEN.search(command):
        raise ValueError(f"not an allowed command: {command!r}")
    return command


def env_values(names) -> dict:
    """Values from the environment, else .env. Never printed."""
    found = {n: os.environ[n] for n in names if n and n in os.environ}
    path = ROOT / ".env"
    for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
        name, _, value = line.partition("=")
        if name in names and name not in found:
            found[name] = value.strip().strip('"').strip("'")
    return {n: v for n, v in found.items() if v}


def secret_values() -> list[str]:
    """Every value in .env that looks like a secret, for literal masking (longest first)."""
    path, out = ROOT / ".env", set()
    for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
        name, _, value = line.partition("=")
        value = value.strip().strip('"').strip("'")
        if re.search(r"PASS|TOKEN|KEY|COMMUNITY|WEBHOOK|SECRET|ENABLE", name) and len(value) >= 4:
            out.add(value)
    return sorted(out, key=len, reverse=True)


def mask(text: str, literals=()) -> str:
    """Secrets out of device output: known values anywhere, and whatever follows a secret keyword on a line."""
    for value in literals:
        text = text.replace(value, "***")
    return "\n".join(SECRET_LINE.sub(lambda m: f"{m.group(1)}{m.group(2)}***", line) for line in text.splitlines())


def read_inventory(path: Path) -> dict:
    with path.open(newline="", encoding="utf-8") as stream:
        return {r["device"]: r for r in csv.DictReader(stream)
                if r.get("device") and r.get("source_ip") and r.get("os") in NETWORK_OS and r.get("environment") != "test"}


def choose_devices(incident: dict, inventory: dict, config: dict) -> list[str]:
    """Devices of the incident first, then the other end of its links; failure candidates last (they may not answer)."""
    topo = incident.get("topology") or {}
    candidates = [c["device"] for c in topo.get("device_failure_candidates", [])]
    own = [t["device"] for t in sorted(incident.get("targets", []), key=lambda t: t.get("state") == "recovered")]
    other = [link.get(end) for link in topo.get("links", []) for end in ("a_device", "b_device")]
    order = [d for d in own + other if d not in candidates] + candidates
    excluded = set(config.get("exclude_roles") or [])
    allowed = set(config.get("only_os") or NETWORK_OS)  # device types that have a login
    out = [d for d in dict.fromkeys(order) if d in inventory and inventory[d].get("role") not in excluded
           and (inventory[d].get("os") in allowed or d in telnet_devices(config))]
    return out[: int(config.get("max_devices") or 4)]


def commands_for(incident: dict, device: str, os_name: str, config: dict) -> list[str]:
    table = config.get("commands") or {}
    lines = list((table.get("common") or {}).get(os_name) or [])
    lines += ((table.get("kinds") or {}).get(incident.get("kind")) or {}).get(os_name) or []
    ports = [t["interface"] for t in incident.get("targets", []) if t.get("device") == device and t.get("interface")
             and INTERFACE.fullmatch(t["interface"])]
    # 2026-12-03: <po> = port-channels of the incident only (NX-OS `show lacp ... interface Ethernet1/18` gives no output)
    channels = [p for p in dict.fromkeys(ports) if re.fullmatch(r"[Pp]ort-channel\d+", p)][:2]
    out = []
    for line in lines:
        if "<po>" in line:
            expanded = [line.replace("<po>", p) for p in channels]
        elif "<if>" in line:
            expanded = [line.replace("<if>", p) for p in list(dict.fromkeys(ports))[:2]]
        else:
            expanded = [line]
        out += [check_command(c) for c in expanded]
    return list(dict.fromkeys(out))


def port_names(name: str) -> set[str]:
    """Every spelling one port may have in show output (Ethernet1/4, Eth1/4, Et1/4; port-channel30, Po30)."""
    text = name or ""
    if m := re.fullmatch(r"[Pp]ort-channel(\d+)|[Pp]o(\d+)", text):
        n = m.group(1) or m.group(2)
        return {f"port-channel{n}", f"Port-channel{n}", f"Po{n}"}
    if m := re.fullmatch(r"(?:Ethernet|Eth|Et|[Ee])(\d+(?:/\d+)*)", text):
        return {f"Ethernet{m.group(1)}", f"Eth{m.group(1)}", f"Et{m.group(1)}"}
    return {text} if text else set()


def focus_ports(incident: dict, device: str) -> list[str]:
    """Ports of the incident on one device: its targets, its ends of the incident's links and their bundles."""
    names = [t.get("interface") for t in incident.get("targets", []) if t.get("device") == device]
    for link in (incident.get("topology") or {}).get("links", []):
        for end in ("a", "b"):
            if link.get(f"{end}_device") == device:
                names += [link.get(f"{end}_if"), link.get("bundle")]
    return sorted({n for n in names if n})


def candidates(db, incidents: dict, config: dict, now: datetime, evidence_dir: Path) -> list[dict]:
    """New active incidents without evidence, newest detection last."""
    start = state.parse_start_after(config.get("start_after"))
    oldest = now - timedelta(minutes=float(config.get("max_age_min") or 15))
    out = []
    for row in state.rows(db):
        incident = incidents.get(row["incident_id"])
        if row["lifecycle"] != "active" or incident is None or incident.get("status") == "recovered":
            continue
        if incident.get("kind") in (config.get("exclude_kinds") or []) or not state.started(row, start):
            continue
        detected = datetime.fromisoformat(row["detected_at"])
        if detected < oldest or (evidence_dir / row["incident_id"] / "evidence.json").exists():
            continue
        out.append((detected, incident))
    return [i for _, i in sorted(out, key=lambda x: (x[0], x[1]["incident_id"]))][: int(config.get("max_incidents_per_run") or 3)]


def anything_new(state_path: Path, config: dict, now: datetime, evidence_dir: Path) -> bool:
    """Cheap check on the state table only: an active incident detected recently, after start_after and without evidence."""
    start = state.parse_start_after(config.get("start_after"))
    oldest = now - timedelta(minutes=float(config.get("max_age_min") or 15))
    db = sqlite3.connect(f"file:{state_path}?mode=ro", uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        return any(row["lifecycle"] == "active" and row["status"] != "recovered" and state.started(row, start)
                   and datetime.fromisoformat(row["detected_at"]) >= oldest
                   and not (evidence_dir / row["incident_id"] / "evidence.json").exists() for row in state.rows(db))
    finally:
        db.close()


# ---------------------------------------------------------------- storage

def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # 2026-12-02: one temp name per writer. Concurrent detector jobs shared usage.tmp and one replace() lost the file
    temp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=1)
    temp.replace(path)


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def load_evidence(incident_id: str, evidence_dir: Path) -> dict | None:
    return read_json(evidence_dir / incident_id / "evidence.json") if SAFE_ID.fullmatch(incident_id or "") else None


def recent(evidence_dir: Path, device: str, config: dict, now: datetime) -> dict | None:
    last = read_json(evidence_dir / "devices" / f"{device}.json")
    if last and now - datetime.fromisoformat(last["collected_at"]) < timedelta(minutes=float(config.get("device_cooldown_min") or 0)):
        return last
    return None


def sessions_today(evidence_dir: Path, now: datetime) -> int:
    usage = read_json(evidence_dir / "usage.json") or {}
    return usage.get("sessions", 0) if usage.get("day") == now.astimezone(KST).date().isoformat() else 0


def prune(evidence_dir: Path, config: dict, now: datetime) -> int:
    """Only directories this script made (an evidence.json inside): older than keep_days, then oldest first over the size cap."""
    items = []
    for folder in evidence_dir.iterdir() if evidence_dir.exists() else []:
        file = folder / "evidence.json"
        if folder.is_dir() and not folder.is_symlink() and SAFE_ID.fullmatch(folder.name) and file.exists():
            items.append((file.stat().st_mtime, file.stat().st_size, folder))
    items.sort()
    total, removed = sum(s for _, s, _ in items), 0
    limit = float(config.get("max_total_mb") or 500) * 1e6
    for mtime, size, folder in items:
        if now.timestamp() - mtime > float(config.get("keep_days") or 14) * 86400 or total > limit:
            shutil.rmtree(folder)
            total, removed = total - size, removed + 1
    return removed


# ---------------------------------------------------------------- Ansible

def ansible_inventory(jobs: dict, inventory: dict, checker=None) -> dict:
    """No secret in here: user and password are looked up from the container environment.
    checker: command check, check_command() unless given (2026-12-06: config_backup.py passes its own 3-command allow-list)."""
    checker = checker or check_command
    hosts = {}
    for device, commands in jobs.items():
        row = inventory[device]
        hosts[device] = {"ansible_host": row["source_ip"], "ansible_network_os": NETWORK_OS[row["os"]],
                         "nms_commands": [checker(c) for c in commands or ["show clock"]]}
        if row.get("port"):
            hosts[device]["ansible_port"] = int(row["port"])
        if row["os"] == "asa":
            hosts[device] |= {"ansible_become": True, "ansible_become_method": "ansible.netcommon.enable",
                              "ansible_become_password": "{{ lookup('env', 'NMS_ENABLE') | default(lookup('env', 'NMS_PASSWORD'), true) }}"}
    return {"all": {"hosts": hosts, "vars": {
        "ansible_connection": "ansible.netcommon.network_cli", "ansible_user": "{{ lookup('env', 'NMS_USER') }}",
        "ansible_password": "{{ lookup('env', 'NMS_PASSWORD') }}"}}}


def telnet_devices(config: dict) -> set:
    """IOS switches reached over telnet (no SSH in the PNET image, 2026-12-02)."""
    return set(config.get("telnet_devices") or [])


def split_telnet(text: str, commands: list[str], host: str) -> list[dict]:
    """One telnet session text -> per-command results shaped like collect.yml's (prompt "HOST#" ends every answer)."""
    parts = re.split(rf"(?m){re.escape(host)}(?:\([^)]*\))?[>#]", text)[1:]
    out = {}
    for part in parts:
        head, _, body = part.replace("\r", "").partition("\n")
        if head.strip() in commands and head.strip() not in out:
            out[head.strip()] = body.rstrip("\n")
    return [{"item": c, "stdout": out[c], "failed": False} if c in out else {"item": c, "failed": True, "msg": "no_output"}
            for c in commands]


def run_ansible(jobs: dict, inventory: dict, config: dict, known_hosts: Path, credentials: dict, work_dir: Path | None = None,
                playbook: str = "collect.yml", extra: dict | None = None, checker=None) -> dict:
    """{device: {"results": [...], "msg": str} or {"error": str}}. Raw output only lives in a private temp directory."""
    # The container mounts this directory from the host, so a service with PrivateTmp must not use /tmp (work_dir is passed then).
    if work_dir:
        work_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix="nms-collect-", dir=work_dir) as folder:
        work = Path(folder)
        (work / "out").mkdir()
        (work / "inventory.json").write_text(json.dumps(ansible_inventory(jobs, inventory, checker)), encoding="utf-8")
        (work / "extra.json").write_text(json.dumps(extra or {}), encoding="utf-8")
        name = f"nms-collect-{os.getpid()}-{secrets.token_hex(3)}"  # 2026-12-02: the detector runs jobs in parallel threads
        command = ["docker", "run", "--rm", "--name", name, "--network", "host", "--cap-drop", "ALL", "--read-only", "--tmpfs", "/tmp",
                   "--memory", "512m", "-e", "NMS_USER", "-e", "NMS_PASSWORD", "-e", "NMS_ENABLE",
                   "-v", f"{work}:/work", "-v", f"{known_hosts}:/tmp/.ssh/known_hosts:ro", str(config.get("image")),
                   "ansible-playbook", "-i", "/work/inventory.json", "-e", "@/work/extra.json", f"/ansible/playbooks/{playbook}"]
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/root"),
               "NMS_USER": credentials["user"], "NMS_PASSWORD": credentials["password"], "NMS_ENABLE": credentials.get("enable", "")}
        error, log = "", ""
        try:
            done = subprocess.run(command, env=env, capture_output=True, text=True, timeout=float(config.get("run_timeout_sec") or 120))
            log = done.stdout + done.stderr
        except subprocess.TimeoutExpired:
            error = "timeout"
            subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        except OSError as problem:
            error = f"runner: {type(problem).__name__}"
        out = {}
        for device in jobs:
            got = read_json(work / "out" / f"{device}.json")
            if got and "telnet" in got:  # collect_telnet.yml: one session text -> per-command results
                got = {"results": split_telnet(got["telnet"], got["commands"], device)} if not got["failed"] or got["telnet"] \
                    else {"error": reason(got.get("msg") or "") if got.get("msg") else "no_output"}
            out[device] = got if got else {"error": error or reason(log, device)}
        return out


def run_split(jobs: dict, inventory: dict, config: dict, known_hosts: Path, credentials: dict, work_dir: Path | None = None) -> dict:
    """SSH devices through collect.yml, telnet devices through collect_telnet.yml."""
    telnet = {d: c for d, c in jobs.items() if d in telnet_devices(config)}
    ssh = {d: c for d, c in jobs.items() if d not in telnet}
    out = run_ansible(ssh, inventory, config, known_hosts, credentials, work_dir) if ssh else {}
    if telnet:
        out.update(run_ansible(telnet, inventory, config, known_hosts, credentials, work_dir, "collect_telnet.yml"))
    return out


def reason(text: str, device: str = "") -> str:
    """A short class of failure; device text is not copied (it may hold anything)."""
    part = "\n".join(line for line in text.splitlines() if not device or device in line) or text
    for word, label in (("host key", "host_key"), ("known_hosts", "host_key"), ("Authentication", "auth_failed"), ("authenticate", "auth_failed"),
                        ("Invalid command", "invalid_command"), ("Invalid input", "invalid_command"), ("timed out", "timeout"), ("timeout", "timeout"), ("Connection refused", "refused"),
                        ("Unable to connect", "unreachable"), ("No route", "unreachable"), ("no such image", "image_missing"), ("Unable to find image", "image_missing")):
        if word.lower() in part.lower():
            return label
    return "no_output"


def device_record(device: str, os_name: str, raw: dict, literals, at: datetime) -> dict:
    record = {"device": device, "os": os_name, "collected_at": at.isoformat(), "outputs": [], "errors": []}
    for item in raw.get("results") or []:
        if item.get("failed") or item.get("unreachable") or not isinstance(item.get("stdout"), str):
            record["errors"].append({"command": item.get("item"), "error": reason(str(item.get("msg") or ""))})
            continue
        text = mask(item["stdout"], literals)
        if re.search(r"^\s*%\s*Invalid|^ERROR: % |Invalid (input|command)", text, re.M):
            record["errors"].append({"command": item.get("item"), "error": "invalid_command"})
            continue
        record["outputs"].append({"command": item.get("item"), "output": text[:OUTPUT_MAX], "truncated": len(text) > OUTPUT_MAX,
                                  "at": at.isoformat()})
    if raw.get("error"):
        record["errors"].append({"command": None, "error": raw["error"]})
    record["status"] = "ok" if record["outputs"] and not record["errors"] else "partial" if record["outputs"] else "failed"
    return record


def collect(incident: dict, inventory: dict, config: dict, evidence_dir: Path, now: datetime, runner, literals=()) -> dict:
    """Evidence for one incident. runner(jobs) -> {device: raw}. Reuses a device's output inside the cooldown."""
    devices, jobs, reused, earlier = choose_devices(incident, inventory, config), {}, {}, {}
    for device in devices:
        wanted = commands_for(incident, device, inventory[device]["os"], config)
        last = recent(evidence_dir, device, config, now)
        if last is not None:
            have = [o for o in last["outputs"] if o["command"] in wanted]
            missing = [c for c in wanted if c not in {o["command"] for o in have}]
            if missing and last.get("sessions", 1) < int(config.get("sessions_per_cooldown") or 1):
                jobs[device], earlier[device] = missing, last  # only what is not there yet
                continue
            reused[device] = {**last, "outputs": have, "reused": True,
                              "errors": [e for e in last["errors"] if e["command"] in wanted or e["command"] is None and not have]
                              + [{"command": c, "error": "cooldown"} for c in missing if c not in {e["command"] for e in last["errors"]}]}
            reused[device]["status"] = ("ok" if not reused[device]["errors"] else "partial") if have else "failed"
        elif wanted:
            jobs[device] = wanted
    room = max(0, int(config.get("daily_max_devices") or 200) - sessions_today(evidence_dir, now))
    over = list(jobs)[room:]
    jobs = {d: jobs[d] for d in list(jobs)[:room]}
    if jobs:
        write_json(evidence_dir / "usage.json", {"day": now.astimezone(KST).date().isoformat(),
                                                 "sessions": sessions_today(evidence_dir, now) + len(jobs)})
    raw = runner(jobs) if jobs else {}
    at, records = datetime.now(timezone.utc), []
    for device in devices:
        if device in reused:
            records.append(reused[device])
            continue
        record = device_record(device, inventory[device]["os"], raw.get(device) or {"error": "daily_cap" if device in over else "no_output"},
                               literals, at)
        if device in earlier:  # the device file keeps everything inside the cooldown; the incident gets what it asked for
            last = earlier[device]
            fresh = {o["command"] for o in record["outputs"]}
            merged = [o for o in last["outputs"] if o["command"] not in fresh] + record["outputs"]
            kept = {**record, "collected_at": last["collected_at"], "outputs": merged, "sessions": last.get("sessions", 1) + 1}
            wanted = commands_for(incident, device, inventory[device]["os"], config)
            record = {**record, "outputs": [o for o in merged if o["command"] in wanted]}
            record["status"] = "ok" if record["outputs"] and not record["errors"] else "partial" if record["outputs"] else "failed"
        else:
            kept = {**record, "sessions": 1}
        records.append(record)
        if device in jobs:
            write_json(evidence_dir / "devices" / f"{device}.json", kept)
    records = [{**r, "focus": focus_ports(incident, r["device"])} for r in records]
    good = [r["status"] for r in records]
    # no_target: no device of this incident has a login (ASA, access) - nothing was tried, so nothing failed
    status = "no_target" if not good else "ok" if all(s == "ok" for s in good) else "partial" if any(s != "failed" for s in good) else "failed"
    evidence = {"incident_id": incident["incident_id"], "kind": incident.get("kind"), "collected_at": at.isoformat(),
                "status": status, "devices": records}
    write_json(evidence_dir / incident["incident_id"] / "evidence.json", evidence)
    return evidence


# ---------------------------------------------------------------- GPT input

TABLES = re.compile(r"show (interfaces? status|interface ip brief|(port-channel|etherchannel) summary|mac address-table|vpc brief|hsrp brief)")


def trim(command: str, text: str, focus: list[str]) -> tuple[str, int]:
    """Output without ruler, legend and blank lines; in a table only the header, the incident's ports and lines that are not
    about another port. Returns the text and how many lines were left out."""
    lines, legend = [], False
    for line in text.splitlines():
        if re.match(r"\s*(Flags|Legend):", line):
            legend = True
        elif legend and (re.match(r"\s*-{5,}", line) or not line.strip()):
            legend = False
        if not legend and line.strip() and not re.fullmatch(r"[\s\-+|]+", line):
            lines.append(line.rstrip())
    names = {n for f in focus for n in port_names(f)}
    if not names or not TABLES.match(command):
        return "\n".join(lines), 0
    mine = re.compile(r"(?<![\w/])(" + "|".join(sorted(map(re.escape, names), key=len, reverse=True)) + r")(?![\d/])")
    port = re.compile(r"(?<![\w/])(Ethernet|Eth|Et|Po|port-channel|Port-channel|Gi|mgmt|Vlan|Vl)\d")
    kept = [line for line in lines if mine.search(line) or not port.search(line)]
    return "\n".join(kept), len(lines) - len(kept)


def ai_part(evidence: dict | None, max_chars: int, kst) -> dict | None:
    """Bounded section for the GPT input. Long outputs are shortened evenly; every cut is marked."""
    if not evidence or not evidence["devices"]:
        return None
    def build(limit):
        devices = []
        for record in evidence["devices"]:
            outputs = []
            for o in record["outputs"]:
                text, dropped = trim(o["command"], o["output"], record.get("focus") or [])
                cut = len(text) > limit
                if cut:  # logs: the newest lines are at the end; everything else: the head carries the summary
                    text = ("…" + text[-limit:]) if "logging" in o["command"] else (text[:limit] + "…")
                outputs.append({"command": o["command"], "output": text} | ({"truncated": True} if cut or o.get("truncated") else {})
                               | ({"other_ports_omitted": dropped} if dropped else {})
                               | ({"collected_at": kst(o["at"])} if o.get("at") and o["at"] != record["collected_at"] else {}))
            devices.append({"device": record["device"], "collected_at": kst(record["collected_at"]), "status": record["status"], "outputs": outputs}
                           | ({"not_collected": sorted({e["error"] for e in record["errors"]})} if record["errors"] else {}))
        return {"status": evidence["status"], "devices": devices}
    part = None
    for limit in (3000, 2000, 1400, 1000, 800, 650, 520, 450, 250, 120):
        part = build(limit)
        if len(json.dumps(part, ensure_ascii=False)) <= max_chars:
            return part
    for record in part["devices"]:
        record["outputs"] = []
        record["not_collected"] = sorted(set(record.get("not_collected", [])) | {"size_limit"})
    return part


def hold_ai(row: dict, evidence_dir: Path, config: dict, now: datetime) -> bool:
    """True while a first analysis should wait for a collection that may still come."""
    if not (config.get("enabled") and config.get("ai_feed")) or load_evidence(row["incident_id"], evidence_dir):
        return False
    if row.get("kind") in (config.get("exclude_kinds") or []) or not row.get("ai_ready_at"):
        return False
    return now - datetime.fromisoformat(row["ai_ready_at"]) < timedelta(seconds=float((config.get("ai") or {}).get("max_wait_sec") or 0))


# ---------------------------------------------------------------- main

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["plan", "run", "show"])
    parser.add_argument("id", nargs="?")
    parser.add_argument("--incident", help="one incident (ID or its first 6+ characters) instead of the new ones")
    parser.add_argument("--state", type=Path, default=ROOT / "data/incidents/incident-snapshot.sqlite")
    parser.add_argument("--incidents", type=Path, default=ROOT / "data/incidents/incident-snapshot.jsonl")
    parser.add_argument("--inventory", type=Path, default=ROOT / "inventory.csv")
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--evidence-dir", type=Path, default=ROOT / "data/evidence")
    parser.add_argument("--known-hosts", type=Path, default=ROOT / "data/ansible/known_hosts")
    args = parser.parse_args()
    config, now = load_config(args.config), datetime.now(timezone.utc)
    if args.action == "run" and not config.get("enabled") and not args.incident:
        print("disabled (config/collect.yaml enabled: false)")
        return 0
    if args.action == "run" and not args.incident and not anything_new(args.state, config, now, args.evidence_dir):
        return 0  # the usual case: do not parse the 100 MB snapshot after every build
    incidents = {}
    for text in args.incidents.read_text(encoding="utf-8").splitlines():
        incident = json.loads(text)
        incidents[incident["incident_id"]] = incident
    wanted = args.id if args.action == "show" else args.incident
    if wanted:
        found = [i for i in incidents if len(wanted) >= 6 and i.startswith(wanted)]
        if len(found) != 1:
            print(f"사건을 하나로 정할 수 없음: {wanted} ({len(found)}건)", file=sys.stderr)
            return 2
        picked = [incidents[found[0]]]
    if args.action == "show":
        evidence = load_evidence(picked[0]["incident_id"], args.evidence_dir) if wanted else None
        if not evidence:
            print("수집된 것이 없습니다.")
            return 1
        print(f"{evidence['incident_id']}  {evidence['status']}  {evidence['collected_at']}")
        if not evidence["devices"]:
            print("이 사건의 장비 중 로그인할 수 있는 장비가 없어 수집하지 않았습니다.")
        for r in evidence["devices"]:
            print(f"== {r['device']} {r['status']}" + (" (앞선 출력 재사용)" if r.get("reused") else "") + "".join(f"\n   못 받음: {e['command'] or '-'} ({e['error']})" for e in r["errors"]))
            for o in r["outputs"]:
                print(f"--- {o['command']}\n{o['output']}")
        return 0
    inventory = read_inventory(args.inventory)
    if not wanted:
        db = sqlite3.connect(f"file:{args.state}?mode=ro", uri=True, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            picked = candidates(db, incidents, config, now, args.evidence_dir)
        finally:
            db.close()
    if args.action == "plan":
        for incident in picked:
            print(f"{incident['incident_id'][:8]} {incident.get('kind')}")
            for device in choose_devices(incident, inventory, config):
                print(f"   {device} ({inventory[device]['source_ip']}): " + "; ".join(commands_for(incident, device, inventory[device]["os"], config)))
        print(f"대상 {len(picked)}건, 오늘 접속 {sessions_today(args.evidence_dir, now)}회. 아무 장비에도 접속하지 않았습니다.")
        return 0
    if not picked:
        return 0
    usage = shutil.disk_usage(args.evidence_dir.parent if args.evidence_dir.parent.exists() else ROOT)
    if usage.used * 100 / usage.total >= float(config.get("stop_disk_percent") or 95):
        print("<4>collect_stopped disk_full")
        return 0
    values = env_values([config.get("user_env"), config.get("password_env"), config.get("enable_env")])
    credentials = {"user": values.get(config.get("user_env")), "password": values.get(config.get("password_env")),
                   "enable": values.get(config.get("enable_env"), "")}
    if not credentials["user"] or not credentials["password"]:
        print(f"<3>refused: {config.get('user_env')} / {config.get('password_env')} are not set in .env")
        return 2
    if not args.known_hosts.exists():
        print(f"<3>refused: {args.known_hosts} is missing (device host keys)")
        return 2
    args.evidence_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (args.evidence_dir / ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("busy")
            return 0
        prune(args.evidence_dir, config, now)
        literals = secret_values() + [v for v in credentials.values() if v and len(v) >= 4 and v != credentials["user"]]
        for incident in picked:
            evidence = collect(incident, inventory, config, args.evidence_dir, datetime.now(timezone.utc),
                               lambda jobs: run_split(jobs, inventory, config, args.known_hosts, credentials,
                                                      args.evidence_dir / ".work"), literals)
            print(f"<5>collected incident={incident['incident_id']} status={evidence['status']} "
                  + " ".join(f"{r['device']}={r['status']}" for r in evidence["devices"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
