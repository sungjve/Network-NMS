"""Stage 3 detection expansion (2026-11-23): SNMP CPU / memory threshold incidents.

The builder reads InfluxDB once a minute, judges the 5-minute average per device with per-OS thresholds and a lower
clear level (hysteresis), and stores each raise / clear as a resource record in the state SQLite. Incidents are
rebuilt from those stored records, so a replay gives the same result without InfluxDB. Missing data never raises
or clears anything.
"""
import importlib.util
import sqlite3
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ra, builder, state, notify, summary = (load(n) for n in ("resource_alerts", "incident_builder", "incident_state",
                                                         "notify_discord", "incident_summary"))
T0 = datetime(2026, 11, 23, 1, 0, tzinfo=timezone.utc)
DEVICES = {"192.168.255.21": "CC1", "192.168.255.11": "ASAv11", "192.168.255.101": "1F1"}
OSES = {"CC1": "nxos", "ASAv11": "asa", "1F1": "ios"}


def cpu(device, values, start=T0, measurement="snmp_resource", index="22"):
    """One row per minute (production polls every 30 s; one per minute keeps the arithmetic simple)."""
    return [{"measurement": measurement, "field": "cpu_1min", "value": v, "time": start + timedelta(minutes=i),
             "device": device, "index": index, "pool": None} for i, v in enumerate(values)]


def mem(device, pairs, start=T0, measurement="snmp_resource", index="22", pool=None):
    rows = []
    for i, (used, free) in enumerate(pairs):
        for field, value in (("mem_used", used), ("mem_free", free)):
            rows.append({"measurement": measurement, "field": field, "value": value, "time": start + timedelta(minutes=i),
                         "device": device, "index": index, "pool": pool})
    return rows


class FakeSource:
    label = "fake"

    def __init__(self, rows, broken=False):
        self.rows, self.broken, self.calls = rows, broken, []

    def query(self, start, stop, devices):
        self.calls.append((start, stop))
        if self.broken:
            raise ra.ResourceUnavailable("influx down")
        return [r for r in self.rows if start <= r["time"] <= stop and r["device"] in devices]


def run_minutes(rows, minutes, states=None):
    """Evaluate every minute boundary up to T0 + minutes (as repeated builder runs would)."""
    samples, states, records = ra.percent_samples(rows), dict(states or {}), []
    for m in range(1, minutes + 1):
        new, states = ra.evaluate(samples, states, OSES, T0 + timedelta(minutes=m), T0 + timedelta(minutes=m - 1))
        records += new
    return records, states


class Stage3Test(unittest.TestCase):
    def test_nxos_cpu_raise_and_clear_once(self):
        values = [64] * 5 + [95] * 8 + [70] * 8
        records, states = run_minutes(cpu("CC1", values), len(values))
        self.assertEqual([(r["metric"], r["state"]) for r in records], [("cpu", "active"), ("cpu", "recovered")])
        raised = records[0]
        self.assertEqual((raised["raise"], raised["clear"], raised["window_sec"]), (90, 80, 300))
        self.assertGreaterEqual(raised["value"], 90)
        self.assertEqual(states[("CC1", "cpu")]["state"], "normal")

    def test_production_baseline_never_raises(self):
        # 2026-11-23 6 h on PNET: NX-OS 1-min CPU averages 62~64 %, single spikes to 81 %
        values = [64, 63, 81, 62, 65, 64, 79, 63, 64, 66, 62, 64]
        self.assertEqual(run_minutes(cpu("CC1", values) + cpu("CC1", values, index="48"), len(values))[0], [])

    def test_hysteresis_keeps_the_incident_open_between_levels(self):
        values = [95] * 6 + [85] * 10
        records, states = run_minutes(cpu("CC1", values), len(values))
        self.assertEqual([r["state"] for r in records], ["active"])
        self.assertEqual(states[("CC1", "cpu")]["state"], "high")

    def test_missing_data_neither_raises_nor_clears(self):
        records, states = run_minutes(cpu("CC1", [95] * 6), 6)
        self.assertEqual([r["state"] for r in records], ["active"])
        later, after = run_minutes([], 30, states)  # device or collector down: no samples at all
        self.assertEqual(later, [])
        self.assertEqual(after[("CC1", "cpu")]["state"], "high")
        few = ra.percent_samples(cpu("CC1", [10, 10], start=T0 + timedelta(minutes=40)))
        new, _ = ra.evaluate(few, after, OSES, T0 + timedelta(minutes=42), T0 + timedelta(minutes=41))
        self.assertEqual(new, [])  # 2 samples < MIN_SAMPLES

    def test_memory_percent_per_os(self):
        nxos = mem("CC1", [(9_500_000, 500_000)] * 6) + mem("CC1", [(9_500_000, 500_000)] * 6, index="48")
        asa = (mem("ASAv11", [(950, 50)] * 6, measurement="snmp_mempool", index="2.1", pool="DP System memory")
               + mem("ASAv11", [(100, 0)] * 6, measurement="snmp_mempool", index="2.3", pool="MEMPOOL_MSGLYR")
               + mem("ASAv11", [(0, 0)] * 6, measurement="snmp_mempool", index="2.4", pool="MEMPOOL_GLOBAL_SHARED"))
        samples = ra.percent_samples(nxos + asa)
        self.assertEqual({(s["device"], s["metric"], s["value"]) for s in samples},
                         {("CC1", "memory", 95.0), ("ASAv11", "memory", 95.0)})  # other ASA pools ignored
        records, _ = run_minutes(nxos + asa, 6)
        self.assertEqual(sorted((r["device"], r["metric"]) for r in records), [("ASAv11", "memory"), ("CC1", "memory")])

    def test_ios_cpu_is_judged_but_marked_unverified(self):
        records, _ = run_minutes(cpu("1F1", [99] * 6, measurement="snmp_system", index=None), 6)
        self.assertEqual(len(records), 1)
        event = ra.event(records[0], {v: k for k, v in DEVICES.items()})
        self.assertTrue(event["unverified_format"])  # S-10: IOL avgBusy1 reads 0, not checked against the CLI
        self.assertEqual(run_minutes(cpu("1F1", [0] * 6, measurement="snmp_system", index=None), 6)[0], [])

    def test_update_stores_records_and_survives_influx_failure(self):
        db = sqlite3.connect(":memory:")
        rows = cpu("CC1", [95] * 12)
        status = ra.update(db, FakeSource(rows), DEVICES, OSES, T0 + timedelta(minutes=2))
        self.assertEqual((status["status"], status["records"]), ("ok", 0))  # first run: starts at the current minute
        broken = ra.update(db, FakeSource(rows, broken=True), DEVICES, OSES, T0 + timedelta(minutes=8))
        self.assertEqual(broken["status"], "unavailable")
        self.assertEqual(ra.stored(db), [])
        ok = ra.update(db, FakeSource(rows), DEVICES, OSES, T0 + timedelta(minutes=8))  # catches up the missed minutes
        self.assertEqual((ok["status"], ok["records"]), ("ok", 1))
        idle = FakeSource(rows)
        self.assertEqual(ra.update(db, idle, DEVICES, OSES, T0 + timedelta(minutes=8, seconds=20))["status"], "idle")
        self.assertEqual(idle.calls, [])  # no new minute boundary: no query
        again = ra.update(db, FakeSource(rows), DEVICES, OSES, T0 + timedelta(minutes=10))
        self.assertEqual(again["records"], 0)  # still high: no repeated record
        self.assertEqual(len(ra.stored(db)), 1)

    def test_catch_up_is_capped(self):
        db = sqlite3.connect(":memory:")
        ra.update(db, FakeSource([]), DEVICES, OSES, T0)
        source = FakeSource([])
        ra.update(db, source, DEVICES, OSES, T0 + timedelta(hours=5))
        start, stop = source.calls[0]
        self.assertEqual(stop - start, ra.CATCH_UP + ra.WINDOW)

    def test_incident_from_stored_records_and_replay(self):
        records, _ = run_minutes(cpu("CC1", [95] * 8 + [60] * 8), 16)
        ips = {v: k for k, v in DEVICES.items()}
        events = [ra.event(r, ips) for r in records]
        self.assertEqual(events, [ra.event(r, ips) for r in run_minutes(cpu("CC1", [95] * 8 + [60] * 8), 16)[0]])
        incidents = builder.assemble(events[:1], [], None, {})[0]
        self.assertEqual((incidents[0]["kind"], incidents[0]["device"], incidents[0]["status"]), ("cpu_high", "CC1", "open"))
        closed = builder.assemble(events, [], None, {})[0]
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0]["status"], "recovered")
        self.assertIn("CPU 5분 평균", closed[0]["evidence"][0]["raw"])
        db = sqlite3.connect(":memory:")
        state.ensure_schema(db)
        state.reconcile(db, incidents, T0)
        embed = notify.build_payload(state.rows(db)[0], incidents[0], "detected", {}, False, datetime.now(timezone.utc))["embeds"][0]
        self.assertTrue(embed["title"].startswith("감지: CPU 과부하 — CC1"), embed["title"])
        self.assertEqual(summary.KIND_LABEL["memory_high"], notify.KIND_LABEL["memory_high"])

    def test_line_protocol_file_source(self):
        path = Path(self.id().replace(".", "_") + ".lp")
        tmp = ROOT / "tests" / path
        ns = int(T0.timestamp()) * 10**9
        tmp.write_text("snmp_mempool,device=ASAv11,index=2.1,pool=DP\\ System\\ memory mem_used=950i,mem_free=50i "
                       f"{ns}\nsnmp_resource,device=CC1,index=22 cpu_1min=95i {ns}\nsnmp_interface,device=CC1 ifInErrors=1i {ns}\n",
                       encoding="utf-8")
        try:
            rows = ra.ResourceFileSource(tmp).query(T0, T0, {"ASAv11", "CC1"})
        finally:
            tmp.unlink()
        self.assertEqual(sorted((r["device"], r["field"], r["pool"]) for r in rows),
                         [("ASAv11", "mem_free", "DP System memory"), ("ASAv11", "mem_used", "DP System memory"),
                          ("CC1", "cpu_1min", None)])

    def test_flux_reads_only_resource_fields(self):
        text = ra.ResourceInfluxSource("http://x", "o", "network-snmp", "t", {"sim_run": "r.s"}).flux(T0, T0, {"CC1", "1F1"})
        for name in ("snmp_system", "snmp_resource", "snmp_mempool", "cpu_1min", "mem_used", "mem_free", 'r.sim_run == "r.s"'):
            self.assertIn(name, text)
        self.assertNotIn("snmp_interface", text)


class Stage3CliTest(unittest.TestCase):
    """The builder run: file source near the wall clock, synthetic inventory, separate temporary paths."""

    def run_builder(self, tmp, *extra):
        import subprocess
        return subprocess.run([sys.executable, str(ROOT / "scripts/incident_builder.py"), "--input", str(tmp / "in.jsonl"),
                               "--output", str(tmp / "out.jsonl"), "--inventory", str(ROOT / "config/inventory.synthetic.csv"),
                               *extra], capture_output=True, text=True, env={"INFLUX_TOKEN": "t", "PATH": "/usr/bin:/bin"})

    def test_cli_file_source_raises_once_and_replays(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            (tmp / "in.jsonl").write_text("")
            now = datetime.now(timezone.utc)
            lines = [f"snmp_resource,device=CC1,index=22 cpu_1min=97i {int((now - timedelta(minutes=m)).timestamp()) * 10**9}"
                     for m in range(1, 8)]
            (tmp / "snmp.lp").write_text("\n".join(lines) + "\n")
            first = self.run_builder(tmp, "--snmp-source", "file", "--snmp-file", str(tmp / "snmp.lp"))
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertIn("resources=ok resource_records=1", first.stdout)  # already high when judging starts
            self.assertIn("incidents=1", first.stdout)
            second = self.run_builder(tmp, "--snmp-source", "file", "--snmp-file", str(tmp / "snmp.lp"))
            self.assertRegex(second.stdout, r"resources=(idle|ok) resource_records=0")  # still high: no new record
            incident = json.loads((tmp / "out.jsonl").read_text().splitlines()[0])
            self.assertEqual((incident["kind"], incident["device"]), ("cpu_high", "CC1"))
            replay = self.run_builder(tmp)  # no SNMP source: stored records still rebuild the incident
            self.assertIn("resources=off", replay.stdout)
            self.assertEqual(json.loads((tmp / "out.jsonl").read_text().splitlines()[0])["incident_id"], incident["incident_id"])

    def test_cli_influx_down_and_switch_off(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            (tmp / "in.jsonl").write_text("")
            down = self.run_builder(tmp, "--snmp-source", "influx", "--snmp-bucket", "nms_synthetic",
                                    "--influx-url", "http://127.0.0.1:9")
            self.assertEqual(down.returncode, 0, down.stderr)
            self.assertIn("resources=unavailable", down.stdout)
            self.assertIn("incidents=0", down.stdout)
            self.assertNotIn("Token", down.stdout + down.stderr)
            db = sqlite3.connect(tmp / "out.sqlite")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM resource_meta").fetchone()[0], 0)  # watermark not moved
            off = self.run_builder(tmp, "--snmp-source", "influx", "--snmp-bucket", "nms_synthetic",
                                   "--influx-url", "http://127.0.0.1:9", "--resource-alerts", "off")
            self.assertIn("resources=off", off.stdout)


if __name__ == "__main__":
    unittest.main()
