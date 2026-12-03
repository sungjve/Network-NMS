"""Synthetic tests for the processing-structure change (approved 2026-11-19: A + B1 + C, 5-second timer).

A   SNMP evidence: one pushdown-friendly Flux filter (fields + interface patterns), cache once the window is final
B1  classification cache: only new records are classified; a rebuilt cache gives byte-identical output
C   indexed integrate / topology / diagnostics: same output as the frozen reference (tests/reference/)
plus the AI start gate and quiet / slow-run logging for the 5-second timer.
"""
import copy
import csv
import importlib.util
import json
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, spec


builder, builder_spec = load("incident_builder", ROOT / "scripts/incident_builder.py")
reference, _ = load("incident_builder_reference", ROOT / "tests/reference/incident_builder_2026_11_19.py")
state, _ = load("incident_state", ROOT / "scripts/incident_state.py")
sim, _ = load("simulate", ROOT / "scripts/simulate.py")
lifecycle, _ = load("test_incident_builder_rows", ROOT / "tests/test_incident_builder.py")

INVENTORY_PATH = ROOT / "config/inventory.synthetic.csv"
INVENTORY = sim.load_inventory(INVENTORY_PATH)
# Frozen copy of the topology the reference implementation was compared on: the 2026-11-28 ASA rebuild brought
# one-number ASA ports (Ethernet0..5) that only the current normalizer knows, which is a rule change, not a
# processing-structure change. Rule changes are covered by the other test files.
TOPOLOGY = builder.load_topology(ROOT / "tests/reference/topology-links-2026-11-26.csv")
CURRENT_TOPOLOGY = builder.load_topology(ROOT / "config/topology-links.csv")  # what the CLI reads by default
DEVICES = builder.inventory(INVENTORY_PATH)
MODES = builder.eem_modes(INVENTORY_PATH)
FORMATS = builder.diag_formats(INVENTORY_PATH)
BASE = sim.parse_base_time("2026-11-17T08:00:00Z")
NEIGHBORS = ("device,interface,vrf,process,neighbor,verified_at,source\n"
             "CC1,Ethernet1/4,default,1,10.9.0.1,2026-11-19,synthetic\n"
             "CC2,Ethernet1/4,default,1,10.9.0.2,2026-11-19,synthetic\n"
             "CC1,Ethernet1/6,default,1,10.9.0.3,2026-11-19,synthetic\n")


def mapping_from(text):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "n.csv"
        path.write_text(text)
        return builder.neighbor_inventory(path)


MAPPING = mapping_from(NEIGHBORS)
PORTS = sorted({(link["row"][f"{side}_device"], link["row"][f"{side}_if"]) for link in TOPOLOGY["links"]
                for side in ("a", "b") if link["row"][f"{side}_device"] in INVENTORY
                and link["row"][f"{side}_if"].lower() != "unknown"})


def random_scenario(seed):
    rng = random.Random(seed)
    events, t = [], 0.0
    for _ in range(rng.randint(5, 45)):
        t += rng.choice([0, 0, 1, 2, 5, 30, 90, 150, 400])
        roll, device_port = rng.random(), rng.choice(PORTS)
        spec = {"device": device_port[0], "port": device_port[1]}
        if roll < 0.5:
            events.append({"at": t, rng.choice(["port_down", "port_down", "port_up"]): spec})
        elif roll < 0.62:
            events.append({"at": t, rng.choice(["link_down", "link_up"]): spec})
        elif roll < 0.66:
            events.append({"at": t, rng.choice(["device_down", "device_up"]): {"device": rng.choice(["CC1", "1F1", "SRV1"])}})
        elif roll < 0.85:
            device, port, nbr = rng.choice([("CC1", "Eth1/4", "10.9.0.1"), ("CC2", "Eth1/4", "10.9.0.2"),
                                            ("CC1", "Eth1/6", "10.9.0.3"), ("CC1", "Eth1/9", "10.9.0.9")])
            state_word = rng.choice(["DOWN", "DOWN", "UP"])
            events.append({"at": t, "raw": {"device": device,
                                            "message": f"%OSPF-5-ADJCHANGE: Nbr {nbr} on {port} went {state_word}, VRF default"}})
        else:
            events.append({"at": t, "raw": {"device": rng.choice(sorted(INVENTORY)),
                                            "message": "%VSHD-5-VSHD_SYSLOG_CONFIG_I: Configured from vty by admin"}})
    options = {}
    if rng.random() < 0.5:
        options["eem"] = True
    if rng.random() < 0.4:
        options.update(reorder="shuffle", duplicate_rate=0.2, jitter_sec=0.5, delay_sec={"default": 1, "1F1": 4})
    return {"name": f"r{seed}", "events": events, "expect": {"incidents": 0}, "options": options}


# Stage 1 detection (2026-11-23) added observation kinds and incident annotations the frozen reference does not
# have; they never change grouping or status, so the comparison drops them on both sides.
STAGE1_KINDS = {"config_change", "duplex_mismatch", "device_restart"}
STAGE1_CODES = re.compile(r"^(VSHD-\d-VSHD_SYSLOG_CONFIG_I|ETH_PORT_CHANNEL-\d-CREATED|ETHPORT-\d-IF_DOWN_(CFG_CHANGE|ADMIN_DOWN)|"
                          r"SYS-\d-(CONFIG_I|RESTART)|ASA-\d-11100[08]|LINK-\d-CHANGED|CDP-\d-DUPLEX_MISMATCH)$")


def without_stage1(result):
    incidents, unclassified, events, diagnostics = copy.deepcopy(list(result))
    for incident in incidents:
        incident.pop("config_activity", None)
    unclassified = [u for u in unclassified if not STAGE1_CODES.match(u.get("message_code") or "")]
    events = [e for e in events if e.get("kind") not in STAGE1_KINDS]
    return [incidents, unclassified, events, diagnostics]


def outputs(module, rows, mapping=MAPPING, topology=TOPOLOGY, devices=DEVICES):
    result = module.analyze(copy.deepcopy(rows), devices, mapping, MODES, FORMATS, topology)
    return json.dumps(without_stage1(result), ensure_ascii=False, default=str)


class ReferenceEquivalenceTest(unittest.TestCase):
    """C: the indexed implementation must produce exactly the reference output."""

    def test_random_corpora_match_reference(self):
        for seed in range(80):
            rows = sim.generate(random_scenario(seed), INVENTORY, TOPOLOGY, BASE, seed=seed)
            for topology in (TOPOLOGY, None):
                self.assertEqual(outputs(builder, rows, topology=topology), outputs(reference, rows, topology=topology),
                                 f"seed {seed} topology={topology is not None}")

    def test_scenario_files_and_shuffles_match_reference(self):
        for path in sorted((ROOT / "scenarios").glob("*.yaml")):
            spec = yaml.safe_load(path.read_text())
            spec.get("options", {}).pop("snmp", None)
            rows = sim.generate(spec, INVENTORY, TOPOLOGY, BASE)
            for seed in range(5):
                shuffled = rows[:]
                random.Random(seed).shuffle(shuffled)
                self.assertEqual(outputs(builder, shuffled), outputs(reference, shuffled), f"{path.name} seed {seed}")

    def test_lifecycle_rows_match_reference(self):
        rows = lifecycle.lifecycle_rows()
        mapping = mapping_from(lifecycle.NEIGHBORS)
        devices = {"192.168.255.2": "n9k-1"}
        for seed in range(30):
            shuffled = rows[:]
            random.Random(seed).shuffle(shuffled)
            self.assertEqual(outputs(builder, shuffled, mapping, None, devices),
                             outputs(reference, shuffled, mapping, None, devices))

    def test_dense_same_bundle_windows_match_reference(self):
        events = []
        for k in range(60):  # many incidents on one bundle, inside and across 120 s windows
            port = ["E1/4", "E1/5"][k % 2]
            device = ["CC1", "CC2"][(k // 2) % 2]
            events += [{"at": k * 40, "port_down": {"device": device, "port": port}},
                       {"at": k * 40 + 20, "port_up": {"device": device, "port": port}}]
        rows = sim.generate({"name": "dense", "events": events, "expect": {"incidents": 0}}, INVENTORY, TOPOLOGY, BASE)
        self.assertEqual(outputs(builder, rows), outputs(reference, rows))


class CliHarness:
    def __init__(self, folder: Path, inventory: Path = INVENTORY_PATH, extra=()):
        self.folder, self.source, self.output = folder, folder / "input.jsonl", folder / "result.jsonl"
        (folder / "n.csv").write_text(NEIGHBORS)
        self.source.write_text("")
        self.inventory, self.extra = inventory, list(extra)

    def command(self, *more):
        return [sys.executable, builder_spec.origin, "--input", str(self.source), "--output", str(self.output),
                "--inventory", str(self.inventory), "--neighbors", str(self.folder / "n.csv"), *self.extra, *more]

    def append(self, rows):
        with self.source.open("a") as stream:
            for row in rows:
                stream.write(json.dumps(row) + "\n")

    def run(self, *more, check=True):
        done = subprocess.run(self.command(*more), capture_output=True, text=True)
        if check:
            assert done.returncode == 0, done.stderr + done.stdout
        return done

    def files(self):
        return [p.read_bytes() for p in (self.output, *(self.output.with_suffix(s) for s in
                                                        (".diagnostics.jsonl", ".events.jsonl", ".unclassified.jsonl")))]

    def db(self):
        return sqlite3.connect(self.output.with_suffix(".sqlite"))


def corpus(seed=7):
    rows = []
    for k in range(4):
        rows += sim.generate(random_scenario(seed + k), INVENTORY, TOPOLOGY, BASE + timedelta(hours=k), seed=k)
    return rows


class ClassificationCacheTest(unittest.TestCase):
    """B1: only new records are classified; rebuilding the cache gives the same bytes."""

    def test_incremental_equals_rebuild_and_pure_analysis(self):
        rows = corpus()
        with tempfile.TemporaryDirectory() as temp:
            cli = CliHarness(Path(temp))
            for chunk in range(4):
                cli.append(rows[chunk::4])
                cli.run()
            incremental = cli.files()
            with cli.db() as db:
                classified = db.execute("SELECT COUNT(*) FROM record_events").fetchone()[0]
                self.assertGreater(classified, 0)
                payloads = [json.loads(p) for (p,) in db.execute("SELECT payload FROM records ORDER BY seq")]
                db.execute("DELETE FROM record_events")
                db.execute("DELETE FROM unclassified_groups")
                db.execute("DELETE FROM builder_meta")
            self.assertIn("new_records=0", cli.run().stdout)
            self.assertEqual(incremental, cli.files())  # cache rebuilt == incremental
            incidents, unclassified, events, diagnostics = builder.analyze(
                payloads, DEVICES, MAPPING, MODES, FORMATS, CURRENT_TOPOLOGY)
            expected = ["".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows_).encode()
                        for rows_ in (incidents, diagnostics, events, unclassified)]
            self.assertEqual(incremental, expected)  # == full recomputation from records

    def test_rerun_and_rewind_do_not_reclassify(self):
        with tempfile.TemporaryDirectory() as temp:
            cli = CliHarness(Path(temp))
            cli.append(corpus())
            cli.run()
            before = cli.files()
            with cli.db() as db:
                count = db.execute("SELECT COUNT(*) FROM record_events").fetchone()[0]
                db.execute("UPDATE cursors SET offset=0, anchor=X''")
            self.assertIn("new_records=0", cli.run().stdout)
            with cli.db() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM record_events").fetchone()[0], count)
            self.assertEqual(before, cli.files())

    def test_inventory_change_rebuilds_classification(self):
        rows = corpus()
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            inventory = tmp / "inventory.csv"
            shutil.copy(INVENTORY_PATH, inventory)
            cli = CliHarness(tmp, inventory)
            cli.append(rows)
            cli.run()
            first = cli.files()
            with inventory.open(newline="") as stream:
                reader = csv.DictReader(stream)
                kept = [r for r in reader if r["device"] != "CC1"]
                fields = reader.fieldnames
            with inventory.open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=fields)
                writer.writeheader()
                writer.writerows(kept)
            self.assertIn("classify_cache=rebuilt", cli.run().stdout)
            devices = builder.inventory(inventory)
            incidents, unclassified, events, diagnostics = builder.analyze(
                rows_with_ids(cli), devices, MAPPING, builder.eem_modes(inventory), builder.diag_formats(inventory), CURRENT_TOPOLOGY)
            expected = ["".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows_).encode()
                        for rows_ in (incidents, diagnostics, events, unclassified)]
            self.assertEqual(cli.files(), expected)
            self.assertNotEqual(first, cli.files())


def rows_with_ids(cli):
    with cli.db() as db:
        return [json.loads(p) for (p,) in db.execute("SELECT payload FROM records ORDER BY seq")]


class CountingSource:
    def __init__(self, inner):
        self.inner, self.label, self.calls = inner, inner.label, []

    def query(self, device, start, stop, ifnames=None):
        self.calls.append((device, tuple(ifnames or ())))
        return self.inner.query(device, start, stop, ifnames)


class BrokenSource:
    label = "file:snmp.lp"

    def query(self, *args, **kwargs):
        raise builder.SnmpUnavailable("down")


DOWN = [{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}}]


def snmp_case(snmp_options=None):
    spec = {"name": "t", "events": DOWN, "expect": {"incidents": 0},
            "options": {"snmp": {"enabled": True, "poll_phase_sec": {"CC1": 10}, **(snmp_options or {})}}}
    return sim.generate_all(spec, INVENTORY, TOPOLOGY, BASE, seed=3)


class SnmpQueryAndCacheTest(unittest.TestCase):
    """A: one pushdown filter, interface narrowing equal to normalize_interface, cache when final."""

    def test_flux_has_one_pushdown_filter(self):
        source = builder.SnmpInfluxSource("http://x", "o", "nms_synthetic", "t", {"sim_run": "r.s"})
        query = source.flux("CC1", BASE, BASE, ["Ethernet1/4", "port-channel11"])
        self.assertNotIn("contains(", query)
        first = next(line for line in query.splitlines() if "r._measurement" in line)
        for part in ('r.device == "CC1"', 'r._field == "ifOperStatus"', 'r._field == "ifHCInOctets"', "r.ifName =~ /"):
            self.assertIn(part, first)
        self.assertIn('|> filter(fn: (r) => r.sim_run == "r.s")', query)
        self.assertNotIn("r.ifName", source.flux("CC1", BASE, BASE))  # no interface list: whole device

    def test_interface_pattern_equals_normalization(self):
        variants = ["Ethernet1/4", "ethernet1/4", "Eth1/4", "ETH1/4", "Et1/4", "e1/4", "E1/4", " Ethernet1/4.",
                    "Ethernet1/40", "Ethernet11/4", "Ethernet1/4x", "Gi1/4", "GigabitEthernet1/4", "gig1/4",
                    "Po11", "po11", "Port-channel11", "port-channel11", "port-channel1", "Po111", "mgmt0", "Vlan11"]
        for target in ("Ethernet1/4", "GigabitEthernet1/4", "port-channel11"):
            pattern = builder.interface_pattern(target)
            for value in variants:
                self.assertEqual(bool(re.search(pattern, value)), builder.normalize_interface(value) == target,
                                 f"{target!r} vs {value!r}")

    def test_cache_after_window_is_final(self):
        records, lines = snmp_case()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "snmp.lp"
            path.write_text("\n".join(lines) + "\n")
            db = sqlite3.connect(":memory:")
            cache = builder.SnmpCache(db)
            counting = CountingSource(builder.SnmpFileSource(path))
            early = {"source": counting, "cache": cache, "now": BASE + timedelta(seconds=60)}
            first = builder.analyze(records, DEVICES, {}, None, None, TOPOLOGY, early)[0]
            builder.analyze(records, DEVICES, {}, None, None, TOPOLOGY, dict(early))
            self.assertEqual(len(counting.calls), 2)  # window not final yet: not cached
            self.assertTrue(all(ifnames for _, ifnames in counting.calls))  # interface-narrowed queries
            late = {"source": counting, "cache": cache, "now": BASE + timedelta(minutes=10)}
            stored = builder.analyze(records, DEVICES, {}, None, None, TOPOLOGY, late)[0]
            calls = len(counting.calls)
            again = builder.analyze(records, DEVICES, {}, None, None, TOPOLOGY, dict(late))[0]
            self.assertEqual(len(counting.calls), calls)  # served from cache
            self.assertEqual(json.dumps(stored), json.dumps(again))
            self.assertEqual(json.dumps(first[0]["snmp_evidence"]), json.dumps(stored[0]["snmp_evidence"]))
            down = builder.analyze(records, DEVICES, {}, None, None, TOPOLOGY,
                                   {"source": BrokenSource(), "cache": cache, "now": BASE + timedelta(minutes=10)})[0]
            self.assertEqual(json.dumps(down[0]["snmp_evidence"]), json.dumps(stored[0]["snmp_evidence"]))

    def test_unavailable_is_never_cached(self):
        records, _ = snmp_case()
        db = sqlite3.connect(":memory:")
        cache = builder.SnmpCache(db)
        builder.analyze(records, DEVICES, {}, None, None, TOPOLOGY,
                        {"source": BrokenSource(), "cache": cache, "now": BASE + timedelta(hours=1)})
        self.assertEqual(db.execute("SELECT COUNT(*) FROM snmp_evidence_cache").fetchone()[0], 0)

    def test_without_cache_output_is_unchanged(self):
        records, lines = snmp_case()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "snmp.lp"
            path.write_text("\n".join(lines) + "\n")
            new = builder.analyze(records, DEVICES, {}, None, None, TOPOLOGY, {"source": builder.SnmpFileSource(path)})
            old = reference.analyze(records, DEVICES, {}, None, None, TOPOLOGY,
                                    {"source": reference.SnmpFileSource(path)})
        self.assertEqual(json.dumps(list(new)), json.dumps(list(old)))


NOW = datetime(2026, 11, 17, 8, 0, 0, tzinfo=timezone.utc)


def phase_incidents(lines, second):
    """Incidents as the builder would see them `second` seconds after the failure (SNMP points so far)."""
    cutoff = int((BASE + timedelta(seconds=second)).timestamp() * 10**9)
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "snmp.lp"
        path.write_text("\n".join(l for l in lines if int(l.rsplit(" ", 1)[1]) <= cutoff) + "\n")
        records = sim.generate({"name": "t", "events": DOWN, "expect": {"incidents": 0}}, INVENTORY, TOPOLOGY, BASE)
        return builder.analyze(records, DEVICES, {}, None, None, TOPOLOGY, {"source": builder.SnmpFileSource(path)})[0]


class AiGateTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        state.ensure_schema(self.db)
        # per-incident gate; burst timing is in test_ai_burst.py (2026-11-23)
        self.gap, state.AI_GROUP_GAP_SEC = state.AI_GROUP_GAP_SEC, 0

    def tearDown(self):
        state.AI_GROUP_GAP_SEC = self.gap

    def run_ai(self, now):
        calls = 0
        for row in state.rows(self.db):
            if state.ai_due(row, now):
                version = state.ai_claim(self.db, row["incident_id"], now)
                state.ai_finish(self.db, row["incident_id"], version, True, now)
                calls += 1
        return calls

    def test_without_snmp_ready_at_once(self):
        records = sim.generate({"name": "t", "events": DOWN, "expect": {"incidents": 0}}, INVENTORY, TOPOLOGY, BASE)
        state.reconcile(self.db, builder.analyze(records, DEVICES, {}, None, None, TOPOLOGY)[0], NOW)
        row = state.rows(self.db)[0]
        self.assertEqual(row["ai_ready_at"], NOW.isoformat())
        self.assertTrue(state.ai_due(row, NOW))
        self.assertEqual(state.notify_due(row), "detected")  # detection never waits for AI

    def test_typical_flow_one_analysis(self):
        _, lines = snmp_case({"poll_phase_sec": {"CC1": 0}, "poll_lag_sec": {"CC1": 45}, "post_sec": 300})
        calls = []
        for second in (5, 30, 65, 200, 300):
            incidents = phase_incidents(lines, second)
            verdict = next(r for r in incidents[0]["snmp_evidence"]["interfaces"] if r["role"] == "target")
            now = NOW + timedelta(seconds=second)
            state.reconcile(self.db, incidents, now)
            calls.append((second, verdict["syslog_vs_snmp"], self.run_ai(now)))
        self.assertEqual([c[2] for c in calls], [0, 0, 1, 0, 0], calls)  # 2026-11-23: no re-analysis (was 0,0,1,1,0)
        self.assertEqual([c[1] for c in calls][:2], ["snmp_not_yet_updated", "snmp_not_yet_updated"])
        self.assertNotEqual(calls[2][1], "snmp_not_yet_updated")

    def test_sixty_second_fallback(self):
        _, lines = snmp_case({"poll_phase_sec": {"CC1": 0}, "poll_lag_sec": {"CC1": 45}})
        incidents = phase_incidents(lines, 5)  # SNMP stays snmp_not_yet_updated
        state.reconcile(self.db, incidents, NOW)
        self.assertEqual(self.run_ai(NOW + timedelta(seconds=30)), 0)
        state.reconcile(self.db, incidents, NOW + timedelta(seconds=59))
        self.assertEqual(self.run_ai(NOW + timedelta(seconds=59)), 0)
        state.reconcile(self.db, incidents, NOW + timedelta(seconds=60))
        self.assertEqual(self.run_ai(NOW + timedelta(seconds=60)), 1)

    def test_unavailable_snmp_waits_for_fallback(self):
        records = sim.generate({"name": "t", "events": DOWN, "expect": {"incidents": 0}}, INVENTORY, TOPOLOGY, BASE)
        incidents = builder.analyze(records, DEVICES, {}, None, None, TOPOLOGY, {"source": BrokenSource()})[0]
        state.reconcile(self.db, incidents, NOW)
        self.assertFalse(state.ai_due(state.rows(self.db)[0], NOW))
        state.reconcile(self.db, incidents, NOW + timedelta(seconds=61))
        self.assertTrue(state.ai_due(state.rows(self.db)[0], NOW + timedelta(seconds=61)))

    def test_old_schema_is_migrated(self):
        db = sqlite3.connect(":memory:")
        old_schema = state.SCHEMA.replace("  detected_at         TEXT,\n", "").replace("  ai_ready_at         TEXT,\n", "")
        self.assertNotIn("ai_ready_at", old_schema)
        db.executescript(old_schema)
        state.ensure_schema(db)
        columns = {row[1] for row in db.execute("PRAGMA table_info(incident_state)")}
        self.assertLessEqual({"detected_at", "ai_ready_at"}, columns)


class QuietLoggingTest(unittest.TestCase):
    def test_unchanged_runs_are_silent_and_summaries_periodic(self):
        with tempfile.TemporaryDirectory() as temp:
            cli = CliHarness(Path(temp), extra=["--quiet-unchanged", "--summary-interval", "3600"])
            cli.append(corpus()[:40])
            first = cli.run().stdout
            self.assertTrue(first.startswith("<5>"), first)
            self.assertIn("new_records=40", first)
            self.assertEqual(cli.run().stdout, "")
            self.assertEqual(cli.run().stdout, "")
            summary = cli.run("--summary-interval", "0").stdout
            self.assertRegex(summary, r"^<5>summary runs=4 changed=1 ")

    def test_slow_runs_warn_and_count_streaks(self):
        with tempfile.TemporaryDirectory() as temp:
            cli = CliHarness(Path(temp), extra=["--quiet-unchanged", "--summary-interval", "3600"])
            cli.append(corpus()[:10])
            cli.run()
            out1 = cli.run("--slow-threshold", "0").stdout
            out2 = cli.run("--slow-threshold", "0").stdout
            self.assertIn("<4>slow_run", out1)
            self.assertIn("consecutive=1", out1)
            self.assertIn("consecutive=2", out2)
            self.assertIn("<5>slow_streak_end consecutive=2", cli.run().stdout)
            stats = json.loads(cli.run("--run-stats").stdout)
            self.assertEqual((stats["slow_total"], stats["slow_max_consecutive"], stats["slow_consecutive"]), (2, 2, 0))

    def test_failure_is_logged_at_error_level(self):
        with tempfile.TemporaryDirectory() as temp:
            cli = CliHarness(Path(temp), extra=["--quiet-unchanged"])
            cli.append(corpus()[:10])
            cli.run()
            cli.source.write_text("")  # truncated below the saved cursor
            done = cli.run(check=False)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("<3>", done.stdout)

    def test_default_output_unchanged_without_quiet(self):
        with tempfile.TemporaryDirectory() as temp:
            cli = CliHarness(Path(temp))
            cli.append(corpus()[:10])
            cli.run()
            self.assertRegex(cli.run().stdout, r"^new_records=0 total_records=10 ")


class TimerUnitTest(unittest.TestCase):
    def test_five_second_timer_units(self):
        timer = (ROOT / "config/systemd/network-nms-incident.timer").read_text()
        service = (ROOT / "config/systemd/network-nms-incident.service").read_text()
        self.assertIn("OnUnitInactiveSec=5s", timer)  # 2026-11-30: was OnCalendar 0/5 (starved the workers)
        self.assertIn("AccuracySec=1s", timer)
        self.assertIn("LogLevelMax=notice", service)
        self.assertIn("--quiet-unchanged", service)
        self.assertIn("--snmp-source influx --snmp-bucket network-snmp", service)


if __name__ == "__main__":
    unittest.main()
