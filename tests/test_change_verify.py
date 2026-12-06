"""Change check after a person's work (scripts/change_verify.py, detector hook, builder event; 2026-12-06).
No device, no container: runners are functions. NX-OS port-channel / vPC and IOS etherchannel samples are real PNET output
(data/evidence, 2026-12-03); HSRP, CDP and MAC count samples follow the documented formats (PNET 실기 확인 필요)."""
import importlib.util
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cv, cb = load("change_verify"), load("config_backup")
NOW = datetime(2026, 12, 6, 8, 0, tzinfo=timezone.utc)
CONFIG = cv.load_config()

NX_PC = """Flags:  D - Down        P - Up in port-channel (members)
        I - Individual  H - Hot-standby (LACP only)
        U - Up (port-channel)
--------------------------------------------------------------------------------
Group Port-       Type     Protocol  Member Ports
      Channel
--------------------------------------------------------------------------------
1     Po1(SU)     Eth      LACP      Eth1/1(P)    Eth1/2(P)
13    Po13(SU)    Eth      LACP      Eth1/8(P)    Eth1/9(P)
30    Po30(SU)    Eth      LACP      Eth1/18(P)   Eth1/19(P)"""
NX_VPC = """Legend:
                (*) - local vPC is down, forwarding via vPC peer-link

vPC domain id                     : 10
Peer status                       : peer adjacency formed ok
vPC keep-alive status             : peer is alive
Configuration consistency status  : success

vPC Peer-link status
---------------------------------------------------------------------
id    Port   Status Active vlans
--    ----   ------ -------------------------------------------------
1     Po1    up     100,110,120,130,140,150,160,210,213,216,255

vPC status
----------------------------------------------------------------------------
Id    Port          Status Consistency Reason                Active vlans
--    ------------  ------ ----------- ------                ---------------
11    Po11          up     success     success               110,120,130,140,
                                                             160,255
13    Po13          up     success     success               110,120,130,140,
                                                             160,255                     """
NX_HSRP = """
                     S -> State is Standby, A -> State is Active
                     P indicates configured to preempt.
                     |
 Interface   Grp  Prio P State    Active addr      Standby addr     Group addr
  Vlan110     110  110  P Active   local            192.0.2.3        192.0.2.1       (conf)
  Vlan120     120  100  P Standby  192.0.2.3        local            192.0.2.65      (conf)
"""
NX_MAC = """MAC Entries for all vlans:
Dynamic Address Count:                  20
Static Address (User-defined) Count:    0
Total MAC Addresses in Use:             25"""
NX_CDP = """Capability Codes: R - Router, T - Trans-Bridge, B - Source-Route-Bridge
Device-ID          Local Intrfce  Hldtme Capability  Platform      Port ID
CC2(9KDSA1CRV7S)   Eth1/1         147    R S s     N9K-C9300v    Eth1/1
1F1                Eth1/4         170    R S I     Linux Unix    Eth0/0
very-long-switch-name.lab.example(9ABCDEF)
                   Eth1/8         160    R S I     Linux Unix    Eth0/0

Total entries displayed: 3"""
IOS_EC = """Flags:  D - down        P - bundled in port-channel
        I - stand-alone s - suspended

Number of channel-groups in use: 1
Number of aggregators:           1

Group  Port-channel  Protocol    Ports
------+-------------+-----------+-----------------------------------------------
11     Po11(SU)        LACP      Et0/0(P)    Et0/1(D)    Et0/2(P)
                                 Et0/3(P)"""
IOS_STANDBY = """                     P indicates configured to preempt.
                     |
Interface   Grp  Pri P State   Active          Standby         Virtual IP
Vl110       110  100 P Standby 192.0.2.2       local           192.0.2.1"""
IOS_CDP = """Capability Codes: R - Router, T - Trans Bridge, B - Source Route Bridge

Device ID        Local Intrfce     Holdtme    Capability  Platform  Port ID
CC1              Eth 0/0           155             R S C  N9K-C9300 Eth 1/4
CC2              Eth 0/2           151             R S C  N9K-C9300 Eth 1/4

Total cdp entries displayed : 2"""
NX_OUT = {"show vpc brief": NX_VPC, "show port-channel summary": NX_PC, "show hsrp brief": NX_HSRP,
          "show mac address-table count": NX_MAC, "show cdp neighbors": NX_CDP}


def texts(table):
    return {c: {"text": t} for c, t in table.items()}


class ParserTest(unittest.TestCase):
    def test_port_channel_nxos_and_ios(self):
        nx = cv.parse_port_channel(NX_PC)
        self.assertEqual(nx["Po13"], {"flags": "SU", "members": {"Eth1/8": "P", "Eth1/9": "P"}})
        self.assertEqual(sorted(nx), ["Po1", "Po13", "Po30"])
        ios = cv.parse_port_channel(IOS_EC)
        self.assertEqual(ios["Po11"]["members"], {"Eth0/0": "P", "Eth0/1": "D", "Eth0/2": "P", "Eth0/3": "P"})  # wrapped line

    def test_vpc(self):
        v = cv.parse_vpc(NX_VPC)
        self.assertEqual((v["peer_status"], v["keepalive"]), ("peer adjacency formed ok", "peer is alive"))
        self.assertEqual(v["peer_link"], {"Po1": "up"})
        self.assertEqual(v["vpcs"], {"11": {"port": "Po11", "status": "up"}, "13": {"port": "Po13", "status": "up"}})
        with self.assertRaises(ValueError):
            cv.parse_vpc("% vPC feature not enabled")

    def test_hsrp_nxos_and_ios(self):
        self.assertEqual(cv.parse_hsrp(NX_HSRP), {"Vlan110 110": "Active", "Vlan120 120": "Standby"})
        self.assertEqual(cv.parse_hsrp(IOS_STANDBY), {"Vlan110 110": "Standby"})

    def test_cdp_nxos_and_ios(self):
        self.assertEqual(cv.parse_cdp(NX_CDP), {"Eth1/1": "CC2", "Eth1/4": "1F1", "Eth1/8": "very-long-switch-name"})
        self.assertEqual(cv.parse_cdp(IOS_CDP), {"Eth0/0": "CC1", "Eth0/2": "CC2"})

    def test_mac_count(self):
        self.assertEqual(cv.parse_mac_count(NX_MAC), {"total": 25})
        self.assertEqual(cv.parse_mac_count("Total Mac Addresses for this criterion: 7"), {"total": 7})
        snap = cv.snapshot("CC1", "nxos", {"show mac address-table count": {"text": "% Invalid"}}, NOW, "post")
        self.assertIn("unparsed", snap["sections"]["mac_count"]["error"])

    def test_production_config_commands_are_plain_show(self):
        for os_name in ("nxos", "ios"):
            self.assertTrue(cv.state_commands(CONFIG, os_name))
        self.assertEqual(sorted(CONFIG["devices"]), ["1F1", "CC1", "CC2", "SRV1", "SRV2"])
        self.assertEqual(cv.settle_seconds(), 600)


class CompareTest(unittest.TestCase):
    def base(self):
        return cv.snapshot("CC1", "nxos", texts(NX_OUT), NOW, "daily")

    def post(self, **changes):
        table = dict(NX_OUT) | changes
        return cv.snapshot("CC1", "nxos", texts(table), NOW + timedelta(minutes=20), "post")

    def test_same_state_has_no_difference(self):
        self.assertEqual(cv.compare(self.base(), self.post(), CONFIG), ([], []))

    def test_each_difference_in_plain_words(self):
        post = self.post(**{
            "show port-channel summary": NX_PC.replace("Eth1/9(P)", "Eth1/9(D)").replace("Eth1/19(P)", ""),
            "show vpc brief": NX_VPC.replace("13    Po13          up", "13    Po13          down"),
            "show hsrp brief": NX_HSRP.replace("P Active ", "P Standby"),
            "show cdp neighbors": "\n".join(l for l in NX_CDP.splitlines() if not l.startswith("1F1 ")),
            "show mac address-table count": NX_MAC.replace("25", "3")})
        diffs, uncompared = cv.compare(self.base(), post, CONFIG)
        self.assertEqual(uncompared, [])
        for expected in ("Po13 멤버 Eth1/9 P→D", "Po30 멤버 Eth1/19 사라짐", "vPC 13(Po13) up→down", "HSRP 110(Vlan110) Active→Standby",
                         "CDP 이웃 1F1(Eth1/4) 사라짐", "MAC 수 25→3"):
            self.assertIn(expected, diffs)

    def test_small_mac_change_is_not_a_difference(self):
        diffs, _ = cv.compare(self.base(), self.post(**{"show mac address-table count": NX_MAC.replace("25", "29")}), CONFIG)
        self.assertEqual(diffs, [])

    def test_unreadable_section_is_not_compared(self):
        post = cv.snapshot("CC1", "nxos", texts(NX_OUT) | {"show vpc brief": {"error": "unreachable"}}, NOW, "post")
        diffs, uncompared = cv.compare(self.base(), post, CONFIG)
        self.assertEqual((diffs, uncompared), ([], ["vpc: unreachable"]))


class JudgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def results(self):
        return [json.loads(l) for l in (self.dir / "results.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_baseline_rules(self):
        first = cv.snapshot("CC1", "nxos", texts(NX_OUT), NOW, "post")
        self.assertEqual(cv.judge(self.dir, first, CONFIG, {"event_id": "j1"}, None)["status"], "no_baseline")
        self.assertEqual(cv.baseline(self.dir, "CC1")["at"], first["at"])           # first look becomes the baseline
        same = cv.snapshot("CC1", "nxos", texts(NX_OUT), NOW + timedelta(hours=1), "post")
        self.assertEqual(cv.judge(self.dir, same, CONFIG, {"event_id": "j2"}, 0)["status"], "no_change")
        self.assertEqual(cv.baseline(self.dir, "CC1")["at"], same["at"])            # checked and equal: new baseline
        changed = cv.snapshot("CC1", "nxos", texts(NX_OUT | {"show port-channel summary": NX_PC.replace("Eth1/9(P)", "")}),
                              NOW + timedelta(hours=2), "post")
        result = cv.judge(self.dir, changed, CONFIG, {"event_id": "j3", "change_event_ids": ["e1"], "changes": ["%PARSER line"]}, 2)
        self.assertEqual((result["status"], result["differences"], result["backup_diff_lines"]), ("changed", ["Po13 멤버 Eth1/9 사라짐"], 2))
        self.assertEqual(cv.baseline(self.dir, "CC1")["at"], same["at"])            # a difference keeps the old baseline
        self.assertEqual(result["record_id"], cv.record_id("CC1", "j3"))
        self.assertEqual([r["status"] for r in self.results()], ["no_baseline", "no_change", "changed"])

    def test_unreachable_device_is_missing_and_keeps_baseline(self):
        cv.set_baseline(self.dir, cv.snapshot("CC1", "nxos", texts(NX_OUT), NOW, "daily"))
        dead = cv.snapshot("CC1", "nxos", {c: {"error": "unreachable"} for c in NX_OUT}, NOW + timedelta(hours=1), "post")
        result = cv.judge(self.dir, dead, CONFIG, {"event_id": "j"}, None)
        self.assertEqual(result["status"], "missing")
        self.assertEqual(result["differences"], [])
        self.assertEqual(cv.baseline(self.dir, "CC1")["reason"], "daily")

    def test_files_are_private(self):
        snap = cv.snapshot("CC1", "nxos", texts(NX_OUT), NOW, "start")
        path = cv.save_snapshot(self.dir, snap, {"show vpc brief": "x"})
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.dir / "CC1").stat().st_mode & 0o777, 0o700)
        cv.judge(self.dir, snap | {"reason": "post"}, CONFIG, {"event_id": "j"}, None)
        self.assertEqual((self.dir / "results.jsonl").stat().st_mode & 0o777, 0o600)
        with self.assertRaises(ValueError):
            cv.device_dir(self.dir, "../x")

    def test_run_check_post_uses_one_container_run_with_backup(self):
        inv = {"CC1": {"device": "CC1", "source_ip": "192.0.2.2", "os": "nxos"}}
        calls = []
        def runner(jobs):
            calls.append(jobs)
            table = NX_OUT | {"show running-config": "hostname CC1\nusername admin password 5 $5$x$y\n",
                              "show startup-config": "hostname CC1\n", "show version": "NXOS: version 10.5(2)"}
            return {d: {"results": [{"item": c, "stdout": table[c], "failed": False} for c in cmds]} for d, cmds in jobs.items()}
        bconf = cb.load_config()
        start = cv.run_check("CC1", "nxos", {"phase": "start", "event_id": "j0"}, inv, CONFIG, bconf, runner, (), self.dir, self.dir / "configs", NOW)
        self.assertEqual(start["status"], "ok")
        self.assertEqual(calls[0]["CC1"], CONFIG["state_commands"]["nxos"])              # start: state only, no backup
        self.assertIsNone(cv.baseline(self.dir, "CC1"))                                   # a start snapshot is never the baseline
        result = cv.run_check("CC1", "nxos", {"phase": "post", "event_id": "j1"}, inv, CONFIG, bconf, runner, (), self.dir,
                              self.dir / "configs", NOW + timedelta(minutes=11))
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]["CC1"][:3], ["show running-config", "show startup-config", "show version"])
        self.assertEqual(result["status"], "no_baseline")
        saved = "".join(p.read_text() for p in (self.dir / "configs").rglob("*.txt"))
        self.assertNotIn("$5$", saved)
        self.assertTrue((self.dir / "configs" / "last_verify_backup.json").exists())
        self.assertFalse((self.dir / "configs" / "last_run.json").exists())             # the daily summary is not overwritten


class WatcherTest(unittest.TestCase):
    def test_start_then_settle_then_post(self):
        w = cv.ChangeWatcher(["CC1"], 600)
        self.assertIsNone(w.note_change("SRV9", 0, "x"))
        self.assertEqual(w.note_change("CC1", 0, "e1", "line1"), "start")
        self.assertEqual(w.due(1), [("CC1", "start")])
        extra = w.begin("CC1", "start")
        self.assertEqual(w.due(2), [])                                   # running
        w.finished("CC1", "start", extra["last_seen"])
        self.assertEqual(w.due(599), [])
        self.assertEqual(w.note_change("CC1", 300, "e2"), "extend")      # a new change restarts the wait
        self.assertEqual(w.due(700), [])
        self.assertEqual(w.due(900), [("CC1", "post")])
        extra = w.begin("CC1", "post")
        self.assertEqual(extra["change_event_ids"], ["e1", "e2"])
        w.finished("CC1", "post", extra["last_seen"])
        self.assertEqual(w.pending, {})

    def test_change_during_the_check_waits_again(self):
        w = cv.ChangeWatcher(["CC1"], 600)
        w.note_change("CC1", 0, "e1")
        w.finished("CC1", "start", w.begin("CC1", "start")["last_seen"])
        extra = w.begin("CC1", "post")
        w.note_change("CC1", 650, "e3")
        w.finished("CC1", "post", extra["last_seen"])
        self.assertIn("CC1", w.pending)
        self.assertEqual(w.due(1000), [])
        self.assertEqual(w.due(1250), [("CC1", "post")])

    def test_busy_device_waits(self):
        w = cv.ChangeWatcher(["CC1"], 600)
        w.note_change("CC1", 0, "e1")
        self.assertEqual(w.due(1, busy={"CC1"}), [])


class DetectorHookTest(unittest.TestCase):
    """Detector: a person's config change starts the watcher; the Ansible account's own change does not."""

    def setUp(self):
        self.det = load("detector")
        import yaml
        policy = self.det.RemediationPolicy(yaml.safe_load((ROOT / "config/remediation.yaml").read_text(encoding="utf-8")))
        self.jobs = []
        def runner(playbook, device, extra):
            self.jobs.append((playbook, device, dict(extra)))
            return 0, "ok"
        self.clock = [1000.0]
        self.d = self.det.Detector({"192.0.2.2": "CC1"}, policy, runner=runner, clock=lambda: self.clock[0], threaded=False)
        self.d.watcher = cv.ChangeWatcher(["CC1"], 600)
        self.det.ANSIBLE_USER = "nmsbot"

    def line(self, msg):
        return json.dumps({"source_ip": "192.0.2.2", "raw": msg})

    def test_person_change_runs_start_then_post(self):
        self.d.handle(self.line("%PARSER-5-CFGLOG_LOGGEDCMD: User:admin cmd:interface Ethernet1/9 ; shutdown"), "ev1")
        self.d.flush_pending()
        self.assertEqual([(p, x["phase"]) for p, _, x in self.jobs], [("verify.yml", "start")])
        self.clock[0] += 599
        self.d.flush_pending()
        self.assertEqual(len(self.jobs), 1)
        self.clock[0] += 2
        self.d.flush_pending()
        playbook, device, extra = self.jobs[-1]
        self.assertEqual((playbook, device, extra["phase"]), ("verify.yml", "CC1", "post"))
        self.assertEqual(extra["change_event_ids"], ["ev1"])
        self.assertIn(cv.record_id("CC1", extra["event_id"]), extra["trigger_event_ids"])   # NMS 6 links the job to the incident
        self.assertIn("ev1", extra["trigger_event_ids"])
        self.assertEqual(self.d.watcher.pending, {})

    def test_ansible_account_change_is_ignored(self):
        self.d.handle(self.line("%PARSER-5-CFGLOG_LOGGEDCMD: User:nmsbot cmd:interface Ethernet2/1 ; shutdown"), "ev1")
        self.d.flush_pending()
        self.assertEqual(self.jobs, [])

    def test_stop_switch_blocks_checks(self):
        with tempfile.TemporaryDirectory() as folder:
            old, self.det.KILL_SWITCH = self.det.KILL_SWITCH, Path(folder) / "STOP"
            try:
                self.det.KILL_SWITCH.write_text("")
                self.d.handle(self.line("%PARSER-5-CFGLOG_LOGGEDCMD: User:admin cmd:vlan 999"), "ev1")
                self.d.flush_pending()
                self.assertEqual(self.jobs, [])
            finally:
                self.det.KILL_SWITCH = old

    def test_change_lines_are_masked(self):
        self.d.handle(self.line("%PARSER-5-CFGLOG_LOGGEDCMD: User:admin cmd:username x password Secret-Pw-1 role network-operator"), "ev1")
        self.assertNotIn("Secret-Pw-1", json.dumps(self.d.watcher.pending))


class BuilderEventTest(unittest.TestCase):
    def test_only_changed_results_become_events(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "results.jsonl"
            rows = [{"record_id": "a" * 20, "device": "CC1", "at": NOW.isoformat(), "status": "no_change", "differences": []},
                    {"record_id": "b" * 20, "device": "CC1", "at": NOW.isoformat(), "status": "changed", "differences": ["Po13 멤버 Eth1/9 사라짐"],
                     "uncompared": [], "backup_diff_lines": 2, "config_change_event_ids": ["e1"], "config_changes": ["%PARSER x"], "job_id": "j"},
                    {"record_id": "c" * 20, "device": "CC9", "at": NOW.isoformat(), "status": "changed", "differences": ["x"]}]
            path.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")
            events = cv.load_events(path, {"192.0.2.2": "CC1"})
            self.assertEqual(len(events), 1)
            e = events[0]
            self.assertEqual((e["kind"], e["state"], e["event_id"], e["source_ip"]), ("change_verification", "active", "b" * 20, "192.0.2.2"))
            self.assertIn("Po13 멤버 Eth1/9 사라짐", e["raw"])
            self.assertIn("설정 diff 2줄", e["raw"])
            self.assertEqual(cv.load_events(Path(folder) / "none.jsonl", {}), [])

    def test_builder_point_kind_and_ai_skip(self):
        builder, state = load("incident_builder"), load("incident_state")
        self.assertIn("change_verification", builder.POINT_KINDS)
        self.assertIn("change_verification", state.AI_SKIP_KINDS)
        notify = load("notify_discord")
        self.assertEqual(notify.KIND_LABEL["change_verification"], "변경 작업 확인")

    def test_discord_message_reads_as_a_change_check(self):
        # 2026-12-06 fake-device screenshot: title showed "FNX config_verify" and 영향 대상 "FNX config_verify — down"
        notify = load("notify_discord")
        ev = {"kind": "change_verification", "differences": ["Po11 멤버 Eth1/5 P→D"], "uncompared": [], "backup_diff_lines": 3,
              "baseline_at": "2026-12-05T19:00:00+00:00", "baseline_reason": "daily", "config_change_event_ids": ["e1"],
              "config_changes": ["FNX %VSHD-5-VSHD_SYSLOG_CONFIG_I: Configured from vty by someone"]}
        incident = {"incident_id": "abc", "kind": "change_verification", "device": "FNX", "scope": "config_verify", "status": "open",
                    "time": "2026-12-06T08:00:00+00:00", "evidence": [ev],
                    "targets": [{"device": "FNX", "interface": None, "scope": "config_verify", "state": "active"}]}
        row = {"incident_id": "abc", "analysis_version": 1, "ai_status": "skipped"}
        embed = notify.build_payload(row, incident, "detected", {}, False, datetime(2026, 12, 6, 8, 10, tzinfo=timezone.utc))["embeds"][0]
        names = [f["name"] for f in embed["fields"]]
        self.assertEqual(embed["title"], "감지: 변경 작업 확인 — FNX")
        self.assertEqual(names[0], "작업 전후 차이")
        self.assertNotIn("영향 대상", names)
        self.assertIn("변경 작업 확인", next(f["value"] for f in embed["fields"] if f["name"] == "AI 분석"))
        body = json.dumps(embed, ensure_ascii=False)
        self.assertIn("Po11 멤버 Eth1/5 P→D", body)
        self.assertIn("설정 diff 3줄", body)
        self.assertNotIn("down", body)


if __name__ == "__main__":
    unittest.main()
