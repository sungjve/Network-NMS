"""Device restart detection (2026-11-23): NX-OS / IOS / ASA restart syslog shapes and SNMP sysUpTime resets.

Both give the device_restart observation that confirms a device-failure candidate (stage 1). sysUpTime resets are
judged by resource_alerts.py and stored like the CPU / memory records, so replays need no InfluxDB.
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


builder, ra, sim, notify, ai = (load(n) for n in ("incident_builder", "resource_alerts", "simulate", "notify_discord", "ai_analyze"))
T0 = datetime(2026, 11, 23, 1, 0, tzinfo=timezone.utc)
CC1, WAN1, ASA = "192.168.255.21", "192.168.255.1", "192.168.255.11"
DEVICES = {CC1: "CC1", WAN1: "WAN1", ASA: "ASAv11"}
OSES = {"CC1": "nxos", "WAN1": "ios", "ASAv11": "asa"}


def line(source, message):
    return {"source_ip": source, "received_at": "2026-11-23T10:00:00+09:00", "device_time_text": "",
            "raw": f"<186>: 2026 Nov 23 01:00:00 UTC: {message}"}


def uptime(device, pairs):
    """pairs: (minutes after T0, uptime seconds)."""
    return [{"measurement": "snmp_system", "field": "sysUpTime", "value": seconds * 100, "time": T0 + timedelta(minutes=m),
             "device": device, "index": None, "pool": None} for m, seconds in pairs]


class FakeSource:
    label = "fake"

    def __init__(self, rows):
        self.rows = rows

    def query(self, start, stop, devices):
        return [r for r in self.rows if start <= r["time"] <= stop and r["device"] in devices]


class RestartTest(unittest.TestCase):
    def test_restart_syslog_shapes(self):
        cases = [(CC1, "%ASCII-CFG-2-CONF_CONTROL: System ready"),
                 (CC1, "%VDC_MGR-2-VDC_ONLINE: vdc 1 has come online"),
                 (WAN1, "%SNMP-5-COLDSTART: SNMP agent on host WAN1 is undergoing a cold start"),
                 (WAN1, "%SYS-5-RESTART: System restarted --"),
                 (ASA, "%ASA-6-199002: Startup completed. Beginning operation.")]
        for source, message in cases:
            event = builder.classify(line(source, message), DEVICES)
            self.assertEqual((event["kind"], event["state"], event["unverified_format"]),
                             ("device_restart", "observation", True), message)
        self.assertEqual(builder.classify(line(CC1, "%ASCII-CFG-2-CONF_CONTROL: System ready"), DEVICES)["message_code"],
                         "ASCII-CFG-2-CONF_CONTROL")
        for message in ("%ASCII-CFG-2-CONF_CONTROL: Config locked by session", "%VDC_MGR-2-VDC_OFFLINE: vdc 2 offline",
                        "%ASA-6-199003: Reducing link MTU"):
            self.assertIsNone(builder.classify(line(CC1 if "ASA" not in message else ASA, message), DEVICES), message)

    def test_uptime_reset_is_one_restart_record(self):
        rows = uptime("CC1", [(0, 100_000), (1, 100_060), (2, 100_120), (5, 75), (6, 135)])
        records, last = ra.uptime_resets(rows, {}, OSES)
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual((record["at"], record["uptime_sec"], record["previous_uptime_sec"]),
                         ("2026-11-23T01:03:45Z", 75, 100_120))  # boot = sample time - uptime
        self.assertEqual(last["CC1"]["value"], 13_500)
        again, _ = ra.uptime_resets(rows, last, OSES)
        self.assertEqual(again, [])  # overlapping query windows: samples already seen are skipped

    def test_normal_growth_and_32bit_wrap_are_not_restarts(self):
        near = ra.UPTIME_WRAP - 3000  # 30 s before the TimeTicks wrap
        rows = [dict(r, value=v) for r, v in zip(uptime("CC1", [(0, 0), (1, 0)]), (near, near + 6000 - ra.UPTIME_WRAP))]
        self.assertEqual(ra.uptime_resets(rows, {}, OSES)[0], [])
        self.assertEqual(ra.uptime_resets(uptime("CC1", [(0, 10), (1, 70), (2, 130)]), {}, OSES)[0], [])

    def test_reset_after_a_long_outage_uses_the_stored_sample(self):
        db = sqlite3.connect(":memory:")
        before = uptime("WAN1", [(0, 500_000), (1, 500_060), (2, 500_120)])
        ra.update(db, FakeSource(before), DEVICES, OSES, T0 + timedelta(minutes=3))
        after = uptime("WAN1", [(40, 120), (41, 180)])  # down 38 minutes: the old samples are outside the query
        result = ra.update(db, FakeSource(before + after), DEVICES, OSES, T0 + timedelta(minutes=42))
        self.assertEqual((result["status"], result["restarts"]), ("ok", 1))
        event = ra.load_events(db, DEVICES)[0]
        self.assertEqual((event["kind"], event["state"], event["message_code"], event["source_ip"]),
                         ("device_restart", "observation", "SNMP-5-UPTIME_RESET", WAN1))
        self.assertIn("SNMP 에이전트만 다시 시작돼도", event["raw"])
        self.assertEqual(ra.update(db, FakeSource(before + after), DEVICES, OSES, T0 + timedelta(minutes=44))["restarts"], 0)

    def test_snmp_restart_confirms_the_candidate(self):
        inventory = sim.load_inventory(ROOT / "config/inventory.synthetic.csv")
        topology = builder.load_topology(ROOT / "config/topology-links.csv")
        base = sim.parse_base_time("2026-11-17T08:00:00Z")
        scenario = {"name": "t", "expect": {"incidents": 0}, "events": [
            {"at": 0, "device_down": {"device": "1F1"}}, {"at": 290, "device_up": {"device": "1F1"}}]}
        rows = sim.generate(scenario, inventory, topology, base)
        devices = builder.inventory(ROOT / "config/inventory.synthetic.csv")
        events = [e for e in (builder.classify_record(r, devices, {})[0] for r in rows) if e]
        as_of = max(builder.received_time(r) for r in rows)
        samples = [{"measurement": "snmp_system", "field": "sysUpTime", "value": v * 100, "time": base + timedelta(seconds=s),
                    "device": "1F1", "index": None, "pool": None} for s, v in ((-30, 90_000), (330, 40))]
        restart = ra.event(ra.uptime_resets(samples, {}, {"1F1": "ios"})[0][0], {v: k for k, v in devices.items()})
        plain = builder.assemble(list(events), [], as_of, {}, None, None, topology)[0][0]
        self.assertFalse(plain["topology"]["device_failure_candidates"][0]["confirmed"])
        incident = builder.assemble(events + [restart], [], as_of, {}, None, None, topology)[0][0]
        candidate = incident["topology"]["device_failure_candidates"][0]
        self.assertTrue(candidate["confirmed"])
        self.assertEqual(candidate["restart_evidence"][0]["message_code"], "SNMP-5-UPTIME_RESET")
        self.assertIn("재부팅 확인(SNMP 가동시간 초기화)", notify.topology_text(incident))
        payload = ai.build_payload(incident, {}, {}, True)
        self.assertTrue(any("sysUpTime 초기화" in log["raw"] for log in payload["logs"]))

    def test_lone_restart_is_its_own_point_incident(self):
        topology = builder.load_topology(ROOT / "config/topology-links.csv")
        stamp = lambda m: (T0 + timedelta(minutes=m)).astimezone(timezone(timedelta(hours=9))).isoformat()
        rows = [dict(line(WAN1, "%SNMP-5-COLDSTART: SNMP agent on host WAN1 is undergoing a cold start"), received_at=stamp(0)),
                dict(line(WAN1, "%SYS-5-RESTART: System restarted --"), received_at=stamp(1))]
        events = [builder.classify(r, DEVICES) for r in rows]
        samples = uptime("WAN1", [(-1, 900_000), (2, 90)])
        events.append(ra.event(ra.uptime_resets(samples, {}, OSES)[0][0], {v: k for k, v in DEVICES.items()}))
        incidents = builder.assemble(list(events), [], T0 + timedelta(minutes=5), {}, None, None, topology)[0]
        self.assertEqual([(i["kind"], i["device"], i["status"]) for i in incidents], [("device_restart", "WAN1", "open")])
        self.assertEqual(len(incidents[0]["evidence"]), 3)  # syslog + SNMP signals of one reload: one incident
        closed = builder.assemble(list(events), [], T0 + timedelta(minutes=20), {}, None, None, topology)[0]
        self.assertEqual((closed[0]["status"], closed[0]["closed_by"]["reason"]), ("recovered", "quiet_period"))
        # a reload a day later is a new incident, not a reopened old one
        later = dict(line(WAN1, "%SYS-5-RESTART: System restarted --"), received_at=stamp(24 * 60))
        both = builder.assemble(events + [builder.classify(later, DEVICES)], [], T0 + timedelta(minutes=24 * 60 + 1),
                                {}, None, None, topology)[0]
        self.assertEqual([i["status"] for i in both], ["recovered", "open"])

    def test_restart_taken_by_a_candidate_makes_no_extra_incident(self):
        inventory = sim.load_inventory(ROOT / "config/inventory.synthetic.csv")
        topology = builder.load_topology(ROOT / "config/topology-links.csv")
        base = sim.parse_base_time("2026-11-17T08:00:00Z")
        scenario = {"name": "t", "expect": {"incidents": 0}, "events": [
            {"at": 0, "device_down": {"device": "1F1"}}, {"at": 290, "device_up": {"device": "1F1"}}]}
        rows = sim.generate(scenario, inventory, topology, base)
        devices = builder.inventory(ROOT / "config/inventory.synthetic.csv")
        events = [e for e in (builder.classify_record(r, devices, {})[0] for r in rows) if e]
        as_of = max(builder.received_time(r) for r in rows)
        samples = [{"measurement": "snmp_system", "field": "sysUpTime", "value": v * 100, "time": base + timedelta(seconds=s),
                    "device": "1F1", "index": None, "pool": None} for s, v in ((-30, 90_000), (330, 40))]
        restart = ra.event(ra.uptime_resets(samples, {}, {"1F1": "ios"})[0][0], {v: k for k, v in devices.items()})
        plain = builder.assemble(list(events), [], as_of, {}, None, None, topology)[0]
        joined = builder.assemble(events + [restart], [], as_of, {}, None, None, topology)[0]
        self.assertEqual([i["incident_id"] for i in joined], [i["incident_id"] for i in plain])
        self.assertNotIn("device_restart", [i["kind"] for i in joined])

    def test_notify_title_for_snmp_only_restart(self):
        samples = uptime("WAN1", [(-1, 900_000), (2, 90)])
        restart = ra.event(ra.uptime_resets(samples, {}, OSES)[0][0], {v: k for k, v in DEVICES.items()})
        incident = builder.assemble([restart], [], T0 + timedelta(minutes=5), {}, None, None, None)[0][0]
        self.assertEqual(notify.KIND_LABEL[incident["kind"]], "장비 재부팅")
        self.assertTrue(all(e["message_code"] == "SNMP-5-UPTIME_RESET" for e in incident["evidence"]))
        row = {"incident_id": incident["incident_id"], "analysis_version": 1}
        title = notify.build_payload(row, incident, "detected", {}, True, T0)["embeds"][0]["title"]
        self.assertIn("장비 재부팅 — WAN1 (SNMP 가동시간 초기화만 확인)", title)

    def test_own_port_downs_at_boot_join_the_restart_incident(self):
        # WAN2 2026-11-23: SNMP boot estimate 06:27:26, then the device itself reported 5 unconnected ports down at 06:27:40
        topology = builder.load_topology(ROOT / "config/topology-links.csv")
        stamp = lambda s: (T0 + timedelta(seconds=s)).astimezone(timezone(timedelta(hours=9))).isoformat()

        def down(port, s):
            text = f"<187>49: *Nov 23 2026 {(T0 + timedelta(seconds=s)):%H:%M:%S} UTC: %LINK-3-UPDOWN: Interface {port}, changed state to down"
            return builder.classify({"source_ip": WAN1, "received_at": stamp(s), "device_time_text": "", "raw": text}, DEVICES)
        restart = ra.event(ra.uptime_resets(uptime("WAN1", [(-1, 900_000), (1, 34)]), {}, OSES)[0][0],
                           {v: k for k, v in DEVICES.items()})  # boot estimate T0 + 26 s
        ports = [down("Ethernet0/3", 39), down("Ethernet2/0", 40)]
        self.assertTrue(all(e and e["kind"] == "interface_link_failure" for e in ports))
        plain = builder.assemble(list(ports), [], T0 + timedelta(minutes=3), {}, None, None, topology)[0]
        self.assertEqual(len(plain), 2)  # without a restart they stay link incidents
        incidents = builder.assemble(ports + [restart], [], T0 + timedelta(minutes=3), {}, None, None, topology)[0]
        self.assertEqual([(i["kind"], i["status"]) for i in incidents], [("device_restart", "open")])
        boot = [t for t in incidents[0]["targets"] if t.get("boot_report")]
        self.assertEqual([(t["interface"], t["counts_for_status"]) for t in boot], [("Ethernet0/3", False), ("Ethernet2/0", False)])
        self.assertEqual(sum(e.get("association") == "port_state_at_boot" for e in incidents[0]["evidence"]), 2)
        self.assertIn("Ethernet0/3 — down (부팅 직후 장비가 보고", "\n".join(notify.target_lines(incidents[0])))
        payload = ai.build_payload(incidents[0], {}, {}, True)
        self.assertEqual(sum(log["association"] == "port_state_at_boot" for log in payload["logs"]), 2)
        closed = builder.assemble(ports + [restart], [], T0 + timedelta(minutes=20), {}, None, None, topology)[0]
        self.assertEqual(closed[0]["status"], "recovered")  # boot reports do not keep it open
        # a port that fails 10 minutes after the boot is a real incident again
        late = builder.assemble(ports + [restart, down("Ethernet1/3", 600)], [], T0 + timedelta(minutes=11), {}, None, None,
                                topology)[0]
        self.assertEqual(sorted(i["kind"] for i in late), ["device_restart", "interface_link_failure"])


if __name__ == "__main__":
    unittest.main()
