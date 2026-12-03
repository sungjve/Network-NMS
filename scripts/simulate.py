#!/usr/bin/env python3
"""Reproduce topology failures without devices: scenarios/*.yaml -> OS-specific syslog JSONL -> incident_builder.

Every run uses config/inventory.synthetic.csv (environment=synthetic only) and writes a fresh directory
data/validation/<date>/simulate/<run-id>/<scenario>/ with its own input JSONL and SQLite state.
Production paths (data/incidents, /var/log/remote) are refused. Log shapes for IOS, ASA and NX-OS vPC/HSRP
are unverified_format: they follow Cisco documentation / general knowledge, not PNET captures.
"""

import argparse
import csv
import importlib.util
import json
import os
import random
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml


ROOT = Path(__file__).resolve().parents[1]
BUILDER = Path(__file__).resolve().parent / "incident_builder.py"
_spec = importlib.util.spec_from_file_location("incident_builder", BUILDER)
builder = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(builder)

DEFAULT_INVENTORY = ROOT / "config/inventory.synthetic.csv"
DEFAULT_TOPOLOGY = ROOT / "config/topology-links.csv"
DEFAULT_SCENARIOS = ROOT / "scenarios"
DEFAULT_BASE_TIME = "2026-11-17T08:00:00Z"
SEOUL = ZoneInfo("Asia/Seoul")
PRODUCTION_PATHS = (ROOT / "data/incidents", Path("/var/log"))
EVENT_TYPES = {"port_down", "port_up", "link_down", "link_up", "bundle_down", "bundle_up",
               "device_down", "device_up", "failover", "raw"}
OPTION_KEYS = {"clock_skew_sec", "delay_sec", "jitter_sec", "reorder", "duplicate_rate", "eem", "snmp"}
EXPECT_KEYS = {"incidents", "kinds_statuses", "device_failure_candidates", "bundles", "diagnostics", "snmp"}
SNMP_KEYS = {"enabled", "poll_interval", "poll_phase_sec", "poll_lag_sec", "pre_sec", "post_sec", "gaps",
             "counter_reset", "error_burst", "discard_burst", "error_counters", "counter_hiword"}
SYNTHETIC_BUCKET = "nms_synthetic"
PRODUCTION_BUCKETS = {"network-snmp", "network-flow"}
SEVERITY_NAMES = ["emerg", "alert", "crit", "err", "warning", "notice", "info", "debug"]
LOCAL7 = 23
ALNUM_PREFIX = {"Ethernet": "ETH", "GigabitEthernet": "GI", "port-channel": "PO"}


# ---------------------------------------------------------------- inputs

def load_inventory(path: Path) -> dict[str, dict]:
    """Device -> inventory row. Every row must be environment=synthetic."""
    with path.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    if not rows or {row["environment"] for row in rows} != {"synthetic"}:
        raise ValueError(f"simulate only runs with an all-synthetic inventory: {path}")
    return {row["device"]: row for row in rows}


def validate_scenario(scenario: dict, path) -> None:
    if not isinstance(scenario, dict) or not isinstance(scenario.get("name"), str):
        raise ValueError(f"{path}: scenario needs a name")
    if not isinstance(scenario.get("events"), list) or not scenario["events"]:
        raise ValueError(f"{path}: scenario needs events")
    for number, event in enumerate(scenario["events"]):
        kinds = set(event) - {"at"}
        if not isinstance(event.get("at"), (int, float)) or len(kinds) != 1 or not kinds <= EVENT_TYPES:
            raise ValueError(f"{path}: event {number} needs 'at' and one of {sorted(EVENT_TYPES)}: {event}")
    if unknown := set(scenario.get("options") or {}) - OPTION_KEYS:
        raise ValueError(f"{path}: unknown options {sorted(unknown)}")
    if unknown := set((scenario.get("options") or {}).get("snmp") or {}) - SNMP_KEYS:
        raise ValueError(f"{path}: unknown snmp options {sorted(unknown)}")
    expect = scenario.get("expect")
    if not isinstance(expect, dict) or "incidents" not in expect or set(expect) - EXPECT_KEYS:
        raise ValueError(f"{path}: expect needs 'incidents' and only {sorted(EXPECT_KEYS)}")


def parse_base_time(text: str) -> datetime:
    if text == "now":
        return datetime.now(timezone.utc).replace(microsecond=0)
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc)


# ---------------------------------------------------------------- generation

def alnum(port: str) -> str:
    """Ethernet1/4 -> ETH1x4, port-channel11 -> PO11 (alphanumeric NMSDIAG forms)."""
    match = re.fullmatch(r"([A-Za-z-]+)(\d+(?:/\d+)*)", port)
    prefix = ALNUM_PREFIX.get(match[1], match[1].upper().replace("-", ""))
    return prefix + match[2].replace("/", "x")


def port_messages(os_name: str, port: str, state: str) -> list[tuple[float, str]]:
    is_po = bool(builder.PORT_CHANNEL.fullmatch(port))
    if os_name == "nxos":
        if state == "down":
            reason = "(No operational members)" if is_po else "(Link failure)"
            code = "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN" if is_po else "IF_DOWN_LINK_FAILURE"
            return [(0, f"%ETHPORT-5-{code}: Interface {port} is down {reason}")]
        return [(0, f"%ETHPORT-5-IF_UP: Interface {port} is up in Layer2")]
    if os_name == "ios":  # unverified_format
        name = port.replace("port-channel", "Port-channel")
        return [(0, f"%LINK-3-UPDOWN: Interface {name}, changed state to {state}"),
                (1, f"%LINEPROTO-5-UPDOWN: Line protocol on Interface {name}, changed state to {state}")]
    if os_name == "asa":  # unverified_format
        code = "411002" if state == "down" else "411001"
        return [(0, f"%ASA-4-{code}: Line protocol on Interface {port}, changed state to {state}")]
    raise ValueError(f"unsupported os {os_name!r}")


class Generator:
    def __init__(self, inventory: dict, topology: dict, options: dict):
        self.inventory, self.topology, self.options = inventory, topology, options
        self.down, self.po_down, self.dead, self.lines = set(), set(), set(), []
        self.timeline, self.dead_log = [], []  # true port / device state changes, for SNMP

    def emit(self, t: float, device: str, message: str) -> None:
        # Devices outside the inventory (ISP) and dead devices send nothing.
        if device in self.inventory and device not in self.dead:
            self.lines.append((t, device, message))

    def port_key(self, device: str, port: str) -> tuple[str, str]:
        key = (device, builder.topology_port_key(port))
        if key[1] is None:
            raise ValueError(f"unknown port {device} {port}")
        return key

    def link_of(self, device: str, port: str) -> dict:
        key = self.port_key(device, port)
        if (index := self.topology["ports"].get(key)) is None:
            raise ValueError(f"{device} {port} is not in the topology")
        return self.topology["links"][index]

    def set_port(self, t: float, end: tuple[str, str], state: str) -> None:
        if (state == "down") == (end in self.down):
            return
        (self.down.add if state == "down" else self.down.discard)(end)
        self.timeline.append((t, end, state))
        device, port = end
        if device in self.inventory:
            for offset, message in port_messages(self.inventory[device]["os"], port, state):
                self.emit(t + offset, device, message)
            if state == "down":
                self.diagnostic(t + 2, device, port, "LINK")
        index = self.topology["ports"].get(end)
        group = self.topology["links"][index]["group"] if index is not None else None
        if group is None or device not in self.inventory:
            return
        local = [e for link in self.topology["groups"][group]["links"]
                 for e in self.topology["links"][link]["ends"] if e[0] == device]
        po, key = self.topology["groups"][group]["po"], (device, group)
        all_down = all(e in self.down for e in local)
        if all_down and key not in self.po_down:
            self.po_down.add(key)
            for offset, message in port_messages(self.inventory[device]["os"], po, "down"):
                self.emit(t + 1 + offset, device, message)
            self.diagnostic(t + 3, device, po, "PO")
        elif not all_down and key in self.po_down:
            self.po_down.discard(key)
            for offset, message in port_messages(self.inventory[device]["os"], po, "up"):
                self.emit(t + 1 + offset, device, message)

    def diagnostic(self, t: float, device: str, port: str, trig: str) -> None:
        row = self.inventory[device]
        if not self.options.get("eem") or row["eem_mode"] not in {"full", "marker"} or row["os"] not in {"nxos", "ios"}:
            return
        fmt = row.get("diag_format") or "v1"
        if fmt == "v1_space":
            body = f"NMSDIAGV1 {trig} {alnum(port)}"
        elif fmt == "v1_compact":
            body = f"NMSDIAGV1{trig}{alnum(port)}"
        else:
            body = f"NMSDIAG v1 trig={trig} if={port}" + (f" out={port} is down" if row["eem_mode"] == "full" else "")
        wrapper = "%EEM_ACTION-5-NOTIF: " if row["os"] == "nxos" else f"%HA_EM-5-LOG: NMS-{trig}-DOWN: "
        self.emit(t, device, wrapper + body)

    def apply(self, t: float, kind: str, spec: dict) -> None:
        state = "down" if kind.endswith("_down") else "up"
        if kind in {"port_down", "port_up"}:
            self.set_port(t, self.port_key(spec["device"], spec["port"]), state)
        elif kind in {"link_down", "link_up"}:
            for end in self.link_of(spec["device"], spec["port"])["ends"]:
                self.set_port(t, end, state)
        elif kind in {"bundle_down", "bundle_up"}:
            # "device" picks one of several bundles with the same name (CC Po1 and WAN Po1 since 2026-11-26)
            groups = [g for g in self.topology["groups"] if g["bundle"] == spec["bundle"]
                      and ("vpc_id" not in spec or g["vpc_id"] == str(spec["vpc_id"]))
                      and ("device" not in spec or any(spec["device"] in (self.topology["links"][l]["row"]["a_device"],
                                                                         self.topology["links"][l]["row"]["b_device"])
                                                       for l in g["links"]))]
            if len(groups) != 1:
                raise ValueError(f"bundle {spec} matches {len(groups)} groups")
            for link in groups[0]["links"]:
                for end in self.topology["links"][link]["ends"]:
                    self.set_port(t, end, state)
        elif kind in {"device_down", "device_up"}:
            device = spec["device"]
            if state == "down":
                self.dead.add(device)
            else:
                self.dead.discard(device)
            self.dead_log.append((t, device, state))
            for link in self.topology["device_links"].get(device, []):
                for end in self.topology["links"][link]["ends"]:
                    self.set_port(t, end, state)
        elif kind == "failover":  # unverified_format ASA failover role switch
            code, role = ("104001", "ACTIVE") if spec["to"] == "active" else ("104002", "STANDBY")
            self.emit(t, spec["device"], f"%ASA-1-{code}: (Secondary) Switching to {role} - Other unit wants me {role.title()}.")
        elif kind == "raw":
            self.emit(t, spec["device"], spec["message"])


def to_records(lines, inventory: dict, base: datetime, options: dict, rng: random.Random) -> list[dict]:
    skew, delay = options.get("clock_skew_sec") or {}, options.get("delay_sec") or 0
    jitter, records = float(options.get("jitter_sec") or 0), []
    for seq, (t, device, message) in enumerate(sorted(lines, key=lambda line: line[0])):
        row = inventory[device]
        true_time = base + timedelta(seconds=t)
        device_time = true_time + timedelta(seconds=float(skew.get(device, 0)))
        wait = float(delay.get(device, delay.get("default", 0)) if isinstance(delay, dict) else delay)
        received = true_time + timedelta(seconds=wait + (rng.uniform(0, jitter) if jitter else 0))
        severity = int(re.search(r"%[A-Z0-9_]+-([0-7])-", message)[1])
        pri = LOCAL7 * 8 + severity
        if row["os"] == "nxos":
            raw = f"<{pri}>: {device_time:%Y %b %d %H:%M:%S} UTC: {message}"
        elif row["os"] == "ios":
            raw = f"<{pri}>{seq}: *{device_time:%b %d %H:%M:%S}.{device_time.microsecond // 1000:03d}: {message}"
        else:
            raw = f"<{pri}>{device_time:%b %d %Y %H:%M:%S}: {message}"
        stamp = received.astimezone(SEOUL).isoformat()
        records.append({"event_time": stamp,
                        "device_time_text": f"{device_time:%Y %b %d %H:%M:%S} UTC" if row["os"] == "nxos" else "",
                        "received_at": stamp, "source_ip": row["source_ip"], "hostname": row["source_ip"],
                        "severity": SEVERITY_NAMES[severity], "raw": raw, "synthetic": True, "_received": received})
    rate = float(options.get("duplicate_rate") or 0)
    for record in list(records):
        if rate and rng.random() < rate:
            records.append({**record, "_received": record["_received"] + timedelta(milliseconds=200),
                            "received_at": (record["_received"] + timedelta(milliseconds=200)).astimezone(SEOUL).isoformat()})
    records.sort(key=lambda r: r["_received"])
    order = options.get("reorder") or "none"
    if order == "reverse":
        records.reverse()
    elif order == "shuffle":
        rng.shuffle(records)
    elif order != "none":
        raise ValueError(f"reorder must be none/reverse/shuffle: {order}")
    for record in records:
        del record["_received"]
    return records


def snmp_lines(generator: Generator, inventory: dict, topology: dict, base: datetime, end_t: float,
               cfg: dict, rng: random.Random) -> list[str]:
    """IF-MIB samples shaped like production snmp_interface points, following the scenario's true port state.

    Traffic: a bundle side carries a fixed rate split over its up members (so the Po total survives a member
    loss); other ports carry a fixed rate. Dead devices are not polled. Errors rise in the polls within 60 s
    before a port goes down; the remaining bundle members get output discards at the next poll.
    """
    poll, pre, post = float(cfg.get("poll_interval", 30)), float(cfg.get("pre_sec", 300)), float(cfg.get("post_sec", 180))
    lags, phases = cfg.get("poll_lag_sec") or {}, cfg.get("poll_phase_sec") or {}
    gaps, resets = cfg.get("gaps") or [], cfg.get("counter_reset") or []
    error_burst, discard_burst = int(cfg.get("error_burst", 25)), int(cfg.get("discard_burst", 10))
    with_errors = cfg.get("error_counters", True)
    hiword = set(cfg.get("counter_hiword") or [])  # devices whose octet counters grow only in the high 32 bits
    start, stop = int(-pre), int(end_t + post)
    ports = {}
    for link in topology["links"]:
        for end in link["ends"]:
            if end[1] and end[0] in inventory:
                ports.setdefault(end[0], {})[end[1]] = link["group"]
    changes, deaths = {}, {}
    for t, end, state in generator.timeline:
        changes.setdefault(end, []).append((t, state == "up"))
    for t, device, state in generator.dead_log:
        deaths.setdefault(device, []).append((t, state == "up"))

    def state_at(history, t):
        up = True
        for when, value in history:
            if when <= t:
                up = value
        return up

    def local(device, group):
        return [e[1] for link in topology["groups"][group]["links"] for e in topology["links"][link]["ends"] if e[0] == device]

    rates = {}
    for device in sorted(ports):
        for port, group in sorted(ports[device].items(), key=lambda kv: kv[0]):
            key = (device, group) if group is not None else (device, port)
            if key not in rates:
                rates[key] = rng.uniform(40e6, 200e6) if group is not None else rng.uniform(5e6, 50e6)

    def rate(device, port, t):
        if not state_at(changes.get((device, port), []), t):
            return 0.0
        group = ports[device][port]
        if group is None:
            return rates[(device, port)]
        return rates[(device, group)] / sum(state_at(changes.get((device, p), []), t) for p in local(device, group))

    seconds = list(range(start, stop + 1))
    cumulative = {}
    for device in ports:
        for port in ports[device]:
            total, series = 0.0, []
            for second in seconds:
                series.append(total)
                total += rate(device, port, second + 0.5) / 8
            cumulative[(device, port)] = series
    lines = []
    for device in sorted(ports):
        row = inventory[device]
        phase = float(phases.get(device, rng.randrange(int(poll))))
        lag = float(lags.get(device, 0))
        polls = [start + phase + k * poll for k in range(int((stop - start - phase) // poll) + 1)]
        reset_at = [float(r["at"]) for r in resets if r["device"] == device]
        names = {port: port for port in ports[device]}
        for group in {g for g in ports[device].values() if g is not None}:
            names[topology["groups"][group]["po"]] = ("po", group)
        index = {name: 1000 + i for i, name in enumerate(sorted(names))}
        offsets = {(name, f): rng.randint(10**9, 10**12) for name in sorted(names)
                   for f in ("in", "out", "err_in", "err_out", "disc_in", "disc_out")}
        errors, discards = {port: [] for port in ports[device]}, {port: [] for port in ports[device]}
        for port in ports[device]:
            for when, up in changes.get((device, port), []):
                if up:
                    continue
                errors[port] += [q for q in polls if when - 60 <= q < when]
                group = ports[device][port]
                if group is not None:
                    following = next((q for q in polls if q >= when), None)
                    for other in local(device, group):
                        if other != port and following is not None and state_at(changes.get((device, other), []), following):
                            discards[other].append(following)  # surviving members absorb the shifted traffic

        def snapshot(name, x):
            members = [name] if name in ports[device] else local(device, names[name][1])
            idx = max(0, min(len(seconds) - 1, int(x) - start))
            octets_in = sum(cumulative[(device, m)][idx] for m in members)
            err = sum(error_burst * sum(1 for q in errors[m] if q <= x) for m in members)
            disc = sum(discard_burst * sum(1 for q in discards[m] if q <= x) for m in members)
            up = any(state_at(changes.get((device, m), []), x) for m in members)
            return up, octets_in, octets_in * 0.6, err, disc

        for p in polls:
            if not state_at(deaths.get(device, []), p) or any(g["device"] == device and g["from"] <= p <= g["to"] for g in gaps):
                continue
            x = p - lag
            for name in sorted(names):
                up, octets_in, octets_out, err, disc = snapshot(name, x)
                values = {"in": octets_in, "out": octets_out, "err_in": err, "err_out": 0, "disc_in": 0, "disc_out": disc}
                passed = [r for r in reset_at if r <= x]
                if passed:  # counters restart from zero at the latest reset
                    _, *at_reset = snapshot(name, max(passed))
                    base_values = dict(zip(("in", "out", "err_in", "disc_out"), (at_reset[0], at_reset[1], at_reset[2], at_reset[3])))
                    values = {k: v - base_values.get(k, 0) + (0 if k in base_values else offsets[(name, k)]) for k, v in values.items()}
                else:
                    values = {k: v + offsets[(name, k)] for k, v in values.items()}
                if device in hiword:  # PNET n9k-1 shape: low word fixed, high word = traffic/256 (stays < 2^63)
                    low = offsets[(name, "in")] & 0xFFFFFFFF
                    values["in"] = ((int(octets_in) >> 8) % 2**31) << 32 | low
                    values["out"] = ((int(octets_out) >> 8) % 2**31) << 32 | low
                fields = (f"ifAdminStatus=1i,ifOperStatus={1 if up else 2}i,"
                          f"ifHCInOctets={int(values['in'])}i,ifHCOutOctets={int(values['out'])}i")
                if with_errors:
                    fields += (f",ifInErrors={int(values['err_in'])}i,ifOutErrors={int(values['err_out'])}i,"
                               f"ifInDiscards={int(values['disc_in'])}i,ifOutDiscards={int(values['disc_out'])}i")
                ns = int(round((base + timedelta(seconds=p)).timestamp() * 1000)) * 1_000_000
                lines.append((ns, device, name,
                              f"snmp_interface,device={device},environment=synthetic,ifName={name},index={index[name]},"
                              f"source={row['source_ip']},source_kind=synthetic,sysName={device} {fields} {ns}"))
    return [line for *_, line in sorted(lines)]


def generate_all(scenario: dict, inventory: dict, topology: dict, base_time: datetime, seed: int = 0,
                 overrides: dict | None = None) -> tuple[list[dict], list[str]]:
    """Syslog records and (if options.snmp.enabled) SNMP line-protocol lines for one scenario."""
    options = {**(scenario.get("options") or {}), **(overrides or {})}
    if (scenario.get("options") or {}).get("snmp") and (overrides or {}).get("snmp"):
        options["snmp"] = {**scenario["options"]["snmp"], **overrides["snmp"]}
    rng = random.Random(f"{seed}:{scenario['name']}")
    generator = Generator(inventory, topology, options)
    for _, event in sorted(enumerate(scenario["events"]), key=lambda pair: (pair[1]["at"], pair[0])):
        kind = next(k for k in event if k != "at")
        generator.apply(float(event["at"]), kind, event[kind])
    records = to_records(generator.lines, inventory, base_time, options, rng)
    snmp = options.get("snmp") or {}
    lines = []
    if snmp.get("enabled"):
        end_t = max(float(event["at"]) for event in scenario["events"])
        lines = snmp_lines(generator, inventory, topology, base_time, end_t, snmp,
                           random.Random(f"{seed}:{scenario['name']}:snmp"))
    return records, lines


def generate(scenario: dict, inventory: dict, topology: dict, base_time: datetime, seed: int = 0,
             overrides: dict | None = None) -> list[dict]:
    return generate_all(scenario, inventory, topology, base_time, seed, overrides)[0]


# ---------------------------------------------------------------- run + compare

def compare(expect: dict, incidents: list[dict], diagnostics: list[dict]) -> list[dict]:
    checks = []

    def check(name, expected, actual):
        checks.append({"check": name, "expected": expected, "actual": actual, "ok": expected == actual})

    check("incidents", expect["incidents"], len(incidents))
    if "kinds_statuses" in expect:
        check("kinds_statuses", sorted(list(pair) for pair in expect["kinds_statuses"]),
              sorted([i["kind"], i["status"]] for i in incidents))
    if "device_failure_candidates" in expect:
        wanted = sorted(({"device": c} if isinstance(c, str) else c for c in expect["device_failure_candidates"]),
                        key=lambda c: c["device"])
        found = sorted((c for i in incidents for c in i.get("topology", {}).get("device_failure_candidates", [])),
                       key=lambda c: c["device"])
        keys = [set(w) for w in wanted]
        actual = ([{k: c.get(k) for k in key} for c, key in zip(found, keys)] if len(found) == len(wanted)
                  else [{"device": c["device"], "links_down": c["links_down"]} for c in found])
        check("device_failure_candidates", wanted, actual)
    for name, fields in (expect.get("bundles") or {}).items():
        found = [b for i in incidents for b in i.get("topology", {}).get("bundles", []) if b["bundle"] == name]
        check(f"bundle {name}", fields, {k: found[0].get(k) for k in fields} if len(found) == 1 else f"{len(found)} matches")
    if "diagnostics" in expect:
        counts = Counter(d["disposition"] for d in diagnostics)
        check("diagnostics", expect["diagnostics"], {k: counts.get(k, 0) for k in expect["diagnostics"]})
    for wanted in expect.get("snmp") or []:
        name = builder.normalize_interface(wanted["if"]) or wanted["if"]
        rows = [row for i in incidents for row in (i.get("snmp_evidence") or {}).get("interfaces", [])
                if row["device"] == wanted["device"] and row["ifName"] == name
                and ("role" not in wanted or row["role"] == wanted["role"])]
        keys = [k for k in wanted if k not in {"device", "if", "role"}]

        def lookup(row, dotted):
            for part in dotted.split("."):
                row = row.get(part) if isinstance(row, dict) else None
            return row
        actual = {k: lookup(rows[0], k) for k in keys} if len(rows) == 1 else f"{len(rows)} matches"
        check(f"snmp {wanted['device']} {wanted['if']} {wanted.get('role', '')}".strip(), {k: wanted[k] for k in keys}, actual)
    return checks


def refuse_production(path: Path) -> None:
    resolved = path.resolve()
    for production in PRODUCTION_PATHS:
        if resolved == production.resolve() or production.resolve() in resolved.parents:
            raise ValueError(f"refusing production path: {path}")


def push_loki(url: str, scenario: str, records: list[dict], inventory: dict) -> dict:
    """Push generated lines to Loki with synthetic labels. Failure is reported, never raised."""
    device_of = {row["source_ip"]: device for device, row in inventory.items()}
    streams = {}
    for record in records:
        device = device_of[record["source_ip"]]
        ns = int(datetime.fromisoformat(record["received_at"]).timestamp() * 1_000_000_000)
        streams.setdefault(device, []).append([str(ns), record["raw"]])
    body = {"streams": [{"stream": {"job": "synthetic", "source_kind": "synthetic", "environment": "synthetic",
                                    "scenario": scenario, "device": device},
                         "values": sorted(values, key=lambda v: int(v[0]))} for device, values in sorted(streams.items())]}
    request = urllib.request.Request(url.rstrip("/") + "/loki/api/v1/push", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            if response.status >= 300:
                return {"ok": False, "error": f"HTTP {response.status}"}
    except (urllib.error.URLError, OSError) as error:
        return {"ok": False, "error": str(error)}
    return {"ok": True, "lines": len(records)}


def tag_lines(lines: list[str], key: str, value: str) -> list[str]:
    """Add one tag to each line (after the existing tags) so scenarios sharing a bucket stay separate."""
    out = []
    for line in lines:
        head, rest = line.split(" ", 1)
        out.append(f"{head},{key}={value} {rest}")
    return out


def write_influx(url: str, org: str, bucket: str, token: str, lines: list[str]) -> dict:
    """Write synthetic SNMP lines. Production buckets are refused; failures are reported, not raised."""
    if bucket in PRODUCTION_BUCKETS:
        raise ValueError(f"refusing production bucket {bucket}")
    query = urllib.parse.urlencode({"org": org, "bucket": bucket, "precision": "ns"})
    request = urllib.request.Request(f"{url.rstrip('/')}/api/v2/write?{query}", data="\n".join(lines).encode(),
                                     headers={"Authorization": f"Token {token}", "Content-Type": "text/plain"},
                                     method="POST")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            if response.status >= 300:
                return {"ok": False, "error": f"HTTP {response.status}"}
    except urllib.error.HTTPError as error:
        return {"ok": False, "error": f"HTTP {error.code}: {error.read()[:200].decode(errors='replace')}"}
    except (urllib.error.URLError, OSError) as error:
        return {"ok": False, "error": str(getattr(error, "reason", error))}
    return {"ok": True, "points": len(lines)}


def run_scenario(path: Path, args, inventory: dict, topology: dict, run_dir: Path, overrides: dict) -> dict:
    scenario = yaml.safe_load(path.read_text(encoding="utf-8"))
    validate_scenario(scenario, path)
    name = path.stem
    base = parse_base_time(args.base_time or scenario.get("base_time") or DEFAULT_BASE_TIME)
    records, lines = generate_all(scenario, inventory, topology, base, args.seed, overrides)
    out = run_dir / name
    out.mkdir(parents=True)
    source = out / "input.jsonl"
    source.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
    command = [sys.executable, str(BUILDER), "--input", str(source), "--output", str(out / "result.jsonl"),
               "--state", str(out / "result.sqlite"), "--inventory", str(args.inventory),
               "--neighbors", str(ROOT / "config/incident-neighbors.csv"), "--topology", str(args.topology)]
    influx = None
    if lines:
        (out / "snmp.lp").write_text("\n".join(lines) + "\n", encoding="utf-8")
        snmp_cfg = {**((scenario.get("options") or {}).get("snmp") or {}), **(overrides.get("snmp") or {})}
        command += ["--snmp-poll", str(float(snmp_cfg.get("poll_interval", 30)))]
        if args.influx:
            run_tag = f"{run_dir.name}.{name}"  # every scenario of every run gets its own series in the bucket
            influx = write_influx(args.influx_url, args.influx_org, args.influx_bucket,
                                  builder.influx_token() or "", tag_lines(lines, "sim_run", run_tag))
            influx["sim_run"] = run_tag
            command += ["--snmp-source", "influx", "--snmp-bucket", args.influx_bucket, "--influx-url", args.influx_url,
                        "--influx-org", args.influx_org, "--snmp-tag", f"sim_run={run_tag}"]
        else:
            command += ["--snmp-source", "file", "--snmp-file", str(out / "snmp.lp")]
    done = subprocess.run(command, capture_output=True, text=True)
    report = {"scenario": name, "description": scenario.get("description"), "out_dir": str(out),
              "records": len(records), "snmp_points": len(lines), "builder": done.stdout.strip() or done.stderr.strip()}
    if influx is not None:
        report["influx"] = influx
    if done.returncode != 0:
        report.update(ok=False, checks=[{"check": "builder", "expected": 0, "actual": done.returncode, "ok": False}])
        return report
    read = lambda suffix: [json.loads(line) for line in (out / f"result{suffix}").read_text().splitlines()]
    incidents, diagnostics = read(".jsonl"), read(".diagnostics.jsonl")
    checks = compare(scenario["expect"], incidents, diagnostics)
    report.update(ok=all(c["ok"] for c in checks), checks=checks,
                  actual=[{"kind": i["kind"], "status": i["status"], "incident_id": i["incident_id"]} for i in incidents])
    if args.loki:
        report["loki"] = push_loki(args.loki_url, name, records, inventory)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenarios", nargs="*", type=Path, help="scenario YAML files (default: scenarios/*.yaml)")
    parser.add_argument("--inventory", type=Path, default=DEFAULT_INVENTORY)
    parser.add_argument("--topology", type=Path, default=DEFAULT_TOPOLOGY)
    parser.add_argument("--out-root", type=Path,
                        default=ROOT / "data/validation" / datetime.now(SEOUL).strftime("%Y-%m-%d") / "simulate")
    parser.add_argument("--run-id", default=datetime.now(SEOUL).strftime("%H%M%S"))
    parser.add_argument("--base-time", help=f"ISO time or 'now' (default: scenario base_time or {DEFAULT_BASE_TIME}; "
                                            "'now' when --loki is given)")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--clock-skew", action="append", default=[], metavar="DEVICE=SEC")
    parser.add_argument("--delay", type=float, help="arrival delay in seconds for every device")
    parser.add_argument("--jitter", type=float)
    parser.add_argument("--reorder", choices=["none", "reverse", "shuffle"])
    parser.add_argument("--duplicate-rate", type=float)
    parser.add_argument("--eem", dest="eem", action="store_const", const=True)
    parser.add_argument("--no-eem", dest="eem", action="store_const", const=False)
    parser.add_argument("--snmp", action="store_true", help="generate SNMP for every scenario (else options.snmp)")
    parser.add_argument("--snmp-poll", type=float)
    parser.add_argument("--snmp-lag", action="append", default=[], metavar="DEVICE=SEC")
    parser.add_argument("--influx", action="store_true", help=f"write SNMP to InfluxDB (bucket {SYNTHETIC_BUCKET})")
    parser.add_argument("--influx-url", default="http://127.0.0.1:8086")
    parser.add_argument("--influx-org", default="network-nms")
    parser.add_argument("--influx-bucket", default=SYNTHETIC_BUCKET)
    parser.add_argument("--loki", action="store_true", help="also push lines to Loki with source_kind=synthetic")
    parser.add_argument("--loki-url", default=os.environ.get("NMS_LOKI_URL"),
                        help="Loki base URL, e.g. http://<loki container IP>:3100 (or env NMS_LOKI_URL)")
    args = parser.parse_args()
    try:
        refuse_production(args.out_root)
        inventory = load_inventory(args.inventory)
        topology = builder.load_topology(args.topology)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    if args.influx_bucket in PRODUCTION_BUCKETS:
        parser.error(f"refusing production bucket {args.influx_bucket}; synthetic SNMP goes to {SYNTHETIC_BUCKET}")
    if args.loki and not args.loki_url:
        parser.error("--loki needs --loki-url or NMS_LOKI_URL")
    if args.loki and not args.base_time:
        args.base_time = "now"  # Loki rejects samples that are too old
    overrides = {k: v for k, v in {
        "clock_skew_sec": dict((d, float(s)) for d, s in (item.split("=", 1) for item in args.clock_skew)) or None,
        "delay_sec": args.delay, "jitter_sec": args.jitter, "reorder": args.reorder,
        "duplicate_rate": args.duplicate_rate, "eem": args.eem,
        "snmp": {k: v for k, v in {"enabled": True if args.snmp else None, "poll_interval": args.snmp_poll,
                                   "poll_lag_sec": dict((d, float(s)) for d, s in (i.split("=", 1) for i in args.snmp_lag)) or None
                                   }.items() if v is not None} or None}.items() if v is not None}
    paths = args.scenarios or sorted(DEFAULT_SCENARIOS.glob("*.yaml"))
    run_dir = args.out_root / args.run_id
    suffix = 1
    while run_dir.exists():  # never reuse (or delete) an earlier run
        suffix += 1
        run_dir = args.out_root / f"{args.run_id}-{suffix}"
    run_dir.mkdir(parents=True)
    reports = [run_scenario(path, args, inventory, topology, run_dir, overrides) for path in paths]
    report_path = run_dir / "report.json"
    report_path.write_text(json.dumps({"run_dir": str(run_dir), "inventory": str(args.inventory),
                                       "topology": str(args.topology), "overrides": overrides,
                                       "scenarios": reports}, ensure_ascii=False, indent=1), encoding="utf-8")
    width = max(len(r["scenario"]) for r in reports)
    for report in reports:
        actual = ", ".join(f"{a['kind']}/{a['status']}" for a in report.get("actual", [])) or "-"
        print(f"{'PASS' if report['ok'] else 'FAIL'}  {report['scenario']:<{width}}  records={report['records']:<3} {actual}")
        for check in report["checks"]:
            if not check["ok"]:
                print(f"      FAIL {check['check']}: expected={check['expected']} actual={check['actual']}")
        if "loki" in report:
            print(f"      loki: {report['loki']}")
        if "influx" in report:
            print(f"      influx: {report['influx']}")
    failed = sum(not r["ok"] for r in reports)
    loki_failed = sum(1 for r in reports if "loki" in r and not r["loki"]["ok"])
    print(f"scenarios={len(reports)} passed={len(reports) - failed} failed={failed}"
          + (f" loki_failed={loki_failed}" if args.loki else "") + f" report={report_path}")
    return 1 if failed else 2 if loki_failed else 0


if __name__ == "__main__":
    sys.exit(main())
