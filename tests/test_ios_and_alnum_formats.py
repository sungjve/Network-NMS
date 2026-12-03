"""Stage 1 follow-up synthetic tests: alphanumeric NMSDIAG formats and IOS rules.

IOS message shapes here (%LINK-3-UPDOWN, %LINEPROTO-5-UPDOWN, %HA_EM-6-LOG) are taken from
general IOS knowledge, NOT from PNET captures -> every IOS case is unverified_format.
"""
import importlib.util
import json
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
NXOS, IOS = "192.168.255.2", "192.168.255.13"
DEVICES = {NXOS: "n9k-1", IOS: "WAN1"}
MODES = {"n9k-1": "marker", "WAN1": "full"}
FORMATS = {"n9k-1": "v1_compact", "WAN1": "v1"}
NX_LINK = "%ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface {} is down (Link failure)"
IOS_LINK = "*Nov 17 08:00:00.123: %LINK-3-UPDOWN: Interface {}, changed state to {}"
IOS_PROTO = "*Nov 17 08:00:00.123: %LINEPROTO-5-UPDOWN: Line protocol on Interface {}, changed state to {}"


def at(raw: str, offset: float, source: str = NXOS, device_time: bool = True) -> dict:
    stamp = BASE + timedelta(seconds=offset)
    row = {"source_ip": source, "received_at": stamp.isoformat(), "raw": raw}
    if device_time:
        row["device_time_text"] = stamp.strftime("%Y %b %d %H:%M:%S UTC")
    return row


def ios(raw: str, offset: float) -> dict:
    # IOS lines do not carry the NX-OS device_time_text shape; server receive time is used.
    return at(raw, offset, IOS, device_time=False)


def analyze(rows, formats=FORMATS):
    return builder.analyze(rows, DEVICES, {}, MODES, formats)


class AlnumFormatTest(unittest.TestCase):
    def test_space_separated_alnum_format(self):
        parsed = builder.parse_nmsdiag("NMSDIAGV1 LINK ETH1x4")
        self.assertEqual((parsed["diag_format"], parsed["trig"], parsed["diag_if"], parsed["out"]),
                         ("v1_space", "LINK", "Ethernet1/4", None))
        self.assertEqual(builder.parse_nmsdiag("NMSDIAGV1 PO PO11")["diag_if"], "port-channel11")
        self.assertEqual(builder.parse_nmsdiag("NMSDIAGV1 TEST")["diag_if"], None)
        self.assertEqual(builder.parse_nmsdiag("NMSDIAGV1 HSRP VLAN10")["diag_if"], "Vlan10")  # SVI normalized (2026-11-23)

    def test_compact_alnum_format(self):
        for text, trig, interface in [
            ("NMSDIAGV1LINKETH1x4", "LINK", "Ethernet1/4"),
            ("NMSDIAGV1LINKE0X0", "LINK", "Ethernet0/0"),
            ("NMSDIAGV1POPO11", "PO", "port-channel11"),
            ("NMSDIAGV1OSPFETH1x2", "OSPF", "Ethernet1/2"),
            ("NMSDIAGV1TEST", "TEST", None),
            ("NMSDIAGV1LINKETH1x4 (message repeated 1 time)", "LINK", "Ethernet1/4"),
        ]:
            parsed = builder.parse_nmsdiag(text)
            self.assertEqual((parsed["diag_format"], parsed["trig"], parsed["diag_if"]),
                             ("v1_compact", trig, interface), text)

    def test_malformed_alnum_is_not_parsed(self):
        for text in ["NMSDIAGV1", "NMSDIAGV1FOO", "NMSDIAGV1 LINK ETH1/4", "NMSDIAGV1 LINK ETH1x4 EXTRA",
                     "NMSDIAGV1LINKeth1x4", "NMSDIAGV1 link ETH1x4"]:
            self.assertIsNone(builder.parse_nmsdiag(text), text)

    def test_compact_marker_attaches_and_inventory_format_is_checked(self):
        rows = [at(NX_LINK.format("Ethernet1/4"), 0),
                at("%EEM_ACTION-5-NOTIF: NMSDIAGV1LINKETH1x4", 2)]
        incidents, _, _, diags = analyze(rows)
        item = incidents[0]["diagnostics"]["items"][0]
        self.assertEqual((item["association"], item["if"], item["format"]), ("eem_auto_match", "Ethernet1/4", "v1_compact"))
        self.assertEqual((diags[0]["expected_format"], diags[0]["format_mismatch"]), ("v1_compact", False))
        # A different format than the inventory says still attaches, but is flagged.
        _, _, _, diags = analyze(rows, formats={"n9k-1": "v1"})
        self.assertEqual((diags[0]["disposition"], diags[0]["format_mismatch"]), ("attached", True))
        _, _, _, diags = analyze(rows, formats={})
        self.assertEqual((diags[0]["expected_format"], diags[0]["format_mismatch"]), (None, None))

    def test_space_and_v1_duplicates_of_same_marker_count_once(self):
        incidents, _, _, diags = analyze([
            at(NX_LINK.format("Ethernet1/4"), 0),
            at("%EEM_ACTION-5-NOTIF: NMSDIAGV1 LINK ETH1x4", 2),
            at("%EEM_ACTION-5-NOTIF: NMSDIAG v1 trig=LINK if=Eth1/4", 3),
        ])
        self.assertEqual([d["disposition"] for d in diags], ["attached", "duplicate"])
        self.assertEqual(len(incidents[0]["diagnostics"]["items"]), 1)


class IosRuleTest(unittest.TestCase):
    def test_ios_link_down_and_up_unverified(self):
        incidents, _, events, _ = analyze([
            ios(IOS_LINK.format("Ethernet0/1", "down"), 0),
            ios(IOS_LINK.format("Ethernet0/1", "up"), 30),
        ])
        self.assertEqual([(i["kind"], i["device"], i["interface"], i["status"]) for i in incidents],
                         [("interface_link_failure", "WAN1", "Ethernet0/1", "recovered")])
        self.assertEqual([e["message_code"] for e in events], ["LINK-3-UPDOWN", "LINK-3-UPDOWN"])
        self.assertTrue(all(e["unverified_format"] for e in events))

    def test_ios_port_channel_link_down(self):
        incidents, _, _, _ = analyze([ios(IOS_LINK.format("Port-channel1", "down"), 0)])
        self.assertEqual([(i["kind"], i["interface"]) for i in incidents], [("port_channel_down", "port-channel1")])

    def test_line_protocol_alone_never_creates_incident(self):
        # Admin shutdown on IOS: LINK-5-CHANGED (administratively down) + LINEPROTO down.
        incidents, unclassified, events, _ = analyze([
            ios("%LINK-5-CHANGED: Interface Ethernet0/2, changed state to administratively down", 0),
            ios(IOS_PROTO.format("Ethernet0/2", "down"), 1),
            ios(IOS_PROTO.format("Ethernet0/2", "up"), 20),
        ])
        self.assertEqual(incidents, [])
        # 2026-11-23: the admin-down line is a config_change observation (config work context), still no incident
        self.assertEqual({(e["kind"], e["state"]) for e in events if e["message_code"] == "LINK-5-CHANGED"},
                         {("config_change", "observation")})
        self.assertEqual({e["state"] for e in events if e["message_code"] != "LINK-5-CHANGED"}, {"supporting"})
        self.assertFalse([u for u in unclassified if u["message_code"] == "LINK-5-CHANGED"])

    def test_line_protocol_is_supporting_evidence_of_link_incident(self):
        incidents, _, _, _ = analyze([
            ios(IOS_LINK.format("Ethernet0/1", "down"), 0),
            ios(IOS_PROTO.format("Ethernet0/1", "down"), 1),
            ios(IOS_LINK.format("Ethernet0/1", "up"), 30),
            ios(IOS_PROTO.format("Ethernet0/1", "up"), 31),
            ios(IOS_PROTO.format("Ethernet0/3", "down"), 2),
        ])
        self.assertEqual(len(incidents), 1)
        incident = incidents[0]
        self.assertEqual(incident["status"], "recovered")
        self.assertEqual([(e["message_code"], e["association"]) for e in incident["evidence"]], [
            ("LINK-3-UPDOWN", "initial_observation"),
            ("LINEPROTO-5-UPDOWN", "supporting_line_protocol"),
            ("LINK-3-UPDOWN", "matching_open_resource_recovery"),
            ("LINEPROTO-5-UPDOWN", "supporting_line_protocol"),
        ])
        self.assertEqual(incident["targets"][0]["down_observations"], 1)
        self.assertEqual(incident["targets"][0]["observations"], 2)

    def test_ios_ha_em_diagnostic_with_output_attaches(self):
        incidents, _, events, diags = analyze([
            ios(IOS_LINK.format("Ethernet0/1", "down"), 0),
            ios("%HA_EM-6-LOG: NMS-LINK-DOWN: NMSDIAG v1 trig=LINK if=Ethernet0/1 "
                "out=Ethernet0/1 is down, line protocol is down", 3),
        ])
        diag = next(e for e in events if e["kind"] == "eem_diagnostic")
        self.assertEqual((diag["eem_applet"], diag["unverified_format"]), ("NMS-LINK-DOWN", True))
        diagnostics = incidents[0]["diagnostics"]
        self.assertEqual(diagnostics["status"], "received")
        self.assertEqual(diagnostics["items"][0]["out"], "Ethernet0/1 is down, line protocol is down")
        self.assertEqual((diags[0]["expected_format"], diags[0]["format_mismatch"]), ("v1", False))

    def test_other_ha_em_logs_stay_unclassified(self):
        incidents, unclassified, events, _ = analyze([
            ios("%HA_EM-6-LOG: SOME-APPLET: hello world", 0),
            ios("%HA_EM-6-LOG: NMSDIAG v1 trig=LINK", 1),  # no applet prefix: shape unknown, reject
        ])
        self.assertEqual((incidents, events), ([], []))
        self.assertEqual(unclassified[0]["count"], 2)

    def test_nxos_rules_do_not_carry_unverified_flag(self):
        _, _, events, _ = analyze([at(NX_LINK.format("Ethernet1/4"), 0)])
        self.assertNotIn("unverified_format", events[0])


class InventoryFormatTest(unittest.TestCase):
    def test_diag_format_column(self):
        path = Path(__file__).resolve().parents[1] / "inventory.csv"
        formats = builder.diag_formats(path)
        self.assertEqual((formats["CC1"], formats["WAN1"], formats.get("ASAv11")), ("v2_compact", "v2", None))  # EEM v2 since 2026-11-27
        with tempfile.TemporaryDirectory() as temp:
            bad = Path(temp) / "inventory.csv"
            bad.write_text("source_ip,device,environment,source_kind,diag_format\n10.0.0.1,X,virtual,network,v3\n")  # unknown format (v2 is valid since 2026-11-27)
            with self.assertRaises(ValueError):
                builder.diag_formats(bad)
            old = Path(temp) / "old.csv"
            old.write_text("source_ip,device,environment,source_kind\n10.0.0.1,X,virtual,network\n")
            self.assertEqual(builder.diag_formats(old), {})

    def test_cli_replay_with_ios_and_compact_is_byte_identical(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            source, output, inventory = folder / "input.jsonl", folder / "result.jsonl", folder / "inventory.csv"
            inventory.write_text(
                "source_ip,device,environment,source_kind,notes,os,eem_mode,role,diag_format\n"
                f"{NXOS},n9k-1,virtual,network,,nxos,marker,core,v1_compact\n"
                f"{IOS},WAN1,virtual,network,,ios,full,wan,v1\n"
            )
            (folder / "neighbors.csv").write_text("device,interface,vrf,process,neighbor,verified_at,source\n")
            rows = [
                at(NX_LINK.format("Ethernet1/4"), 0),
                at("%EEM_ACTION-5-NOTIF: NMSDIAGV1LINKETH1x4", 2),
                ios(IOS_LINK.format("Ethernet0/1", "down"), 5),
                ios(IOS_PROTO.format("Ethernet0/1", "down"), 6),
                ios("%HA_EM-6-LOG: NMS-LINK-DOWN: NMSDIAG v1 trig=LINK if=Ethernet0/1 out=x", 7),
            ]
            source.write_text("".join(json.dumps(r) + "\n" for r in rows))
            command = [sys.executable, spec.origin, "--input", str(source), "--output", str(output),
                       "--inventory", str(inventory), "--neighbors", str(folder / "neighbors.csv")]
            outputs = [output.with_suffix(s) for s in (".jsonl", ".diagnostics.jsonl", ".events.jsonl", ".unclassified.jsonl")]
            self.assertIn("incidents=2", subprocess.check_output(command, text=True))
            snapshot = [p.read_bytes() for p in outputs]
            diags = [json.loads(line) for line in outputs[1].read_text().splitlines()]
            self.assertEqual([(d["device"], d["disposition"], d["expected_format"]) for d in diags],
                             [("n9k-1", "attached", "v1_compact"), ("WAN1", "attached", "v1")])
            self.assertIn("new_records=0", subprocess.check_output(command, text=True))
            self.assertEqual(snapshot, [p.read_bytes() for p in outputs])


if __name__ == "__main__":
    unittest.main()
