#!/usr/bin/env python3
"""End-to-end check of the collection with fake devices on 127.0.0.1 (2026-12-01). No real device is contacted.

  python3 scripts/ansible_selftest.py        needs the image network-nms-ansible:1 (docker build -t network-nms-ansible:1 ansible)
Checks: NX-OS / IOS / ASA output arrives, only show commands were sent, secrets are masked, a wrong password, a changed host
key and a dead device end as "failed" with a reason, and the GPT part is built.
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("evidence_collect", ROOT / "scripts/evidence_collect.py")
ec = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ec)
PORTS = {"FNX": ("nxos", 22601), "FIOS": ("ios", 22602), "FASA": ("asa", 22603), "FBAD": ("ios", 22604)}
CRED = {"user": "nms-ro", "password": "Selftest-Pw-91", "enable": "Selftest-Pw-91"}


def main() -> int:
    config = ec.load_config() | {"run_timeout_sec": 120, "max_devices": 6, "only_os": []}
    inventory = {d: {"device": d, "source_ip": "127.0.0.1", "os": o, "port": p, "role": "core"} for d, (o, p) in PORTS.items()}
    inventory["FDEAD"] = {"device": "FDEAD", "source_ip": "127.0.0.1", "os": "nxos", "port": 22699, "role": "core"}
    incident = {"incident_id": "0123456789abcdef", "kind": "interface_link_failure", "status": "open",
                "targets": [{"device": d, "interface": i, "state": "active"} for d, i in
                            (("FNX", "Ethernet1/4"), ("FIOS", "Ethernet0/0"), ("FASA", None), ("FBAD", "Ethernet0/0"), ("FDEAD", "Ethernet1/4"))]}
    checks, name = [], f"nms-fake-{os.getpid()}"
    with tempfile.TemporaryDirectory(prefix="nms-fake-") as folder:
        subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "--network", "host", "-e", "FAKE_USER", "-e", "FAKE_PASSWORD",
                        "-v", f"{folder}:/fake", "-v", f"{ROOT}/tests/ansible_fake/server.py:/server.py:ro", config["image"], "python3", "/server.py", "/fake",
                        *[f"{d}:{o}:{p}" for d, (o, p) in PORTS.items()]], check=True, capture_output=True,
                       env={**os.environ, "FAKE_USER": CRED["user"], "FAKE_PASSWORD": CRED["password"]})
        try:
            keys = Path(folder) / "keys.txt"
            for _ in range(60):
                if keys.exists() and len(keys.read_text().splitlines()) == len(PORTS):
                    break
                time.sleep(0.5)
            time.sleep(1)
            known = Path(folder) / "known_hosts"
            rows = [line.split() for line in keys.read_text().splitlines()]
            wrong = next(k for n, _, _, k in rows if n == "FNX")
            known.write_text("".join(f"[127.0.0.1]:{p} {t} {wrong if n == 'FBAD' else k}\n" for n, p, t, k in rows))
            run = lambda jobs, cred=CRED: ec.run_ansible(jobs, inventory, config, known, cred)
            out = Path(folder) / "evidence"
            started = time.time()
            evidence = ec.collect(incident, inventory, config, out, datetime.now(timezone.utc), run, [CRED["password"]])
            took = time.time() - started
            by = {r["device"]: r for r in evidence["devices"]}
            text = json.dumps(evidence, ensure_ascii=False)
            got = lambda d: [o["command"] for o in by[d]["outputs"]]
            checks += [("NX-OS output", "show port-channel summary" in got("FNX")), ("IOS output", "show etherchannel summary" in got("FIOS")),
                       ("ASA output (enable)", "show clock" in got("FASA")),
                       ("unknown command = not collected", any(e["error"] == "invalid_command" for e in by["FNX"]["errors"] + by["FASA"]["errors"])),
                       ("changed host key refused", by["FBAD"]["status"] == "failed"),
                       ("dead device = failed", by["FDEAD"]["status"] == "failed"),
                       ("secrets masked", not any(s in text for s in ("LEAKED", CRED["password"]))),
                       ("evidence 0600", (out / incident["incident_id"] / "evidence.json").stat().st_mode & 0o777 == 0o600)]
            received = [line.split("\t") for line in (Path(folder) / "received.log").read_text().splitlines()]
            sent = sorted({c for _, c in received})
            checks.append(("only show / terminal / enable were sent", all(c.startswith(("show ", "terminal ", "no terminal pager")) or c == "enable" for c in sent)))
            checks.append(("refused host got no command", not any(n == "FBAD" for n, _ in received)))
            bad = ec.run_ansible({"FIOS": ["show clock"]}, inventory, config, known, CRED | {"password": "wrong-Pw-1"})
            checks.append(("wrong password = no output", not (bad["FIOS"].get("results") and not bad["FIOS"]["results"][0].get("failed", False))))
            part = ec.ai_part(evidence, 6000, lambda t: t)
            checks.append(("GPT part within size", 0 < len(json.dumps(part, ensure_ascii=False)) <= 6000))
            for d in by:
                print(f"{d:6} {by[d]['status']:8} outputs={len(by[d]['outputs'])} errors={sorted({e['error'] for e in by[d]['errors']})}")
            print(f"wrong password -> {ec.device_record('FIOS', 'ios', bad['FIOS'], [], datetime.now(timezone.utc))['errors']}")
            print(f"run {took:.0f}s, sent: {sent}")
        finally:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    for label, ok in checks:
        print(("OK   " if ok else "FAIL ") + label)
    return 0 if all(ok for _, ok in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
