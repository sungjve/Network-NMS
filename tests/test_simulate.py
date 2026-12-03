"""Synthetic tests for scripts/simulate.py and the ASA rules it exercises.

All log shapes for IOS / ASA / NX-OS vPC are unverified_format (no PNET capture yet).
The simulator only writes under a temporary out-root here; it never touches production paths.
"""
import importlib.util
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, spec


sim, sim_spec = load("simulate")
builder, _ = load("incident_builder")
SCENARIOS = sorted((ROOT / "scenarios").glob("*.yaml"))
INVENTORY = ROOT / "config/inventory.synthetic.csv"
TOPOLOGY = ROOT / "config/topology-links.csv"


def generate(events, **options):
    scenario = {"name": "t", "events": events, "expect": {"incidents": 0}, "options": options}
    return sim.generate(scenario, sim.load_inventory(INVENTORY), builder.load_topology(TOPOLOGY),
                        base_time=sim.parse_base_time("2026-11-17T08:00:00Z"), seed=1)


def by_device(records, device):
    ip = sim.load_inventory(INVENTORY)[device]["source_ip"]
    return [r for r in records if r["source_ip"] == ip]


class ScenarioFilesTest(unittest.TestCase):
    def test_required_scenarios_exist_with_expectations(self):
        names = {p.stem for p in SCENARIOS}
        for required in ("cc1_e1_4_single", "1f1_uplinks_all_down", "po1_peer_link_down", "cc1_total_down",
                         "unrelated_failures_separate", "partial_recovery"):
            self.assertIn(required, names)
        for path in SCENARIOS:
            scenario = yaml.safe_load(path.read_text())
            sim.validate_scenario(scenario, path)
            self.assertIn("incidents", scenario["expect"], path.name)
            self.assertIn("kinds_statuses", scenario["expect"], path.name)

    def test_all_scenarios_pass_on_separate_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            done = subprocess.run([sys.executable, sim_spec.origin, "--out-root", temp, "--run-id", "t"],
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertIn(f"scenarios={len(SCENARIOS)} passed={len(SCENARIOS)} failed=0", done.stdout)
            report = json.loads((Path(temp) / "t" / "report.json").read_text())
            self.assertEqual({r["scenario"] for r in report["scenarios"]}, {p.stem for p in SCENARIOS})
            sqlite = sorted(Path(temp).glob("t/*/result.sqlite"))
            self.assertEqual(len(sqlite), len(SCENARIOS))

    def test_cc1_total_down_observes_asa_links(self):
        with tempfile.TemporaryDirectory() as temp:
            subprocess.run([sys.executable, sim_spec.origin, str(ROOT / "scenarios/cc1_total_down.yaml"),
                            "--out-root", temp, "--run-id", "t"], check=True, capture_output=True)
            incident = json.loads((Path(temp) / "t/cc1_total_down/result.jsonl").read_text())
            candidate = incident["topology"]["device_failure_candidates"][0]
            self.assertEqual((candidate["device"], candidate["links_down"], candidate["links_total"]), ("CC1", 19, 19))  # 2026-11-28: ASA Po1 = E1/18 + E1/19
            asa_links = [l for l in incident["topology"]["links"] if l["link_role"] == "fw_core"]
            self.assertEqual(len(asa_links), 2)  # 2026-11-28: ASAv11 Ethernet1/2 <-> CC1 E1/18/19

    def test_wrong_expectation_fails_report(self):
        with tempfile.TemporaryDirectory() as temp:
            bad = Path(temp) / "bad.yaml"
            bad.write_text(yaml.safe_dump({"name": "bad", "events": [{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}}],
                                           "expect": {"incidents": 2, "kinds_statuses": [["port_channel_down", "open"]]}}))
            done = subprocess.run([sys.executable, sim_spec.origin, str(bad), "--out-root", temp, "--run-id", "t"],
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 1)
            self.assertIn("FAIL", done.stdout)
            self.assertIn("failed=1", done.stdout)


class GeneratorFormatTest(unittest.TestCase):
    def test_os_specific_formats(self):
        records = generate([{"at": 0, "link_down": {"device": "CC1", "port": "E1/4"}},
                            {"at": 0, "link_down": {"device": "CC1", "port": "E1/18"}}])
        nx = by_device(records, "CC1")
        self.assertTrue(all(r["device_time_text"] and r["raw"].startswith("<") for r in nx))
        self.assertIn("%ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface Ethernet1/4 is down (Link failure)", nx[0]["raw"])
        ios = by_device(records, "1F1")
        self.assertEqual([r["device_time_text"] for r in ios], ["", ""])
        self.assertIn("%LINK-3-UPDOWN: Interface Ethernet0/0, changed state to down", ios[0]["raw"])
        self.assertIn("%LINEPROTO-5-UPDOWN", ios[1]["raw"])
        asa = by_device(records, "ASAv11")
        self.assertIn("%ASA-4-411002: Line protocol on Interface Ethernet1, changed state to down", asa[0]["raw"])
        self.assertTrue(all(r["synthetic"] for r in records))

    def test_port_channel_log_only_when_all_local_members_down(self):
        records = generate([{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}}])
        self.assertFalse(any("port-channel11" in r["raw"] for r in records))
        records = generate([{"at": 0, "bundle_down": {"bundle": "Po11"}}])
        po = [r for r in records if "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN" in r["raw"]
              or "%LINK-3-UPDOWN: Interface Port-channel11, changed" in r["raw"]]  # IOS also adds a LINEPROTO line
        self.assertEqual(len(po), 3)  # CC1, CC2 (NX-OS) and 1F1 (IOS)

    def test_clock_skew_delay_reorder_duplicate(self):
        events = [{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}},
                  {"at": 5, "port_down": {"device": "CC1", "port": "E1/5"}}]
        plain = generate(events)
        skewed = generate(events, clock_skew_sec={"CC1": 30})
        self.assertEqual(plain[0]["received_at"], skewed[0]["received_at"])
        self.assertNotEqual(plain[0]["device_time_text"], skewed[0]["device_time_text"])
        delayed = generate(events, delay_sec={"default": 7})
        self.assertNotEqual(plain[0]["received_at"], delayed[0]["received_at"])
        self.assertEqual(plain[0]["device_time_text"], delayed[0]["device_time_text"])
        reversed_ = generate(events, reorder="reverse")
        self.assertEqual([r["raw"] for r in reversed_], [r["raw"] for r in plain][::-1])
        dup = generate(events, duplicate_rate=1.0)
        self.assertEqual(len(dup), 2 * len(plain))
        self.assertEqual(len({r["raw"] for r in dup}), len(plain))

    def test_eem_diagnostics_follow_inventory_format(self):
        records = generate([{"at": 0, "link_down": {"device": "CC1", "port": "E1/4"}}], eem=True)
        nx = [r["raw"] for r in by_device(records, "CC1") if "EEM_ACTION" in r["raw"]]
        self.assertEqual(len(nx), 1)
        self.assertTrue(nx[0].endswith("%EEM_ACTION-5-NOTIF: NMSDIAGV1LINKETH1x4"))  # CC1 diag_format=v1_compact
        ios = [r["raw"] for r in by_device(records, "1F1") if "HA_EM" in r["raw"]]
        self.assertEqual(len(ios), 1)
        self.assertIn("NMSDIAG v1 trig=LINK if=Ethernet0/0 out=", ios[0])  # 1F1 eem_mode=full, diag_format=v1
        asa = by_device(generate([{"at": 0, "link_down": {"device": "CC1", "port": "E1/18"}}], eem=True), "ASAv11")
        self.assertEqual([r for r in asa if "NMSDIAG" in r["raw"]], [])  # ASA eem_mode=none
        self.assertEqual(len(asa), 1)

    def test_dead_device_sends_nothing(self):
        records = generate([{"at": 0, "device_down": {"device": "CC1"}}], eem=True)
        self.assertEqual(by_device(records, "CC1"), [])
        self.assertEqual(len(by_device(records, "CC2")), 3 + 1 + 3 + 1)  # 3 ports + Po1, 3 compact diags + 1 PO diag


class SafetyTest(unittest.TestCase):
    def test_refuses_production_paths_and_inventory(self):
        for args in (["--out-root", str(ROOT / "data/incidents")],
                     ["--out-root", "/var/log/remote"],
                     ["--inventory", str(ROOT / "inventory.csv")]):
            with tempfile.TemporaryDirectory() as temp:
                extra = [] if "--out-root" in args else ["--out-root", temp]
                done = subprocess.run([sys.executable, sim_spec.origin, *args, *extra], capture_output=True, text=True)
                self.assertNotEqual(done.returncode, 0, args)
        self.assertFalse((ROOT / "data/incidents/simulate").exists())


class LokiPushTest(unittest.TestCase):
    def test_push_uses_synthetic_labels(self):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            records = generate([{"at": 0, "link_down": {"device": "CC1", "port": "E1/4"}}])
            result = sim.push_loki(f"http://127.0.0.1:{server.server_port}", "t", records, sim.load_inventory(INVENTORY))
        finally:
            server.shutdown()
        self.assertEqual(result, {"ok": True, "lines": len(records)})
        path, body = received[0]
        self.assertEqual(path, "/loki/api/v1/push")
        labels = [s["stream"] for s in body["streams"]]
        self.assertTrue(all(l["source_kind"] == "synthetic" and l["environment"] == "synthetic"
                            and l["job"] == "synthetic" and l["scenario"] == "t" for l in labels))
        self.assertEqual({l["device"] for l in labels}, {"CC1", "1F1"})
        self.assertEqual(sum(len(s["values"]) for s in body["streams"]), len(records))

    def test_push_failure_is_reported_not_raised(self):
        records = generate([{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}}])
        result = sim.push_loki("http://127.0.0.1:9", "t", records, sim.load_inventory(INVENTORY))
        self.assertFalse(result["ok"])


class AsaRuleTest(unittest.TestCase):
    DEVICES = {"192.0.2.11": "ASAv11", "192.0.2.12": "ASAv12"}

    def asa(self, message, t=0, ip="192.0.2.11"):
        return {"source_ip": ip, "received_at": f"2026-11-17T08:00:{t:02d}+00:00", "raw": f"<164>Nov 17 2026 08:00:{t:02d}: {message}"}

    def test_line_protocol_down_up(self):
        incidents, _, events, _ = builder.analyze([
            self.asa("%ASA-4-411002: Line protocol on Interface GigabitEthernet0/2, changed state to down"),
            self.asa("%ASA-4-411001: Line protocol on Interface GigabitEthernet0/2, changed state to up", 20),
        ], self.DEVICES, {})
        self.assertEqual([(i["kind"], i["interface"], i["status"]) for i in incidents],
                         [("interface_link_failure", "GigabitEthernet0/2", "recovered")])
        self.assertTrue(all(e["unverified_format"] for e in events))

    def test_admin_down_is_not_a_failure(self):
        incidents, unclassified, _, _ = builder.analyze([
            self.asa("%ASA-4-411004: Configuration status on Interface GigabitEthernet0/2, changed state to administratively down")],
            self.DEVICES, {})
        self.assertEqual((incidents, unclassified[0]["message_code"]), ([], "ASA-4-411004"))

    def test_failover_messages(self):
        incidents, _, events, _ = builder.analyze([
            self.asa("%ASA-1-104001: (Secondary) Switching to ACTIVE - Other unit wants me Active.", 0, "192.0.2.12"),
            self.asa("%ASA-1-105005: (Secondary) Lost Failover communications with mate on interface folink", 1, "192.0.2.12"),
        ], self.DEVICES, {})
        self.assertEqual([(i["kind"], i["device"], i["status"]) for i in incidents], [("asa_failover", "ASAv12", "open")])
        self.assertEqual([e["failover_event"] for e in events], ["switch_to_active", "failover_link_lost"])
        self.assertTrue(all(e["unverified_format"] for e in events))

    def test_gigabit_normalization(self):
        for raw in ("Gi0/2", "gi0/2", "GigabitEthernet0/2", "Gig0/2"):
            self.assertEqual(builder.normalize_interface(raw), "GigabitEthernet0/2", raw)


if __name__ == "__main__":
    unittest.main()
