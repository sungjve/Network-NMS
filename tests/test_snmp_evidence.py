"""Synthetic tests: SNMP evidence attached to incidents (no devices, no production InfluxDB).

Synthetic SNMP follows the production schema seen in InfluxDB (bucket network-snmp, measurement
snmp_interface, tags device/environment/ifName/index/source/source_kind/sysName, fields ifAdminStatus,
ifOperStatus, ifHCInOctets, ifHCOutOctets). Error/discard counters (ifInErrors, ifOutErrors, ifInDiscards,
ifOutDiscards) are NOT collected in production yet; synthetic data can include or omit them.
"""
import csv
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, spec


builder, builder_spec = load("incident_builder")
sim, sim_spec = load("simulate")
INVENTORY_PATH = ROOT / "config/inventory.synthetic.csv"
INVENTORY = sim.load_inventory(INVENTORY_PATH)
TOPOLOGY = builder.load_topology(ROOT / "config/topology-links.csv")
DEVICES = builder.inventory(INVENTORY_PATH)
BASE = sim.parse_base_time("2026-11-17T08:00:00Z")
PRODUCTION_TAGS = {"device", "environment", "ifName", "index", "source", "source_kind", "sysName"}
PRODUCTION_FIELDS = {"ifAdminStatus", "ifOperStatus", "ifHCInOctets", "ifHCOutOctets"}


def scenario(events, snmp=None, **options):
    return {"name": "t", "events": events, "expect": {"incidents": 0},
            "options": {**options, "snmp": {"enabled": True, **(snmp or {})}}}


def run(events, snmp=None, **options):
    """Generate syslog + SNMP for a scenario and build incidents with a file-backed SNMP source."""
    spec = scenario(events, snmp, **options)
    records, lines = sim.generate_all(spec, INVENTORY, TOPOLOGY, BASE, seed=3)
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "snmp.lp"
        path.write_text("\n".join(lines) + "\n")
        source = builder.SnmpFileSource(path)
        poll = float((snmp or {}).get("poll_interval", 30))
        result = builder.analyze(records, DEVICES, {}, None, None, TOPOLOGY,
                                 {"source": source, "poll": timedelta(seconds=poll)})
    return result[0], lines


def interface(incident, device, port, role=None):
    name = builder.normalize_interface(port)
    found = [i for i in incident["snmp_evidence"]["interfaces"]
             if i["device"] == device and i["ifName"] == name and (role is None or i["role"] == role)]
    assert len(found) == 1, incident["snmp_evidence"]
    return found[0]


DOWN = [{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}}]


class SnmpEvidenceTest(unittest.TestCase):
    def test_syslog_and_snmp_state_agree(self):
        incidents, _ = run(DOWN, {"poll_phase_sec": {"CC1": 10}})
        evidence = interface(incidents[0], "CC1", "E1/4", "target")
        self.assertEqual((evidence["status"], evidence["oper_before"], evidence["oper_after"]), ("ok", 1, 2))
        self.assertEqual(evidence["syslog_vs_snmp"], "consistent")
        self.assertEqual(evidence["state_change_lag_sec"], 10.0)
        self.assertEqual(evidence["traffic_change"], "stopped")
        self.assertGreater(evidence["bps"]["in_before"], 0)
        self.assertEqual(evidence["bps"]["in_after"], 0)
        self.assertEqual(evidence["errors"]["ifInErrors"], 50)  # 2 polls x error_burst 25 before the down
        self.assertFalse(evidence["counter_reset"])
        self.assertEqual(incidents[0]["snmp_evidence"]["source"], "file:snmp.lp")

    def test_snmp_collection_gap_is_missing_not_zero(self):
        incidents, _ = run(DOWN, {"gaps": [{"device": "CC1", "from": -400, "to": 400}]})
        evidence = interface(incidents[0], "CC1", "E1/4", "target")
        self.assertEqual(evidence["status"], "missing")
        self.assertNotIn("bps", evidence)
        self.assertNotIn("errors", evidence)
        incidents, _ = run(DOWN, {"gaps": [{"device": "CC1", "from": -170, "to": -80}]})
        evidence = interface(incidents[0], "CC1", "E1/4", "target")
        self.assertEqual(evidence["status"], "partial")
        self.assertEqual(len(evidence["gaps"]), 1)
        self.assertIsNotNone(evidence["bps"]["in_before"])

    def test_counter_reset_is_flagged_and_skipped(self):
        incidents, _ = run(DOWN, {"counter_reset": [{"device": "CC1", "at": -100}], "poll_phase_sec": {"CC1": 0}})
        evidence = interface(incidents[0], "CC1", "E1/4", "target")
        self.assertTrue(evidence["counter_reset"])
        self.assertGreater(evidence["bps"]["in_before"], 0)
        self.assertLess(evidence["bps"]["in_before"], 1e9)  # no huge value from a negative delta

    def test_syslog_down_but_snmp_not_polled_yet(self):
        incidents, _ = run(DOWN, {"poll_lag_sec": {"CC1": 45}, "poll_phase_sec": {"CC1": 0}, "post_sec": 25})
        evidence = interface(incidents[0], "CC1", "E1/4", "target")
        self.assertEqual((evidence["oper_after"], evidence["syslog_vs_snmp"]), (1, "snmp_not_yet_updated"))
        self.assertFalse(evidence["after_window_complete"])
        incidents, _ = run(DOWN, {"poll_lag_sec": {"CC1": 45}, "poll_phase_sec": {"CC1": 0}, "post_sec": 180})
        evidence = interface(incidents[0], "CC1", "E1/4", "target")
        self.assertEqual(evidence["syslog_vs_snmp"], "consistent_delayed")
        self.assertEqual(evidence["state_change_lag_sec"], 60.0)

    def test_one_member_down_keeps_port_channel_traffic(self):
        incidents, _ = run(DOWN, {"poll_phase_sec": {"CC1": 5}})
        target = interface(incidents[0], "CC1", "E1/4", "target")
        bundle = interface(incidents[0], "CC1", "port-channel11", "bundle")
        self.assertEqual(target["traffic_change"], "stopped")
        self.assertEqual(bundle["traffic_change"], "maintained")
        self.assertEqual(bundle["oper_after"], 1)
        self.assertNotIn("syslog_vs_snmp", bundle)

    def test_port_channel_target_includes_members(self):
        incidents, _ = run([{"at": 0, "device_down": {"device": "1F1"}}], {"poll_phase_sec": {"CC1": 5, "CC2": 5}})
        roles = {(i["device"], i["ifName"], i["role"]) for i in incidents[0]["snmp_evidence"]["interfaces"]}
        self.assertIn(("CC1", "port-channel11", "target"), roles)
        self.assertIn(("CC1", "Ethernet1/5", "target"), roles)
        po = interface(incidents[0], "CC1", "port-channel11", "target")
        self.assertEqual((po["oper_after"], po["traffic_change"]), (2, "stopped"))

    def test_error_counters_absent_are_missing(self):
        incidents, lines = run(DOWN, {"error_counters": False})
        self.assertNotIn("ifInErrors", lines[0])
        evidence = interface(incidents[0], "CC1", "E1/4", "target")
        self.assertEqual(evidence["errors"], {f: "missing" for f in builder.ERROR_FIELDS})

    def test_saturated_counters_are_invalid(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "snmp.lp"
            start = int(BASE.timestamp()) - 300
            path.write_text("".join(
                f"snmp_interface,device=CC1,ifName=Ethernet1/4 ifOperStatus={1 if t < 300 else 2}i,"
                f"ifHCInOctets={2**63 - 1}i,ifHCOutOctets={2**63 - 1}i {(start + t) * 10**9}\n" for t in range(0, 420, 30)))
            records = sim.generate(scenario(DOWN), INVENTORY, TOPOLOGY, BASE)
            incidents = builder.analyze(records, DEVICES, {}, None, None, TOPOLOGY,
                                        {"source": builder.SnmpFileSource(path)})[0]
        evidence = interface(incidents[0], "CC1", "E1/4", "target")
        self.assertTrue(evidence["counter_invalid"])
        self.assertEqual(evidence["bps"], {"in_before": None, "in_after": None, "out_before": None, "out_after": None})
        self.assertIsNone(evidence["traffic_change"])
        self.assertEqual(evidence["syslog_vs_snmp"], "consistent")

    def test_synthetic_schema_matches_production(self):
        _, lines = run(DOWN)
        head, fields, _ = lines[0].split(" ")
        measurement, *tags = head.split(",")
        self.assertEqual(measurement, "snmp_interface")
        self.assertEqual({t.split("=")[0] for t in tags}, PRODUCTION_TAGS)
        self.assertLessEqual(PRODUCTION_FIELDS, {f.split("=")[0] for f in fields.split(",")})
        self.assertIn("source_kind=synthetic", head)
        self.assertIn("environment=synthetic", head)

    def test_without_snmp_source_nothing_is_attached(self):
        records = sim.generate(scenario(DOWN), INVENTORY, TOPOLOGY, BASE)
        incidents = builder.analyze(records, DEVICES, {}, None, None, TOPOLOGY)[0]
        self.assertNotIn("snmp_evidence", incidents[0])


class InfluxSourceTest(unittest.TestCase):
    def serve(self, handler):
        server = HTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def test_flux_query_and_csv_parsing(self):
        _, lines = run(DOWN)
        points = [p for p in builder.parse_line_protocol("\n".join(lines)) if p["device"] == "CC1"]
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append((self.path, self.headers["Authorization"], body["query"]))
                out = io.StringIO()
                writer = csv.writer(out, lineterminator="\r\n")
                writer.writerow(["", "result", "table", "_time", "_field", "_value", "device", "ifName"])
                for p in points:
                    writer.writerow(["", "_result", 0, p["time"].isoformat().replace("+00:00", "Z"), p["field"], p["value"],
                                     p["device"], p["ifName"]])
                data = out.getvalue().encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/csv")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        url = self.serve(Handler)
        source = builder.SnmpInfluxSource(url, "network-nms", "nms_synthetic", "test-token")
        records = sim.generate(scenario(DOWN), INVENTORY, TOPOLOGY, BASE)
        incidents = builder.analyze(records, DEVICES, {}, None, None, TOPOLOGY, {"source": source})[0]
        path, auth, query = seen[0]
        self.assertTrue(path.startswith("/api/v2/query?org=network-nms"))
        self.assertEqual(auth, "Token test-token")
        self.assertIn('from(bucket: "nms_synthetic")', query)
        self.assertIn('r.device == "CC1"', query)
        self.assertIn('r._measurement == "snmp_interface"', query)
        self.assertEqual(len(seen), 1)  # one query per device per incident
        self.assertEqual(interface(incidents[0], "CC1", "E1/4", "target")["syslog_vs_snmp"], "consistent")
        self.assertEqual(incidents[0]["snmp_evidence"]["source"], "influx:nms_synthetic")

    def test_influx_down_does_not_stop_incidents(self):
        source = builder.SnmpInfluxSource("http://127.0.0.1:9", "network-nms", "nms_synthetic", "t")
        records = sim.generate(scenario(DOWN + [{"at": 0, "port_down": {"device": "CC2", "port": "E1/15"}}]),
                               INVENTORY, TOPOLOGY, BASE)
        incidents = builder.analyze(records, DEVICES, {}, None, None, TOPOLOGY, {"source": source})[0]
        self.assertEqual(len(incidents), 2)
        self.assertEqual({i["snmp_evidence"]["status"] for i in incidents}, {"unavailable"})

    def test_cli_with_unreachable_influx_still_writes_incidents(self):
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            records = sim.generate(scenario(DOWN), INVENTORY, TOPOLOGY, BASE)
            (tmp / "in.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))
            done = subprocess.run([sys.executable, builder_spec.origin, "--input", str(tmp / "in.jsonl"),
                                   "--output", str(tmp / "out.jsonl"), "--inventory", str(INVENTORY_PATH),
                                   "--snmp-source", "influx", "--snmp-bucket", "nms_synthetic",
                                   "--influx-url", "http://127.0.0.1:9"],
                                  capture_output=True, text=True, env={"INFLUX_TOKEN": "t", "PATH": "/usr/bin:/bin"})
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("incidents=1", done.stdout)
            self.assertIn("snmp_unavailable=1", done.stdout)
            self.assertNotIn("Token", done.stdout + done.stderr)  # credentials are never echoed

    def test_synthetic_inventory_refuses_production_bucket(self):
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            (tmp / "in.jsonl").write_text("")
            done = subprocess.run([sys.executable, builder_spec.origin, "--input", str(tmp / "in.jsonl"),
                                   "--output", str(tmp / "out.jsonl"), "--inventory", str(INVENTORY_PATH),
                                   "--snmp-source", "influx", "--snmp-bucket", "network-snmp"],
                                  capture_output=True, text=True)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("network-snmp", done.stderr)
            self.assertFalse((tmp / "out.jsonl").exists())


class SyntheticIsolationTest(unittest.TestCase):
    """Scenarios share one synthetic bucket; a per-run tag keeps their series apart (found 2026-11-19)."""

    def test_flux_adds_tag_filters(self):
        source = builder.SnmpInfluxSource("http://x", "network-nms", "nms_synthetic", "t",
                                          {"sim_run": "r1.snmp_poll_lag"})
        query = source.flux("CC1", BASE, BASE)
        self.assertIn('|> filter(fn: (r) => r.sim_run == "r1.snmp_poll_lag")', query)
        self.assertNotIn("sim_run", builder.SnmpInfluxSource("http://x", "o", "b", "t").flux("CC1", BASE, BASE))
        with self.assertRaises(ValueError):
            builder.SnmpInfluxSource("http://x", "o", "b", "t", {"bad key": "v"})

    def test_tagged_lines_only_for_influx(self):
        _, lines = run(DOWN)
        tagged = sim.tag_lines(lines, "sim_run", "r1.t")
        self.assertTrue(all(",sim_run=r1.t " in line for line in tagged))
        self.assertEqual([l.replace(",sim_run=r1.t", "") for l in tagged], lines)
        points = builder.parse_line_protocol("\n".join(tagged))
        self.assertEqual(len(points), len(builder.parse_line_protocol("\n".join(lines))))

    def test_simulator_isolates_scenarios_in_one_bucket(self):
        writes, queries = [], []
        store = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"])).decode()
                if self.path.startswith("/api/v2/write"):
                    writes.append(body)
                    store.extend(body.splitlines())
                    self.send_response(204)
                    self.end_headers()
                    return
                query = json.loads(body)["query"]
                queries.append(query)
                run_tag = query.split('r.sim_run == "')[1].split('"')[0]
                device = query.split('r.device == "')[1].split('"')[0]
                out = io.StringIO()
                writer = csv.writer(out, lineterminator="\r\n")
                writer.writerow(["", "result", "table", "_time", "_field", "_value", "device", "ifName"])
                for p in builder.parse_line_protocol("\n".join(l for l in store if f",sim_run={run_tag} " in l)):
                    if p["device"] == device:
                        writer.writerow(["", "_result", 0, p["time"].isoformat().replace("+00:00", "Z"), p["field"],
                                         p["value"], p["device"], p["ifName"]])
                data = out.getvalue().encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as temp:
                paths = [ROOT / "scenarios/snmp_member_down_po_traffic.yaml", ROOT / "scenarios/snmp_poll_lag.yaml"]
                done = subprocess.run([sys.executable, sim_spec.origin, *map(str, paths), "--out-root", temp, "--run-id", "r1",
                                       "--influx", "--influx-url", f"http://127.0.0.1:{server.server_port}", "--base-time", "now"],
                                      capture_output=True, text=True, env={"INFLUX_TOKEN": "t", "PATH": "/usr/bin:/bin"})
        finally:
            server.shutdown()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(len(writes), 2)
        self.assertEqual({q.split('r.sim_run == "')[1].split('"')[0] for q in queries},
                         {"r1.snmp_member_down_po_traffic", "r1.snmp_poll_lag"})


class SimulatorSnmpTest(unittest.TestCase):
    def test_snmp_scenarios_and_file_written(self):
        with tempfile.TemporaryDirectory() as temp:
            paths = [ROOT / "scenarios/snmp_member_down_po_traffic.yaml", ROOT / "scenarios/snmp_poll_lag.yaml"]
            done = subprocess.run([sys.executable, sim_spec.origin, *map(str, paths), "--out-root", temp, "--run-id", "t"],
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertTrue((Path(temp) / "t/snmp_member_down_po_traffic/snmp.lp").stat().st_size > 0)

    def test_refuses_production_bucket(self):
        with tempfile.TemporaryDirectory() as temp:
            done = subprocess.run([sys.executable, sim_spec.origin, "--out-root", temp, "--influx",
                                   "--influx-bucket", "network-snmp"], capture_output=True, text=True)
            self.assertNotEqual(done.returncode, 0)

    def test_influx_write_payload(self):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append((self.path, self.headers["Authorization"],
                                 self.rfile.read(int(self.headers["Content-Length"])).decode()))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            _, lines = run(DOWN)
            result = sim.write_influx(f"http://127.0.0.1:{server.server_port}", "network-nms", "nms_synthetic", "tok", lines)
        finally:
            server.shutdown()
        self.assertEqual(result, {"ok": True, "points": len(lines)})
        path, auth, body = received[0]
        self.assertEqual(path, "/api/v2/write?org=network-nms&bucket=nms_synthetic&precision=ns")
        self.assertEqual(auth, "Token tok")
        self.assertEqual(body.splitlines(), lines)
        self.assertFalse(sim.write_influx("http://127.0.0.1:9", "network-nms", "nms_synthetic", "tok", lines)["ok"])
        with self.assertRaises(ValueError):
            sim.write_influx("http://127.0.0.1:9", "network-nms", "network-snmp", "tok", lines)


if __name__ == "__main__":
    unittest.main()
