import importlib.util
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


spec = importlib.util.spec_from_file_location(
    "incident_builder", Path(__file__).resolve().parents[1] / "scripts/incident_builder.py"
)
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


def event(raw: str, second: int, source: str = "192.168.255.2") -> dict:
    return {
        "source_ip": source,
        "received_at": f"2026-11-17T17:00:{second:02d}+09:00",
        "device_time_text": f"2026 Nov 17 08:00:{second:02d} UTC",
        "raw": raw,
    }


def lifecycle_rows():
    # Arrival order: the first OSPF neighbor is reported before the failed link.
    return [
        event("%OSPF-5-ADJCHANGE: Nbr 10.0.0.1 on Eth1/2 went DOWN, VRF lab", 11),
        {**event("%ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface Eth1/2 is down (Link failure)", 10),
         "received_at": "2026-11-17T17:00:12+09:00"},
        event("%OSPF-5-NBRSTATE: Process 1, Nbr 10.0.0.2 on Eth1/2 from FULL to DOWN, VRF lab", 12),
        event("%ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface Eth1/2 is down (Link failure)", 13),
        event("%ETHPORT-5-IF_UP: Interface Eth1/2 is up in Layer3", 20),
        event("%OSPF-5-ADJCHANGE: Nbr 10.0.0.1 on Eth1/2 went UP, VRF lab", 21),
        event("%OSPF-5-ADJCHANGE: Nbr 10.0.0.2 on Eth1/2 went UP, VRF lab", 22),
        event("%ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface Eth1/2 is down (Link failure)", 25),
    ]


NEIGHBORS = (
    "device,interface,vrf,process,neighbor,verified_at,source\n"
    "n9k-1,Ethernet1/2,lab,1,10.0.0.1,2026-11-17,synthetic\n"
    "n9k-1,Ethernet1/2,lab,1,10.0.0.2,2026-11-17,synthetic\n"
)


class IncidentBuilderTest(unittest.TestCase):
    def test_only_explicit_same_device_interface_neighbors_join(self):
        rows = [
            event("%ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface Ethernet1/2 is down (Link failure)", 10),
            event("%OSPF-5-ADJCHANGE: Nbr 10.0.0.1 on Eth1/2 went DOWN", 11),
            event("%OSPF-5-NBRSTATE: Process 1, Nbr 10.0.0.2 on Ethernet1/2 from FULL to DOWN, Dead timer", 12),
            event("%OSPF-5-ADJCHANGE: Nbr 10.0.0.3 on Ethernet1/3 went DOWN", 11),
            event("%OSPF-5-ADJCHANGE: Nbr 10.0.0.4 on Ethernet1/2 went DOWN", 11, "192.168.255.3"),
            event("%ETHPORT-5-IF_DOWN_ADMIN_DOWN: Interface Ethernet1/4 is down (Administratively down)", 10),
            event("%ETHPORT-5-IF_DOWN_CFG_CHANGE: Interface Ethernet1/5 is down(Config change)", 10),
        ]
        devices = {"192.168.255.2": "n9k-1", "192.168.255.3": "n9k-2"}
        incidents = builder.build(rows, devices)
        self.assertEqual(len(incidents), 3)
        linked = next(item for item in incidents if item["kind"] == "interface_link_failure")
        self.assertEqual(linked["interface"], "Ethernet1/2")
        self.assertEqual({e["neighbor"] for e in linked["evidence"] if e["neighbor"]}, {"10.0.0.1", "10.0.0.2"})
        standalone = [item for item in incidents if item["kind"] == "ospf_neighbor_down"]
        self.assertEqual({item["neighbor"] for item in standalone}, {"10.0.0.3", "10.0.0.4"})
        self.assertEqual(builder.build(rows, devices), incidents)

    def test_other_domains_and_matching_recoveries(self):
        rows = [
            event("%BGP-5-ADJCHANGE: neighbor 10.0.0.9 Down Hold Timer Expired", 10),
            event("%BGP-5-ADJCHANGE: neighbor 10.0.0.9 Up", 20),
            event("%STP-2-ROOTGUARD_BLOCK: Root guard blocking port Ethernet1/3 on VLAN0010.", 11),
            event("%STP-2-ROOTGUARD_UNBLOCK: Root guard unblocking port Ethernet1/3 on VLAN0010.", 21),
            event("%PLATFORM-2-MEMORY_ALERT: Memory Status Alert : CRITICAL. Usage 95% of Available Memory", 12),
            event("%PLATFORM-2-MEMORY_ALERT_RECOVERED: Memory Status Alert : CRITICAL ALERT RECOVERED", 22),
            event("%ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface Ethernet1/4 is down (Link failure)", 13),
            event("%ETHPORT-5-IF_UP: Interface Ethernet1/4 is up in Layer3", 23),
            event("%OSPF-5-ADJCHANGE: Nbr 10.0.0.5 on Eth1/5 went DOWN", 14),
            event("%OSPF-5-ADJCHANGE: Nbr 10.0.0.5 on Eth1/5 went UP", 24),
        ]
        incidents = builder.build(rows, {"192.168.255.2": "n9k-1"})
        self.assertEqual(len(incidents), 5)
        self.assertEqual({i["kind"] for i in incidents}, {
            "bgp_neighbor_down", "stp_rootguard_block", "system_memory_alert",
            "interface_link_failure", "ospf_neighbor_down",
        })
        for incident in incidents:
            self.assertEqual([e["state"] for e in incident["evidence"]], ["active", "recovered"])
            self.assertTrue(all("severity" in e and "received_at" in e for e in incident["evidence"]))

    def test_unrelated_or_unsupported_messages_do_not_create_incidents(self):
        rows = [
            event("%STP-4-HELLOTIME_CONFIG_CHANGE: Hello time change to 2 seconds for instance 1", 1),
            event("%STP-5-TOPOLOGY_CHANGE: Topology change on VLAN 10", 2),
            event("%PLATFORM-2-CPU_ALERT: CPU usage is high", 3),
            event("%ETHPORT-5-IF_UP: Interface Ethernet1/4 is up in Layer3", 4),
            event("%BGP-5-ADJCHANGE: neighbor 10.0.0.9 Up", 5),
            event("%STP-2-ROOTGUARD_BLOCK: Root guard blocking port Ethernet1/3 on VLAN0010.", 6, "192.168.255.99"),
        ]
        self.assertEqual(builder.build(rows, {"192.168.255.2": "n9k-1"}), [])

    def test_recovery_needs_same_entity_and_device(self):
        rows = [
            event("%BGP-5-ADJCHANGE: neighbor 10.0.0.9 Down Hold Timer Expired", 10),
            event("%BGP-5-ADJCHANGE: neighbor 10.0.0.8 Up", 11),
            event("%BGP-5-ADJCHANGE: neighbor 10.0.0.9 Up", 12, "192.168.255.3"),
            event("%STP-2-ROOTGUARD_BLOCK: Root guard blocking port Ethernet1/3 on VLAN0010.", 13),
            event("%STP-2-ROOTGUARD_UNBLOCK: Root guard unblocking port Ethernet1/3 on VLAN0020.", 14),
        ]
        incidents = builder.build(rows, {"192.168.255.2": "n9k-1", "192.168.255.3": "n9k-2"})
        self.assertEqual(len(incidents), 2)
        self.assertTrue(all(len(i["evidence"]) == 1 for i in incidents))


    def test_cli_replay_and_lifecycle(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assert_lifecycle_cli(Path(temp))

    def assert_lifecycle_cli(self, folder):
        input_path, output, neighbors = [folder / name for name in ("input.jsonl", "result.jsonl", "neighbors.csv")]
        neighbors.write_text(NEIGHBORS)
        input_path.write_text("")
        # own inventory: the production inventory.csv changes as real devices are added (2026-11-21: .2 became WAN2)
        inventory = folder / "inventory.csv"
        inventory.write_text("source_ip,device,environment,source_kind,notes,os,eem_mode,role,diag_format\n"
                             "192.168.255.2,n9k-1,virtual,network,,nxos,marker,core,v1_compact\n")
        command = [sys.executable, spec.origin, "--input", str(input_path), "--output", str(output),
                   "--neighbors", str(neighbors), "--inventory", str(inventory)]

        def run(rows):
            with input_path.open("a") as stream:
                for row in rows:
                    stream.write(json.dumps(row) + "\n")
            result = subprocess.check_output(command, text=True)
            return result, [json.loads(line) for line in output.read_text().splitlines()]

        rows = lifecycle_rows()
        _, early = run(rows[:1])
        first_id = early[0]["incident_id"]
        _, partial = run(rows[1:6])
        self.assertEqual((len(partial), partial[0]["status"]), (1, "partial_recovery"))
        # 2026-11-19: the id is the earliest event (link down at :10), not the first arrival (OSPF at :11).
        link_root = min((e for e in partial[0]["evidence"] if e["kind"] == "interface_link_failure"),
                        key=lambda e: (e["time"], e["event_id"]))
        self.assertEqual(partial[0]["incident_id"], link_root["event_id"])
        self.assertIn(first_id, {e["event_id"] for e in partial[0]["evidence"]})  # old id is now evidence
        self.assertEqual(len(partial[0]["evidence"]), 6)
        (folder / "partial.json").write_text(json.dumps(partial, indent=2))
        link = next(t for t in partial[0]["targets"] if t["kind"] == "interface_link_failure")
        self.assertEqual(link["down_observations"], 2)
        late = event(f"%EEM_ACTION-5-NOTIF: NMSDIAG {first_id}", 40)
        late["received_at"] = "2026-11-17T17:15:40+09:00"
        # A recovery outside the original 120-second relation window still counts.
        rows[6]["received_at"] = "2026-11-17T17:04:22+09:00"
        rows[6]["device_time_text"] = "2026 Nov 17 08:04:22 UTC"
        rows[7]["received_at"] = "2026-11-17T17:04:25+09:00"
        rows[7]["device_time_text"] = "2026 Nov 17 08:04:25 UTC"
        _, final = run(rows[6:] + [late])
        self.assertEqual([x["status"] for x in final], ["recovered", "open"])
        self.assertEqual(len(final[0]["evidence"]), 8)
        self.assertEqual(sum(len(t["recovery_event_ids"]) for t in final[0]["targets"]), 3)
        self.assertIn("explicit_eem_event_reference", {e["association"] for e in final[0]["evidence"]})
        snapshot = output.read_bytes()
        log, replay = run([])
        self.assertIn("new_records=0", log)
        self.assertEqual(final, replay)
        self.assertEqual(snapshot, output.read_bytes())
        # Simulate rewinding the persisted cursor to force a read of the same offsets.
        with sqlite3.connect(output.with_suffix(".sqlite")) as db:
            db.execute("UPDATE cursors SET offset=0, anchor=X''")
        self.assertIn("new_records=0", run([])[0])
        self.assertEqual(snapshot, output.read_bytes())
        return final

    def test_port_channel_and_normal_hsrp_observation(self):
        rows = [
            event("%ETH_PORT_CHANNEL-5-PORT_DOWN: port-channel10: Ethernet1/2 is down", 10),
            event("%HSRP_ENGINE-5-GRPSTATECHANGE: Interface Vlan10 IPv4 Grp 1 state changed from Standby to Active reason preempt", 10),
            event("%ETHPORT-5-IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel10 is down (No operational members)", 11),
            event("%ETHPORT-5-IF_UP: Interface Po10 is up in Layer2", 12),
            event("%VRRP-5-STATECHANGE: transition to Master", 10),
        ]
        incidents, unknown, events = builder.evaluate(rows, {"192.168.255.2": "n9k-1"}, {})
        self.assertEqual([(i["kind"], i["status"]) for i in incidents], [("port_channel_down", "recovered")])
        self.assertEqual({e["kind"] for e in events if e["state"] == "observation"}, {"port_channel_member", "hsrp_role_change"})
        self.assertEqual(unknown[0]["message_code"], "VRRP-5-STATECHANGE")

    def test_wrong_vrf_yields_candidate_without_merge(self):
        rows = lifecycle_rows()[:2]
        with tempfile.TemporaryDirectory() as temp:
            mapping = Path(temp) / "neighbors.csv"
            mapping.write_text(NEIGHBORS.replace(",lab,", ",other,"))
            incidents = builder.build(rows, {"192.168.255.2": "n9k-1"}, builder.neighbor_inventory(mapping))
        self.assertEqual(len(incidents), 2)
        self.assertEqual(incidents[1]["association_candidates"], [incidents[0]["incident_id"]])


if __name__ == "__main__":
    unittest.main()
