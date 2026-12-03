"""Stage 2 detection expansion (2026-11-23): MAC flapping (L2 loop sign), quiet closure of point events (ASA
failover, MAC flapping have no recovery message), HSRP / vPC / MAC diagnostics attached to their incidents, and the
matching EEM applets (NX-OS markers, IOS MAC table entry, BGP prepared but off)."""
import importlib.util
import sqlite3
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder, state, notify, eem = (load(n) for n in ("incident_builder", "incident_state", "notify_discord", "eem_configs"))
CC1, ACCESS, ASA, WAN2 = "192.168.255.21", "192.168.255.101", "192.168.255.11", "192.168.255.2"
DEVICES = {CC1: "CC1", ACCESS: "1F1", ASA: "ASAv11", WAN2: "WAN2"}
MODES = {"CC1": "marker", "1F1": "full", "ASAv11": "none"}
FORMATS = {"CC1": "v1_compact", "1F1": "v1"}


def row(source, message, minute, second=0):
    prefix = "<188>: 2026 Nov 23 01:00:00 UTC: " if source == CC1 else "<188>1: Nov 23 2026 01:00:00 UTC: "
    return {"source_ip": source, "received_at": f"2026-11-23T10:{minute:02d}:{second:02d}+09:00", "device_time_text": "",
            "raw": prefix + message}


def flap(mac, minute, second=0):
    return row(ACCESS, f"%SW_MATM-4-MACFLAP_NOTIF: Host {mac} in vlan 10 is flapping between port Et0/1 and port Et0/2", minute, second)


def analyze(rows):
    return builder.analyze(rows, DEVICES, {}, MODES, FORMATS, None)


class Stage2Test(unittest.TestCase):
    def test_mac_flapping_is_one_incident_per_device_and_vlan(self):
        incidents = analyze([flap("0050.7966.6800", 0), flap("0050.7966.6801", 0, 5), flap("0050.7966.6800", 1)])[0]
        self.assertEqual(len(incidents), 1)
        incident = incidents[0]
        self.assertEqual((incident["kind"], incident["device"], incident["status"]), ("mac_flapping", "1F1", "open"))
        self.assertEqual(incident["evidence"][0]["flap_ports"], ["Ethernet0/1", "Ethernet0/2"])
        self.assertTrue(incident["evidence"][0]["unverified_format"])

    def test_nxos_mac_move_shape(self):
        event = builder.classify(row(CC1, "%L2FM-4-L2FM_MAC_MOVE: Mac 0050.7966.6800 in vlan 20 has moved from Eth1/4 to Eth1/5", 0), DEVICES)
        self.assertEqual((event["kind"], event["scope"], event["flap_ports"]), ("mac_flapping", "Vlan20", ["Ethernet1/4", "Ethernet1/5"]))

    def test_point_incident_closes_after_quiet_period(self):
        later = row(CC1, "%VSHD-5-VSHD_SYSLOG_CONFIG_I: Configured from vty by admin on console0", 16)  # any newer record
        early = row(CC1, "%VSHD-5-VSHD_SYSLOG_CONFIG_I: Configured from vty by admin on console0", 14)
        self.assertEqual(analyze([flap("0050.7966.6800", 0), early])[0][0]["status"], "open")  # 14 min quiet
        closed = analyze([flap("0050.7966.6800", 0), later])[0][0]
        self.assertEqual(closed["status"], "recovered")
        self.assertEqual((closed["closed_by"]["reason"], closed["closed_by"]["quiet_sec"]), ("quiet_period", 900))
        db = sqlite3.connect(":memory:")
        state.ensure_schema(db)
        state.reconcile(db, [closed], datetime(2026, 11, 23, 1, 20, tzinfo=timezone.utc))
        embed = notify.build_payload(state.rows(db)[0], closed, "recovered", {}, False, datetime.now(timezone.utc))["embeds"][0]
        self.assertIn("15분간 새 로그가 없어 자동 종료", embed["description"])

    def test_asa_failover_closes_but_links_never_do(self):
        failover = row(ASA, "%ASA-1-104001: (Primary) Switching to ACTIVE - Other unit wants me Active.", 0)
        later = row(CC1, "%VSHD-5-VSHD_SYSLOG_CONFIG_I: Configured from vty by admin on console0", 30)
        self.assertEqual(analyze([failover, later])[0][0]["status"], "recovered")
        link = row(CC1, "%ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface Ethernet1/4 is down (Link failure)", 0)
        incident = analyze([link, later])[0][0]
        self.assertEqual(incident["status"], "open")  # link failures need a real recovery log
        self.assertNotIn("closed_by", incident)

    def test_hsrp_vpc_mac_markers_attach(self):
        hsrp = row(CC1, "%HSRP_ENGINE-5-GRPSTATECHANGE: Interface Vlan10 IPv4 Grp 1 state changed from Active to Speak reason peer", 0)
        vpc = row(CC1, "%VPC-2-PEER_KEEP_ALIVE_RECV_FAIL: In domain 10, VPC peer keep-alive receive has failed", 0, 5)
        markers = [row(CC1, f"%EEM_ACTION-5-NOTIF: {msg}", 0, 7) for msg in ("NMSDIAGV1HSRP", "NMSDIAGV1VPC")]
        incidents, _, _, diagnostics = analyze([hsrp, vpc] + markers)
        attached = {i["kind"]: [d["trig"] for d in i["diagnostics"]["items"]] for i in incidents}
        self.assertEqual(attached, {"hsrp_role_change": ["HSRP"], "vpc_keepalive_down": ["VPC"]})
        self.assertEqual({d["disposition"] for d in diagnostics}, {"attached"})

    def test_ios_mac_diag_attaches_with_the_table_entry(self):
        diag = row(ACCESS, "%HA_EM-5-LOG: NMS-MAC-FLAP: NMSDIAG v1 trig=MAC out=  10    0050.7966.6800    DYNAMIC     Et0/2", 0, 3)
        incident = analyze([flap("0050.7966.6800", 0), diag])[0][0]
        self.assertEqual([(i["trig"], i["if"]) for i in incident["diagnostics"]["items"]], [("MAC", None)])
        self.assertIn("DYNAMIC", incident["diagnostics"]["items"][0]["out"])

    def test_applets_by_role_and_server_parsing(self):
        for _, applet, _, _ in eem.NXOS_MARKERS:
            self.assertEqual(builder.parse_nmsdiag(applet[2])["diag_format"], "v1_compact", applet[0])
        mac = builder.parse_nmsdiag(eem.IOS_MAC[2].replace("$_cli_result", "x"))
        self.assertEqual((mac["trig"], mac["diag_if"]), ("MAC", None))
        self.assertEqual(builder.parse_nmsdiag(eem.IOS_BGP[2].replace("$_cli_result", "x"))["trig"], "BGP")
        # 2026-11-25 VRF design: no OSPF (static routes CC <-> ASA); HSRP marker for losing and taking Active
        self.assertEqual([a[0] for a, _, _ in eem.nxos_markers("core")], ["NMS-HSRP-CHANGE", "NMS-VPC-DOWN", "NMS-MAC-MOVE"])
        self.assertEqual([a[0] for a, _, _ in eem.nxos_markers("server-sw")], ["NMS-VPC-DOWN", "NMS-MAC-MOVE"])
        self.assertEqual([a[0] for a, _ in eem.ios_applets("access")], ["NMS-LINK-DOWN", "NMS-LINK-FLAP", "NMS-LACP-SUSP", "NMS-MAC-FLAP"])
        # WAN: eBGP to ISP1/ISP2 and HSRP Vlan201/202 seen on WAN2 (2026-11-23 reload); no OSPF seen anywhere
        self.assertEqual([a[0] for a, _ in eem.ios_applets("wan")], ["NMS-LINK-DOWN", "NMS-LINK-FLAP", "NMS-LACP-SUSP", "NMS-BGP-DOWN", "NMS-HSRP-CHANGE"])
        hsrp = builder.parse_nmsdiag(eem.IOS_HSRP[2].replace("$ifname", "Vlan201").replace("$_cli_result", "x"))
        self.assertEqual((hsrp["trig"], hsrp["diag_if"]), ("HSRP", "Vlan201"))
        text = (ROOT / "docs/device-configs/EEM_CONFIGS.md").read_text(encoding="utf-8")
        devices = text.split("## 장비별 설정")[1]
        self.assertNotIn("NMS-OSPF-DOWN", devices)
        self.assertIn("## VRF 구성에서 예상 장애와 진단", text)
        self.assertNotIn("## 선택: BGP 이웃 Down (꺼 둠)", text)

    def test_ios_hsrp_state_change_real_shape(self):
        # real WAN2 lines (2026-11-23 reload): "%HSRP-5-STATECHANGE: Vlan201 Grp 201 state Speak -> Standby"
        seen = row(WAN2, "<189>67: *Nov 23 2026 06:28:06 UTC: %HSRP-5-STATECHANGE: Vlan201 Grp 201 state Speak -> Standby", 0)
        lost = row(WAN2, "<189>70: *Nov 23 2026 06:40:00 UTC: %HSRP-5-STATECHANGE: Vlan201 Grp 201 state Active -> Speak", 0)
        took = row(WAN2, "<189>71: *Nov 23 2026 06:40:00 UTC: %HSRP-5-STATECHANGE: Vlan202 Grp 202 state Standby -> Active", 0)
        events = [builder.classify(r, DEVICES) for r in (seen, lost, took)]
        self.assertEqual([(e["kind"], e["interface"], e["state"]) for e in events],
                         [("hsrp_role_change", "Vlan201", "observation"), ("hsrp_role_change", "Vlan201", "active"),
                          ("hsrp_role_change", "Vlan202", "observation")])  # IOS gives no preempt reason: taking Active is not an incident
        self.assertEqual((events[1]["previous_state"], events[1]["observed_state"], events[1]["scope"]), ("Active", "Speak", "Vlan201:201"))
        self.assertFalse(events[0].get("unverified_format"))
        diag = row(WAN2, "%HA_EM-5-LOG: NMS-HSRP-CHANGE: NMSDIAG v1 trig=HSRP if=Vlan201 out=Vlan201 201 P Speak", 0, 2)
        incidents, _, _, _ = builder.analyze([lost, diag], DEVICES, {}, {"WAN2": "full"}, {"WAN2": "v1"})
        self.assertEqual([(i["kind"], i["diagnostics"]["status"]) for i in incidents], [("hsrp_role_change", "received")])


if __name__ == "__main__":
    unittest.main()
