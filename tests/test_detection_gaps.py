"""Failures the builder missed on the lab (2026-11-21): IOS LACP member suspended (real PNET lines), err-disable
(IOS / NX-OS) and vPC peer keep-alive loss (unverified_format until captured)."""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("incident_builder", ROOT / "scripts/incident_builder.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)

ACCESS, CORE = "192.168.255.101", "192.168.255.21"
DEVICES = {ACCESS: "1F1", CORE: "CC1"}


def row(source, raw, second, minute=6):
    return {"source_ip": source, "received_at": f"2026-11-21T15:{minute:02d}:{second:02d}.769575+09:00",
            "device_time_text": "", "raw": raw}


# Real lines from 1F1 on 2026-11-21 15:06 (CC side had no Po11, so LACP never answered).
REAL_SUSPENDED = [
    row(ACCESS, "<189>221: *Nov 21 2026 06:06:57 UTC: %EC-5-L3DONTBNDL2: Et0/2 suspended: LACP currently not enabled on the remote port.", 58),
    row(ACCESS, "<189>222: *Nov 21 2026 06:06:57 UTC: %EC-5-L3DONTBNDL2: Et0/3 suspended: LACP currently not enabled on the remote port.", 58),
    row(ACCESS, "<189>223: *Nov 21 2026 06:06:57 UTC: %EC-5-L3DONTBNDL2: Et0/1 suspended: LACP currently not enabled on the remote port.", 58),
    row(ACCESS, "<189>224: *Nov 21 2026 06:06:58 UTC: %LINEPROTO-5-UPDOWN: Line protocol on Interface Ethernet0/2, changed state to down", 58),
]


class DetectionGapsTest(unittest.TestCase):
    def test_real_lacp_suspended_lines_are_link_failures(self):
        events = [builder.classify(r, DEVICES) for r in REAL_SUSPENDED[:3]]
        self.assertEqual([(e["kind"], e["state"], e["interface"]) for e in events],
                         [("interface_link_failure", "active", f"Ethernet0/{n}") for n in (2, 3, 1)])
        self.assertTrue(all(e["bundle_suspended"] == "LACP currently not enabled on the remote port" for e in events))
        self.assertTrue(all("unverified_format" not in e for e in events))  # L3DONTBNDL2 is a captured PNET shape

    def test_real_lines_make_one_bundle_incident_and_bundle_join_recovers(self):
        topology = builder.load_topology(ROOT / "config/topology-links.csv")  # 1F1 e0/0~0/3 = Po11 (draft)
        analyze = lambda rows: builder.analyze(rows, DEVICES, {}, None, None, topology)[0]
        incidents = analyze(REAL_SUSPENDED)
        self.assertEqual(len(incidents), 1)  # grouped by the Po11 bundle, not one per member
        self.assertEqual(incidents[0]["status"], "open")
        self.assertEqual({e["interface"] for e in incidents[0]["evidence"] if e["kind"] == "interface_link_failure"},
                         {"Ethernet0/1", "Ethernet0/2", "Ethernet0/3"})
        joined = [row(ACCESS, f"<189>23{n}: Nov 21 2026 06:20:00 UTC: %EC-5-BUNDLE: Interface Et0/{n} joined port-channel Po11", 10 + n, 20)
                  for n in (1, 2, 3)]
        self.assertEqual([i["status"] for i in analyze(REAL_SUSPENDED + joined)], ["recovered"])

    def test_admin_shutdown_is_still_not_a_failure(self):
        admin = row(ACCESS, "<189>220: *Nov 21 2026 06:06:51 UTC: %LINK-5-CHANGED: Interface Ethernet0/0, changed state to administratively down", 52)
        event = builder.classify(admin, DEVICES)  # 2026-11-23: config work context, never a failure
        self.assertEqual((event["kind"], event["state"]), ("config_change", "observation"))
        self.assertEqual(builder.build([admin], DEVICES), [])

    def test_err_disable_ios_and_nxos(self):
        ios = builder.classify(row(ACCESS, "<188>231: Nov 21 2026 06:07:00 UTC: %PM-4-ERR_DISABLE: bpduguard error detected on Et0/1, putting Et0/1 in err-disable state", 1), DEVICES)
        nxos = builder.classify(row(CORE, "<186>: 2026 Nov 21 06:07:00 UTC: %ETHPORT-2-IF_DOWN_ERROR_DISABLED: Interface Ethernet1/4 is down (Error disabled. Reason:BPDUGuard)", 1), DEVICES)
        self.assertEqual((ios["kind"], ios["state"], ios["interface"], ios["err_disabled"]),
                         ("interface_link_failure", "active", "Ethernet0/1", "bpduguard"))
        self.assertEqual((nxos["kind"], nxos["interface"], nxos["err_disabled"]), ("interface_link_failure", "Ethernet1/4", "BPDUGuard"))
        self.assertTrue(ios["unverified_format"] and nxos["unverified_format"])

    def test_vpc_keepalive_down_and_back(self):
        lost = row(CORE, "<186>: 2026 Nov 21 06:07:00 UTC: %VPC-2-PEER_KEEP_ALIVE_RECV_FAIL: In domain 10, VPC peer keep-alive receive has failed", 1)
        back = row(CORE, "<186>: 2026 Nov 21 06:09:00 UTC: %VPC-2-PEER_KEEP_ALIVE_RECV_SUCCESS: In domain 10, vPC peer keep-alive receive is successful", 1, 9)
        event = builder.classify(lost, DEVICES)
        self.assertEqual((event["kind"], event["state"], event["scope"], event["vpc_domain"]),
                         ("vpc_keepalive_down", "active", "vpc-keepalive:10", "10"))
        self.assertNotEqual(event["kind"], "vpc_peer_link_down")  # keep-alive is not the peer-link
        self.assertEqual([i["status"] for i in builder.build([lost], DEVICES)], ["open"])
        self.assertEqual([i["status"] for i in builder.build([lost, back], DEVICES)], ["recovered"])

    def test_keepalive_only_is_not_a_peer_link_failure_with_topology(self):
        # 2026-11-26 real CC lines: keep-alive failed while Po1 stayed up; it was reported as "vPC Peer-link 장애"
        topology = builder.load_topology(ROOT / "config/topology-links.csv")
        lost = row(CORE, "<186>: 2026 Nov 26 02:09:27 UTC: %VPC-2-PEER_KEEP_ALIVE_RECV_FAIL: In domain 10, VPC peer keep-alive receive has failed (message repeated 1 time)", 1)
        incident = builder.analyze([lost], DEVICES, {}, None, None, topology)[0][0]
        self.assertEqual(incident["kind"], "vpc_keepalive_down")
        self.assertNotIn("vpc_peer_link_down", (incident.get("topology") or {}).get("assessment", []))

    def test_alive_candidate_is_not_called_a_device_failure_in_discord(self):
        # 1F1 itself logged all four uplinks suspended -> it is alive and cut off, not a failed device
        topology = builder.load_topology(ROOT / "config/topology-links.csv")
        admin_down = row(ACCESS, "<189>228: *Nov 21 2026 06:08:15 UTC: %EC-5-L3DONTBNDL2: Et0/0 suspended: LACP currently not enabled on the remote port.", 59)
        incident = builder.analyze(REAL_SUSPENDED + [admin_down], DEVICES, {}, None, None, topology)[0][0]
        self.assertEqual(incident["kind"], "device_failure_candidate")
        self.assertTrue(incident["topology"]["device_failure_candidates"][0]["device_reported_events"])
        notify_spec = importlib.util.spec_from_file_location("notify_discord", ROOT / "scripts/notify_discord.py")
        notify = importlib.util.module_from_spec(notify_spec)
        notify_spec.loader.exec_module(notify)
        row_ = {"incident_id": incident["incident_id"], "analysis_version": 1, "ai_status": "pending"}
        embed = notify.build_payload(row_, incident, "detected", {}, False, builder.datetime.now(builder.timezone.utc))["embeds"][0]
        self.assertEqual(embed["title"], f"감지: {notify.ALIVE_ISOLATED} — 1F1")
        topo = next(f["value"] for f in embed["fields"] if f["name"] == "토폴로지")
        self.assertIn("장비가 직접 로그를 보냄(장비는 살아 있음)", topo)

    def test_labels_exist_for_the_new_kind(self):
        for name in ("notify_discord", "incident_summary"):
            source = (ROOT / f"scripts/{name}.py").read_text(encoding="utf-8")
            self.assertIn('"vpc_keepalive_down": "vPC Keepalive 장애"', source, name)


if __name__ == "__main__":
    unittest.main()
