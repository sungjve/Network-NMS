"""EEM v2 (2026-11-27, user design reviewed and decided): key=value diagnostics, NX-OS v2 markers, lab simulation
(test=1 -> Discord only, no AI), heartbeat silence -> "수집 경로 끊김" (10 min beats, 25 min silence)."""
import importlib.util
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder, state, notify = load("incident_builder"), load("incident_state"), load("notify_discord")
ACCESS, CORE = "192.0.2.101", "192.0.2.21"
DEVICES = {ACCESS: "1F1", CORE: "CC1"}
T0 = datetime(2026, 11, 27, 1, 0, tzinfo=timezone.utc)


def ios(text, second=0, source=ACCESS, minute=0):
    at = T0 + timedelta(minutes=minute, seconds=second)
    return {"source_ip": source, "received_at": at.astimezone(timezone(timedelta(hours=9))).isoformat(),
            "device_time_text": "", "raw": f"<189>: *{at:%b %d %Y %H:%M:%S} UTC: {text}"}


def nx(text, second=0, minute=0):
    at = T0 + timedelta(minutes=minute, seconds=second)
    return {"source_ip": CORE, "received_at": at.astimezone(timezone(timedelta(hours=9))).isoformat(),
            "device_time_text": "", "raw": f"<189>: {at:%Y %b %d %H:%M:%S} UTC: {text}"}


class ParserTest(unittest.TestCase):
    SAMPLES = [  # the design's example lines (shape only)
        ("NMSDIAG v2 trig=LINK st=DOWN if=Ethernet0/1 proto=down inerr=0 crc=0 resets=4 lostcar=2 test=0", "LINK", "DOWN", "Ethernet0/1"),
        ("NMSDIAG v2 trig=LINK st=UP if=Ethernet0/1 inerr=0 crc=0 resets=5 test=0", "LINK", "UP", "Ethernet0/1"),
        ("NMSDIAG v2 trig=LINK st=PARSEFAIL test=0", "LINK", "PARSEFAIL", None),
        ("NMSDIAG v2 trig=LACP st=SUSP if=Et0/0 po=12 reason=PARTNER_NO_LACP test=0", "LACP", "SUSP", "Ethernet0/0"),
        ("NMSDIAG v2 trig=ERRDIS st=DOWN if=Et0/3 cause=bpduguard test=1", "ERRDIS", "DOWN", "Ethernet0/3"),
        ("NMSDIAG v2 trig=STP st=GUARD kind=ROOT if=Ethernet0/2 vlan=VLAN0010 test=0", "STP", "GUARD", "Ethernet0/2"),
        ("NMSDIAG v2 trig=MAC st=FLAP mac=aabb.cc00.0100 vlan=10 p1=Et0/0 p2=Et0/1 test=0", "MAC", "FLAP", None),
        ("NMSDIAG v2 trig=BGP st=DOWN peer=192.0.2.1 reason=PEER_CLOSED bstate=Idle test=0", "BGP", "DOWN", None),
        ("NMSDIAG v2 trig=BGP st=UP peer=192.0.2.1 pfx=NA test=0", "BGP", "UP", None),
        ("NMSDIAG v2 trig=HSRP st=GAIN if=Vlan201 grp=201 from=Standby to=Active prio=100 act=local test=0", "HSRP", "GAIN", "Vlan201"),
        ("NMSDIAG v2 trig=BOOT st=UP reason=Reload test=0", "BOOT", "UP", None),
        ("NMSDIAG v2 trig=HB st=OK test=0", "HB", "OK", None),
    ]

    def test_v2_lines(self):
        for text, trig, st, interface in self.SAMPLES:
            parsed = builder.parse_nmsdiag(text)
            self.assertEqual((parsed["diag_format"], parsed["trig"], parsed["st"], parsed["diag_if"]), ("v2", trig, st, interface), text)
        lacp = builder.parse_nmsdiag(self.SAMPLES[3][0])
        self.assertEqual(lacp["diag_values"], {"po": "12", "reason": "PARTNER_NO_LACP"})  # unknown keys are kept
        self.assertTrue(builder.parse_nmsdiag(self.SAMPLES[4][0])["test"])
        for bad in ("NMSDIAG v2 st=DOWN test=0", "NMSDIAG v2 trig=LINK test=0", "NMSDIAG v2 trig=LINK st=DOWN if=", "NMSDIAG v2 trig=LINK st=DOWN st=UP"):
            self.assertIsNone(builder.parse_nmsdiag(bad), bad)
        # v1 still parses as before
        self.assertEqual(builder.parse_nmsdiag("NMSDIAG v1 trig=LINK if=Ethernet0/1 out=x")["diag_format"], "v1")
        self.assertEqual(builder.parse_nmsdiag("NMSDIAGV1LINKETH1x4")["diag_if"], "Ethernet1/4")

    def test_v2_compact_markers(self):
        cases = {"NMSDIAGV2LINKDOWNETH1x4": ("LINK", "DOWN", "Ethernet1/4"), "NMSDIAGV2PODOWNPO11": ("PO", "DOWN", "port-channel11"),
                 "NMSDIAGV2HSRPGAIN": ("HSRP", "GAIN", None), "NMSDIAGV2HSRPLOSS": ("HSRP", "LOSS", None),
                 "NMSDIAGV2VPCKA": ("VPC", "KA", None), "NMSDIAGV2VPCPL": ("VPC", "PL", None),
                 "NMSDIAGV2MACFLAP": ("MAC", "FLAP", None), "NMSDIAGV2HB": ("HB", None, None), "NMSDIAGV2STP": ("STP", None, None)}
        for text, expected in cases.items():
            parsed = builder.parse_nmsdiag(text)
            self.assertEqual((parsed["diag_format"], parsed["trig"], parsed["st"], parsed["diag_if"]), ("v2_compact",) + expected, text)


class GeneratorTest(unittest.TestCase):
    def test_every_generated_message_parses_with_values_na_and_parsefail(self):
        import re
        eem = load("eem_configs")
        text = (ROOT / "docs/device-configs/EEM_CONFIGS.md").read_text(encoding="utf-8")
        sample = {"$ifname": "Ethernet0/1", "$tf": "1", "$peer": "192.0.2.1", "$st": "GAIN", "$grp": "201", "$from": "Standby",
                  "$to": "Active", "$cause": "bpduguard", "$kind": "ROOT", "$vlan": "VLAN0010", "$mac": "aabb.cc00.0100",
                  "$p1": "Et0/0", "$p2": "Et0/1", "$po": "12"}
        msgs = set(re.findall(r'msg "(NMSDIAG v2 [^"]+)"', text))
        self.assertTrue(msgs)
        for msg in msgs:
            for fill in ("value", "NA"):
                line = msg
                for var, value in sample.items():
                    line = line.replace(var, value)
                line = re.sub(r"\$[a-z_]+", "NA" if fill == "NA" else "7", line)
                parsed = builder.parse_nmsdiag(line)
                self.assertIsNotNone(parsed, line)
                self.assertEqual(parsed["diag_format"], "v2", line)
                self.assertIn(parsed["trig"], builder.DIAG_V2_TRIGS, line)
                self.assertIn(parsed["st"], builder.DIAG_V2_STATES, line)
        self.assertTrue(any("st=PARSEFAIL" in m for m in msgs))
        for marker in set(re.findall(r"msg (NMSDIAGV2[A-Za-z0-9]+)", text)):
            self.assertEqual(builder.parse_nmsdiag(marker)["diag_format"], "v2_compact", marker)
        # decisions: heartbeat 10 min, CC representative HSRP Vlan210 Grp 210 with the NX-OS "IPv4" shape
        self.assertIn("event timer watchdog time 600", text)
        self.assertIn("time start now repeat 10", text)
        self.assertIn('"Vlan210 IPv4 Grp 210 state changed from .* to Active"', text)
        self.assertNotIn("[^", text.split("## 장비별 설정")[1])  # Notion footnote syntax (TS-006)
        self.assertNotIn("NMS-LINK-FLAP\n event", text)  # v1 flap applet only appears as removed


class ServerTest(unittest.TestCase):
    def test_v2_link_diag_attaches_and_up_attaches_after_the_window(self):
        rows = [ios("%LINK-3-UPDOWN: Interface Ethernet0/1, changed state to down", 0),
                ios("%HA_EM-5-LOG: NMS-LINK-DOWN: NMSDIAG v2 trig=LINK st=DOWN if=Ethernet0/1 proto=down inerr=0 crc=0 resets=4 lostcar=2 test=0", 2),
                ios("%LINK-3-UPDOWN: Interface Ethernet0/1, changed state to up", 0, minute=10),
                ios("%HA_EM-5-LOG: NMS-LINK-UP: NMSDIAG v2 trig=LINK st=UP if=Ethernet0/1 inerr=0 crc=0 resets=5 test=0", 3, minute=10)]
        incidents, _, _, diagnostics = builder.analyze(rows, DEVICES, {})
        self.assertEqual(len(incidents), 1)
        self.assertEqual(incidents[0]["status"], "recovered")  # closed by the original up log
        self.assertEqual([d["disposition"] for d in diagnostics], ["attached", "attached"])
        items = incidents[0]["diagnostics"]["items"]
        self.assertEqual([i.get("st") for i in items], ["DOWN", "UP"])
        self.assertEqual(items[0]["values"]["resets"], "4")

    def test_lacp_and_errdis_attach_to_link_failures(self):
        rows = [ios("%EC-5-L3DONTBNDL2: Et0/0 suspended: LACP currently not enabled on the remote port.", 0),
                ios("%HA_EM-5-LOG: NMS-LACP-SUSP: NMSDIAG v2 trig=LACP st=SUSP if=Et0/0 po=11 reason=PARTNER_NO_LACP test=0", 2)]
        _, _, _, diagnostics = builder.analyze(rows, DEVICES, {})
        self.assertEqual(diagnostics[0]["disposition"], "attached")

    def test_lab_simulation_is_a_test_incident_without_ai(self):
        rows = [ios("%SYS-5-USERLOG_NOTICE: Message from tty0(user id: ): LAB_SIM_ONLY %LINK-3-UPDOWN: Interface Ethernet0/3, changed state to down", 0),
                ios("%HA_EM-5-LOG: NMS-LINK-DOWN: NMSDIAG v2 trig=LINK st=DOWN if=Ethernet0/3 proto=down inerr=0 crc=0 resets=0 lostcar=0 test=1", 2)]
        incidents = builder.analyze(rows, DEVICES, {})[0]
        self.assertEqual([i["kind"] for i in incidents], ["eem_test"])  # the simulated log itself makes no link incident
        db = sqlite3.connect(":memory:")
        state.ensure_schema(db)
        state.reconcile(db, incidents, T0 + timedelta(minutes=1))
        row = state.rows(db)[0]
        self.assertEqual(row["ai_status"], "skipped")
        self.assertFalse(state.ai_due(row, T0 + timedelta(hours=1)))
        self.assertEqual(notify.ai_text(row), notify.AI_SKIPPED_TEXT)
        self.assertEqual(notify.KIND_LABEL["eem_test"], "EEM 모의 시험")
        # 15 quiet minutes close it like the other point kinds
        late = builder.analyze(rows + [ios("%SYS-5-CONFIG_I: Configured from console by console", 0, minute=20)], DEVICES, {})[0]
        self.assertEqual([i["status"] for i in late if i["kind"] == "eem_test"], ["recovered"])

    def test_heartbeat_silence_opens_and_next_beat_closes_collection_path_lost(self):
        beats = [nx("%EEM_ACTION-5-NOTIF: NMSDIAGV2HB", minute=m) for m in (0, 10, 20)]
        quiet = builder.analyze(beats + [ios("%SYS-5-CONFIG_I: x", 0, minute=40)], DEVICES, {})[0]
        self.assertEqual(quiet, [])  # 20 min after the last beat: still within 25 min
        lost = builder.analyze(beats + [ios("%SYS-5-CONFIG_I: x", 0, minute=46)], DEVICES, {})[0]
        self.assertEqual([(i["kind"], i["status"], i["device"]) for i in lost], [("collection_path_lost", "open", "CC1")])
        back = builder.analyze(beats + [nx("%EEM_ACTION-5-NOTIF: NMSDIAGV2HB", minute=60)], DEVICES, {})[0]
        self.assertEqual([(i["kind"], i["status"]) for i in back], [("collection_path_lost", "recovered")])
        events = builder.analyze(beats, DEVICES, {})[2]
        self.assertFalse([e for e in events if e["kind"] == "heartbeat"])  # beats leave the event list
        never = builder.analyze([ios("%SYS-5-CONFIG_I: x", 0, minute=90)], DEVICES, {})[0]
        self.assertEqual(never, [])  # a device that never sent a heartbeat is not judged
        db = sqlite3.connect(":memory:")
        state.ensure_schema(db)
        state.reconcile(db, lost, T0 + timedelta(minutes=46))
        self.assertEqual(state.rows(db)[0]["ai_status"], "skipped")


if __name__ == "__main__":
    unittest.main()
