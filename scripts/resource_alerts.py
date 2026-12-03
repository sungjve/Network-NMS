"""Stage 3 (2026-11-23): SNMP CPU / memory threshold incidents for incident_builder.py.

Once per minute the builder reads the CPU / memory samples Telegraf stored in InfluxDB, judges the 5-minute average
of every device against per-OS levels (raise at `raise`, clear only below the lower `clear`: hysteresis), and stores
each raise or clear as a resource record in the state SQLite (`resource_records`). Incidents are rebuilt from those
stored records like syslog records, so a replay needs no InfluxDB and gives the same incidents.

Rules: missing data (device or collector down, fewer than MIN_SAMPLES distinct poll times) raises and clears
nothing. An InfluxDB failure stores nothing and does not move the watermark; the next run catches up (at most
CATCH_UP). The levels are proposals (INTEGRATION_CHECKLIST F-21): on 2026-11-23 NX-OSv 1-min CPU averaged 62~64 %
(spikes to 81 %), memory about 73 %; ASAv CPU about 19 %, DP System memory about 58 %; IOL CPU reads 0 (S-10).
"""
import csv
import hashlib
import io
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

WINDOW = timedelta(minutes=5)
STEP = timedelta(minutes=1)
LAG = timedelta(seconds=30)        # wait for the poll of the minute to be written
CATCH_UP = timedelta(minutes=60)   # longest gap judged after a builder or InfluxDB outage
MIN_SAMPLES = 3                    # distinct poll times in the window (poll is 30 s: about 10 per window)
THRESHOLDS = {                     # os -> metric -> (raise %, clear %)
    "nxos": {"cpu": (90, 80), "memory": (90, 85)},
    "asa": {"cpu": (80, 70), "memory": (90, 85)},
    "ios": {"cpu": (80, 70), "memory": (90, 85)},
}
UNVERIFIED = {("ios", "cpu")}      # S-10: IOL OLD-CISCO-CPU avgBusy1 reads 0, not compared with the CLI yet
MEASUREMENTS = ("snmp_system", "snmp_resource", "snmp_mempool")
FIELDS = ("cpu_1min", "mem_used", "mem_free", "sysUpTime")
UPTIME_WRAP = 2**32                # sysUpTime is TimeTicks (1/100 s, 32 bit): wraps after about 497 days
SYSTEM_POOL = re.compile(r"System memory")  # ASA CEMP pool used for memory % (same rule as the Grafana panel)
KIND = {"cpu": "cpu_high", "memory": "memory_high"}
LABEL = {"cpu": "CPU", "memory": "메모리"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS resource_records (seq INTEGER PRIMARY KEY, record_id TEXT NOT NULL UNIQUE, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS resource_state (device TEXT NOT NULL, metric TEXT NOT NULL, state TEXT NOT NULL,
    since TEXT NOT NULL, PRIMARY KEY (device, metric));
CREATE TABLE IF NOT EXISTS resource_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS uptime_last (device TEXT PRIMARY KEY, at TEXT NOT NULL, value INTEGER NOT NULL);
"""


class ResourceUnavailable(Exception):
    """InfluxDB (or the file) could not be read."""


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def floor_minute(moment: datetime) -> datetime:
    return moment.astimezone(timezone.utc).replace(second=0, microsecond=0)


def row(measurement, field, value, moment, device, index=None, pool=None) -> dict:
    return {"measurement": measurement, "field": field, "value": value, "time": moment, "device": device,
            "index": index, "pool": pool}


class ResourceInfluxSource:
    """One Flux query for all devices and the whole range. The token is never logged."""

    def __init__(self, url: str, org: str, bucket: str, token: str, tags: dict | None = None, timeout: float = 5):
        for key in tags or {}:
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                raise ValueError(f"invalid tag key {key!r}")
        self.url, self.org, self.bucket, self.token, self.timeout = url.rstrip("/"), org, bucket, token, timeout
        self.tags = dict(tags or {})
        self.label = f"influx:{bucket}"

    def flux(self, start: datetime, stop: datetime, devices) -> str:
        stamp = lambda t: t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        either = lambda column, values: " or ".join(f"r.{column} == {json.dumps(v)}" for v in values)
        return (f"from(bucket: {json.dumps(self.bucket)})\n"
                f"  |> range(start: {stamp(start)}, stop: {stamp(stop + timedelta(seconds=1))})\n"
                f"  |> filter(fn: (r) => ({either('_measurement', MEASUREMENTS)}) and ({either('_field', FIELDS)}))\n"
                f"  |> filter(fn: (r) => {either('device', sorted(devices))})\n"
                + "".join(f"  |> filter(fn: (r) => r.{key} == {json.dumps(value)})\n" for key, value in self.tags.items())
                + '  |> keep(columns: ["_time", "_measurement", "_field", "_value", "device", "index", "pool"])')

    def query(self, start: datetime, stop: datetime, devices) -> list[dict]:
        import urllib.error
        import urllib.parse
        import urllib.request
        body = json.dumps({"query": self.flux(start, stop, devices), "dialect": {"annotations": []}}).encode()
        request = urllib.request.Request(
            f"{self.url}/api/v2/query?org={urllib.parse.quote(self.org)}", data=body, method="POST",
            headers={"Authorization": f"Token {self.token}", "Content-Type": "application/json", "Accept": "application/csv"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                text = response.read().decode("utf-8")
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise ResourceUnavailable(f"influx query failed: {getattr(error, 'reason', error)}") from error
        rows = []
        try:
            for block in text.replace("\r\n", "\n").strip().split("\n\n"):
                for item in csv.DictReader(io.StringIO(block)):
                    if not item.get("_time") or item["_time"] == "_time":
                        continue
                    rows.append(row(item["_measurement"], item["_field"], float(item["_value"]), parse_time(item["_time"]),
                                    item.get("device"), item.get("index") or None, item.get("pool") or None))
        except (KeyError, ValueError) as error:
            raise ResourceUnavailable(f"unexpected influx response: {error}") from error
        return rows


def _split(text: str, separator: str) -> list[str]:
    """Split line protocol on unescaped separators and drop the escapes."""
    parts = re.split(rf"(?<!\\){re.escape(separator)}", text)
    return [re.sub(r"\\(.)", r"\1", part) for part in parts]


class ResourceFileSource:
    """Line-protocol file (simulator / offline runs)."""

    def __init__(self, path: Path):
        self.path, self.label, self._rows = path, f"file:{path.name}", None

    def query(self, start: datetime, stop: datetime, devices) -> list[dict]:
        if self._rows is None:
            try:
                self._rows = []
                for line in self.path.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    head, fields, stamp = re.split(r"(?<!\\) ", line)
                    measurement, *tags = _split(head, ",")
                    if measurement not in MEASUREMENTS:
                        continue
                    tags = dict(tag.split("=", 1) for tag in tags)
                    moment = datetime.fromtimestamp(int(stamp) / 10**9, timezone.utc)
                    for field in _split(fields, ","):
                        key, value = field.split("=", 1)
                        if key in FIELDS:
                            self._rows.append(row(measurement, key, float(value.rstrip("iu")), moment, tags.get("device"),
                                                  tags.get("index"), tags.get("pool")))
            except (OSError, ValueError) as error:
                self._rows = None
                raise ResourceUnavailable(f"cannot read {self.path.name}: {error}") from error
        return [r for r in self._rows if start <= r["time"] <= stop and r["device"] in devices]


def percent_samples(rows: list[dict]) -> list[dict]:
    """Raw rows -> {"device", "metric", "value" (%), "time"}. Memory is used / (used + free) per row index."""
    samples, memory = [], {}
    for item in rows:
        if item["field"] == "cpu_1min":
            samples.append({"device": item["device"], "metric": "cpu", "value": float(item["value"]), "time": item["time"]})
        elif item["measurement"] == "snmp_resource" or (item["measurement"] == "snmp_mempool"
                                                        and SYSTEM_POOL.search(item["pool"] or "")):
            key = (item["device"], item["measurement"], item["index"], item["time"])
            memory.setdefault(key, {})[item["field"]] = float(item["value"])
    for (device, _, _, moment), pair in memory.items():
        if {"mem_used", "mem_free"} <= pair.keys() and pair["mem_used"] + pair["mem_free"] > 0:
            value = pair["mem_used"] * 100 / (pair["mem_used"] + pair["mem_free"])
            samples.append({"device": device, "metric": "memory", "value": value, "time": moment})
    return sorted(samples, key=lambda s: (s["time"], s["device"], s["metric"], s["value"]))


def record(device, metric, state, at, values, times, levels, os_name) -> dict:
    payload = {"device": device, "metric": metric, "state": state, "at": iso(at),
               "value": round(sum(values) / len(values), 1), "peak": round(max(values), 1), "samples": len(times),
               "raise": levels[0], "clear": levels[1], "window_sec": int(WINDOW.total_seconds()), "os": os_name}
    payload["record_id"] = hashlib.sha256(f"{device}\0{metric}\0{state}\0{payload['at']}".encode()).hexdigest()[:20]
    return payload


def evaluate(samples: list[dict], states: dict, oses: dict, cutoff: datetime, start: datetime):
    """Judge every minute boundary m in (start, cutoff] on the window (m - WINDOW, m]. Pure.

    states: {(device, metric): {"state": "high" | "normal", "since": iso}}. Returns (new records, new states).
    """
    states = {key: dict(value) for key, value in states.items()}
    series = {}
    for sample in samples:
        series.setdefault((sample["device"], sample["metric"]), []).append(sample)
    records = []
    minute = floor_minute(start) + STEP
    while minute <= cutoff:
        for (device, metric), items in sorted(series.items()):
            levels = THRESHOLDS.get(oses.get(device), {}).get(metric)
            if levels is None:
                continue
            window = [s for s in items if minute - WINDOW < s["time"] <= minute]
            times = {s["time"] for s in window}
            if len(times) < MIN_SAMPLES:
                continue  # missing data: no judgement either way
            values = [s["value"] for s in window]
            average = sum(values) / len(values)
            current = states.get((device, metric), {}).get("state", "normal")
            if current == "normal" and average >= levels[0]:
                change = "active"
            elif current == "high" and average < levels[1]:
                change = "recovered"
            else:
                continue
            records.append(record(device, metric, change, minute, values, times, levels, oses[device]))
            states[(device, metric)] = {"state": "high" if change == "active" else "normal", "since": iso(minute)}
        minute += STEP
    return records, states


def uptime_resets(rows: list[dict], last: dict, oses: dict):
    """sysUpTime going down = device reboot (or only the SNMP agent restarted). Pure.

    last: {device: {"at": iso, "value": ticks}} from earlier runs, so a reset after a long outage is still seen.
    Samples not newer than `last` are skipped (the query window overlaps earlier runs). A drop that a 32-bit wrap
    explains is not a reset. Returns (restart records, new last).
    """
    last = {device: dict(value) for device, value in last.items()}
    records = []
    for item in sorted((r for r in rows if r["field"] == "sysUpTime"), key=lambda r: (r["device"], r["time"])):
        device, value, moment = item["device"], int(item["value"]), item["time"]
        previous = last.get(device)
        if previous is not None and moment <= parse_time(previous["at"]):
            continue
        if previous is not None and value < previous["value"]:
            elapsed = (moment - parse_time(previous["at"])).total_seconds()
            expected = previous["value"] + elapsed * 100
            if not (expected >= UPTIME_WRAP and value <= expected - UPTIME_WRAP + 6000):
                boot = (moment - timedelta(seconds=value / 100)).replace(microsecond=0)
                payload = {"device": device, "metric": "uptime", "state": "restart", "at": iso(boot),
                           "sample_at": iso(moment), "uptime_sec": round(value / 100), "previous_at": previous["at"],
                           "previous_uptime_sec": round(previous["value"] / 100), "os": oses.get(device, "")}
                payload["record_id"] = hashlib.sha256(f"{device}\0uptime\0restart\0{payload['sample_at']}".encode()).hexdigest()[:20]
                records.append(payload)
        last[device] = {"at": iso(moment), "value": value}
    return records, last


def ensure_schema(db) -> None:
    """Plain execute(): executescript() would commit the builder's open transaction and drop its savepoint."""
    for statement in filter(str.strip, SCHEMA.split(";")):
        db.execute(statement)


def load_states(db) -> dict:
    return {(device, metric): {"state": state, "since": since}
            for device, metric, state, since in db.execute("SELECT device, metric, state, since FROM resource_state")}


def update(db, source, devices: dict, oses: dict, now: datetime) -> dict:
    """Judge the minutes since the last run and store raises / clears. Returns {"status", "records"}.

    status: ok, idle (no new minute: no query), unavailable (nothing stored, watermark kept).
    devices: source IP -> device name (inventory); oses: device -> os.
    """
    ensure_schema(db)
    cutoff = floor_minute(now - LAG)
    stored_mark = db.execute("SELECT value FROM resource_meta WHERE key = 'evaluated_to'").fetchone()
    mark = parse_time(stored_mark[0]) if stored_mark else cutoff - STEP
    if cutoff <= mark:
        return {"status": "idle", "records": 0}
    start = max(mark, cutoff - CATCH_UP)
    names = {name for name in devices.values() if name in oses}
    try:
        rows = source.query(start - WINDOW, cutoff, names)
    except ResourceUnavailable as error:
        return {"status": "unavailable", "records": 0, "error": str(error)}
    records, states = evaluate(percent_samples(rows), load_states(db), oses, cutoff, start)
    last = {device: {"at": at, "value": value} for device, at, value in db.execute("SELECT device, at, value FROM uptime_last")}
    restarts, last = uptime_resets(rows, last, oses)
    records += restarts
    added = 0
    for payload in records:
        added += db.execute("INSERT OR IGNORE INTO resource_records(record_id, payload) VALUES (?, ?)",
                            (payload["record_id"], json.dumps(payload, ensure_ascii=False, sort_keys=True))).rowcount
    for (device, metric), value in states.items():
        db.execute("INSERT OR REPLACE INTO resource_state VALUES (?, ?, ?, ?)", (device, metric, value["state"], value["since"]))
    for device, value in last.items():
        db.execute("INSERT OR REPLACE INTO uptime_last VALUES (?, ?, ?)", (device, value["at"], value["value"]))
    db.execute("INSERT OR REPLACE INTO resource_meta VALUES ('evaluated_to', ?)", (iso(cutoff),))
    return {"status": "ok", "records": added, "restarts": len(restarts)}


def stored(db) -> list[dict]:
    ensure_schema(db)
    return [json.loads(text) for (text,) in db.execute("SELECT payload FROM resource_records ORDER BY seq")]


def duration(seconds: float) -> str:
    days, rest = divmod(int(seconds), 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    return (f"{days}일 {hours}시간" if days else f"{hours}시간 {minutes}분" if hours else f"{minutes}분 {secs}초")


def restart_event(payload: dict, ips: dict) -> dict:
    """sysUpTime reset -> device_restart observation (the same event IOS %SYS-5-RESTART gives)."""
    raw = (f"SNMP {payload['device']} sysUpTime 초기화: 현재 {duration(payload['uptime_sec'])}"
           f"(직전 표본 {duration(payload['previous_uptime_sec'])}) → 부팅 추정 {payload['at']}. "
           "SNMP 에이전트만 다시 시작돼도 같은 값이 나옴")
    return {"event_id": payload["record_id"], "message_code": "SNMP-5-UPTIME_RESET", "signal_source": "snmp_uptime",
            "uptime_sec": payload["uptime_sec"], "sample_at": payload["sample_at"],
            "kind": "device_restart", "device": payload["device"], "source_ip": ips.get(payload["device"]),
            "interface": None, "neighbor": None, "scope": "restart", "state": "observation", "severity": 5,
            "time": payload["at"], "received_at": payload["sample_at"], "device_time_text": "", "raw": raw,
            "source_ref": {"resource_record": payload["record_id"]}, "processed_at": payload["sample_at"],
            "_datetime": parse_time(payload["at"])}


def event(payload: dict, ips: dict) -> dict:
    """A stored record -> an event shaped like incident_builder.classify() output."""
    if payload["metric"] == "uptime":
        return restart_event(payload, ips)
    metric, active = payload["metric"], payload["state"] == "active"
    label = LABEL[metric]
    bound = f"기준 {payload['raise']}% 이상" if active else f"해제 기준 {payload['clear']}% 미만"
    raw = (f"SNMP {payload['device']} {label} 5분 평균 {payload['value']}% ({bound}, 최고 {payload['peak']}%, "
           f"표본 {payload['samples']}개)")
    moment = parse_time(payload["at"])
    item = {
        "event_id": payload["record_id"],
        "message_code": f"SNMP-{4 if active else 5}-{metric.upper()}_{'HIGH' if active else 'NORMAL'}",
        "metric": metric, "metric_value": payload["value"], "metric_peak": payload["peak"],
        "metric_samples": payload["samples"], "threshold_raise": payload["raise"], "threshold_clear": payload["clear"],
        "window_sec": payload["window_sec"], "signal_source": "snmp_threshold",
        "kind": KIND[metric], "device": payload["device"], "source_ip": ips.get(payload["device"]),
        "interface": None, "neighbor": None, "scope": metric, "state": payload["state"],
        "severity": 4 if active else 5, "time": payload["at"], "received_at": payload["at"], "device_time_text": "",
        "raw": raw, "source_ref": {"resource_record": payload["record_id"]}, "processed_at": payload["at"],
        "_datetime": moment,
    }
    if (payload["os"], metric) in UNVERIFIED:
        item["unverified_format"] = True
    return item


def load_events(db, devices: dict) -> list[dict]:
    ips = {name: ip for ip, name in devices.items()}
    return [event(payload, ips) for payload in stored(db)]


def inventory_oses(path: Path, devices: dict) -> dict:
    """Device -> os from inventory.csv, only for the devices the builder already accepted."""
    names, oses = set(devices.values()), {}
    with path.open(newline="", encoding="utf-8") as stream:
        for item in csv.DictReader(stream):
            if item.get("device") in names and (item.get("os") or "").strip() in THRESHOLDS:
                oses[item["device"]] = item["os"].strip()
    return oses
