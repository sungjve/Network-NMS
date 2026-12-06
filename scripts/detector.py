#!/usr/bin/env python3
"""
NMS 빠른 감지기 — Syslog 이벤트를 보고 Ansible 진단·자동 복구를 실행한다.

  network-events.jsonl (rsyslog 출력) 의 새 줄만 따라 읽기
    → 장애 유형 판별 (EEM 대신 서버가 판단)
    → err-disabled(bpduguard)이고 복구 조건을 모두 통과 → port_recover.yml (증거 저장 + 복구)
    → 그 밖의 장애                                  → diagnose.yml (읽기 전용 진단)
    → 결과 JSON은 data/evidence/diag, data/remediation 에 저장 (비밀값은 가린 뒤)

이 프로그램은 사건을 만들지 않는다. 사건·Discord·AI는 기존 Incident Builder가 맡는다.
감지기가 죽어도 수집·사건·알림은 그대로 돈다.

2026-12-02 서버 반영(초안 nms-ansible/ 기준):
  - 입력: /var/log/remote/network-events.jsonl, 필드 source_ip·raw. 주소 → 장비는 inventory.csv(현재 주소).
  - Ansible은 기존 컨테이너(network-nms-ansible:1)를 evidence_collect.run_ansible로 실행. IOS 1F1·1F2는 telnet.
  - 진단 명령은 config/collect.yaml(show만 허용, 파이프 금지). 접속은 기존 하루 상한(daily_max_devices)을 같이 쓴다.
  - 자동화 이력: data/automation/automation-events.jsonl + Loki(source_kind=automation)로 바로 보냄(Alloy 변경 없음).
  - remediation.yaml은 판단할 때마다 다시 읽는다(enabled: false가 즉시 적용). 복구 횟수는 파일에 남겨 재시작 뒤에도 유지.
"""
import csv
import importlib.util
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from collections import defaultdict, deque
from pathlib import Path

import yaml  # PyYAML
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))

# ── 설정 ──────────────────────────────────────────────
BASE = Path(__file__).resolve().parent.parent
EVENT_LOG = Path(os.environ.get("NMS_EVENT_LOG", "/var/log/remote/network-events.jsonl"))
INVENTORY = BASE / "inventory.csv"
REMEDIATION_CFG = BASE / "config" / "remediation.yaml"
KILL_SWITCH = Path(os.environ.get("NMS_DIAG_DISABLE", str(BASE / "data/remediation/STOP")))  # 이 파일이 있으면 아무것도 실행 안 함
ANSIBLE_USER = ""          # main()에서 .env의 NMS_SSH_USER로 채움 (Ansible 자신의 설정 변경 로그는 관리자 작업으로 안 셈)

# 자동화 작업마다 한 줄 → data/automation/automation-events.jsonl, 그리고 Loki(source_kind=automation)로 바로
AUTOMATION_LOG = BASE / "data/automation/automation-events.jsonl"
RESULT_DIRS = {"diagnose.yml": BASE / "data/evidence/diag", "port_recover.yml": BASE / "data/remediation",
               "verify.yml": BASE / "data/verify/jobs"}   # 2026-12-06 change check (change_verify.py)
STATE_FILE = BASE / "data/remediation/state.json"   # 포트별 복구 시각 (재시작 뒤에도 30분·하루 3회 유지)

DIAG_COOLDOWN_SEC = 300     # 같은 장비·유형·포트 진단은 5분에 1번
PLAYBOOK_TIMEOUT_SEC = 150
PRIORITY = {"port_err_disabled", "l2_loop"}   # 시연 대상. 다른 장애의 진단은 장비당 10분에 1번
DEVICE_COOLDOWN_SEC = 1800   # 운영 로그 재생(11-28~12-02): 10분이면 하루 약 250회 → 30분

EVENT_FIELDS = {"source_ip": "source_ip", "message": "raw"}

# ── 장애 유형 판별 규칙 (Syslog mnemonic → 유형) ──
INTF = r"(?P<intf>[A-Za-z\-]+\d+(?:/\d+){0,3}(?:\.\d+)?)"
RULES = [
    ("port_err_disabled", re.compile(r"%PM-4-ERR_DISABLE: (?P<cause>[\w\-]+) error detected on " + INTF)),
    ("port_channel",      re.compile(r"%(?:EC|ETH_PORT_CHANNEL)-\d-\S+.*?(?:Port-channel|port-channel)\s?(?P<intf>\d+)")),
    ("link_down",         re.compile(r"%LINK-3-UPDOWN: Interface " + INTF + r", changed state to down")),
    ("link_down",         re.compile(r"%ETHPORT-5-IF_DOWN\S*: Interface " + INTF)),
    ("ospf",              re.compile(r"%OSPF-5-ADJCHG: .*? on " + INTF + r" from FULL")),
    ("bgp",               re.compile(r"%BGP-5-ADJCHANGE: neighbor \S+ .*Down")),
    ("hsrp",              re.compile(r"%(?:HSRP|STANDBY)-\d-STATECHANGE: " + INTF)),
    ("vpc",               re.compile(r"%VPC-\d-\S+")),
    ("mac_flap",          re.compile(r"%(?:SW_MATM-\d-MAC_?(?:FLAP|MOVE)\S*|L2FM-\d-L2FM_MAC_(?:FLAP_DISABLE_LEARN|MOVE)\S*)")),
    ("asa_failover",      re.compile(r"%ASA-\d-(?:104001|104002|105005|105008|105009)")),
]
# 설정 변경 로그 (onboarding에서 넣은 archive log config가 남기는 것)
CONFIG_CHANGE = re.compile(r"%(?:PARSER-5-CFGLOG_LOGGEDCMD|SYS-5-CONFIG_I)\b")
CONFIG_USER = re.compile(r"User:\s*(\S+?)[,\s]|by (\S+) on")

# IOS 긴 이름 → show interfaces status 에 나오는 짧은 이름
SHORT_NAMES = [("GigabitEthernet", "Gi"), ("FastEthernet", "Fa"), ("Ethernet", "Et")]


def short_intf(name):
    for long, short in SHORT_NAMES:
        if name.startswith(long):
            return short + name[len(long):]
    return name


MAC_FLAP_VLAN = re.compile(r"\bvlan\s+(\d+)", re.I)
MAC_FLAP_PORTS = [re.compile(r"between port (\S+?),? and port (\S+)"),   # IOS SW_MATM-4-MACFLAP_NOTIF (Cisco 문서 형식, PNET 원문 미확인)
                  re.compile(r"moved from (\S+?),? to (\S+)")]            # NX-OS L2FM_MAC_MOVE (mac-move 알림을 켠 장비, 원문 미확인)
MAC_FLAP_COOLDOWN_SEC = 600   # 장비+VLAN 10분에 1번 (11-28~30 운영 로그 재생: 58건 → 진단 24회, 하루 최대 12회)


def mac_flap_info(message):
    """(VLAN, 포트 목록). NX-OS L2FM_MAC_FLAP_DISABLE_LEARN 실제 원문에는 포트가 없다 → []. 포트를 지어내지 않는다."""
    vlan = MAC_FLAP_VLAN.search(message)
    for pattern in MAC_FLAP_PORTS:
        m = pattern.search(message)
        if m:
            return (vlan[1] if vlan else ""), [p.rstrip(".,") for p in m.groups()]
    return (vlan[1] if vlan else ""), []


def diag_status(record):
    """진단 결과 상태. 출력이 하나도 없고 접속 문제(시간 초과·연결 불가·거부)뿐이면 unreachable — 관리 경로 영향의 근거 (2026-12-02)."""
    errors = {e.get("error") for e in record.get("errors") or []}
    if record.get("status") == "failed" and not record.get("outputs") and errors and errors <= {"timeout", "unreachable", "refused"}:
        return "unreachable"
    return record.get("status") or "failed"


def classify(message):
    """(유형, 인터페이스, 원인) — 해당 없으면 (None, None, None)"""
    for event_type, pattern in RULES:
        m = pattern.search(message)
        if m:
            g = m.groupdict()
            intf = g.get("intf") or ""
            if event_type == "port_channel" and intf.isdigit():
                intf = f"Port-channel{intf}"
            return event_type, intf, g.get("cause")
    return None, None, None


def load_inventory(path=INVENTORY):
    """inventory.csv의 현재 관리 주소 → 장비 이름 (사건 처리와 같은 목록, 시험 장비 제외)."""
    with open(path, newline="", encoding="utf-8") as stream:
        return {r["source_ip"]: r["device"] for r in csv.DictReader(stream)
                if r.get("source_ip") and r.get("device") and r.get("source_kind") == "network" and r.get("environment") != "test"}


class RemediationPolicy:
    """Notion 설계 6절 — 하나라도 아니면 자동 복구하지 않는다."""

    def __init__(self, cfg, path=None, state_file=None):
        self.cfg, self.path, self.state_file, self.mtime = cfg, path, state_file, None
        self.lim = cfg["limits"]
        self.loop_cfg = cfg["loop"]
        self.port_runs = defaultdict(list)        # (장비, 포트) → 복구 시각 목록
        if state_file and Path(state_file).exists():
            try:
                for key, times in json.loads(Path(state_file).read_text(encoding="utf-8")).items():
                    self.port_runs[tuple(key.split("|", 1))] = list(times)
            except (OSError, ValueError):
                pass
        self.last_config_change = {}              # 장비 → 마지막 사람 설정 변경 시각
        self.recent_blocks = deque()              # (시각, 장비, 포트) — 동시 다발 차단 감지

    def reload(self):
        """remediation.yaml이 바뀌었으면 다시 읽는다 (enabled: false가 재시작 없이 적용)."""
        if not self.path:
            return
        try:
            mtime = Path(self.path).stat().st_mtime
            if mtime != self.mtime:
                self.cfg = yaml.safe_load(Path(self.path).read_text(encoding="utf-8"))
                self.lim, self.loop_cfg, self.mtime = self.cfg["limits"], self.cfg["loop"], mtime
        except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as error:   # 깨진 설정 = 자동 복구 안 함
            self.cfg = {**self.cfg, "enabled": False}
            log(f"remediation.yaml 읽기 실패 — 자동 복구 끔: {type(error).__name__}")

    def note_config_change(self, device, message, now):
        m = CONFIG_USER.search(message)
        user = next((u for u in (m.groups() if m else ()) if u), "")
        if ANSIBLE_USER and user == ANSIBLE_USER:
            return False                           # Ansible 자신의 변경은 관리자 작업으로 보지 않음
        self.last_config_change[device] = now
        return True

    def note_block(self, device, intf, now, cause="bpduguard"):
        self.recent_blocks.append((now, device, intf, cause))
        while self.recent_blocks and now - self.recent_blocks[0][0] > self.lim["storm_window_sec"]:
            self.recent_blocks.popleft()

    def loop_ports(self, device, now):
        """같은 장비에서 window_sec 안에 bpduguard로 err-disabled 된 서로 다른 포트 (다른 원인은 세지 않음)"""
        w = self.loop_cfg["window_sec"]
        ports = []
        for t, d, i, cause in self.recent_blocks:
            if d == device and now - t <= w and cause == "bpduguard" and i not in ports:
                ports.append(i)
        return ports

    def decide(self, device, intf, cause, now):
        """(실행 여부, 이유)"""
        c, lim = self.cfg, self.lim
        if not c.get("enabled", False):
            return False, "자동 복구 꺼짐(enabled: false)"
        if cause not in c["allowed_causes"]:
            return False, f"허용 원인 아님({cause})"
        if device not in c["allowed_devices"]:
            return False, "허용 장비 아님"
        if intf not in (c["user_ports"].get(device) or []):
            return False, "사용자 포트 목록에 없음(업링크·묶음 멤버일 수 있음)"
        ports = {(d, i) for _, d, i, _ in self.recent_blocks}
        if len(ports) >= lim["storm_ports"]:
            return False, f"{lim['storm_window_sec']}초 안에 차단 포트 {len(ports)}개 — 관리자에게 넘김"
        changed = self.last_config_change.get(device)
        if changed and now - changed < lim["recent_config_change_sec"]:
            return False, "최근 10분 안에 설정 변경 — 관리자 작업 중일 수 있음"
        runs = self.port_runs[(device, intf)]
        if runs and now - runs[-1] < lim["per_port_cooldown_sec"]:
            return False, "같은 포트 30분 안에 이미 복구 시도"
        today = time.strftime("%Y-%m-%d", time.localtime(now))
        if sum(1 for t in runs if time.strftime("%Y-%m-%d", time.localtime(t)) == today) >= lim["per_port_daily_max"]:
            return False, "같은 포트 오늘 복구 횟수 초과"
        return True, "조건 모두 통과"

    def record_run(self, device, intf, now):
        self.port_runs[(device, intf)].append(now)
        if self.state_file:
            try:
                Path(self.state_file).parent.mkdir(parents=True, exist_ok=True)
                cut = now - 2 * 86400
                Path(self.state_file).write_text(json.dumps({f"{d}|{i}": [x for x in v if x > cut] for (d, i), v in self.port_runs.items()}))
            except OSError as error:
                log(f"복구 기록 저장 실패: {error}")


def _sibling(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


KIND_OF = {"port_err_disabled": "port_err_disabled", "l2_loop": "l2_loop", "link_down": "interface_link_failure",
           "port_channel": "port_channel_down", "vpc": "vpc_peer_link_down", "hsrp": "hsrp_role_change",
           "mac_flap": "l2_loop", "asa_failover": "asa_failover", "reboot": "device_restart"}


class AnsibleRunner:
    """실제 실행. 기존 컨테이너·known_hosts·.env 계정·하루 접속 상한을 그대로 쓴다. 시험에서는 가짜 함수로 바꿔 끼운다."""

    def __init__(self):
        self.ec = _sibling("evidence_collect")
        self.config = self.ec.load_config()
        self.inventory = self.ec.read_inventory(INVENTORY)
        values = self.ec.env_values([self.config.get("user_env"), self.config.get("password_env"), self.config.get("enable_env")])
        self.credentials = {"user": values.get(self.config.get("user_env"), ""), "password": values.get(self.config.get("password_env"), ""),
                            "enable": values.get(self.config.get("enable_env"), "")}
        self.literals = self.ec.secret_values() + [v for v in self.credentials.values() if len(v or "") >= 4 and v != self.credentials["user"]]
        self.evidence_dir = BASE / "data/evidence"
        self.known_hosts = BASE / "data/ansible/known_hosts"

    def can_login(self, device):
        row = self.inventory.get(device)
        return bool(row) and (row["os"] in (self.config.get("only_os") or []) or device in self.ec.telnet_devices(self.config))

    def __call__(self, playbook, device, extra):
        ec, now = self.ec, time.time()
        if not self.can_login(device):
            return 0, "no_login"
        priority = playbook == "port_recover.yml" or extra.get("event_type") in PRIORITY   # 시연 대상은 하루 상한에 막히지 않게
        if not priority and ec.sessions_today(self.evidence_dir, datetime.fromtimestamp(now, timezone.utc)) >= int(self.config.get("daily_max_devices") or 200):
            return 0, "daily_cap"
        with USAGE_LOCK:                             # 동시 작업이 같은 파일을 읽고 쓰므로 (2026-12-02)
            ec.write_json(self.evidence_dir / "usage.json", {"day": datetime.now(KST).date().isoformat(),
                                                              "sessions": ec.sessions_today(self.evidence_dir, datetime.now(timezone.utc)) + 1})
        if playbook == "verify.yml":                 # 2026-12-06 변경 작업 확인: 읽기 전용(상태 show + 사후 백업)
            cv = _sibling("change_verify")
            cb = cv._sibling("config_backup")
            backup_config = cb.load_config()
            result = cv.run_check(device, self.inventory[device]["os"], extra, self.inventory, cv.load_config(), backup_config,
                                  lambda jobs: cb.run_backup(jobs, self.inventory, backup_config, self.known_hosts, self.credentials,
                                                             BASE / "data/configs/.work"), self.literals)
            record = {"event_id": extra["event_id"], "device": device, "phase": extra["phase"], "status": result["status"],
                      **{k: result[k] for k in ("differences", "uncompared", "backup_diff_lines", "record_id") if k in result},
                      "started": datetime.fromtimestamp(now, KST).isoformat(), "finished": datetime.now(KST).isoformat()}
            ec.write_json(RESULT_DIRS[playbook] / f"{extra['event_id']}_{device}.json", record)
            return (1 if result["status"] == "missing" else 0), result["status"]
        if playbook == "port_recover.yml":
            if device not in ec.telnet_devices(self.config):
                return 1, "not_a_telnet_access_switch"
            raw = ec.run_ansible({device: []}, self.inventory, self.config, self.known_hosts, self.credentials, self.evidence_dir / ".work",
                                 "port_recover_telnet.yml", {k: extra[k] for k in ("intf", "cause", "event_id", "approved_by", "dry_run") if k in extra})
            got = raw.get(device) or {}
            record = {"event_id": extra["event_id"], "device": device, "interface": extra.get("intf"), "cause": extra.get("cause"),
                      "mode": "manual" if extra.get("approved_by") else "auto", "approved_by": extra.get("approved_by", ""),
                      "status": dry_status(got), "reason": got.get("reason") or got.get("error", ""),
                      "still_errdisabled": got.get("still_errdisabled"),
                      "evidence": ec.mask(got.get("evidence", ""), self.literals), "watch": ec.mask(got.get("watch", ""), self.literals),
                      "started": datetime.fromtimestamp(now, KST).isoformat(), "finished": datetime.now(KST).isoformat()}
        else:
            kind = KIND_OF.get(extra["event_type"], extra["event_type"])
            incident = {"kind": kind, "targets": [{"device": device, "interface": i} for i in ([extra.get("intf")] + list(extra.get("ports") or [])) if i]}
            commands = ec.commands_for(incident, device, self.inventory[device]["os"], self.config)
            raw = ec.run_split({device: commands}, self.inventory, self.config, self.known_hosts, self.credentials, self.evidence_dir / ".work")
            record = ec.device_record(device, self.inventory[device]["os"], raw.get(device) or {"error": "no_output"}, self.literals,
                                      datetime.now(timezone.utc))
            record = {"event_id": extra["event_id"], "event_type": extra["event_type"], "interface": extra.get("intf", ""),
                      "related_ports": extra.get("ports", []), **record}
            record["status"] = diag_status(record)
            if extra.get("event_type") == "mac_flap":
                record["vlan"] = extra.get("vlan", "")
                if not extra.get("ports"):
                    record["related_ports_note"] = "로그 원문에 포트가 없음(NX-OS L2FM) — 진단 출력의 mac address-table·spanning-tree로 확인"
        ec.write_json(RESULT_DIRS[playbook] / f"{extra['event_id']}_{device}.json", record)
        return (0 if record["status"] not in ("failed",) else 1), record["status"]


class Detector:
    def __init__(self, by_ip, policy, runner=None, clock=time.time, threaded=True):
        self.by_ip = by_ip
        self.policy = policy
        self.runner = runner or AnsibleRunner()
        self.clock = clock
        self.threaded = threaded
        self.last_diag = {}         # (장비, 유형, 포트) → 마지막 진단 시각
        self.last_device = {}       # 장비 → 마지막 일반 진단 시각 (시연 대상이 아닌 장애)
        self.busy = set()           # 지금 작업 중인 장비 (장비당 동시 1개)
        self.pending = {}           # 장비 → {"since": 시각, "ports": [...]}  bpduguard 보류
        self.calls_inline = []      # threaded=False(시험)일 때 실행 대기 작업
        self.lock = threading.Lock()
        self.watcher = None         # 2026-12-06 변경 작업 확인(change_verify.ChangeWatcher). main()에서 config/verify.yaml로 켬
        self.mask = _sibling("evidence_collect").mask

    def handle(self, line, event_id=None):
        """event_id: the incident builder's id of this input line (LineReader). Jobs keep it as trigger_event_ids."""
        r = self._handle(line, event_id)
        if not self.threaded:
            self.run_inline()
        return r

    def _handle(self, line, event_id=None):
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            return None
        device = self.by_ip.get(ev.get(EVENT_FIELDS["source_ip"]))
        msg = ev.get(EVENT_FIELDS["message"], "")
        if not device:
            return None                             # 인벤토리에 없는 장비는 무시
        now = self.clock()

        self.policy.reload()
        if CONFIG_CHANGE.search(msg):
            if self.policy.note_config_change(device, msg, now) and self.watcher is not None:
                with self.lock:                     # 사람의 변경만: 작업 직후 참고 스냅샷, 마지막 변경 10분 뒤 사후 점검
                    self.watcher.note_change(device, now, event_id, self.mask(msg[:300]))
            return None

        event_type, intf, cause = classify(msg)
        if not event_type:
            return None
        if event_type == "port_err_disabled":
            intf = short_intf(intf)
            self.policy.note_block(device, intf, now, cause)
            if cause == "bpduguard":
                # 바로 판단하지 않고 hold_sec 동안 보류 → 같은 장비의 다른 포트가 연달아 막히면 루프로 판정
                with self.lock:
                    self.pending.setdefault(device, {"since": now, "ports": []})
                    self.pending[device]["last"] = now  # 루프 판정 기준 시각 (판정이 늦어져도 차단 시각 기준으로 센다)
                    if intf not in self.pending[device]["ports"]:
                        self.pending[device]["ports"].append(intf)
                    if event_id:
                        self.pending[device].setdefault("triggers", {}).setdefault(intf, event_id)
                return "pending"

        if event_type == "link_down" and self._err_disabled_port(device, short_intf(intf), now):
            return "covered"    # 2026-12-02 실기: 차단 2초 뒤 오는 링크 다운이 먼저 진단을 잡아 복구가 13초 늦어졌다
        with self.lock:
            if KILL_SWITCH.exists():
                log(f"정지 스위치 켜짐 — 건너뜀 {device} {event_type}")
                return "killed"
            if device in self.busy:
                return "busy"
            if event_type == "port_err_disabled":
                _, reason = self.policy.decide(device, intf, cause, now)   # bpduguard 외 원인 → 진단만
                log(f"자동 복구 안 함 {device} {intf}: {reason}")
            triggers = [event_id] if event_id else []
            if event_type == "mac_flap":
                vlan, ports = mac_flap_info(msg)
                return self._diagnose_locked(device, event_type, "", now, ports=ports, vlan=vlan, triggers=triggers)
            return self._diagnose_locked(device, event_type, intf, now, triggers=triggers)

    def _err_disabled_port(self, device, intf, now, window=30):
        """이 포트가 방금 err-disabled 됐거나 판정을 기다리는 중이면 True (링크 다운은 그 결과일 뿐)."""
        with self.lock:
            if intf in (self.pending.get(device) or {}).get("ports", []):
                return True
        return any(d == device and i == intf and now - t <= window for t, d, i, _ in self.policy.recent_blocks)

    def flush_pending(self, now=None):
        """보류한 bpduguard 차단을 판정한다. 1초마다 호출 (시험에서는 직접 호출)."""
        r = self._flush(now)
        self._verify_tick(self.clock() if now is None else now)
        if not self.threaded:
            self.run_inline()
        return r

    def _flush(self, now=None):
        now = self.clock() if now is None else now
        self.policy.reload()
        hold = self.policy.loop_cfg["hold_sec"]
        actions = []
        with self.lock:
            for device in list(self.pending):
                p = self.pending[device]
                # 2026-12-02: 루프(같은 장비 bpduguard 포트 window_sec 안 min_ports개 이상)는 hold를 기다리지 않고 바로 판정.
                # hold는 단일 포트에서 장비를 뺄 시간을 주는 값이다. 루프 포트는 판정 시각이 아니라 마지막 차단 시각 기준으로 센다
                # (hold 30초 > window 10초가 되면서 판정 때 두 포트가 창 밖으로 빠져 단일 포트로 처리되던 문제).
                loop_ports = self.policy.loop_ports(device, p.get("last", p["since"]))
                is_loop = len(loop_ports) >= self.policy.loop_cfg["min_ports"]
                if now - p["since"] < hold and not is_loop:
                    continue
                if KILL_SWITCH.exists():
                    del self.pending[device]
                    actions.append("killed")
                    continue
                if device in self.busy:
                    continue                        # 작업이 끝나면 다음 틱에 다시 판정 (버리지 않음)
                del self.pending[device]
                known = p.get("triggers", {})

                if is_loop:
                    log(f"L2 루프 의심 {device} {loop_ports} — 자동 복구 안 함, 루프 추적 진단")
                    actions.append(self._diagnose_locked(device, "l2_loop", "", now, ports=loop_ports,
                                                         triggers=[known[i] for i in loop_ports if i in known]))
                    continue

                intf = p["ports"][0]
                if p["ports"][1:]:                  # 루프가 아닌 다른 포트(멀리 떨어진 차단)는 따로 다시 보류
                    self.pending[device] = {"since": now, "last": p.get("last", now), "ports": p["ports"][1:],
                                            "triggers": {i: known[i] for i in p["ports"][1:] if i in known}}
                triggers = [known[intf]] if intf in known else []
                ok, reason = self.policy.decide(device, intf, "bpduguard", now)
                if ok:
                    self.policy.record_run(device, intf, now)
                    extra = {"intf": intf, "cause": "bpduguard"}
                    if triggers:
                        extra["trigger_event_ids"] = triggers
                    actions.append(self._start_locked(device, "recover", "port_recover.yml", extra))
                else:
                    log(f"자동 복구 안 함 {device} {intf}: {reason}")
                    actions.append(self._diagnose_locked(device, "port_err_disabled", intf, now, triggers=triggers))
        return actions

    def _diagnose_locked(self, device, event_type, intf, now, ports=None, vlan=None, triggers=None):
        if event_type == "mac_flap":                # 장비+VLAN 10분, 장비별 30분 제한과는 따로 (하루 상한은 적용)
            key = (device, event_type, vlan or "")
            if now - self.last_diag.get(key, -1e18) < MAC_FLAP_COOLDOWN_SEC:
                return "cooldown"
            self.last_diag[key] = now
            extra = {"event_type": event_type, "intf": "", "vlan": vlan or "", "ports": list(ports or [])}
            if triggers:
                extra["trigger_event_ids"] = list(triggers)
            return self._start_locked(device, "diagnose", "diagnose.yml", extra)
        key = (device, event_type, intf)
        if now - self.last_diag.get(key, -1e18) < DIAG_COOLDOWN_SEC:
            return "cooldown"                       # flapping 폭주 방지
        if event_type not in PRIORITY:
            if now - self.last_device.get(device, -1e18) < DEVICE_COOLDOWN_SEC:
                return "cooldown"                   # 일반 장애 진단은 장비당 30분에 1번 (2026-12-02 운영 로그 재생으로 정함)
            self.last_device[device] = now
        self.last_diag[key] = now
        extra = {"event_type": event_type, "intf": intf}
        if ports:
            extra["ports"] = ports
        if triggers:
            extra["trigger_event_ids"] = list(triggers)
        return self._start_locked(device, "loop" if event_type == "l2_loop" else "diagnose", "diagnose.yml", extra)

    def _verify_tick(self, now):
        """변경 작업 확인(2026-12-06): 처음 변경 로그 → 참고 스냅샷, 마지막 변경 뒤 settle 초 동안 조용 → 사후 점검.
        같은 장비의 진단·복구 작업과 겹치지 않는다(busy). 정지 스위치가 있으면 시작하지 않는다."""
        if self.watcher is None:
            return
        with self.lock:
            if KILL_SWITCH.exists():
                return
            for device, phase in self.watcher.due(now, self.busy):
                info = self.watcher.begin(device, phase)
                job_id = f"verify-{time.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}"
                triggers = list(info["change_event_ids"])
                if phase == "post":   # 결과 사건의 근거 ID — NMS 6이 이 작업을 그 사건에 붙인다
                    triggers.append(_sibling("change_verify").record_id(device, job_id))
                extra = {"event_type": "change_verify_start" if phase == "start" else "change_verify", "intf": "", "event_id": job_id,
                         **info, "trigger_event_ids": triggers}
                self._start_locked(device, "verify", "verify.yml", extra)

    def _start_locked(self, device, action, playbook, extra):
        """self.lock 을 잡은 상태에서 호출. 장비를 busy로 표시하고 플레이북 실행."""
        self.busy.add(device)
        prefix = "rem" if action == "recover" else "diag"
        extra.setdefault("event_id", f"{prefix}-{time.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}")
        if self.threaded:
            threading.Thread(target=self._run, args=(device, playbook, extra), daemon=True).start()
        else:
            self.calls_inline.append((device, playbook, extra))   # 시험 모드: 잠금 밖에서 실행
        return action

    def run_inline(self):
        """시험 모드에서 쌓인 작업을 실행 (잠금 밖)."""
        while self.calls_inline:
            self._run(*self.calls_inline.pop(0))

    def _run(self, device, playbook, extra):
        try:
            run_job(self.runner, device, playbook, extra)
        finally:
            with self.lock:
                self.busy.discard(device)
                if playbook == "verify.yml" and self.watcher is not None:
                    self.watcher.finished(device, extra["phase"], extra["last_seen"])


def run_job(runner, device, playbook, extra):
    """작업 하나를 실행하고 시작·끝을 자동화 이력(파일 + Loki)에 남긴다. 감지기 자동 작업과 관리자 승인 복구가 함께 쓴다."""
    t0 = time.time()
    job = "recover" if playbook == "port_recover.yml" else "verify" if playbook == "verify.yml" else \
        ("loop" if extra.get("event_type") == "l2_loop" else "diagnose")
    base = {"event_id": extra["event_id"], "device": device, "job": job,
            "event_type": extra.get("event_type", "port_err_disabled"), "intf": extra.get("intf", ""),
            "ports": extra.get("ports", []), "mode": "manual" if extra.get("approved_by") else "auto"}
    if extra.get("approved_by"):
        base["approved_by"] = extra["approved_by"]
    if extra.get("request_id"):
        base["request_id"] = extra["request_id"]
    if extra.get("vlan"):
        base["vlan"] = extra["vlan"]
    if extra.get("dry_run"):
        base["dry_run"] = True
    if extra.get("trigger_event_ids"):          # 2026-12-03: builder event ids of the lines that started this job
        base["trigger_event_ids"] = list(extra["trigger_event_ids"])
    log(f"시작 {extra['event_id']} {device} {playbook} {extra.get('intf', '')}")
    write_automation({**base, "phase": "start", "status": "running"})
    rc, status = None, "failed"
    try:
        rc, tail = runner(playbook, device, extra)
        status = tail if tail in ("no_login", "daily_cap") else result_status(playbook, extra["event_id"], device, rc)
        log(f"종료 {extra['event_id']} rc={rc} {status} {time.time() - t0:.1f}s")
        if rc != 0:
            log(tail)
    except subprocess.TimeoutExpired:
        status = "timeout"
        log(f"시간 초과 {extra['event_id']}")
    except Exception as e:                      # 감지기는 죽지 않는다
        log(f"실행 오류 {extra['event_id']}: {e}")
    finally:
        write_automation({**base, "phase": "end", "status": status, "rc": rc,
                          "duration_sec": round(time.time() - t0, 1)})
    return status


class WebApprovals:
    """Requests from the web page (recover_requests.py). The page holds no credentials; everything is checked again here.

    check   -> dry_run (evidence only). A passing check (port still err-disabled) is remembered for CHECK_VALID.
    recover -> real recovery, only after a passing check of the same device and port.
    Every request gets one automation line with its request_id (rejected ones too) so the page can show the result.
    """

    def __init__(self, detector, runner, devices, clock=time.time):
        self.d, self.runner, self.devices, self.clock = detector, runner, set(devices), clock
        self.rr = _sibling("recover_requests")
        self.checked = {}          # (device, intf) -> time of the last passing check
        self.done = set()          # request ids already handled in this process

    def reject(self, row, reason):
        log(f"승인 요청 거절 {row.get('request_id')}: {reason}")     # validate()를 통과한 요청만 여기 온다
        write_automation({"event_id": f"req-{row['request_id']}", "device": row["device"], "job": "recover", "intf": row["intf"],
                          "ports": [], "mode": "manual", "approved_by": row["by"], "request_id": row["request_id"],
                          "event_type": "l2_loop" if row.get("cause") == "l2_loop" else "port_err_disabled",
                          "phase": "end", "status": "rejected", "reason": reason})
        return "rejected"

    def handle(self, row, wait_busy=60):
        now = datetime.now(timezone.utc)
        if not isinstance(row, dict) or row.get("request_id") in self.done:
            return "duplicate"
        reason = self.rr.validate(row, now, self.devices)
        if reason:
            log(f"승인 요청 무시 {str(row.get('request_id'))[:16]}: {reason}")
            return "invalid"
        self.done.add(row["request_id"])
        if KILL_SWITCH.exists():
            return self.reject(row, "정지 스위치 켜짐")
        key = (row["device"], row["intf"])
        if row["action"] == "recover":
            last = self.checked.get(key)
            if last is None or self.clock() - last > self.rr.CHECK_VALID.total_seconds():
                return self.reject(row, "먼저 점검(변경 없음)을 해 주세요")
        deadline = self.clock() + wait_busy
        while True:
            with self.d.lock:
                if row["device"] not in self.d.busy:
                    self.d.busy.add(row["device"])
                    break
            if self.clock() > deadline:
                return self.reject(row, "장비가 다른 작업 중")
            time.sleep(1)
        try:
            event_id = f"rem-manual-{datetime.now(KST):%Y%m%d%H%M%S}-{row['request_id'][:6]}"
            extra = {"intf": row["intf"], "cause": row["cause"], "event_id": event_id, "approved_by": row["by"],
                     "event_type": "l2_loop" if row["cause"] == "l2_loop" else "port_err_disabled", "request_id": row["request_id"]}
            if row["action"] == "check":
                extra["dry_run"] = True
            status = run_job(self.runner, row["device"], "port_recover.yml", extra)
        finally:
            with self.d.lock:
                self.d.busy.discard(row["device"])
        if row["action"] == "check":
            if status == "dry_run":
                self.checked[key] = self.clock()
            else:
                self.checked.pop(key, None)
        else:
            self.checked.pop(key, None)     # one recover per check
        return status

    def follow(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(exist_ok=True)
        for line in follow(path):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            try:
                self.handle(row)
            except Exception as e:                  # 감지기는 죽지 않는다
                log(f"승인 요청 처리 오류: {type(e).__name__}: {e}")


def approved_recover(runner, device, intf, cause, approved_by, dry_run=False):
    """관리자 승인 복구 (루프 원인을 없앤 뒤, 또는 자동 복구 대상이 아닌 포트). 감지기의 횟수 기록은 건드리지 않는다."""
    if not approved_by:
        raise ValueError("approved_by 가 필요합니다")
    event_id = f"rem-manual-{datetime.now(KST):%Y%m%d%H%M%S}" + ("-dry" if dry_run else "")
    extra = {"intf": short_intf(intf), "cause": cause, "event_id": event_id, "approved_by": approved_by,
             "event_type": "l2_loop" if cause == "l2_loop" else "port_err_disabled"}
    if dry_run:
        extra["dry_run"] = True
    return event_id, run_job(runner, device, "port_recover.yml", extra)


def dry_status(got):
    """Playbook status. A dry run of a port that is no longer err-disabled reads not_errdisabled (2026-12-02, web check)."""
    status = got.get("status") or "failed"
    if status == "dry_run" and str(got.get("still_errdisabled")).lower() == "false":
        return "not_errdisabled"
    return status


def result_status(playbook, event_id, device, rc):
    """플레이북이 남긴 결과 JSON의 status (recovered / reblocked / ok / unreachable ...). 없으면 rc로 판단."""
    path = RESULT_DIRS.get(playbook, Path("/nonexistent")) / f"{event_id}_{device}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("status") or ("ok" if rc == 0 else "failed")
    except (OSError, ValueError):
        return "ok" if rc == 0 else "failed"


USAGE_LOCK = threading.Lock()
LOKI_URL = ""   # main()에서 config/ai.yaml loki_push_url로 채움. 비어 있으면 파일에만 남김


def write_automation(record):
    """automation-events.jsonl 에 한 줄 + Loki(source_kind=automation). 실패해도 감지기는 계속 돈다."""
    record = {"ts": datetime.now(KST).isoformat(timespec="seconds"), "source": record.pop("source", "detector"), **record}
    try:
        AUTOMATION_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(AUTOMATION_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError as e:
        log(f"자동화 기록 실패: {e}")
    if LOKI_URL:
        try:
            push = _sibling("incident_summary").push
            labels = {"job": "nms", "source_kind": "automation", "environment": "network", "device": str(record.get("device") or "-"),
                      "job_type": str(record.get("job") or "-"), "status": str(record.get("status") or "-"), "phase": str(record.get("phase") or "-")}
            if not push(LOKI_URL, [{"stream": labels, "values": [[str(time.time_ns()), json.dumps(record, ensure_ascii=False)]]}]):
                log("Loki 전송 실패(파일에는 남음)")
        except Exception as e:
            log(f"Loki 전송 오류: {type(e).__name__}")


class LineReader:
    """Complete new lines of the input file with the incident builder's event id (2026-12-03).

    The builder's id is sha256(f"{resolved path}:{st_dev}:{st_ino}:{byte offset}:" + line bytes)[:20] (ingest()), so a
    job can name the exact log lines that started it and incident_summary.py can match them to incident evidence.
    Starts at the end (past logs are not handled again); a line still being written waits for its newline."""

    def __init__(self, path, from_start=False):
        self.path = Path(path)
        self._open(from_start)

    def _open(self, from_start):
        self.f = open(self.path, "rb")
        stat = os.fstat(self.f.fileno())
        self.identity = f"{self.path.resolve()}:{stat.st_dev}:{stat.st_ino}"
        self.inode = stat.st_ino
        if not from_start:
            self.f.seek(0, os.SEEK_END)
        self.start, self.partial = self.f.tell(), b""

    def read(self):
        out = []
        while True:
            chunk = self.f.readline()
            if not chunk:
                return out
            if not self.partial:
                self.start = self.f.tell() - len(chunk)
            self.partial += chunk
            if self.partial.endswith(b"\n"):
                line, self.partial = self.partial, b""
                event_id = hashlib.sha256(f"{self.identity}:{self.start}:".encode() + line).hexdigest()[:20]
                out.append((line.decode("utf-8", errors="replace"), event_id))

    def check_rotation(self):
        try:
            if os.stat(self.path).st_ino != self.inode:     # 파일이 회전됨: 새 파일을 처음부터
                self.f.close()
                self._open(from_start=True)
        except FileNotFoundError:
            pass


def follow(path):
    """tail -F 처럼 새 줄만 (줄, 빌더 event_id)로 읽는다. 처음 켤 때 과거 로그는 처리하지 않는다. 로그 회전도 따라간다.
    쓰는 중인 반쪽 줄은 줄 끝이 올 때까지 모은다 (그냥 넘기면 그 이벤트를 잃는다)."""
    reader = LineReader(path)
    while True:
        lines = reader.read()
        yield from lines
        if not lines:
            time.sleep(0.5)
            reader.check_rotation()


def log(text):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), text, flush=True)


def main():
    global ANSIBLE_USER, LOKI_URL
    if "--test" in sys.argv:                        # 분류 규칙만 시험: 원문 또는 network-events.jsonl 줄을 stdin으로
        for line in sys.stdin:
            text = line.strip()
            try:
                text = json.loads(text).get("raw", text)
            except ValueError:
                pass
            print(classify(text), "<=", text[:160])
        return
    runner = AnsibleRunner()
    ANSIBLE_USER = runner.credentials["user"]
    LOKI_URL = (yaml.safe_load((BASE / "config/ai.yaml").read_text(encoding="utf-8")) or {}).get("loki_push_url") or ""
    if "--approve" in sys.argv:                     # 관리자 승인 복구: --approve 1F1 Et2/2 --cause l2_loop --by 이름 [--dry-run]
        import argparse
        ap = argparse.ArgumentParser(prog="detector.py --approve")
        ap.add_argument("--approve", nargs=2, metavar=("DEVICE", "INTF"), required=True)
        ap.add_argument("--cause", choices=["bpduguard", "l2_loop"], required=True)
        ap.add_argument("--by", required=True)
        ap.add_argument("--dry-run", action="store_true")
        a = ap.parse_args()
        event_id, status = approved_recover(runner, a.approve[0], a.approve[1], a.cause, a.by, a.dry_run)
        print(event_id, status)
        sys.exit(0 if status in ("recovered", "dry_run", "not_errdisabled") else 1)
    policy = RemediationPolicy(yaml.safe_load(REMEDIATION_CFG.read_text(encoding="utf-8")), REMEDIATION_CFG, STATE_FILE)
    d = Detector(load_inventory(), policy, runner=runner)
    cv = _sibling("change_verify")
    verify = cv.load_config()
    if verify.get("enabled"):                       # 2026-12-06 변경 작업 확인 (config/verify.yaml)
        d.watcher = cv.ChangeWatcher([x for x in verify.get("devices") or [] if runner.can_login(x)], cv.settle_seconds())
    log(f"감지기 시작 — 장비 {len(d.by_ip)}대, 감시 파일 {EVENT_LOG}, 자동 복구 {'켜짐' if policy.cfg.get('enabled') else '꺼짐'}")
    def ticker():                                   # 보류한 bpduguard 판정을 1초마다
        while True:
            time.sleep(1)
            try:
                d.flush_pending()
            except Exception as e:
                log(f"판정 오류: {e}")

    threading.Thread(target=ticker, daemon=True).start()
    web = WebApprovals(d, runner, runner.ec.telnet_devices(runner.config))
    threading.Thread(target=web.follow, args=(web.rr.FILE,), daemon=True).start()   # 웹 승인 복구 요청 (2026-12-02)
    for line, event_id in follow(EVENT_LOG):
        d.handle(line, event_id)


if __name__ == "__main__":
    main()
