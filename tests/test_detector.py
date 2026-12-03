"""장비 없이 감지기 판단 로직 시험 (초안 nms-ansible/tests 22개를 서버 기준으로 맞춤, 2026-12-02).

시연 포트: 1F1 Et2/1(개인 스위치), 1F1 Et2/2·Et2/3(책상 허브 루프, 2026-12-02 1F2는 무선이 있어 제외). e0/x는 업링크.
"""
import json
import time
import sys
import unittest
from pathlib import Path

import yaml

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / "scripts"))
import detector  # noqa: E402

detector.log = lambda *_: None   # 시험 중 출력 끄기


def ev(ip, msg):
    return json.dumps({detector.EVENT_FIELDS["source_ip"]: ip, detector.EVENT_FIELDS["message"]: msg})


IP_1F1, IP_CC1 = "192.168.255.101", "192.168.255.2"
BPDU = "%PM-4-ERR_DISABLE: bpduguard error detected on Et2/1, putting Et2/1 in err-disable state"


class Clock:
    def __init__(self):
        self.t = time.mktime((2026, 12, 2, 9, 0, 0, 0, 0, -1))   # 오전 9시 고정 (하루 횟수 시험이 자정을 넘지 않게)

    def __call__(self):
        return self.t


class DetectorTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.clock = Clock()
        cfg = yaml.safe_load((BASE / "config" / "remediation.yaml").read_text(encoding="utf-8"))
        cfg["enabled"] = True                     # 운영 파일은 꺼진 채 시작하므로 시험에서만 켠다
        cfg["loop"]["hold_sec"] = 5               # 시험 시계는 5초 단위로 진행 (운영 값은 시연용 30초, 2026-12-02)
        self.policy = detector.RemediationPolicy(cfg)
        self.d = detector.Detector(detector.load_inventory(), self.policy,
                                   runner=self.fake_runner, clock=self.clock, threaded=False)
        import tempfile
        self.tmp = Path(tempfile.mkdtemp())
        detector.AUTOMATION_LOG = self.tmp / "automation-events.jsonl"
        detector.RESULT_DIRS = {"diagnose.yml": self.tmp, "port_recover.yml": self.tmp}
        detector.KILL_SWITCH = self.tmp / "STOP"

    def block(self, ip, msg=BPDU):
        """bpduguard 차단 로그를 넣고 보류 시간이 지난 뒤 판정 결과를 돌려준다."""
        self.assertEqual(self.d.handle(ev(ip, msg)), "pending")
        self.clock.t += 5
        out = self.d.flush_pending(self.clock())
        return out[0] if out else None

    def fake_runner(self, playbook, device, extra):
        self.calls.append((playbook, device, extra))
        return 0, ""

    # ── 진단 ──
    def test_link_down_runs_diagnose(self):
        self.assertEqual(self.d.handle(ev(IP_CC1, "%ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface Ethernet1/19 is down")), "diagnose")
        pb, dev, extra = self.calls[0]
        self.assertEqual((pb, dev, extra["event_type"], extra["intf"]), ("diagnose.yml", "CC1", "link_down", "Ethernet1/19"))

    def test_flapping_cooldown(self):
        msg = "%LINK-3-UPDOWN: Interface Ethernet0/1, changed state to down"
        results = [self.d.handle(ev(IP_1F1, msg)) for _ in range(20)]
        self.assertEqual(results.count("diagnose"), 1)
        self.clock.t += 301
        self.assertEqual(self.d.handle(ev(IP_1F1, msg)), "cooldown")   # 2026-12-02: 일반 장애 진단은 장비당 30분에 1번
        self.clock.t += 1500
        self.assertEqual(self.d.handle(ev(IP_1F1, msg)), "diagnose")

    def test_unknown_device_and_up_ignored(self):
        self.assertIsNone(self.d.handle(ev("10.9.9.9", "%LINK-3-UPDOWN: Interface Ethernet0/1, changed state to down")))
        self.assertIsNone(self.d.handle(ev(IP_1F1, "%LINK-3-UPDOWN: Interface Ethernet0/1, changed state to up")))
        self.assertIsNone(self.d.handle("not json"))
        self.assertEqual(self.calls, [])

    def test_busy_device_skipped(self):
        self.d.busy.add("1F1")
        self.assertEqual(self.d.handle(ev(IP_1F1, BPDU)), "pending")
        self.clock.t += 5
        self.assertEqual(self.d.flush_pending(self.clock()), [])   # 작업 중이면 버리지 않고 대기
        self.d.busy.discard("1F1")
        self.assertEqual(self.d.flush_pending(self.clock()), ["recover"])

    # ── 자동 복구 판정 ──
    def test_bpduguard_user_port_recovers(self):
        self.assertEqual(self.block(IP_1F1), "recover")
        pb, dev, extra = self.calls[0]
        self.assertEqual((pb, dev, extra["intf"], extra["cause"]), ("port_recover.yml", "1F1", "Et2/1", "bpduguard"))

    def test_long_interface_name_normalized(self):
        msg = "%PM-4-ERR_DISABLE: bpduguard error detected on Ethernet2/1, putting Ethernet2/1 in err-disable state"
        self.assertEqual(self.block(IP_1F1, msg), "recover")

    def test_uplink_pagp_flap_only_diagnose(self):
        msg = "%PM-4-ERR_DISABLE: pagp-flap error detected on Et0/0, putting Et0/0 in err-disable state"
        self.assertEqual(self.d.handle(ev(IP_1F1, msg)), "diagnose")

    def test_non_user_port_only_diagnose(self):
        msg = BPDU.replace("Et2/1", "Et0/3")      # 업링크(Po11 멤버)
        self.assertEqual(self.block(IP_1F1, msg), "diagnose")

    def test_port_cooldown_30min(self):
        self.assertEqual(self.block(IP_1F1), "recover")
        self.clock.t += 60
        self.assertEqual(self.block(IP_1F1), "diagnose")   # 30분 안 재차단 → 진단만
        self.clock.t += 1800
        self.assertEqual(self.block(IP_1F1), "recover")

    def test_daily_max_3(self):
        results = []
        for _ in range(5):
            results.append(self.block(IP_1F1))
            self.clock.t += 1801
        self.assertEqual(results.count("recover"), 3)

    def test_recent_admin_config_change_blocks(self):
        self.d.handle(ev(IP_1F1, "%PARSER-5-CFGLOG_LOGGEDCMD: User:admin  logged command:interface Et2/1"))
        self.clock.t += 120
        self.assertEqual(self.block(IP_1F1), "diagnose")
        self.clock.t += 600
        self.assertEqual(self.block(IP_1F1), "recover")

    def test_ansible_own_change_not_counted(self):
        detector.ANSIBLE_USER = "nmsbot"
        try:
            self.d.handle(ev(IP_1F1, "%PARSER-5-CFGLOG_LOGGEDCMD: User:nmsbot  logged command:no shutdown"))
            self.assertEqual(self.block(IP_1F1), "recover")
        finally:
            detector.ANSIBLE_USER = ""

    def test_storm_three_ports_on_different_switches(self):
        # 서로 다른 스위치 3곳에서 동시에 차단 → 루프는 아니지만 대량 차단 → 자동 복구 안 함
        self.policy.cfg["user_ports"].update({"2F1": ["Et0/5"], "3F1": ["Et0/6"]})
        self.d.handle(ev("192.168.255.103", BPDU.replace("Et2/1", "Et0/5")))
        self.d.handle(ev("192.168.255.105", BPDU.replace("Et2/1", "Et0/6")))
        self.d.handle(ev(IP_1F1, BPDU))
        self.clock.t += 5
        self.assertEqual(sorted(self.d.flush_pending(self.clock())), ["diagnose"] * 3)

    def test_disabled_policy(self):
        self.policy.cfg["enabled"] = False
        self.assertEqual(self.block(IP_1F1), "diagnose")

    def test_runner_crash_does_not_kill_detector(self):
        def boom(*_):
            raise RuntimeError("ssh 실패")
        self.d.runner = boom
        self.assertEqual(self.block(IP_1F1), "recover")
        self.assertNotIn("1F1", self.d.busy)        # 장비 잠금이 풀려야 다음 작업 가능


    # ── 시나리오 S1: 책상 허브 루프 ──
    def test_s1_two_ports_same_switch_is_loop(self):
        IP_1F2 = "192.168.255.102"
        self.assertEqual(self.d.handle(ev(IP_1F2, BPDU.replace("Et2/1", "Et2/1"))), "pending")
        self.clock.t += 0.2
        self.assertEqual(self.d.handle(ev(IP_1F2, BPDU.replace("Et2/1", "Et2/2"))), "pending")
        self.clock.t += 5
        self.assertEqual(self.d.flush_pending(self.clock()), ["loop"])
        pb, dev, extra = self.calls[0]
        self.assertEqual((pb, dev, extra["event_type"], extra["ports"]), ("diagnose.yml", "1F2", "l2_loop", ["Et2/1", "Et2/2"]))
        self.assertEqual(len(self.calls), 1)                      # 포트 복구는 한 번도 실행 안 됨

    # ── 2026-12-02 루프 즉시 판정 (운영 hold 30초) ──
    def hold30(self):
        self.policy.loop_cfg["hold_sec"] = 30

    def test_loop_with_user_port_is_never_recovered_after_30s_hold(self):
        # 버그 재현: hold 30초 > window 10초면 판정 시점에 두 포트가 창 밖 → Et2/1 이 단일 포트로 자동 복구됐다
        self.hold30()
        self.d.handle(ev(IP_1F1, BPDU))
        self.clock.t += 0.2
        self.d.handle(ev(IP_1F1, BPDU.replace("Et2/1", "Et2/2")))
        self.clock.t += 30
        self.d.flush_pending(self.clock())
        self.assertNotIn("port_recover.yml", [c[0] for c in self.calls])

    def test_loop_is_decided_immediately(self):
        self.hold30()
        self.d.handle(ev(IP_1F1, BPDU.replace("Et2/1", "Et2/3")))
        self.clock.t += 0.2
        self.d.handle(ev(IP_1F1, BPDU.replace("Et2/1", "Et2/2")))
        self.clock.t += 0.5
        self.assertEqual(self.d.flush_pending(self.clock()), ["loop"])    # 30초를 기다리지 않음
        self.assertEqual(self.calls[0][2]["ports"], ["Et2/3", "Et2/2"])

    def test_single_port_still_waits_hold(self):
        self.hold30()
        self.d.handle(ev(IP_1F1, BPDU))
        self.clock.t += 10
        self.assertEqual(self.d.flush_pending(self.clock()), [])          # 장비를 뺄 시간
        self.clock.t += 20
        self.assertEqual(self.d.flush_pending(self.clock()), ["recover"])

    def test_loop_still_found_when_device_was_busy(self):
        # 장비가 다른 작업 중이라 판정이 window(10초)보다 늦어져도 루프는 루프
        self.hold30()
        self.d.busy.add("1F1")
        self.d.handle(ev(IP_1F1, BPDU))
        self.clock.t += 0.2
        self.d.handle(ev(IP_1F1, BPDU.replace("Et2/1", "Et2/2")))
        self.clock.t += 20
        self.assertEqual(self.d.flush_pending(self.clock()), [])
        self.d.busy.discard("1F1")
        self.clock.t += 1
        self.assertEqual(self.d.flush_pending(self.clock()), ["loop"])
        self.assertNotIn("port_recover.yml", [c[0] for c in self.calls])

    def test_two_blocks_far_apart_are_not_a_loop(self):
        # 20초 간격 = 루프 아님: 첫 포트는 단일 포트로 판정, 두 번째 포트는 다시 보류
        self.hold30()
        self.d.handle(ev(IP_1F1, BPDU))
        self.clock.t += 20
        self.d.handle(ev(IP_1F1, BPDU.replace("Et2/1", "Et2/2")))
        self.clock.t += 10
        self.assertEqual(self.d.flush_pending(self.clock()), ["recover"])
        self.assertIn("1F1", self.d.pending)
        self.assertEqual(self.d.pending["1F1"]["ports"], ["Et2/2"])

    # ── 2026-12-02 C. MAC flapping: l2_loop 진단만, 장비+VLAN 10분, related_ports ──
    NXOS_FLAP = "%L2FM-2-L2FM_MAC_FLAP_DISABLE_LEARN: Disabling learning in vlan 255 for 120s due to too many mac moves"   # CC2 실제 원문
    IOS_FLAP = "%SW_MATM-4-MACFLAP_NOTIF: Host 0050.56a5.1234 in vlan 110 is flapping between port Et2/2 and port Et2/3"  # Cisco 문서 형식

    def test_mac_flap_info(self):
        self.assertEqual(detector.mac_flap_info(self.NXOS_FLAP), ("255", []))
        self.assertEqual(detector.mac_flap_info(self.IOS_FLAP), ("110", ["Et2/2", "Et2/3"]))
        self.assertEqual(detector.mac_flap_info("%L2FM-4-L2FM_MAC_MOVE: Mac 0050.56a5.1234 in vlan 255 has moved from Eth1/1 to Eth1/2"),
                         ("255", ["Eth1/1", "Eth1/2"]))

    def test_mac_flap_runs_loop_diagnosis_with_vlan_and_ports(self):
        self.assertEqual(self.d.handle(ev(IP_1F1, self.IOS_FLAP)), "diagnose")
        pb, dev, extra = self.calls[0]
        self.assertEqual((pb, dev, extra["event_type"], extra["vlan"], extra["ports"]), ("diagnose.yml", "1F1", "mac_flap", "110", ["Et2/2", "Et2/3"]))
        self.assertEqual(detector.KIND_OF["mac_flap"], "l2_loop")          # 루프 추적 명령 세트
        self.assertNotIn("port_recover.yml", [c[0] for c in self.calls])  # 자동 조치 없음
        self.assertNotIn("mac_flap", detector.PRIORITY)                     # 하루 접속 상한 안에서

    def test_mac_flap_cooldown_is_device_and_vlan_10_min(self):
        self.assertEqual(self.d.handle(ev(IP_CC1, self.NXOS_FLAP)), "diagnose")
        self.clock.t += 120
        self.assertEqual(self.d.handle(ev(IP_CC1, self.NXOS_FLAP)), "cooldown")
        self.assertEqual(self.d.handle(ev(IP_CC1, self.NXOS_FLAP.replace("vlan 255", "vlan 110"))), "diagnose")   # 다른 VLAN
        self.clock.t += 481
        self.assertEqual(self.d.handle(ev(IP_CC1, self.NXOS_FLAP)), "diagnose")                                   # 10분 지남

    def test_mac_flap_not_blocked_by_device_cooldown(self):
        self.assertEqual(self.d.handle(ev(IP_CC1, "%VPC-2-PEER_KEEP_ALIVE_RECV_FAIL: x")), "diagnose")
        self.clock.t += 60
        self.assertEqual(self.d.handle(ev(IP_CC1, self.NXOS_FLAP)), "diagnose")   # 장비 30분 제한과 따로

    def test_unreachable_status(self):
        self.assertEqual(detector.diag_status({"status": "failed", "outputs": [], "errors": [{"error": "timeout"}]}), "unreachable")
        self.assertEqual(detector.diag_status({"status": "failed", "outputs": [], "errors": [{"error": "unreachable"}, {"error": "refused"}]}), "unreachable")
        self.assertEqual(detector.diag_status({"status": "failed", "outputs": [], "errors": [{"error": "auth_failed"}]}), "failed")
        self.assertEqual(detector.diag_status({"status": "partial", "outputs": [1], "errors": [{"error": "timeout"}]}), "partial")

    def test_s1_wait_before_decide(self):
        self.d.handle(ev(IP_1F1, BPDU))
        self.clock.t += 2
        self.assertEqual(self.d.flush_pending(self.clock()), [])  # 5초 전에는 판단 안 함
        self.assertEqual(self.calls, [])

    def test_storm_control_cause_only_diagnose(self):
        msg = "%PM-4-ERR_DISABLE: storm-control error detected on Et2/1, putting Et2/1 in err-disable state"
        self.assertEqual(self.d.handle(ev(IP_1F1, msg)), "diagnose")

    def test_kill_switch_drops_pending(self):
        self.d.handle(ev(IP_1F1, BPDU))
        orig = detector.KILL_SWITCH
        detector.KILL_SWITCH = Path(__file__)                      # 존재하는 파일 = 정지 스위치 켜짐
        try:
            self.clock.t += 5
            self.assertEqual(self.d.flush_pending(self.clock()), ["killed"])
            self.assertEqual(self.calls, [])
        finally:
            detector.KILL_SWITCH = orig


    # ── Grafana 자동화 이력 ──
    def automation_lines(self):
        return [json.loads(l) for l in detector.AUTOMATION_LOG.read_text(encoding="utf-8").splitlines()]

    def test_automation_log_start_end_with_playbook_status(self):
        def runner(playbook, device, extra):     # 플레이북이 결과 JSON을 남긴 것처럼
            (self.tmp / f"{extra['event_id']}_{device}.json").write_text(json.dumps({"status": "recovered"}))
            return 0, ""
        self.d.runner = runner
        self.assertEqual(self.block(IP_1F1), "recover")
        lines = self.automation_lines()
        self.assertEqual([(l["phase"], l["status"]) for l in lines], [("start", "running"), ("end", "recovered")])
        self.assertEqual((lines[1]["job"], lines[1]["device"], lines[1]["intf"]), ("recover", "1F1", "Et2/1"))
        self.assertIn("duration_sec", lines[1])

    def test_automation_log_loop_job(self):
        IP_1F2 = "192.168.255.102"
        self.d.handle(ev(IP_1F2, BPDU.replace("Et2/1", "Et2/1")))
        self.d.handle(ev(IP_1F2, BPDU.replace("Et2/1", "Et2/2")))
        self.clock.t += 5
        self.d.flush_pending(self.clock())
        end = self.automation_lines()[-1]
        self.assertEqual((end["job"], end["ports"], end["status"]), ("loop", ["Et2/1", "Et2/2"], "ok"))

    def test_approved_recover_logged_as_manual(self):
        seen = []
        def runner(playbook, device, extra):
            seen.append((playbook, device, extra))
            (self.tmp / f"{extra['event_id']}_{device}.json").write_text(json.dumps({"status": "recovered"}))
            return 0, ""
        event_id, status = detector.approved_recover(runner, "1F1", "Ethernet2/2", "l2_loop", "User")
        self.assertEqual(status, "recovered")
        self.assertTrue(event_id.startswith("rem-manual-"))
        self.assertEqual(seen[0][2]["intf"], "Et2/2")
        end = self.automation_lines()[-1]
        self.assertEqual((end["job"], end["mode"], end["approved_by"], end["event_type"], end["status"]),
                         ("recover", "manual", "User", "l2_loop", "recovered"))
        with self.assertRaises(ValueError):
            detector.approved_recover(runner, "1F1", "Et2/2", "l2_loop", "")

    def test_automation_log_failure_recorded(self):
        def boom(*_):
            raise RuntimeError("ssh 실패")
        self.d.runner = boom
        self.block(IP_1F1)
        self.assertEqual(self.automation_lines()[-1]["status"], "failed")


class ServerFitTest(unittest.TestCase):
    """2026-12-02: 실제 서버 기준으로 맞춘 부분."""

    def setUp(self):
        self.cfg = yaml.safe_load((BASE / "config" / "remediation.yaml").read_text(encoding="utf-8"))

    def test_demo_ports_are_not_uplinks(self):
        import csv
        with open(BASE / "config/topology-links.csv", newline="", encoding="utf-8") as stream:
            links = {(r["a_device"], r["a_if"].lower().replace("e", "Et", 1)) for r in csv.DictReader(stream)}
        for device, ports in self.cfg["user_ports"].items():
            for port in ports:
                self.assertNotIn((device, port), links, f"{device} {port} is in topology-links.csv")
        self.assertEqual(self.cfg["user_ports"]["1F1"], ["Et2/1"])
        self.assertIsInstance(self.cfg["enabled"], bool)   # 2026-12-02 09:47 사용자 승인으로 켬
        self.assertLessEqual(self.cfg["loop"]["window_sec"], self.cfg["loop"]["hold_sec"])     # 루프는 즉시 판정, 단일 포트만 hold 대기

    def test_real_event_fields_and_inventory(self):
        self.assertEqual(detector.EVENT_FIELDS, {"source_ip": "source_ip", "message": "raw"})
        self.assertEqual(detector.EVENT_LOG, Path("/var/log/remote/network-events.jsonl"))
        by_ip = detector.load_inventory()
        self.assertEqual((by_ip["192.168.255.101"], by_ip["192.168.255.3"]), ("1F1", "CC2"))
        self.assertNotIn("127.0.0.1", by_ip)

    def test_loop_counts_bpduguard_only(self):
        self.cfg["loop"]["hold_sec"] = 5
        policy = detector.RemediationPolicy(self.cfg)
        policy.note_block("1F1", "Et0/0", 100, "pagp-flap")
        policy.note_block("1F1", "Et2/1", 101, "bpduguard")
        self.assertEqual(policy.loop_ports("1F1", 102), ["Et2/1"])

    def test_policy_reloads_and_broken_file_turns_it_off(self):
        import tempfile
        path = Path(tempfile.mkdtemp()) / "r.yaml"
        path.write_text(yaml.safe_dump({**self.cfg, "enabled": True}))
        policy = detector.RemediationPolicy(self.cfg, path)
        policy.reload()
        self.assertTrue(policy.cfg["enabled"])
        path.write_text("enabled: [")
        import os
        os.utime(path, (1, 1))
        policy.reload()
        self.assertFalse(policy.cfg["enabled"])

    def test_recovery_count_survives_restart(self):
        import tempfile
        state = Path(tempfile.mkdtemp()) / "state.json"
        detector.RemediationPolicy(self.cfg, state_file=state).record_run("1F1", "Et2/1", 1000.0)
        self.assertEqual(detector.RemediationPolicy(self.cfg, state_file=state).port_runs[("1F1", "Et2/1")], [1000.0])

    def test_follow_waits_for_the_end_of_a_line(self):
        import tempfile, threading
        path = Path(tempfile.mkdtemp()) / "e.jsonl"
        path.write_text("")
        got, gen = [], detector.follow(path)
        thread = threading.Thread(target=lambda: got.append(next(gen)), daemon=True)
        thread.start()
        time.sleep(0.2)
        with open(path, "a") as f:
            f.write('{"a": ')
            f.flush()
            time.sleep(0.7)
            f.write('1}\n')
        thread.join(5)
        # 2026-12-03: follow() yields (line, builder event id); the half line keeps its start offset (offset 0 here)
        self.assertEqual([line for line, _ in got], ['{"a": 1}\n'])
        import hashlib
        identity = f"{path.resolve()}:{path.stat().st_dev}:{path.stat().st_ino}"
        self.assertEqual(got[0][1], hashlib.sha256(f"{identity}:0:".encode() + b'{"a": 1}\n').hexdigest()[:20])

    def test_demo_on_1f1_only(self):
        # S2 then S1 on the same switch: the S2 port recovers, the two S1 ports are a loop and are never recovered automatically
        cfg = {**self.cfg, "enabled": True, "loop": {**self.cfg["loop"], "hold_sec": 5}}
        calls = []
        clock = Clock()
        d = detector.Detector(detector.load_inventory(), detector.RemediationPolicy(cfg), runner=lambda p, v, x: calls.append((p, v, x)) or (0, ""),
                              clock=clock, threaded=False)
        d.handle(ev(IP_1F1, BPDU))
        clock.t += 5
        self.assertEqual(d.flush_pending(clock()), ["recover"])
        clock.t += 120
        d.handle(ev(IP_1F1, BPDU.replace("Et2/1", "Et2/2")))
        d.handle(ev(IP_1F1, BPDU.replace("Et2/1", "Et2/3")))
        clock.t += 5
        self.assertEqual(d.flush_pending(clock()), ["loop"])
        self.assertEqual([(p, x.get("ports")) for p, _, x in calls], [("port_recover.yml", None), ("diagnose.yml", ["Et2/2", "Et2/3"])])

    def test_link_down_after_err_disable_is_covered(self):
        # 2026-12-02 09:42 1F1: ERR_DISABLE, then LINEPROTO / LINK-3-UPDOWN down two seconds later
        cfg = {**self.cfg, "enabled": True, "loop": {**self.cfg["loop"], "hold_sec": 5}}
        calls, clock = [], Clock()
        d = detector.Detector(detector.load_inventory(), detector.RemediationPolicy(cfg), runner=lambda p, v, x: calls.append(p) or (0, ""),
                              clock=clock, threaded=False)
        self.assertEqual(d.handle(ev(IP_1F1, BPDU)), "pending")
        clock.t += 2
        self.assertEqual(d.handle(ev(IP_1F1, "%LINK-3-UPDOWN: Interface Ethernet2/1, changed state to down")), "covered")
        clock.t += 3
        self.assertEqual(d.flush_pending(clock()), ["recover"])
        self.assertEqual(calls, ["port_recover.yml"])
        clock.t += 60
        self.assertEqual(d.handle(ev(IP_1F1, "%LINK-3-UPDOWN: Interface Ethernet2/2, changed state to down")), "diagnose")  # another port

    def test_real_nxos_mac_flap_shape(self):
        self.assertEqual(detector.classify("%L2FM-2-L2FM_MAC_FLAP_DISABLE_LEARN: Disabling learning in vlan 255 for 120s")[0], "mac_flap")
        self.assertIsNone(detector.classify("%L2FM-2-L2FM_MAC_FLAP_RE_ENABLE_LEARN: Re-enabling learning in vlan 255")[0])


if __name__ == "__main__":
    unittest.main()
