"""Synthetic tests: chain failures grouped into one incident using topology links.

The topology here is a self-contained fixture shaped like the Collapsed Core 2-Tier lab, so these
tests do not depend on the provisional config/topology-links.csv (which a teammate will replace).
NX-OS vPC / HSRP and IOS message shapes are unverified_format.
"""
import csv
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("incident_builder", ROOT / "scripts/incident_builder.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)

BASE = datetime(2026, 11, 17, 8, 0, 0, tzinfo=timezone.utc)
FIELDS = ["a_device", "a_if", "b_device", "b_if", "bundle", "vpc_id", "link_role", "source", "verified", "note"]
ACCESS = ["1F1", "1F2", "2F1", "2F2", "3F1", "3F2"]


def fixture_rows(rename=None, verified="false"):
    """Lab-shaped topology. `rename` maps device names to prove nothing is hardcoded."""
    n = (rename or {}).get
    name = lambda d: n(d, d)
    rows = []

    def r(a, ai, b, bi, bundle="", vpc="", role=""):
        rows.append(dict(a_device=name(a), a_if=ai, b_device=name(b), b_if=bi, bundle=bundle, vpc_id=vpc,
                         link_role=role, source="fixture", verified=verified, note=""))
    for i, dev in enumerate(ACCESS):
        port = 4 + 2 * i
        for k, (ai, cc) in enumerate([("e0/0", "CC1"), ("e0/1", "CC1"), ("e0/2", "CC2"), ("e0/3", "CC2")]):
            r(dev, ai, cc, f"E1/{port + k % 2}", f"Po{11 + i}", str(11 + i), "access_uplink")
    for a, b, po in [("CC1", "CC2", "Po1"), ("SRV1", "SRV2", "Po200")]:
        for p in (1, 2, 3):
            r(a, f"E1/{p}", b, f"E1/{p}", po, "", "vpc_peer_link")
        r(a, "unknown", b, "unknown", "", "", "vpc_peer_keepalive")
    for a, ai, b, bi in [("CC1", "E1/16", "SRV1", "E1/4"), ("CC1", "E1/17", "SRV2", "E1/4"),
                         ("CC2", "E1/16", "SRV1", "E1/5"), ("CC2", "E1/17", "SRV2", "E1/5")]:
        r(a, ai, b, bi, "Po20", "20", "dc_vpc")
    for a, ai, b, bi in [("ASAv11", "Gi0/2", "CC1", "E1/18"), ("ASAv12", "Gi0/2", "CC2", "E1/18"),
                         ("ASAv11", "Gi0/3", "CC2", "E1/19"), ("ASAv12", "Gi0/3", "CC1", "E1/19")]:
        r(a, ai, b, bi, "", "", "fw_core")
    return rows


def topology(rows=None):
    return builder.build_topology(rows if rows is not None else fixture_rows())


DEVICE_NAMES = ["CC1", "CC2", "SRV1", "SRV2", "ASAv11", "ASAv12", *ACCESS]
IP = {d: f"192.0.2.{i + 1}" for i, d in enumerate(DEVICE_NAMES)}
DEVICES = {ip: d for d, ip in IP.items()}


def at(device, raw, offset, nxos=True):
    stamp = BASE + timedelta(seconds=offset)
    row = {"source_ip": IP[device], "received_at": stamp.isoformat(), "raw": raw}
    if nxos:
        row["device_time_text"] = stamp.strftime("%Y %b %d %H:%M:%S UTC")
    return row


def nx_down(device, port, t):
    return at(device, f"%ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface {port} is down (Link failure)", t)


def nx_up(device, port, t):
    return at(device, f"%ETHPORT-5-IF_UP: Interface {port} is up in Layer2", t)


def nx_po_down(device, po, t):
    return at(device, f"%ETHPORT-5-IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface {po} is down (No operational members)", t)


def ios_down(device, port, t):
    return at(device, f"%LINK-3-UPDOWN: Interface {port}, changed state to down", t, nxos=False)


def run(rows, topo=None, devices=DEVICES):
    return builder.analyze(rows, devices, {}, None, None, topo if topo is not None else topology())


def bundle(incident, name):
    found = [b for b in incident["topology"]["bundles"] if b["bundle"] == name]
    assert len(found) == 1, incident["topology"]["bundles"]
    return found[0]


class TopologyChainTest(unittest.TestCase):
    def test_cc1_e1_4_single_down_is_redundancy_degraded(self):
        incidents = run([nx_down("CC1", "Ethernet1/4", 0)])[0]
        self.assertEqual(len(incidents), 1)
        incident = incidents[0]
        self.assertEqual(incident["kind"], "redundancy_degraded")
        topo = incident["topology"]
        self.assertEqual([(l["a_device"], l["a_if"], l["b_device"], l["b_if"], l["verified"]) for l in topo["links"]],
                         [("1F1", "e0/0", "CC1", "E1/4", False)])
        po11 = bundle(incident, "Po11")
        self.assertEqual((po11["vpc_id"], po11["members_total"], po11["members_down_peak"], po11["state_now"]),
                         ("11", 4, 1, "redundancy_degraded"))
        self.assertEqual(topo["device_failure_candidates"], [])
        self.assertTrue(topo["unverified_links_used"])

    def test_both_ends_of_same_link_are_one_incident(self):
        incidents = run([nx_down("CC1", "Ethernet1/4", 0), ios_down("1F1", "Ethernet0/0", 1)])[0]
        self.assertEqual(len(incidents), 1)
        topo = incidents[0]["topology"]
        self.assertEqual(len(topo["links"]), 1)
        self.assertEqual([(r["relation"], r["verified"]) for r in topo["relations"]], [("topology_same_link", False)])
        merged = [e for e in incidents[0]["evidence"] if e.get("topology_merged_from")]
        self.assertEqual([e["device"] for e in merged], ["1F1"])
        self.assertEqual(merged[0]["topology_relation"]["link_verified"], False)
        self.assertEqual(sorted(t["device"] for t in incidents[0]["targets"]), ["1F1", "CC1"])

    def test_1f1_all_four_uplinks_down(self):
        rows = [nx_down("CC1", "Ethernet1/4", 0), nx_down("CC1", "Ethernet1/5", 1),
                nx_down("CC2", "Ethernet1/4", 1), nx_down("CC2", "Ethernet1/5", 2),
                nx_po_down("CC1", "port-channel11", 2), nx_po_down("CC2", "port-channel11", 3)]
        incidents = run(rows)[0]
        self.assertEqual(len(incidents), 1)
        incident = incidents[0]
        po11 = bundle(incident, "Po11")
        self.assertEqual((po11["members_down_peak"], po11["members_total"], po11["peak_state"], po11["state_now"]),
                         (4, 4, "down", "down"))
        self.assertIn("port_channel_down", incident["topology"]["assessment"])
        candidates = incident["topology"]["device_failure_candidates"]
        self.assertEqual([(c["device"], c["links_down"], c["links_total"], c["confirmed"]) for c in candidates],
                         [("1F1", 4, 4, False)])
        self.assertEqual(candidates[0]["restart_evidence"], [])
        self.assertFalse(candidates[0]["device_reported_events"])
        self.assertEqual(incident["kind"], "device_failure_candidate")
        self.assertEqual(len(incident["merged_incident_ids"]), 5)

    def test_only_one_vpc_peer_side_down_is_not_bundle_failure(self):
        rows = [nx_down("CC1", "Ethernet1/4", 0), nx_down("CC1", "Ethernet1/5", 1),
                nx_po_down("CC1", "port-channel11", 2)]
        incident = run(rows)[0][0]
        po11 = bundle(incident, "Po11")
        self.assertEqual((po11["members_down_peak"], po11["peak_state"]), (2, "redundancy_degraded"))
        self.assertEqual(incident["kind"], "redundancy_degraded")
        self.assertEqual(incident["topology"]["device_failure_candidates"], [])

    def test_po1_peer_link_down(self):
        rows = [nx_down(d, f"Ethernet1/{p}", p) for d in ("CC1", "CC2") for p in (1, 2, 3)]
        rows += [nx_po_down("CC1", "port-channel1", 4), nx_po_down("CC2", "port-channel1", 4),
                 at("CC2", "%VPC-2-VPC_SUSP_ALL_VPC: Peer-link going down, suspending all vPCs on secondary", 5)]
        incidents, _, events, _ = run(rows)
        self.assertEqual(len(incidents), 1)
        incident = incidents[0]
        self.assertEqual(incident["kind"], "vpc_peer_link_down")
        po1 = bundle(incident, "Po1")
        self.assertEqual((po1["link_role"], po1["members_down_peak"], po1["members_total"], po1["peak_state"]),
                         ("vpc_peer_link", 3, 3, "down"))
        self.assertEqual(incident["topology"]["device_failure_candidates"], [])
        vpc_event = next(e for e in events if e["message_code"] == "VPC-2-VPC_SUSP_ALL_VPC")
        self.assertTrue(vpc_event["unverified_format"])
        self.assertIn(vpc_event["event_id"], {e["event_id"] for e in incident["evidence"]})
        # Ports recover; the unverified vPC message is evidence only and must not hold the incident open.
        rows += [nx_up(d, f"Ethernet1/{p}", 30 + p) for d in ("CC1", "CC2") for p in (1, 2, 3)]
        incident = run(rows)[0][0]
        self.assertEqual((incident["status"], bundle(incident, "Po1")["state_now"]), ("recovered", "recovered"))

    def test_vpc_message_alone_is_peer_link_incident(self):
        incident = run([at("CC2", "%VPC-2-VPC_SUSP_ALL_VPC: Peer-link going down, suspending all vPCs on secondary", 0)])[0][0]
        self.assertEqual(incident["kind"], "vpc_peer_link_down")
        self.assertEqual(bundle(incident, "Po1")["peak_state"], "members_not_observed")
        self.assertTrue(incident["evidence"][0]["unverified_format"])

    def test_cc1_total_down_is_device_candidate_only(self):
        rows = [ios_down(dev, port, 1) for dev in ACCESS for port in ("Ethernet0/0", "Ethernet0/1")]
        rows += [nx_down("CC2", f"Ethernet1/{p}", 0) for p in (1, 2, 3)]
        rows += [nx_po_down("CC2", "port-channel1", 1), nx_down("SRV1", "Ethernet1/4", 2), nx_down("SRV2", "Ethernet1/4", 2)]
        incidents = run(rows)[0]
        self.assertEqual(len(incidents), 1)
        incident = incidents[0]
        self.assertEqual(incident["kind"], "device_failure_candidate")
        candidates = incident["topology"]["device_failure_candidates"]
        self.assertEqual([(c["device"], c["links_down"], c["links_total"], c["confirmed"]) for c in candidates],
                         [("CC1", 17, 19, False)])
        self.assertIn("restart", candidates[0]["confirmation_required"])
        self.assertEqual(bundle(incident, "Po1")["peak_state"], "down")
        for po in ("Po11", "Po12", "Po13", "Po14", "Po15", "Po16", "Po20"):
            self.assertEqual(bundle(incident, po)["peak_state"], "redundancy_degraded", po)
        self.assertEqual(incident["topology"]["assessment"][0], "device_failure_candidate")

    def test_unrelated_3f2_failure_at_same_time_stays_separate(self):
        incidents = run([nx_down("CC1", "Ethernet1/4", 0), nx_down("CC2", "Ethernet1/15", 0),
                         nx_down("CC2", "Ethernet1/6", 0)])[0]
        self.assertEqual(len(incidents), 3)
        bundles = sorted(b["bundle"] for i in incidents for b in i["topology"]["bundles"])
        self.assertEqual(bundles, ["Po11", "Po12", "Po16"])
        self.assertTrue(all(i["topology"]["relations"] == [] for i in incidents))

    def test_same_bundle_far_apart_in_time_not_merged(self):
        incidents = run([nx_down("CC1", "Ethernet1/4", 0), nx_down("CC2", "Ethernet1/4", 600)])[0]
        self.assertEqual(len(incidents), 2)

    def test_partial_recovery_of_1f1_uplinks(self):
        down = [nx_down("CC1", "Ethernet1/4", 0), nx_down("CC1", "Ethernet1/5", 1),
                nx_down("CC2", "Ethernet1/4", 1), nx_down("CC2", "Ethernet1/5", 2)]
        partial = down + [nx_up("CC1", "Ethernet1/4", 30), nx_up("CC1", "Ethernet1/5", 31)]
        incident = run(partial)[0][0]
        po11 = bundle(incident, "Po11")
        self.assertEqual((incident["status"], po11["peak_state"], po11["state_now"], po11["members_down_now"]),
                         ("partial_recovery", "down", "redundancy_degraded", 2))
        self.assertEqual(incident["topology"]["device_failure_candidates"][0]["links_still_down"], 2)
        full = partial + [nx_up("CC2", "Ethernet1/4", 40), nx_up("CC2", "Ethernet1/5", 41)]
        incident = run(full)[0][0]
        self.assertEqual((incident["status"], bundle(incident, "Po11")["state_now"]), ("recovered", "recovered"))


class TopologyDataDrivenTest(unittest.TestCase):
    def test_renamed_topology_uses_same_logic(self):
        rename = {"CC1": "CORE-A", "1F1": "FLOOR1-A"}
        topo = topology(fixture_rows(rename))
        devices = {**DEVICES, IP["CC1"]: "CORE-A", IP["1F1"]: "FLOOR1-A"}
        incident = run([nx_down("CC1", "Ethernet1/4", 0)], topo, devices)[0][0]
        self.assertEqual((incident["device"], incident["kind"]), ("CORE-A", "redundancy_degraded"))
        self.assertEqual(incident["topology"]["links"][0]["a_device"], "FLOOR1-A")

    def test_verified_links_are_reported_as_verified(self):
        incident = run([nx_down("CC1", "Ethernet1/4", 0), ios_down("1F1", "Ethernet0/0", 1)],
                       topology(fixture_rows(verified="true")))[0][0]
        self.assertFalse(incident["topology"]["unverified_links_used"])
        self.assertTrue(incident["topology"]["relations"][0]["verified"])

    def test_without_topology_behaviour_is_unchanged(self):
        rows = [nx_down("CC1", "Ethernet1/4", 0), ios_down("1F1", "Ethernet0/0", 1)]
        incidents = builder.analyze(rows, DEVICES, {}, None, None, None)[0]
        self.assertEqual([(i["kind"], "topology" in i) for i in incidents],
                         [("interface_link_failure", False), ("interface_link_failure", False)])

    def test_repo_topology_file_loads(self):
        topo = builder.load_topology(ROOT / "config/topology-links.csv")
        self.assertGreater(len(topo["links"]), 0)

    def test_broken_topology_does_not_stop_builder(self):
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bad = tmp / "topology.csv"
            stream = io.StringIO()
            writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(fixture_rows() + [dict(fixture_rows()[0], b_device="CC2")])  # port reused
            bad.write_text(stream.getvalue())
            inventory = tmp / "inventory.csv"
            inventory.write_text("source_ip,device,environment,source_kind\n" +
                                 "".join(f"{ip},{d},synthetic,network\n" for ip, d in DEVICES.items()))
            (tmp / "n.csv").write_text("device,interface,vrf,process,neighbor,verified_at,source\n")
            source = tmp / "input.jsonl"
            source.write_text(json.dumps(nx_down("CC1", "Ethernet1/4", 0)) + "\n")
            done = subprocess.run([sys.executable, spec.origin, "--input", str(source), "--output", str(tmp / "out.jsonl"),
                                   "--inventory", str(inventory), "--neighbors", str(tmp / "n.csv"), "--topology", str(bad)],
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("topology_disabled", done.stdout)
            self.assertIn("incidents=1", done.stdout)


class HsrpTest(unittest.TestCase):
    def hsrp(self, change, t, device="CC1"):
        return at(device, f"%HSRP_ENGINE-5-GRPSTATECHANGE: Interface Vlan10 IPv4 Grp 1 state changed from {change}", t)

    def test_active_lost_then_restored(self):
        rows = [self.hsrp("Active to Speak reason peer", 0)]
        incident = run(rows)[0][0]
        self.assertEqual((incident["kind"], incident["status"]), ("hsrp_role_change", "open"))
        self.assertTrue(incident["evidence"][0]["unverified_format"])
        rows.append(self.hsrp("Standby to Active reason preempt", 40))
        incident = run(rows)[0][0]
        self.assertEqual(incident["status"], "recovered")
        self.assertEqual(incident["evidence"][-1]["association"], "hsrp_role_restored")

    def test_unexpected_takeover_is_incident_but_preempt_is_normal(self):
        incidents, _, events, _ = run([self.hsrp("Standby to Active reason Active timer expired", 0, "CC2")])
        self.assertEqual([i["kind"] for i in incidents], ["hsrp_role_change"])
        incidents, _, events, _ = run([self.hsrp("Standby to Active reason preempt", 0)])
        self.assertEqual((incidents, events[0]["state"]), ([], "observation"))


if __name__ == "__main__":
    unittest.main()
