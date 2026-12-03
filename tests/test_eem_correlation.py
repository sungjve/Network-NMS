"""Stage 1 synthetic tests: EEM diagnostics <-> incident correlation.

Numbering follows docs/stage1-eem-correlation.md section 5.
"""
import importlib.util
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path


spec = importlib.util.spec_from_file_location(
    "incident_builder", Path(__file__).resolve().parents[1] / "scripts/incident_builder.py"
)
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)

BASE = datetime(2026, 11, 17, 8, 0, 0, tzinfo=timezone.utc)
DEVICES = {"192.168.255.2": "n9k-1", "192.168.255.3": "n9k-2"}
MODES = {"n9k-1": "marker", "n9k-2": "marker"}
LINK = "%ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface {} is down (Link failure)"


def at(raw: str, offset: float, source: str = "192.168.255.2") -> dict:
    stamp = BASE + timedelta(seconds=offset)
    return {
        "source_ip": source,
        "received_at": stamp.astimezone(timezone(timedelta(hours=9))).isoformat(),
        "device_time_text": stamp.strftime("%Y %b %d %H:%M:%S UTC"),
        "raw": raw,
    }


def diag(body: str, offset: float, source: str = "192.168.255.2") -> dict:
    return at(f"%EEM_ACTION-5-NOTIF: {body}", offset, source)


def analyze(rows, modes=MODES, devices=DEVICES):
    return builder.analyze(rows, devices, {}, modes)


def only(rows, **match):
    found = [r for r in rows if all(r.get(k) == v for k, v in match.items())]
    assert len(found) == 1, found
    return found[0]


class EemCorrelationTest(unittest.TestCase):
    # 1
    def test_01_marker_with_interface_attaches_to_same_link_incident(self):
        incidents, _, _, diags = analyze([
            at(LINK.format("Ethernet1/2"), 0),
            diag("NMSDIAG v1 trig=LINK if=Ethernet1/2", 3),
        ])
        self.assertEqual(len(incidents), 1)
        items = incidents[0]["diagnostics"]["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual((items[0]["association"], items[0]["trig"], items[0]["if"], items[0]["delay_sec"]),
                         ("eem_auto_match", "LINK", "Ethernet1/2", 3.0))
        self.assertEqual(incidents[0]["diagnostics"]["status"], "marker_only")
        evidence = only(incidents[0]["evidence"], kind="eem_diagnostic")
        self.assertEqual(evidence["association"], "eem_auto_match")
        self.assertEqual(evidence["association_basis"]["device"], "n9k-1")
        self.assertEqual(only(diags, event_id=items[0]["event_id"])["disposition"], "attached")

    # 2
    def test_02_marker_without_interface_single_candidate_attaches(self):
        incidents, _, _, diags = analyze([
            at(LINK.format("Eth1/2"), 0),
            diag("NMSDIAG v1 trig=LINK", 10),
        ])
        items = incidents[0]["diagnostics"]["items"]
        self.assertEqual([(i["association"], i["if"]) for i in items], [("eem_auto_match", None)])
        self.assertEqual(diags[0]["incident_id"], incidents[0]["incident_id"])

    # 3
    def test_03_two_link_incidents_marker_without_interface_is_ambiguous(self):
        incidents, _, _, diags = analyze([
            at(LINK.format("Ethernet1/2"), 0),
            at(LINK.format("Ethernet1/3"), 1),
            diag("NMSDIAG v1 trig=LINK", 4),
        ])
        self.assertEqual(len(incidents), 2)
        orphan = only(diags)
        self.assertEqual((orphan["disposition"], orphan["reason"]), ("orphan", "ambiguous"))
        self.assertEqual(sorted(orphan["candidate_incident_ids"]), sorted(i["incident_id"] for i in incidents))
        for incident in incidents:
            self.assertEqual(incident["diagnostics"]["items"], [])
            self.assertEqual(incident["association_candidates"], [orphan["event_id"]])
            self.assertNotIn("eem_diagnostic", {e["kind"] for e in incident["evidence"]})

    # 4
    def test_04_marker_outside_window_is_orphan(self):
        incidents, _, _, diags = analyze([
            at(LINK.format("Ethernet1/2"), 0),
            diag("NMSDIAG v1 trig=LINK if=Ethernet1/2", -6),
            diag("NMSDIAG v1 trig=LINK if=Ethernet1/2", 75),
            diag("NMSDIAG v1 trig=LINK if=Ethernet1/2", 60),
        ])
        # Output is ordered by diagnostic time: -6s, +60s (edge, inside), +75s.
        self.assertEqual([d["reason"] for d in diags], ["out_of_window", None, "out_of_window"])
        self.assertEqual([i["delay_sec"] for i in incidents[0]["diagnostics"]["items"]], [60.0])

    # 5
    def test_05_marker_from_other_device_does_not_attach(self):
        incidents, _, _, diags = analyze([
            at(LINK.format("Ethernet1/2"), 0),
            diag("NMSDIAG v1 trig=LINK if=Ethernet1/2", 2, "192.168.255.3"),
        ])
        self.assertEqual(incidents[0]["diagnostics"]["items"], [])
        self.assertEqual((diags[0]["device"], diags[0]["reason"]), ("n9k-2", "no_incident"))

    # 6
    def test_06_marker_only_creates_no_incident(self):
        incidents, unclassified, events, diags = analyze([diag("NMSDIAG v1 trig=LINK if=Eth1/9", 0)])
        self.assertEqual(incidents, [])
        self.assertEqual(unclassified, [])
        self.assertEqual([e["kind"] for e in events], ["eem_diagnostic"])
        self.assertEqual((diags[0]["disposition"], diags[0]["reason"]), ("orphan", "no_incident"))

    # 7
    def test_07_interface_notation_is_normalized(self):
        for raw, expected in [
            ("Eth1/1", "Ethernet1/1"), ("Ethernet1/1", "Ethernet1/1"), ("ethernet1/1", "Ethernet1/1"),
            ("e0/0", "Ethernet0/0"), ("Et0/0", "Ethernet0/0"), ("Ethernet0/0,", "Ethernet0/0"),
            ("Po11", "port-channel11"), ("port-channel11", "port-channel11"), ("Port-channel11", "port-channel11"),
        ]:
            self.assertEqual(builder.normalize_interface(raw), expected, raw)
        self.assertEqual(builder.normalize_interface("Vlan10"), "Vlan10")  # SVI normalized since 2026-11-23 (OSPF over SVI)
        self.assertEqual(builder.normalize_interface("Vl10"), "Vlan10")
        incidents, _, _, _ = analyze([
            at(LINK.format("Eth1/1"), 0),
            diag("NMSDIAG v1 trig=LINK if=Ethernet1/1", 1),
            at("%ETHPORT-5-IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel11 is down (No operational members)", 2),
            diag("NMSDIAG v1 trig=PO if=Po11", 3),
        ])
        self.assertEqual({(i["kind"], len(i["diagnostics"]["items"])) for i in incidents},
                         {("interface_link_failure", 1), ("port_channel_down", 1)})

    # 8
    def test_08_missing_middle_part_is_truncated(self):
        incidents, _, _, _ = analyze([
            at(LINK.format("Ethernet1/2"), 0),
            diag("NMSDIAG v1 trig=LINK if=Eth1/2 part=1/3 out=Ethernet1/2 is down", 2),
            diag("NMSDIAG v1 trig=LINK if=Eth1/2 part=3/3 out=0 input errors", 3),
        ], modes={"n9k-1": "full"})
        diagnostics = incidents[0]["diagnostics"]
        self.assertEqual(diagnostics["status"], "truncated")
        self.assertEqual([i["part"] for i in diagnostics["items"]], ["1/3", "3/3"])

    def test_08b_complete_parts_with_output_are_received(self):
        incidents, _, _, _ = analyze([
            at(LINK.format("Ethernet1/2"), 0),
            diag("NMSDIAG v1 trig=LINK if=Eth1/2 part=1/2 out=Ethernet1/2 is down", 2),
            diag("NMSDIAG v1 trig=LINK if=Eth1/2 part=2/2 out=0 input errors", 3),
        ], modes={"n9k-1": "full"})
        self.assertEqual(incidents[0]["diagnostics"]["status"], "received")
        self.assertEqual(incidents[0]["diagnostics"]["items"][1]["out"], "0 input errors")

    # 9
    def test_09_expected_diagnostic_missing_and_not_supported(self):
        later = at("%VRRP-5-STATECHANGE: unrelated later record", 120)
        rows = [at(LINK.format("Ethernet1/2"), 0), later]
        incidents, _, _, _ = analyze(rows, modes={"n9k-1": "full"})
        self.assertEqual(incidents[0]["diagnostics"],
                         {"expected": True, "eem_mode": "full", "status": "missing", "items": []})
        incidents, _, _, _ = analyze(rows, modes={"n9k-1": "none"})
        self.assertEqual((incidents[0]["diagnostics"]["expected"], incidents[0]["diagnostics"]["status"]),
                         (False, "not_supported"))
        # Without a later record the 60-second window is still open.
        incidents, _, _, _ = analyze(rows[:1], modes={"n9k-1": "full"})
        self.assertEqual(incidents[0]["diagnostics"]["status"], "pending")

    # 10
    def test_10_legacy_hex20_reference_still_attaches(self):
        link = at(LINK.format("Ethernet1/2"), 0)
        first = analyze([link])[0][0]
        late = diag(f"NMSDIAG {first['incident_id']}", 900)
        incidents, _, _, diags = analyze([link, late])
        items = incidents[0]["diagnostics"]["items"]
        self.assertEqual([(i["association"], i["trig"]) for i in items], [("explicit_eem_event_reference", None)])
        self.assertIn("explicit_eem_event_reference", {e["association"] for e in incidents[0]["evidence"]})
        self.assertEqual(diags[0]["disposition"], "attached")
        # A legacy reference to an unknown event stays visible as an orphan.
        _, _, _, diags = analyze([link, diag("NMSDIAG 0123456789abcdef0123", 5)])
        self.assertEqual(diags[0]["reason"], "no_incident")

    # 11
    def test_11_duplicate_diagnostic_counted_once_and_preserved(self):
        rows = [
            at(LINK.format("Ethernet1/2"), 0),
            diag("NMSDIAG v1 trig=LINK if=Ethernet1/2", 2),
            diag("NMSDIAG v1 trig=LINK if=Eth1/2", 9),
            diag("NMSDIAG v1 trig=LINK if=Ethernet1/2", 25),
        ]
        incidents, _, events, diags = analyze(rows)
        self.assertEqual(len([e for e in events if e["kind"] == "eem_diagnostic"]), 3)
        self.assertEqual([d["disposition"] for d in diags], ["attached", "duplicate", "attached"])
        self.assertEqual(diags[1]["duplicate_of"], diags[0]["event_id"])
        self.assertEqual([i["delay_sec"] for i in incidents[0]["diagnostics"]["items"]], [2.0, 25.0])
        self.assertEqual(sum(e["kind"] == "eem_diagnostic" for e in incidents[0]["evidence"]), 2)
        self.assertEqual(only(events, event_id=diags[1]["event_id"])["raw"], rows[2]["raw"])

    # 12
    def test_12_replay_and_cursor_rewind_are_byte_identical(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            source, output = folder / "input.jsonl", folder / "result.jsonl"
            inventory = folder / "inventory.csv"
            inventory.write_text(
                "source_ip,device,environment,source_kind,notes,os,eem_mode,role\n"
                "192.168.255.2,n9k-1,virtual,network,,nxos,marker,core\n"
                ",CC1,virtual,network,ip unknown,nxos,marker,core\n"
            )
            (folder / "neighbors.csv").write_text("device,interface,vrf,process,neighbor,verified_at,source\n")
            command = [sys.executable, spec.origin, "--input", str(source), "--output", str(output),
                       "--inventory", str(inventory), "--neighbors", str(folder / "neighbors.csv")]
            outputs = [output, output.with_suffix(".diagnostics.jsonl"),
                       output.with_suffix(".events.jsonl"), output.with_suffix(".unclassified.jsonl")]
            rows = [
                at(LINK.format("Ethernet1/2"), 0),
                diag("NMSDIAG v1 trig=LINK if=Ethernet1/2", 2),
                diag("NMSDIAG v1 trig=LINK if=Ethernet1/2", 4),
                diag("NMSDIAG v1 trig=TEST", 5),
            ]
            source.write_text("".join(json.dumps(r) + "\n" for r in rows))
            first = subprocess.check_output(command, text=True)
            self.assertIn("new_records=4", first)
            self.assertIn("diagnostics=3", first)
            snapshot = [p.read_bytes() for p in outputs]
            diags = [json.loads(line) for line in outputs[1].read_text().splitlines()]
            self.assertEqual([d["disposition"] for d in diags], ["attached", "duplicate", "orphan"])
            self.assertIn("new_records=0", subprocess.check_output(command, text=True))
            self.assertEqual(snapshot, [p.read_bytes() for p in outputs])
            with sqlite3.connect(output.with_suffix(".sqlite")) as db:
                db.execute("UPDATE cursors SET offset=0, anchor=X''")
            self.assertIn("new_records=0", subprocess.check_output(command, text=True))
            self.assertEqual(snapshot, [p.read_bytes() for p in outputs])

    # 13
    def test_13_test_trigger_never_attaches(self):
        incidents, _, _, diags = analyze([
            at(LINK.format("Ethernet1/2"), 0),
            diag("NMSDIAG v1 trig=TEST", 1),
            diag("NMSDIAG v1 trig=HSRP if=Vlan10", 2),
        ])
        self.assertEqual(incidents[0]["diagnostics"]["items"], [])
        self.assertEqual([(d["trig"], d["reason"]) for d in diags],
                         [("TEST", "unsupported_trig"), ("HSRP", "no_incident")])  # HSRP supported since 2026-11-23

    def test_malformed_v1_and_manual_test_marker_stay_unclassified(self):
        _, unclassified, events, diags = analyze([
            diag("NMSDIAG v1 if=Ethernet1/2", 0),
            diag("NMSDIAG v1 trig=LINK part=4/3", 1),
            diag("NMSEEMTEST20261117C2", 2),
        ])
        self.assertEqual((events, diags), ([], []))
        self.assertEqual(unclassified[0]["count"], 3)
        # NX-OS appended "(message repeated 1 time)" to a real PNET EEM line on 2026-11-17.
        parsed = builder.parse_nmsdiag("NMSDIAG v1 trig=LINK if=Eth1/2 (message repeated 1 time)")
        self.assertEqual((parsed["diag_if"], parsed["device_repeat_note"]), ("Ethernet1/2", 1))

    def test_inventory_skips_blank_ip_and_reads_eem_mode(self):
        path = Path(__file__).resolve().parents[1] / "inventory.csv"
        devices = builder.inventory(path)
        self.assertNotIn("", devices)
        self.assertEqual(devices["192.168.255.2"], "CC1")  # in-band Vlan255 address plan since 2026-11-28
        self.assertEqual(devices["192.168.255.21"], "ASAv11")
        self.assertEqual(builder.eem_modes(path)["CC1"], "marker")
        self.assertEqual(builder.eem_modes(path)["WAN1"], "full")
        self.assertEqual(builder.eem_modes(path)["ASAv11"], "none")


    def test_inventory_history_names_records_by_receive_time(self):
        """2026-11-28 re-addressing: .2 was WAN2 until 2026-11-27 19:00 KST and is CC1 after it."""
        root = Path(__file__).resolve().parents[1]
        history = builder.load_inventory_history(root / "config/inventory-history.csv")
        devices = builder.inventory(root / "inventory.csv")
        saved = dict(builder.INVENTORY_HISTORY)
        builder.INVENTORY_HISTORY.clear()
        builder.INVENTORY_HISTORY.update(history)
        try:
            old = {"source_ip": "192.168.255.2", "received_at": "2026-11-27T18:03:20+09:00"}
            new = {"source_ip": "192.168.255.2", "received_at": "2026-11-27T19:47:56+09:00"}
            self.assertEqual(builder.devices_at(old, devices)["192.168.255.2"], "WAN2")
            self.assertEqual(builder.devices_at(new, devices)["192.168.255.2"], "CC1")
            self.assertEqual(builder.devices_at({**old, "source_ip": "192.168.255.1"}, devices)["192.168.255.1"], "WAN1")
            self.assertNotIn("192.168.255.1", builder.devices_at({**new, "source_ip": "192.168.255.1"}, devices))
            self.assertIs(builder.devices_at({"source_ip": "192.168.255.101", "received_at": old["received_at"]}, devices),
                          devices)  # unchanged addresses use the current map as is
            raw = "<189>: 2026 Nov 27 09:03:20 UTC: %ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface Ethernet1/4 is down (Link failure)"
            event, _ = builder.classify_record({**old, "raw": raw, "device_time_text": ""}, devices, {})
            self.assertEqual(event["device"], "WAN2")
            event, _ = builder.classify_record({**new, "raw": raw, "device_time_text": ""}, devices, {})
            self.assertEqual(event["device"], "CC1")
        finally:
            builder.INVENTORY_HISTORY.clear()
            builder.INVENTORY_HISTORY.update(saved)
        with tempfile.TemporaryDirectory() as temp, self.assertRaises(ValueError):  # offset is required
            path = Path(temp) / "history.csv"
            path.write_text("source_ip,device,valid_until\n192.0.2.1,X,2026-11-27T19:00:00\n", encoding="utf-8")
            builder.load_inventory_history(path)


if __name__ == "__main__":
    unittest.main()
