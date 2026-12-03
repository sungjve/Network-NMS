"""Stage 1 detection expansion (2026-11-23): config work near an incident, duplex mismatch (observation), device
restart evidence for candidates, IOS OSPF ADJCHANGE / SPANTREE shapes, and the new EEM applets (OSPF, LACP)."""
import importlib.util
import json
import sqlite3
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder, state, sim, notify, ai, eem = (load(n) for n in ("incident_builder", "incident_state", "simulate",
                                                          "notify_discord", "ai_analyze", "eem_configs"))
TOPOLOGY = builder.load_topology(ROOT / "config/topology-links.csv")
CC1, CC2, WAN1, ACCESS = "192.168.255.21", "192.168.255.22", "192.168.255.1", "192.168.255.101"
DEVICES = {CC1: "CC1", CC2: "CC2", WAN1: "WAN1", ACCESS: "1F1"}


def row(source, raw, stamp):
    return {"source_ip": source, "received_at": f"2026-11-21T{stamp}+09:00", "device_time_text": "", "raw": raw}


# Real lines: CC1/CC2 Po11 created on 2026-11-21 15:12 (config work, alerted as a Port-channel failure)
PO11_CREATED = [
    row(CC1, "<189>: 2026 Nov 21 06:12:11 UTC: %ETH_PORT_CHANNEL-5-CREATED: port-channel11 created", "15:12:12.744887"),
    row(CC1, "<189>: 2026 Nov 21 06:12:12 UTC: %ETHPORT-5-IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel11 is down (No operational members)", "15:12:13.756461"),
    row(CC1, "<189>: 2026 Nov 21 06:12:12 UTC: %ETHPORT-5-IF_DOWN_CFG_CHANGE: Interface Ethernet1/4 is down(Config change)", "15:12:13.756813"),
    row(CC2, "<189>: 2026 Nov 21 06:12:19 UTC: %ETH_PORT_CHANNEL-5-CREATED: port-channel11 created", "15:12:20.929866"),
    row(CC2, "<189>: 2026 Nov 21 06:12:20 UTC: %ETHPORT-5-IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel11 is down (No operational members)", "15:12:20.945286"),
]
DUPLEX = row(WAN1, "<188>412: *Nov 21 2026 05:55:19 UTC: %CDP-4-DUPLEX_MISMATCH: duplex mismatch discovered on Ethernet1/0 "
                   "(not half duplex), with ISP1 Ethernet1/0 (half duplex).", "14:55:20.000000")


def incident_row(incident):
    db = sqlite3.connect(":memory:")
    state.ensure_schema(db)
    state.reconcile(db, [incident], datetime(2026, 11, 21, 6, 30, tzinfo=timezone.utc))
    return state.rows(db)[0]


class Stage1Test(unittest.TestCase):
    def test_po_creation_is_marked_as_config_work(self):
        incidents = builder.analyze(PO11_CREATED, DEVICES, {}, None, None, TOPOLOGY)[0]
        self.assertEqual(len(incidents), 1)  # still alerted (a real failure could start the same way)
        activity = incidents[0]["config_activity"]
        self.assertEqual(activity["count"], 3)
        self.assertEqual([n["message_code"] for n in activity["nearest"]][:2],
                         ["ETHPORT-5-IF_DOWN_CFG_CHANGE", "ETH_PORT_CHANNEL-5-CREATED"])
        warnings = notify.warnings_text(incidents[0])
        self.assertIn("설정 작업과 시간이 겹침 — CC1 IF_DOWN_CFG_CHANGE 로그가 장애 같은 시각 외 2건", warnings)
        payload = ai.build_payload(incidents[0], {}, {}, False)
        context = [log for log in payload["logs"] if log["state"] == "context"]
        self.assertTrue(any("port-channel11 created" in log["raw"] for log in context))

    def test_config_far_away_is_not_attached(self):
        late = row(CC1, "<189>: 2026 Nov 21 06:44:31 UTC: %VSHD-5-VSHD_SYSLOG_CONFIG_I: Configured from vty by admin on console0", "15:44:32.466702")
        incidents = builder.analyze(PO11_CREATED[1:2] + [late], DEVICES, {}, None, None, TOPOLOGY)[0]
        self.assertNotIn("config_activity", incidents[0])

    def test_duplex_mismatch_is_a_config_warning(self):
        lines = [DUPLEX, {**DUPLEX, "received_at": "2026-11-21T14:56:20+09:00"}]
        incidents, unclassified, events, _ = builder.analyze(lines, DEVICES, {}, None, None, TOPOLOGY)
        self.assertEqual((incidents, events), ([], []))  # repeats every minute: no event per line
        self.assertEqual([(u["message_code"], u["reason"], u["count"]) for u in unclassified],
                         [("CDP-4-DUPLEX_MISMATCH", "config_warning", 2)])

    def test_config_work_changes_the_hash_only_when_present(self):
        incident = builder.analyze(PO11_CREATED, DEVICES, {}, None, None, TOPOLOGY)[0][0]
        plain = {k: v for k, v in incident.items() if k != "config_activity"}
        self.assertNotEqual(state.analysis_hash(incident, "none"), state.analysis_hash(plain, "none"))
        self.assertNotIn("config_work", state.analysis_core(plain))

    def test_restart_log_confirms_the_device_candidate(self):
        inventory = sim.load_inventory(ROOT / "config/inventory.synthetic.csv")
        base = sim.parse_base_time("2026-11-17T08:00:00Z")
        scenario = {"name": "t", "expect": {"incidents": 0}, "events": [
            {"at": 0, "device_down": {"device": "1F1"}},
            {"at": 290, "device_up": {"device": "1F1"}},  # a down device sends nothing; the restart log comes on the way up
            {"at": 300, "raw": {"device": "1F1", "message": "%SYS-5-RESTART: System restarted --"}}]}
        rows = sim.generate(scenario, inventory, TOPOLOGY, base)
        devices = builder.inventory(ROOT / "config/inventory.synthetic.csv")
        before = builder.analyze([r for r in rows if "RESTART" not in r["raw"]], devices, {}, None, None, TOPOLOGY)[0][0]
        after = builder.analyze(rows, devices, {}, None, None, TOPOLOGY)[0][0]
        self.assertFalse(before["topology"]["device_failure_candidates"][0]["confirmed"])
        candidate = after["topology"]["device_failure_candidates"][0]
        self.assertTrue(candidate["confirmed"])
        self.assertEqual(candidate["restart_evidence"][0]["message_code"], "SYS-5-RESTART")
        self.assertNotIn("confirmation_required", candidate)
        embed = notify.build_payload(incident_row(after), after, "detected", {}, True, datetime.now(timezone.utc))["embeds"][0]
        self.assertEqual(embed["title"], "[SYNTHETIC] 감지: 장비 장애 후보 — 1F1 (재부팅 확인)")
        payload = ai.build_payload(after, {}, {}, True)
        self.assertTrue(ai.direct_evidence(payload))  # restart line reaches the AI as direct evidence

    def test_ios_ospf_and_spantree_shapes(self):
        ospf = builder.classify(row(WAN1, "<189>5: Nov 23 2026 01:00:00 UTC: %OSPF-5-ADJCHANGE: Process 10, Nbr 10.254.0.2 on "
                                          "Ethernet0/0 from FULL to DOWN, Neighbor Down: Interface down or detached", "10:00:00"), DEVICES)
        self.assertEqual((ospf["kind"], ospf["state"], ospf["interface"], ospf["neighbor"], ospf["unverified_format"]),
                         ("ospf_neighbor_down", "active", "Ethernet0/0", "10.254.0.2", True))
        nxos = builder.classify(row(CC1, "<189>: 2026 Nov 23 01:00:00 UTC: %OSPF-5-ADJCHANGE: ospf-1 [6012] Nbr 10.254.0.1 on "
                                         "Vlan10 went DOWN, VRF lab", "10:00:00"), DEVICES)
        self.assertEqual((nxos["interface"], nxos["vrf"]), ("Vlan10", "lab"))  # SVI (OSPF over SVI on the cores)
        self.assertNotIn("unverified_format", nxos)
        stp = builder.classify(row(ACCESS, "<186>7: Nov 23 2026 01:00:00 UTC: %SPANTREE-2-ROOTGUARD_BLOCK: Root guard blocking "
                                           "port Ethernet0/1 on VLAN0010.", "10:00:00"), DEVICES)
        self.assertEqual((stp["kind"], stp["state"], stp["unverified_format"]), ("stp_rootguard_block", "active", True))

    def test_new_eem_messages_reach_the_right_trigger(self):
        lacp = eem.IOS_LACP[2].replace("$ifname", "Et0/2").replace("$_cli_result", "Po11(SD) LACP Et0/2(s)")
        parsed = builder.parse_nmsdiag(lacp)
        self.assertEqual((parsed["trig"], parsed["diag_if"]), ("LINK", "Ethernet0/2"))
        ospf = builder.parse_nmsdiag(eem.IOS_OSPF[2].replace("$ifname", "Ethernet0/0").replace("$_cli_result", "x"))
        self.assertEqual((ospf["trig"], ospf["diag_if"]), ("OSPF", "Ethernet0/0"))
        self.assertEqual(builder.parse_nmsdiag(eem.NXOS_OSPF[2])["trig"], "OSPF")
        text = (ROOT / "docs/device-configs/EEM_CONFIGS.md").read_text(encoding="utf-8")
        wan = text.split("### WAN1 (")[1].split("\n### ")[0]
        access = text.split("### 1F1 (")[1].split("\n### ")[0]
        core = text.split("### CC1 (")[1].split("\n### ")[0]
        server = text.split("### SRV1 (")[1].split("\n### ")[0]
        self.assertTrue(all(a in wan for a in ("NMS-LINK-DOWN", "NMS-LACP-SUSP", "NMS-BGP-DOWN", "NMS-HSRP-CHANGE")))
        self.assertNotIn("NMS-OSPF-DOWN", wan)  # 2026-11-25: no OSPF in the VRF design
        self.assertIn("NMS-LACP-SUSP", access)
        self.assertNotIn("NMS-OSPF-DOWN", access)  # access switches are L2 only
        self.assertNotIn("msg NMSDIAGV1OSPF", core)
        self.assertIn("msg NMSDIAGV2HSRPGAIN", core)  # EEM v2 (2026-11-27): direction in the marker
        self.assertNotIn("OSPF", server)  # CC-SRV is an L2 trunk, no OSPF

    def test_lacp_diag_attaches_to_the_real_suspended_incident(self):
        real = [row(ACCESS, f"<189>22{n}: *Nov 21 2026 06:06:57 UTC: %EC-5-L3DONTBNDL2: Et0/{n} suspended: LACP currently not enabled on the remote port.", "15:06:58.769575")
                for n in (1, 2, 3)]
        diag = row(ACCESS, "<189>230: Nov 21 06:06:58.100: %HA_EM-5-LOG: NMS-LACP-SUSP: NMSDIAG v1 trig=LINK if=Et0/1 out=Po11(SD) LACP", "15:06:59.000000")
        incidents, _, _, diagnostics = builder.analyze(real + [diag], DEVICES, {}, {"1F1": "full"}, {"1F1": "v1"}, TOPOLOGY)
        self.assertEqual(len(incidents), 1)
        self.assertEqual([d["disposition"] for d in diagnostics], ["attached"])
        self.assertEqual(incidents[0]["diagnostics"]["items"][0]["if"], "Ethernet0/1")


if __name__ == "__main__":
    unittest.main()
