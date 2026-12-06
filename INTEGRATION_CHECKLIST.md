# 실장비 연동 체크리스트

이 문서는 장비를 하나씩 붙이면서 확인할 항목을 모은 것입니다. 지금 기능은 모두 합성 데이터로만 완성되어 있습니다. 출처는 코드(`unverified_format`, 제안값 상수), 문서(`PNET 실기 확인 필요`), WORKLOG, 토폴로지 임시본(`verified=false`)입니다.

**작성·갱신:** 2026-11-19. 새 기능에서 실기 확인 항목이 생기면 이 문서에 계속 추가합니다(CLAUDE.md 작업 규칙 11).

**상태 표기**
- **미확인:** 아직 장비로 확인하지 않음
- **확인:** 장비로 확인했고 코드 변경이 필요 없음
- **수정 완료:** 확인한 결과에 맞춰 코드·설정을 고침

장비 명령은 제안만 합니다. 장비 접속과 설정은 사용자가 합니다(CLAUDE.md 작업 규칙 8). 장비 명령의 문법이 확실하지 않은 것은 "실기 확인 필요"로 둡니다.

---

## 1) 장비 등록·수신 확인

| ID | 항목 | 확인 방법 | 기대 결과 | 확인 후 바꿀 곳 | 상태 |
|---|---|---|---|---|---|
| R-1 | 토폴로지 장비 14대의 관리 IP(Syslog 송신 IP) | 장비: `show logging`(NX-OS·IOS), `show logging setting`(ASA). 서버: `tail -f /var/log/remote/network.log`에서 출발지 IP 확인 | 장비마다 송신 IP 1개 이상 확정 | `inventory.csv`의 `source_ip`. IP가 여러 개면 행을 추가합니다. 장비 설정은 [SYSLOG_CONFIGS.md](docs/device-configs/SYSLOG_CONFIGS.md), 수신 확인은 `python3 scripts/syslog_sources.py` | 확인(2026-11-21 14:57 관리 IP 14대 모두 수신, `scripts/syslog_sources.py`. ASAv12는 `logging standby`로 standby IP에서 보냄) |
| R-2 | 관리 IP가 UDP 514 필터 대역(192.168.255.0/24) 안인지 | R-1의 IP 목록과 대조 | 모두 대역 안 | 대역 밖이면 `config/rsyslog/10-remote.conf` 필터 조건을 바꾸고 **rsyslog 재시작 승인**을 받습니다. 그전까지 그 장비 로그는 `/var/log/remote/unexpected-514.log`에만 남습니다 | 확인(2026-11-21 관리 IP 14대 모두 192.168.255.0/24, 가상화 전용 .250/.251과 겹치지 않음) |
| R-3 | 관리 IP 로그가 514 필터를 통과하는지(필터 적용 2026-11-19 14:29 이후 실수신 없음. 시험 장비 n9k-1은 2026-11-21 랩에서 빠지고 .1/.2는 WAN1/WAN2가 씀) | SYSLOG_CONFIGS.md 적용 뒤 장비에서 설정 모드를 들어갔다 나옴. 서버: `python3 scripts/syslog_sources.py --hours 1`, `ls -l /var/log/remote/unexpected-514.log` | 그 장비가 `수신`이고, unexpected-514.log에는 기록되지 않음 | 없음(필터에 문제가 있으면 10-remote.conf) | 확인(2026-11-21 14대 network-events.jsonl 수신, unexpected-514.log 변화 없음) |
| R-4 | 장비 시각 동기화(NTP) | `show clock`, `show ntp status`(NX-OS) / `show ntp associations`(IOS) | 서버 시각과 1초 안쪽 차이 | 차이가 크면 장비 NTP 설정(사용자). 사건 시각은 장비 시각을 쓰고, 진단 창·토폴로지 창도 장비 시각 기준입니다 | 미확인 |
| R-5 | 장비 로그 시각 형식 `YYYY Mon DD HH:MM:SS UTC` | 서버 `network-events.jsonl`의 `device_time_text`가 채워지는지 | 비어 있지 않음 | 형식이 다르면 `config/rsyslog/10-remote.conf`의 `re_extract` 정규식(rsyslog 재시작 필요)과 `scripts/incident_builder.py` `event_time()` | 진행 중(2026-11-21: NX-OS CC1·CC2·SRV1·SRV2 읽음. IOS `<pri>순번: *Nov 21 2026 05:55:11 UTC:`와 ASA `<pri>Nov 21 2026 05:55:36:`(시간대 없음)는 정규식과 달라 비어 있음 → 빌더는 서버 수신 시각을 씀. 읽으려면 10-remote.conf 정규식(rsyslog 재시작) 또는 빌더에서 원문 시각 해석) |
| R-6 | Loki 장비 라벨(`device`) | Grafana Explore에서 `{job="syslog", source_ip="<IP>"}`의 라벨 확인 | `device="CC1"` 처럼 inventory 이름 | `config/alloy/config.alloy`의 `loki.relabel "network"`(지금은 n9k-1 규칙만 있음). 아래 **R-6 적용 절차**를 따른다. 규칙이 없으면 Discord의 Grafana 링크(`device=~"CC1"`)에 로그가 보이지 않는다 | 확인(2026-11-21 15:56 Alloy 재시작(사용자 승인). 재시작 뒤 Loki `device=WAN1/WAN2` 확인, 가상화 6514 수신 계속. 나머지 장비는 다음 로그부터 이름 라벨) |
| R-7 | Incident Builder가 장비를 인식하는지 | R-1 반영 뒤 `python3 scripts/incident_builder.py`. 출력과 `data/incidents/incident-snapshot.unclassified.jsonl` | 그 장비 로그가 `source_not_in_network_inventory`로 남지 않음 | `inventory.csv`(빌더 분류 캐시는 inventory가 바뀌면 자동으로 다시 만들어짐) | 미확인 |
| R-8 | 인밴드 VLAN 255 전환(2026-11-28): 장비 14대가 기존 주소로 Vlan255에서 보내는지 | SYSLOG_CONFIGS.md 블록 적용 뒤 서버 `ping 192.168.255.x`, `python3 scripts/syslog_sources.py --hours 1`, `ls -l /var/log/remote/unexpected-514.log` | 장비마다 ping 응답·`수신`, unexpected-514.log에 그 장비 줄 없음 | 없음(주소가 같아 inventory·rsyslog 필터·Telegraf 그대로). 장비 설정만(사용자) | 미확인 |
| R-9 | access 쪽 업링크 Port-channel 번호 | access에서 `show etherchannel summary` | CC 쪽과 같은 Po11~16 | 다르면 `config/topology-links.csv` bundle은 그대로 두고 `scripts/syslog_configs.py` `trunk_bundles()`에 access 번호 표를 넣는다. LACP가 안 묶였으면 물리 포트에도 `switchport trunk allowed vlan add 255` | 미확인 |
| R-10 | NX-OS `logging server … use-vrf default`·`ntp server … use-vrf default` 문법 | CC1에 넣을 때 거부 여부, `show logging server` | 받아들임, 서버 표시 | 거부되면 `scripts/syslog_configs.py` `config_lines()`에서 `use-vrf default`를 뺀다 | 미확인 |
| R-11 | 192.168.255.1 HSRP 가상 MAC(0000.0c9f.f0ff, 2026-11-28 서버 ARP) | CC1·CC2 `show hsrp brief`에서 Vlan255 그룹 확인 | 게이트웨이 VIP라면 그대로 둠 | 2026-11-28 새 주소표에서 .1은 장비 주소가 아니라 충돌 없음. inventory에 넣지 않는다(이력 파일에만 예전 WAN1) | 확인(주소표 변경으로 충돌 해소, 2026-11-28) |
| R-12 | WAN1·WAN2 수집 경로(ASA 경유, 2026-11-28 설계) | WAN에 Loopback255 /32·서버 /32 경로, CC에 WAN /32 → ASA INSIDE 192.168.210.1, 서버에 WAN /32 → 192.168.255.1, ASA 허용(UDP 514·123 WAN→서버, 161 서버→WAN)·NAT 제외·경로. 확인: 서버 `ping 192.168.255.11`, `python3 scripts/syslog_sources.py`, Telegraf WAN 표본 | WAN1·WAN2 `수신`, 출발지가 .11·.12 그대로(NAT 안 됨), SNMP 응답 | WAN 다음 홉 172.31.201.4(ASA outside_a), ASA 경로 → WAN Vlan201 .2·.3(show run 2026-11-28). ASA INSIDE Active 주소가 다르면 `scripts/syslog_configs.py` `ASA_INSIDE_ACTIVE`. 서버 경로는 **사용자 승인** 후 nmcli | 미확인 |
| R-13 | 주소표 변경(2026-11-28: CC1 .2, CC2 .3, WAN1 .11, WAN2 .12, ASA .21·.22) 뒤 Telegraf·Alloy가 새 주소를 쓰는지 | 서버: Influx `snmp_system` 장비별 최신 표본, Grafana Explore `{source_ip="192.168.255.2"}`의 `device` 라벨 | CC1 수치가 CC1 태그로, .2 로그가 `device="CC1"` | `config/telegraf/telegraf.conf.candidate` → telegraf.conf(**Telegraf 재시작 승인**), `config/alloy/config.alloy.candidate` → config.alloy(**Alloy 재시작 승인**, 가상화 파트와 시점 조율). 빌더는 `config/inventory-history.csv`로 2026-11-27 19:00 KST 이전 로그를 예전 이름으로 유지 | 미확인(후보만 생성, 2026-11-28 09:21 빌더·inventory 운영 반영) |

### R-6 적용 절차 (관리 IP를 받은 뒤 한 번에)
Alloy에는 가상화 수신기(TCP 6514)도 함께 있습니다. 재시작 시점은 **가상화 파트와 맞추고 사용자 승인을 받은 뒤** 정합니다. 스크립트는 후보 파일만 만들고, `loki.relabel "network"` 블록 밖(가상화 부분 포함)은 한 글자도 바꾸지 않습니다.

```bash
cd /root/Network_NMS
# 1) inventory.csv에 관리 IP를 채운다(R-1). 한 장비에 IP가 여러 개면 행을 여러 개 둔다.
python3 -m unittest discover -s tests                        # inventory 관련 테스트 포함
# 2) 후보 생성 (config/alloy/config.alloy.candidate). 출력에 missing_ip=로 IP 없는 장비가 나온다.
python3 scripts/alloy_device_labels.py
diff config/alloy/config.alloy config/alloy/config.alloy.candidate   # network 블록만 바뀌어야 함
# 3) 문법 검사 (운영 Alloy에 영향 없음)
docker run --rm -v $PWD/config/alloy/config.alloy.candidate:/c.alloy:ro grafana/alloy:v1.22.0 fmt /c.alloy >/dev/null && echo fmt-ok
# 4) 백업 후 적용 (같은 inode에 덮어써서 bind mount가 바로 보게 함)
cp -p config/alloy/config.alloy backups/config.alloy.pre-r6-$(date +%F-%H%M)
cat config/alloy/config.alloy.candidate > config/alloy/config.alloy
# 5) Alloy 재시작 (승인 후, 가상화 파트와 시점 합의)
docker compose restart alloy
# 6) 확인: 에러 없이 시작하고, 장비 라벨과 가상화 수신이 모두 정상인지
docker logs --since 2m network-nms-alloy-1 2>&1 | grep -iE 'error|listening'
#    Grafana Explore: {job="syslog", device="CC1"} 결과 / {source_kind="virtualization"} 최근 1분 결과
```
문제가 있으면 4)의 백업을 `cat`으로 되돌리고 Alloy를 다시 재시작합니다.

## 2) 로그 형식

`unverified_format`으로 표시한 규칙은 합성 시험만 통과했습니다. 실제 원문으로 확인할 때까지 사건의 `evidence[].unverified_format=true`, Discord 메시지의 "실기 확인 전 로그 형식 포함" 표시가 남습니다.

| ID | 항목 | 확인 방법 | 기대 결과 | 확인 후 바꿀 곳 | 상태 |
|---|---|---|---|---|---|
| F-1 | NX-OS 링크 장애·복구 원문(CC1/CC2/SRV) | 상대 포트 shut/no shut. 서버 `grep ETHPORT /var/log/remote/network.log` | `%ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface EthernetX/Y is down (Link failure)`, `%ETHPORT-5-IF_UP` | 다르면 `incident_builder.py` `LINK_FAILURE`, `INTERFACE_UP` | 미확인(n9k-1은 확인) |
| F-2 | IOS 링크·line protocol 원문(WAN1/2, 1F1~3F2) — EEM I-6 | 시험 포트 shut/no shut | `%LINK-3-UPDOWN: Interface Ethernet0/0, changed state to down`, `%LINEPROTO-5-UPDOWN: Line protocol on Interface ..., changed state to down` | `IOS_LINK_UPDOWN`, `IOS_LINEPROTO_UPDOWN`(형식 확인 뒤 `unverified_format` 해제), docs/technical-details.md "실기 확인 전 규칙" | 미확인 |
| F-3 | IOS 관리자 shutdown과 장애의 구분 | `shutdown`과 실제 링크 끊김을 각각 발생시켜 비교 | admin down은 `%LINK-5-CHANGED ... administratively down`이고 장애로 분류되지 않음 | `classify()` IOS 분기(지금은 LINEPROTO를 보조 근거로만 씀) | 미확인 |
| F-4 | IOS·NX-OS Port-channel 원문 | Po 멤버를 모두 shut | NX-OS `%ETH_PORT_CHANNEL-5-PORT_DOWN`, `IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN` / IOS `%EC-5-UNBUNDLE` 등 | `classify()` Port-channel 분기, `PORT_MEMBER` | 미확인 |
| F-5 | NX-OS vPC peer-link 메시지 코드·형식 | CC1–CC2 Po1 멤버 전체 shut(실습 영향 큼, 시점 협의) | `%VPC-...` 원문, peer-link down/up 문구 | `VPC_PEER_LINK` 정규식, `vpc_message` 분기 | 미확인 |
| F-6 | HSRP 상태 변경 형식(CC1/CC2 SVI) | Active 쪽 SVI shut | `%HSRP_ENGINE-5-GRPSTATECHANGE: Interface VlanX ... Grp N state changed from Active to Speak ...` | `HSRP` 정규식(unverified_format) | 미확인 |
| F-7 | ASA 인터페이스 line protocol(411001/411002)과 admin(411003/411004) | ASAv 인터페이스 shut / 상대 끊김 | `%ASA-4-411002: Line protocol on Interface X, changed state to down` | `ASA_LINE_PROTOCOL`, `classify()` ASA 분기 | 미확인 |
| F-8 | ASA failover 메시지(104001/104002/103001/105005) | Active 유닛 failover 시험(시점 협의) | 코드와 문구가 `ASA_FAILOVER_CODES`와 일치. 복구 메시지 유무 | `ASA_FAILOVER_CODES`, 시뮬레이터 `failover` | 미확인 |
| F-9 | OSPF·BGP 이웃 메시지(VRF 표기 포함) | 이웃 인터페이스 shut | `%OSPF-5-ADJCHANGE ... went DOWN, VRF x` 등 | `OSPF_ADJCHANGE`, `OSPF_NBRSTATE`, `VRF`, `config/incident-neighbors.csv`(지금 헤더만 있음) | 미확인 |
| F-10 | `(message repeated N times)` 접미어 | 같은 로그 반복 발생 | 서버 원문에 접미어 | `DEVICE_REPEAT` | 미확인 |
| F-11 | IOS LACP 멤버 suspended(`%EC-5-L3DONTBNDL2`)와 재가입(`%EC-5-BUNDLE`) | Po 상대편 LACP를 끄거나 멤버 재가입 | suspended는 링크 장애로, 재가입은 복구로 잡힘 | `IOS_EC_SUSPENDED`, `IOS_EC_BUNDLE` | 진행 중(2026-11-21 suspended 원문 PNET 1F1로 확인·규칙 추가. 재가입 원문 미확인) |
| F-12 | err-disable 원문(IOS `%PM-4-ERR_DISABLE`, NX-OS `%ETHPORT-2-IF_DOWN_ERROR_DISABLED`) | bpduguard 포트에 BPDU 유입(시점 협의) | 링크 장애 + `err_disabled` 이유 | `IOS_ERR_DISABLE`, `NXOS_ERR_DISABLED` | 미확인(2026-11-21 규칙 추가, unverified_format) |
| F-13 | vPC keep-alive 실패·복구 원문 | keep-alive 인터페이스 shut / no shut(CC는 지금 keep-alive Suspended) | `vpc_keepalive_down` 사건 생성·복구 | `VPC_KEEPALIVE` | 미확인(2026-11-21 규칙 추가, unverified_format) |
| F-14 | 장비 재부팅 감지(IOS `%SYS-5-RESTART`, NX-OS 재시작 로그) | access 스위치 1대 PNET 노드 Stop → Start | 장비 장애 후보가 "재부팅 확인"으로 바뀜(`restart_evidence`, confirmed=true), AI 직접 근거 | `incident_builder.py` `RESTART_SIGNALS`·`RESTART_TEXT`(IOS SYS-5-RESTART·SNMP-5-COLDSTART, NX-OS ASCII-CFG CONF_CONTROL "System ready"·VDC_MGR VDC_ONLINE, ASA 199002, 모두 unverified_format, F-23), SNMP sysUpTime 초기화(F-24). 창 `RESTART_BEFORE/AFTER`(-60초~+30분) | 진행 중(규칙·SNMP 경로 추가 2026-11-23, 실기 미확인) |
| F-15 | IOS OSPF 이웃 Down 원문(`%OSPF-5-ADJCHANGE: Process N, Nbr X on IF from FULL to DOWN`) | WAN1–ASA/CC 구간 OSPF 이웃 인터페이스 shut | ospf_neighbor_down 사건 | `classify()` OSPF 분기(ADJCHANGE에 NBRSTATE 모양 허용, unverified_format). 2026-11-23 이전에는 IOS ADJCHANGE를 놓치고 있었음 | 미확인 |
| F-16 | IOS STP guard 원문(`%SPANTREE-2-ROOTGUARD_BLOCK`) | root guard 포트에 상위 BPDU 유입(시점 협의) | stp_rootguard_block 사건 | `classify()` STP 분기 facility `SPANTREE`(unverified_format). 이전에는 NX-OS `STP`만 받았음 | 미확인 |
| F-17 | 설정 작업 표시 창(`CONFIG_BEFORE` 300초, `CONFIG_AFTER` 120초)과 신호 목록(`CONFIG_SIGNALS`) | 링크 shut 시험·Po 생성 때 Discord 주의 칸 | 설정 작업이면 "설정 작업과 시간이 겹침", 실제 장애에는 붙지 않음 | `incident_builder.py` 상수, `annotate()` | 진행 중(2026-11-21 Po11 생성·1F1 admin down 실원문으로 확인, 창 크기는 제안값) |
| F-18 | SVI 인터페이스 이름(Vlan10, Vl10) | CC OSPF·HSRP 원문, SNMP ifName | `Vlan10`으로 정규화되어 OSPF over SVI가 사건이 됨 | `normalize_interface()` `SVI` | 미확인(2026-11-23 추가) |
| F-19 | MAC flapping 원문(IOS `%SW_MATM-4-MACFLAP_NOTIF`, NX-OS `%L2FM-4-L2FM_MAC_MOVE`) | access 두 포트를 같은 VLAN으로 루프(시점 협의, 짧게) | 장비·VLAN당 mac_flapping 사건 1건, `flap_ports` | `IOS_MACFLAP`, `NXOS_MACMOVE`(unverified_format). IOL L2 이미지가 이 로그를 내는지도 확인 | 미확인(2026-11-23 추가) |
| F-20 | 복구 로그가 없는 사건의 자동 종료(`POINT_KINDS` asa_failover·mac_flapping·device_restart, `POINT_QUIET` 15분. 15분 뒤 같은 종류 로그는 새 사건) | ASA Failover 시험(F-8)·MAC flapping 시험 후 15분 | Discord "15분간 새 로그가 없어 자동 종료", 상태 복구 | `incident_builder.py` `POINT_QUIET`, `close_quiet_points()`. 15분은 제안값 | 미확인(2026-11-23 추가) |
| F-21 | SNMP CPU·메모리 임계값 사건(`cpu_high`·`memory_high`) | Nexus 1대에서 CPU 부하(예: `show tech-support details | no-more`를 여러 세션에서 반복, 또는 평소값보다 낮춘 임시 기준으로 합성 확인) 5분 이상, 이후 정상화 | 5분 평균 90% 이상에서 사건 1건, 80% 미만에서 복구. 높은 동안 알림 반복 없음. PNET에서 부하를 못 주면 운영 평소값이 기준 아래인지(오탐 0)만 확인 | `scripts/resource_alerts.py` `THRESHOLDS`(제안값: NX-OS CPU 90/80, ASA·IOS CPU 80/70, 메모리 90/85), `WINDOW`, `MIN_SAMPLES` | 진행 중(2026-11-23 운영 1시간 재생 오탐 0. 실제 과부하 미시험) |
| F-22 | 표본 없음 처리: 장비·Telegraf가 멈춘 동안 CPU·메모리 사건이 열리거나 닫히지 않음 | CPU 사건이 열린 상태(또는 합성)에서 Telegraf 정지 또는 장비 SNMP 차단 몇 분 | `resources=ok`인데 기록 0, 사건 상태 그대로. InfluxDB 정지 시 `resources=unavailable`, 복구 후 따라잡기 | `resource_alerts.py` `MIN_SAMPLES`, `CATCH_UP` | 미확인(합성 시험만, 2026-11-23 추가) |
| F-23 | 재부팅 Syslog 원문(NX-OS·IOS·ASA) | CC2 또는 SRV2(NX-OS), access 1대(IOS), ASAv12(Standby) PNET 노드 Stop → Start. 부팅 뒤 `tail -f /var/log/remote/network.log` | NX-OS `%ASCII-CFG-2-CONF_CONTROL: System ready`·`%VDC_MGR-2-VDC_ONLINE`, IOS `%SYS-5-RESTART`·`%SNMP-5-COLDSTART`, ASA `%ASA-x-199002: Startup completed` 중 하나 이상이 서버에 도착(로깅 설정이 올라온 뒤라 부팅 초반 로그는 안 올 수 있음) | `incident_builder.py` `RESTART_SIGNALS`, `RESTART_TEXT`, `NXOS_SYSTEM_READY`. 실제로 오는 코드만 남기고 unverified_format 해제 | 진행 중(2026-11-23 WAN2 IOS 재부팅: `%SYS-5-RESTART`·`COLDSTART` 원문 안 옴. 서버 로깅이 부팅 끝에 `%SYS-6-LOGGINGHOST_STARTSTOP ... started - reconnection`으로 다시 붙어 그 전 로그는 유실. NX-OS·ASA 미확인) |
| F-24 | SNMP sysUpTime 초기화로 재부팅 감지 | F-23과 같은 재부팅. 부팅 뒤 1~2분 | `device_restart`(SNMP-5-UPTIME_RESET) 관찰 1건, 부팅 추정 시각이 실제와 1분 안. 장비 장애 후보가 있으면 "재부팅 확인(SNMP 가동시간 초기화)". `snmp-server` 설정만 다시 넣어도 NX-OS 에이전트가 재시작되는지(오탐 여부) 확인 | `resource_alerts.py` `uptime_resets()`, `UPTIME_WRAP` | 진행 중(2026-11-23 WAN2(IOS) 재부팅 감지 확인: 부팅 추정 06:27:26Z, 장비 첫 up 로그 06:27:28Z. NX-OS·ASA 미확인. 운영 2일치 14대 오탐 0) |
| F-25 | 장비 장애 후보가 없는 단독 재부팅 사건 | ASAv12(Standby) 또는 WAN2 PNET 노드 Stop → Start(링크가 적어 후보가 안 생김) | Discord "장비 재부팅 — 장비명" 1건(Syslog·SNMP 신호가 한 사건), 15분 뒤 자동 종료. access/코어 재부팅 때는 이 사건이 따로 생기지 않고 후보 사건의 "재부팅 확인"만 나옴 | `incident_builder.py` `lone_restarts()`, `assemble()` 두 번째 integrate, `notify_discord.py` device_restart 제목 | 미확인(2026-11-23 추가. 운영 기록 재실행 시 기존 사건 변화 0) |
| F-26 | 장애 묶음당 AI 분석 1회 | WAN2(또는 ASAv12) 재부팅 1회 | Discord 알림은 사건마다 오고, AI 분석은 묶음 대표 1건만 호출(`ai_results` 1행), 나머지 메시지에 "같은 시각 사건 N건을 묶어 한 번 분석"과 같은 분석. 분석이 재부팅을 원인 1개로 정리하는지 | `incident_state.AI_GROUP_GAP_SEC`(90초)·`AI_GROUP_MAX_SEC`(300초) **제안값**, `assign_groups()`, `ai_analyze.burst_part()`, 프롬프트 15번 | 미확인(2026-11-23 추가. 실제 WAN2 사건 8건의 감지 시각으로 재현 시 호출 1회, 입력 6,725자·자름 없음) |
| F-27 | 부팅 직후 장비가 보고한 포트 Down을 재부팅 사건에 붙임 | WAN2 또는 ASAv12 재부팅 | 부팅 직후 Down 보고 포트가 링크 장애 사건으로 남지 않고 "장비 재부팅" 사건 영향 대상에 "부팅 직후 장비가 보고"로 표시. SNMP 감지 전 1~2분 동안 생긴 링크 사건은 "합쳐짐"으로 바뀜. 그 포트가 실제 미사용인지 `show ip interface brief`로 확인 | `incident_builder.py` `BOOT_PORT_BEFORE/AFTER`(-60초~+5분, **제안값**), `boot_ports()`, `attach_boot_ports()`, 프롬프트 16번 | 진행 중(2026-11-23 추가. 운영 기록 재실행: WAN2 링크 사건 5건 → 재부팅 사건으로 합쳐짐, 다른 사건 변화 없음, AI 추가 호출 0. WAN2 다섯 포트 미사용 사용자 확인 2026-11-23) |
| F-28 | ASA SLA 경로 추적 로그(622001) | WAN1 e0/0(ASA outside_a 상대) shutdown 또는 ISP1 쪽 끊기 → 복구 | `%ASA-6-622001: Removing tracked route 0.0.0.0 0.0.0.0 172.31.201.1 … on interface outside_a` 뒤 Adding. NMS "WAN 경로 전환" 사건 감지 → 복구. ASA `logging trap`이 notifications(5)면 수준 6이라 안 옴 → ASA `logging message 622001 level 5`(PNET 실기 확인 필요) | `incident_builder.py` `ASA_ROUTE_TRACK`, `wan_path_switch` | 미확인(2026-11-25 추가) |
| F-29 | CC HSRP 구역 표시와 CC 로그 수준 | CC1 Vlan213 HSRP를 잠깐 shutdown → no shutdown | `HSRP_ENGINE-5` 상태 변화가 서버에 오고 사건 대상에 `vrf_zone=Dev`. 2026-11-25 현재 CC1에서 수준 3(AUTHPRIV)은 왔지만 VRF 작업 중 수준 5(설정·HSRP) 로그가 한 줄도 없음 → `show logging server`로 서버 수준이 6인지 확인 | `config/vrf-zones.csv`, `vlan_zone()` | 미확인(2026-11-25 추가) |
| F-30 | ASA ACL 차단 로그(106023·106100) | VRF 문서 "검증 및 시연"의 HR → Dev ping, Guest → Infra ping | NMS 3 "VRF 구간별 ASA 차단" 표에 Default → Dev, Guest → Default 줄. `log`를 붙인 ACE는 106100(수준 6)이라 trap notifications면 안 옴 → ASA `logging message 106100 level 4`(PNET 실기 확인 필요). 106023(수준 4)은 그대로 옴 | `incident_builder.py` `POLICY_LOG_CODES`, `grafana_dashboards.py` 정책 표 정규식 | 미확인(2026-11-25 추가) |
| F-31 | ASA 새 nameif와 SNMP ifName | ASA SNMP 재설정 뒤 `show nameif`, Telegraf ifName | INSIDE·DEV·GUEST·AWS가 SNMP ifName으로 나오고 별칭으로 Gi0/2에 붙음. 물리 Gi0/2와 서브인터페이스 4개가 같은 포트로 합쳐져 SNMP 근거가 섞이면 서브인터페이스 별칭을 빼고 Syslog 쪽만 쓰도록 조정 | `config/interface-aliases.csv`(verified_at 비어 있음) | 미확인(2026-11-25 추가) |
| F-32 | 주소 충돌(ARP collision·duplicate address) | 이미 수신: ASA 405001(11-21 mgmt .252, 11-26 DEV 192.168.213.5). IOS는 같은 IP를 다른 장비에 넣어 보기 | ASA·IOS 장비 1대·IP 1개당 "주소 충돌(ARP)" 사건 1건, HSRP 가상 MAC이면 표시. IOS `%IP-4-DUPADDR` 원문 형식 확인 | `incident_builder.py` `ASA_ARP_COLLISION`(확인), `IOS_DUPADDR`(unverified_format), `HSRP_VMAC` | 진행 중(2026-11-26 추가. ASA 형식 실기 확인, IOS 미확인) |
| F-33 | NX-OS 링크 Down 실제 형식 | 이미 수신: CC1 `IF_DOWN_INITIALIZING`(11-26 13:15·15:31), CC2 `IF_DOWN_NONE`(11-21), CC1 `ETH_PORT_CHANNEL-5-PORT_SUSPENDED` | 상대 장비 쪽 링크 장애와 같은 사건에 CC 쪽 포트가 붙음(운영 재생: 9c4c… 1F1 e0/1 + CC1 E1/5) | `incident_builder.py` `NXOS_PEER_DOWN_CODES`·`NXOS_SUSPENDED` | 확인(2026-11-27 실기 원문으로 규칙 추가) |

## 3) EEM

상세 절차는 [docs/eem/pnet-checklist.md](docs/eem/pnet-checklist.md)에 있습니다. 결과 칸은 그 문서와 이 표 두 곳에 모두 적습니다.

| ID | 항목 | 확인 방법 | 기대 결과 | 확인 후 바꿀 곳 | 상태 |
|---|---|---|---|---|---|
| E-1 | NX-OS N-1~N-11: msg의 공백·`=`·따옴표, 트리거 변수, cli 출력, 길이 제한, 실행 횟수 제한, 대체 형식(NMSDIAGV1 …) | pnet-checklist.md NX-OS 표 | 쓸 수 있는 형식 1개 확정 | inventory `diag_format`(v1 / v1_space / v1_compact), docs/eem/nxos.md 확정본 | 진행 중(2026-11-21 CC1: 애플릿 27개 적용, `event none` 시험 `NMSDIAGV1TEST` 서버 수신·v1_compact 해석. 링크·Po 애플릿 실제 실행, 소문자 x는 미확인) |
| E-2 | IOS I-0~I-7: `%HA_EM-<sev>-LOG: <애플릿>:` 형식, ratelimit, regexp, `$_cli_result` 개행, 길이 | pnet-checklist.md IOS 표 | 형식이 `HA_EM_APPLET` 정규식과 일치 | `HA_EM_APPLET`, docs/eem/ios.md, inventory `eem_mode`·`diag_format` | 진행 중(2026-11-21 WAN1: `%HA_EM-5-LOG: NMS-DIAG-TEST: NMSDIAG v1 trig=TEST` 수신, `HA_EM_APPLET`과 일치(I-1), 따옴표·공백 msg 허용. EEM 줄만 시각이 `Nov 21 06:55:00.260`(연도·시간대 없음, debug 형식). ratelimit·regexp·$_cli_result는 실제 링크 Down 때 확인) |
| E-3 | ASA EEM 가능 여부 | docs/eem/asa.md | 임의 syslog 출력이 가능한지 | 가능하면 inventory `eem_mode`(지금 none) | 미확인 |
| E-4 | 원 장애 로그와 EEM 마커의 시간차(N-9) | 링크 shut 시험 시각 기록 | 대부분 0~10초 | `DIAG_WINDOW = (-5초, +60초)`(**제안값**), `DIAG_DUPLICATE = 10초` | 미확인 |
| E-5 | AI 첫 분석이 진단 대기로 늦어지는 정도 | marker 장비에서 링크 장애 뒤 `incident_state.ai_ready_at` - `detected_at` | 진단이 오면 수 초, 안 오면 60초 | `incident_state.AI_FIRST_WAIT_SEC = 60`(**제안값**), `ai_gate_open()` | 미확인 |
| E-6 | 1단계 확장 애플릿(2026-11-23): IOS `NMS-OSPF-DOWN`·`NMS-LACP-SUSP`, NX-OS `NMS-OSPF-DOWN`(마커) | 해당 장애 발생(F-15, F-11) 후 서버 `NMSDIAG` | IOS: `trig=OSPF if=<if>` / `trig=LINK if=<Et0/x>`가 사건 진단에 붙음. NX-OS: `NMSDIAGV1OSPF`가 같은 장비 OSPF 사건에 붙음(패턴 `OSPF-5-ADJCHANGE.*went DOWN`이 정규식으로 동작하는지) | `scripts/eem_configs.py` `IOS_OSPF`·`IOS_LACP`·`NXOS_OSPF`, `OSPF_ROLES`·`LACP_ROLES` | 미확인(장비 미적용) |
| E-7 | 2단계 애플릿(2026-11-23): NX-OS `NMS-HSRP-LOST`(2026-11-25 `NMS-HSRP-CHANGE`로 바뀜, E-8)·`NMS-VPC-DOWN`·`NMS-MAC-MOVE`(마커), IOS `NMS-MAC-FLAP` | HSRP Active 장비 SVI shut, keep-alive shut(F-13), MAC flapping 시험(F-19) | 해당 사건 진단에 trig=HSRP/VPC/MAC가 붙음. NX-OS 패턴의 `(A\|B)` 선택이 동작하는지, IOS `show mac address-table address` 출력 | `scripts/eem_configs.py` `NXOS_MARKERS`, `IOS_BY_ROLE`, `HSRP/VPC/MAC_ROLES`. BGP는 `BGP_ROLES`(비어 있음)에 wan을 넣어야 생성 | 미확인(장비 미적용) |
| E-8 | VRF 구성 EEM(2026-11-25): WAN `NMS-BGP-DOWN`·`NMS-HSRP-CHANGE`, CC `NMS-HSRP-CHANGE`(Active 상실·인계), OSPF 애플릿 제거 | EEM_CONFIGS.md "VRF 구성에서 예상 장애와 진단" 1·4·5번 시험: CC1 E1/18 shutdown, WAN에서 ISP1 쪽 BGP 끊기, WAN1 Vlan201 shutdown | CC2·WAN2 `HSRP-CHANGE` 진단이 HSRP 사건에 붙고(`diagnostics.status=received`), BGP 진단에 `show ip bgp summary` 출력. NX-OS `(from Active\|to Active)` 정규식이 동작하는지 | `scripts/eem_configs.py` `BGP_ROLES`·`IOS_HSRP_ROLES`·`NXOS_HSRP`·`OSPF_ROLES` | 미확인(2026-11-25 추가) |
| E-9 | EEM 추가 포트(WLC·vDS) | CC1·CC2 E1/20, SRV1 E1/6 shutdown → no shutdown | `NMSDIAGV1LINKETH1x20`·`NMSDIAGV1LINKETH1x6`이 링크 사건에 붙음. SRV2 쪽 vDS 포트(E1/6·E1/7?)가 있으면 추가 | `config/eem-extra-ports.csv`(SRV1·SRV2 E1/6·E1/7은 계획만, 아직 미연결) | 미확인(2026-11-26 추가) |
| E-10 | NX-OS EEM 증거 파일 | CC1에서 `event manager run`이 아니라 링크 하나 shut/no shut 후 `show file bootflash:nms-diag.log` | 애플릿마다 `show interface ... brief`·`counters errors` 등이 파일에 쌓임 | `scripts/eem_configs.py` `nxos_evidence()`·`EVIDENCE`(안 되면 `cli local` 또는 `>> bootflash:` 없이 실행만) | 미확인(2026-11-27 추가) |
| E-11 | NX-OS 링크 애플릿 중첩 패턴 | CC1 E1/5 쪽 업링크 끊기(1F1 e0/1 shutdown) → `IF_DOWN_INITIALIZING`·`PORT_SUSPENDED` | `NMSDIAGV1LINKETH1x5`가 한 번(또는 두 번) 오고 링크 사건에 붙음 | `eem_configs.py` `nxos_link_applet()` 패턴(안 되면 IF_DOWN용·SUSPENDED용 애플릿으로 나눔) | 대체됨(2026-11-27 EEM v2: E-17) |
| E-12 | IOS 링크 플랩 애플릿 | access 업링크 하나를 2분 안에 shut/no shut 3번 | 세 번째 Down에 `NMSDIAG v1 trig=LINK ... out=FLAP3x120s` 1건 | `eem_configs.py` `IOS_FLAP`(`occurs 3 period 120`) | 대체됨(2026-11-27 EEM v2: 플랩은 서버가 포트별로 판정) |
| E-13 | ASA EEM(선택) | ASAv11에 선택 블록 적용 후 `failover exec mate`가 아닌 실제 Failover 시험 | `disk0:/nms-eem-failover.txt`에 `show failover state` 결과가 쌓임 | `eem_configs.py` `ASA_APPLETS`(ASAv가 EEM 미지원이면 블록 삭제) | 미확인(2026-11-27 추가) |
| E-14 | EEM v2 하트비트·수집 경로 끊김 | IOS `event timer watchdog time 600`, NX-OS scheduler `repeat 10` 적용 후 1시간 대기, 3F2 `no logging host`로 30분 끊기(T9) | 10분마다 `trig=HB`/`NMSDIAGV2HB`, 끊긴 뒤 25분에 "수집 경로 끊김" Discord(AI 없음), 다시 켜면 복구 | `incident_builder.py` `HB_PERIOD`·`HB_SILENCE`, `eem_configs.py` `HB_SECONDS` | 미확인(2026-11-27 추가) |
| E-15 | `send log` 모의 시험 | 1F1에서 `send log 5 "LAB_SIM_ONLY %LINK-3-UPDOWN: ..."`(T1·T8) | 원문은 USERLOG 류라 링크 사건 없음, EEM `test=1` → "EEM 모의 시험" Discord만(AI 없음) | `diag_event()`(test=1), IOL `send log` 원문 형식 | 미확인(2026-11-27 추가) |
| E-16 | IOS v2 값 추출·증거 파일 | 반대편 장비에서 링크 끊기(T2) | `proto`·`inerr`·`crc`·`resets`·`lostcar`가 NA가 아님, `unix:nms-diag.txt`에 show가 쌓임 | `eem_configs.py` `IOS2_LINK_DOWN`(문구가 다르면 regexp, unix: 안 되면 증거 줄 삭제) | 미확인(2026-11-27 추가) |
| E-17 | NX-OS v2 링크 패턴 | 1F1 e0/1 shutdown(T3) | CC1 `NMSDIAGV2LINKDOWNETH1x5` 1건, bootflash에 시각·logging last 5·show interface | `nxos2_link()` 패턴 `(down .[BD-Z]\|suspended)`(정규식이 아니면 사유별 애플릿) | 미확인(2026-11-27 추가) |
| E-18 | CC HSRP 대표 그룹 원문 | CC1 E1/18 끝단 끊기(T7) | CC2 `NMSDIAGV2HSRPGAIN` 1번(그룹 수만큼 반복 안 됨). NX-OS HSRP 원문이 `Interface Vlan210 IPv4 Grp 210 state changed from X to Y` 형식인지 | `nxos2_hsrp()`, inventory `hsrp_rep`, 서버 `HSRP` 정규식 | 미확인(2026-11-27 추가) |
| E-19 | IOS 재부팅 표식 | 3F2 reload(T10) | 로깅 재연결 뒤 `trig=BOOT st=UP reason=`이 재부팅 사건에 붙음 | `IOS2_BOOT`(`@reboot` 미지원이면 `event timer countdown time 90`) | 미확인(2026-11-27 추가) |
| E-20 | BGP v2 이웃·사유·prefix | ISP1에서 WAN1 이웃 shutdown → 해제(T5) | `trig=BGP st=DOWN peer= reason=`(NOTIFY_RCVD 또는 PEER_CLOSED), 30초 뒤 `st=UP pfx=`(숫자) | `IOS2_BGP_DOWN`·`IOS2_BGP_UP`(pfx=NA면 accepted prefixes 문구 확인) | 미확인(2026-11-27 추가) |

## 4) 토폴로지·연쇄 장애

| ID | 항목 | 확인 방법 | 기대 결과 | 확인 후 바꿀 곳 | 상태 |
|---|---|---|---|---|---|
| T-1 | 토폴로지 팀원 완성본 반영(52행 모두 `verified=false`) | [docs/topology-handoff.md](docs/topology-handoff.md) 절차. `python3 scripts/topology_check.py` | errors=0. 증빙이 있는 행만 `verified=true` | `config/topology-links.csv`, `tests/test_topology_links.py` 기대값 | 미확인 |
| T-2 | Access 업링크 포트 짝(e0/0↔E1/4 …) | `show cdp neighbors`(IOS), `show cdp neighbors`/`show lldp neighbors`(NX-OS) | CSV 행과 일치 | topology-links.csv | 미확인 |
| T-3 | Peer-keepalive 포트, WAN1–WAN2 Port-channel 번호 | `show vpc peer-keepalive`, `show etherchannel summary` | 값 확정(지금 `unknown`, topology_check 경고 2건) | topology-links.csv | 미확인 |
| T-4 | 연쇄 장애 시간 창 | 실제 장비 장애에서 이웃 로그가 도착하는 시간 범위 | 120초 안 | `WINDOW = 120초`(**제안값**) | 미확인 |
| T-5 | 장비 장애 후보 기준 | 장비 1대 재부팅/전원 차단 시험(시점 협의) | 이웃 로그로 후보가 1건 생기고 `confirmed=false` | `DEVICE_CANDIDATE_MIN_LINKS = 3`, `_MIN_FRACTION = 0.5`, `_MIN_NEIGHBORS = 2`(**제안값**) | 미확인 |
| T-6 | 장비 재시작 증거(후보 확정용) | 재부팅 뒤 `%SYSMGR`/`%SYS-5-RESTART` 등 원문, SNMP `sysUpTime` 리셋 | 원문 확보 | 아직 미구현: `confirmation_required` 문구, 새 분류 규칙 | 미확인 |
| T-7 | 깜빡임 기준 | 실제 링크 깜빡임 시험 | 3회 이상 Down이면 깜빡임 | `incident_state.FLAP_DOWN_OBSERVATIONS = 3`(**제안값**) | 미확인 |
| T-8 | 2026-11-28 PNET 그림 반영 행(ASA 재구성): WAN e0/0·e0/3 ↔ ASA Ethernet0·3(Po2), ASA Ethernet1·2 ↔ CC E1/18·E1/19(CC Po30), ASA Ethernet4·5 Failover, SRV1 E1/7 ↔ NMS 서버 | ASA `show port-channel summary`, CC `show port-channel summary`, WAN `show etherchannel summary` | 포트 짝이 CSV와 같음 | `config/topology-links.csv`(fw_core bundle = CC 쪽 Po30, ASA 쪽은 Po1) | 확인(사용자 2026-11-28: CC Po30, WAN e0/0-Eth0·e0/3-Eth3 짝 맞음. 장비 출력 증빙은 없어 verified=false 유지) |

## 5) SNMP

| ID | 항목 | 확인 방법 | 기대 결과 | 확인 후 바꿀 곳 | 상태 |
|---|---|---|---|---|---|
| S-1 | 장비별 SNMP 수집 추가(지금은 n9k-1만) | `config/telegraf/telegraf.conf`에 장비마다 `[[inputs.snmp]]`를 추가하고 `device` 태그를 **inventory 이름과 똑같이** 둠. `telegraf --test`로 확인 | InfluxDB `snmp_interface`에 `device=CC1` 등 | telegraf.conf(Telegraf 재시작 필요, 승인 후). 태그가 다르면 빌더가 근거를 `missing`으로 냅니다 | 확인(2026-11-21 15:33 telegraf.conf를 SNMP_CONFIGS 후보로 교체·Telegraf 재시작(승인). 14대 30초 주기로 InfluxDB 기록, device 태그 = inventory 이름) |
| S-2 | IOS `ifName` 줄임 이름(Et0/0, Gi0/1, Po11) | `telegraf --test` 결과 `ifName` | `normalize_interface()`가 토폴로지 이름과 같게 정규화 | `interface_pattern()`, `normalize_interface()` | 확인(2026-11-21 IOS ifName `Et0/0`·`Po11` → `normalize_interface()`가 Ethernet0/0·port-channel11로 정규화) |
| S-3 | 장비 CLI 카운터와 SNMP 값 대조(n9k-1부터) | `show interface ethernet1/1-4 counters`, `show interface ethernet1/1 counters errors`, `show version` | CLI와 SNMP 값이 같은지 | 다르면 `counter_suspect` 판정 범위, docs/perf·WORKLOG | 미확인 |
| S-4 | n9k-1 64비트 카운터 비정상(상위 32비트만 증가, E1/1은 2^63 초과) | WORKLOG 2026-11-19 13:08 | 장비 문제로 확인 | `counter_suspect`(2^32 배수 증가) 구현 | 수정 완료 |
| S-5 | n9k-1 오류 카운터 쓰레기 고정값(ifInErrors=2902544388 등) | S-3과 함께 | 증가량 0은 "오류 없음"의 근거가 아님 | 고정값 판정은 미구현(README 주의 문구만 있음) | 확인(대책 미정) |
| S-6 | CC1/CC2/SRV(같은 NX-OS 가상 이미지)의 카운터 상태 | S-1 뒤 S-3과 같은 대조 | n9k-1과 같은 증상인지 | 같으면 그대로, 다르면 판정 조정 | 미확인 |
| S-7 | SNMP 창·폴링·캐시 여유 | 실제 장애에서 `snmp_evidence`의 `state_change_lag_sec` | 대부분 폴링 30초 안 | `SNMP_WINDOW = 300초`, `SNMP_AFTER = 120초`, `SNMP_POLL = 30초`, `SNMP_CACHE_GRACE = 90초`(**제안값**) | 미확인 |
| S-8 | 장애 때 SNMP 판정 흐름(snmp_not_yet_updated → consistent) | 링크 shut 뒤 사건의 `syslog_vs_snmp` 변화 | 1~2폴링 안에 consistent | AI 시작 조건 `snmp_gate_open()` | 미확인 |
| S-9 | ASA SNMP `ifName`이 nameif(`outside_a`, `inside_a`, `FO`, `STATE`, `mgmt`)이고 이름 없는 포트만 `GigabitEthernet0/6` 형식 | `telegraf --test`의 ASAv11 `ifName` (2026-11-21 확인) | 토폴로지(`Gi0/0` 등)와 SNMP 근거가 연결됨 | nameif→하드웨어 이름 대응표(ASA `show nameif`) 또는 SNMP `ifDescr`/`ifAlias` 수집 후 `normalize_interface()`·SNMP 근거 조회. ASAv12의 sysName도 `ASAv11`(Failover 복제) — device 태그는 inventory 이름이라 영향 없음 | 수정 완료(2026-11-21 ASAv11 `show nameif`·`show failover`(FO=Gi0/4, STATE=Gi0/5) → `config/interface-aliases.csv`. SNMP 근거 조회·ASA 411001/2 규칙이 별칭을 씀) |
| S-10 | CPU·메모리 SNMP 값(2026-11-23 수집 항목 추가) | IOS: `show processes cpu | include CPU`, `show memory statistics` / NX-OS: `show system resources` / ASA: `show cpu usage`, `show memory`. 대시보드 "NMS 2. 장비 상세" CPU·메모리 패널과 대조 | 값이 CLI와 비슷함. IOS(IOL)는 OLD-CISCO-CPU-MIB가 0을 줌 — CLI도 0~1%면 정상, 아니면 IOS CPU는 "미지원"으로 표시 | `scripts/snmp_configs.py` `resource_block()`, `scripts/grafana_dashboards.py` `cpu_mem_query()` | 진행 중(2026-11-23 09:57 Telegraf 반영. 패널 값: CC1 CPU 62.5%·메모리 73%, SRV1 61%·72%, ASAv11 19%·58%, IOS 0%·메모리 없음. CLI 대조 미확인) |

## 6) 알림·AI

| ID | 항목 | 확인 방법 | 기대 결과 | 확인 후 바꿀 곳 | 상태 |
|---|---|---|---|---|---|
| N-1 | Discord 메시지 생성·수정(합성 사건 1건) | WORKLOG 2026-11-19 15:40 | 메시지 1개가 감지 → 복구로 바뀜 | 없음 | 확인 |
| N-2 | Discord의 Grafana 링크 접근 | 알림을 받는 PC·휴대폰에서 링크 열기 | Grafana 로그인 화면 뒤 **사건 이력 대시보드**가 그 사건 ID·환경으로 열림(2026-11-20부터. `incident_dashboard_uid`를 비우면 Explore) | `config/notify.yaml` `grafana_url`(지금 `http://192.168.0.8:3000`, 내부망), `incident_dashboard_uid: nms-incidents`. 외부에서 못 열면 주소를 바꾸거나 링크를 뺌 | 미확인 |
| N-3 | 실제 장비 첫 사건 알림 | n9k-1 링크 shut(PNET 복구 뒤) | 10초 안에 감지 메시지, 복구 시 같은 메시지가 바뀜 | 지연이 크면 타이머·작업기 실행 방식 | 미확인 |
| N-4 | 알림 지연 실측(기본 알림 10초 이내 요구) | 장비 로그 시각, 서버 `received_at`, Discord 메시지 시각 비교 | 10초 이내 | `network-nms-incident.timer` 주기, `max_per_run` | 미확인 |
| N-5 | 재시도·포기 기준 | Discord 장애 상황(실제로는 드묾) | 감지·복구는 계속 시도, 나머지는 3회 실패 후 포기 | `incident_state.NOTIFY_MAX_ATTEMPTS = 3`, `NOTIFY_BACKOFF_SEC = (60, 300, 900)`, `NOTIFY_PERSIST_SEC = 900`(**제안값**). "재시도 3회"는 3회 실패로 해석함 | 확인(합성 시험) |
| N-6 | AI 연결(GPT 분석 작업기) | 모델 `gpt-5.5-2026-04-23`(2026-11-19 선택, 예산 100회 약 10달러) → 합성 사건 `--call` 시험 → 유닛에 `--call`(사용자 승인) | 사건마다 분석 1~2회, 결과가 Discord AI 칸에 요약됨 | `scripts/ai_analyze.py`, `config/ai.yaml`, `network-nms-ai.service` | 운영 `--call` 전환(2026-11-19). 합성 3개 실호출 확인(기대값 위반 0건), 실장비 사건 미확인 |
| N-7 | 사건 이력·AI 결과 Loki 기록(source_kind=incident_summary, record=state/ai/evidence/open/unclassified) | Loki 컨테이너 IP 확인 `docker inspect network-nms-loki-1 --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}'` → `config/ai.yaml` `loki_push_url: http://<IP>:3100/loki/api/v1/push`(2026-11-19 `172.18.0.2`로 설정) | Grafana `{source_kind="incident_summary"}`에 결과. 2026-11-20 운영(network) open·unclassified 줄 기록 확인, 합성 사건으로 state·ai·evidence 확인 | Loki는 호스트에 포트를 공개하지 않고, 컨테이너를 다시 만들면 IP가 바뀔 수 있다. 바뀌면 push 실패는 경고로만 남고 분석은 계속된다 | 확인(2026-11-20: 운영 open·unclassified 줄, 합성 사건 state·ai·evidence 줄) |
| N-8 | 선택한 모델의 JSON 스키마 출력(Structured Outputs strict)과 `max_completion_tokens` 지원 | 합성 사건 1건으로 `--call` 시험 | `ai_results.status=ok`, 스키마 검사 통과(2026-11-19 확인) | 지원하지 않으면 `call_openai()`의 `response_format`·토큰 파라미터. 추론형 모델은 숨은 추론 토큰이 출력 한도를 쓰므로 `max_output_tokens` 조정 | 확인(2026-11-19 합성 실호출 중 성공한 9회 모두 스키마 통과, 30초 타임아웃 1회 제외, gpt-5.5-2026-04-23) |
| N-9 | 입력 토큰 추정치 | 실제 호출의 `usage.prompt_tokens`와 dry-run `estimated_input_tokens` 비교 | ±30% 안 | `ai_analyze.estimate_tokens()`(문자 수 기반 추정, **제안값**) | 확인(2026-11-19 실측: 추정 대비 -27%~+16%, ±30% 안. 큰 사건일수록 적게 추정) |
| N-10 | 증거 수집 show 명령 문법·출력(NX-OS 10.5, IOL 15.2, ASA 9.1) | `evidence_collect.py run --incident <ID>` → `show <ID>` | 장비마다 status ok, invalid_command 없음 | `config/collect.yaml` commands | 진행 중(2026-12-01 NX-OS 13개 CC1·SRV1 확인. IOS·ASA 미확인) |
| N-11 | IOL SSH(`crypto key generate rsa`)와 ASA 9.1 enable 로그인 | 장비 준비 설정 뒤 한 대씩 수집 | auth_failed·timeout 없음 | `ansible/ansible.cfg`, `ansible_inventory()` | 미확인 |
| N-12 | 수집 출력을 넣은 GPT 판단 | 허락 후 실호출, tests/ai_expectations.json 기준 | 확정 남용 없음, 수집 시각과 로그 시각 구분 | `COLLECTED_PROMPT`, `ai.max_chars`·`max_wait_sec`(제안값) | 진행 중(2026-12-01 실호출 2회: 스키마 ok·규칙 위반 0·확정 없음. 출력이 잘려 멤버 상태를 못 본 경우 있음) |
| N-13 | 감지기 MAC flap: IOS `SW_MATM-4-MACFLAP_NOTIF`("Host … in vlan N is flapping between port A and port B", Cisco 문서 형식)·NX-OS `L2FM_MAC_MOVE`("… moved from A to B", mac-move 알림을 켠 경우) 원문 | access(IOS)에 루프를 만들어 원문 확보, `python3 scripts/detector.py --test`로 분류·`mac_flap_info()` 확인 | mac_flap, VLAN·포트 2개 추출 | `detector.py` `MAC_FLAP_PORTS`·`MAC_FLAP_VLAN` | 미확인(NX-OS `L2FM_MAC_FLAP_DISABLE_LEARN`은 11-28~30 실제 원문 58건으로 확인, 포트 없음) |

## 6-1) Ansible 정기 작업 (2026-12-06)

| ID | 항목 | 확인 방법 | 기대 결과 | 확인 후 바꿀 곳 | 상태 |
|---|---|---|---|---|---|
| B-1 | 정기 설정 백업 첫 PNET 실행(CC1·CC2·SRV1·SRV2 SSH, 1F1 telnet) | 사용자 승인 후 서버: `python3 scripts/config_backup.py run`, `python3 scripts/config_backup.py show CC1` | 5대 모두 ok, 장비마다 running·startup·version 파일 1개씩(0600), 파일 안 비밀값은 `***`(`grep -E '\$[0-9]\$' data/configs -r` 결과 없음) | 실패 이유별: config/backup.yaml `run_timeout_sec`, data/ansible/known_hosts | 확인(2026-12-06 16:42 PNET: 5대 ok, 49.9초, 해시·.env 비밀값 0건) |
| B-2 | IOS 1F1 telnet으로 긴 show running-config 받기(PNET 실기 확인 필요) | B-1의 1F1 결과 | running 파일이 `end`로 끝남(중간 잘림 없음), startup·version도 분리됨 | ansible/playbooks/backup_telnet.yml `timeout`, scripts/evidence_collect.py `split_telnet()` | 확인(2026-12-06: 1F1 running이 end로 끝남, startup·version 분리) |
| B-3 | 매번 바뀌는 줄 목록(PNET 실기 확인 필요) | B-1 직후 한 번 더 `run` | 두 번째 실행은 5대 모두 `same`(새 파일 없음) | config/backup.yaml `ignore_lines` | 확인(2026-12-06: NX-OS `!No configuration change since last restart` 추가 후 두 번째 실행 5대 same) |
| B-4 | 변경 작업 전후 비교(사용자 시험) — 2026-12-06 기능 꺼 둠, 켤 때 확인 | CC1에서 쓰지 않는 VLAN description 한 줄 변경 → 10분 뒤 결과 `python3 scripts/change_verify.py show CC1`, 그다음 시험용 Po 멤버 하나 shutdown → 10분 뒤 Discord "변경 작업 확인"(원복은 사용자) | 첫 번째: no_change(또는 기준점 없으면 no_baseline), 사건 없음. 두 번째: Po 멤버 차이 문구 + 설정 diff 줄 수, 사건 1건·Discord 1메시지 | config/verify.yaml, scripts/change_verify.py 파서 | 미확인 |
| B-5 | `show mac address-table count` — 2026-12-06 기능 꺼 둠, 켤 때 확인·`show cdp neighbors` 출력 형식(PNET 실기 확인 필요) | B-4 사후 점검의 data/verify/CC1/raw, 1F1 raw | 스냅샷의 mac_count·cdp 절이 value(unparsed 아님) | scripts/change_verify.py `parse_mac_count()`·`parse_cdp()` | 미확인 |

## 7) Grafana 대시보드

대시보드 확인 항목(G-1~G-9)과 절차는 [GRAFANA_CHECKLIST.md](GRAFANA_CHECKLIST.md)로 옮겼습니다(2026-11-20). 위 1)~6)을 마친 뒤 그 문서를 씁니다.

---

## 갱신 기록
- 2026-11-19: 처음 작성. 출처는 incident_builder.py의 unverified_format·제안값 상수, docs/eem/*, docs/topology-handoff.md, docs/technical-details.md "실기 확인 전 규칙", WORKLOG 2026-11-17~19입니다. R-6(Alloy 장비 라벨)과 S-1(Telegraf 장비 태그)은 체크리스트를 작성하면서 새로 찾은 항목입니다.
- 2026-11-20: 7) Grafana 대시보드(G-1~G-9) 추가, N-2(링크가 사건 이력 대시보드로 바뀜)·N-7(기록 종류 확대) 갱신.
- 2026-11-20: 7) Grafana 대시보드 항목을 GRAFANA_CHECKLIST.md로 분리.
- 2026-11-20: 저장소 최상단으로 이동(INTEGRATION_CHECKLIST.md). N-7·N-8·N-9 상태를 실제 확인 결과에 맞춰 확인으로 고침.
- 2026-11-28: 인밴드 VLAN 255 전환 R-8~R-12 추가(SYSLOG_CONFIGS.md 생성기 인밴드 모드).
- 2026-11-28: R-11 해소, R-13(주소표 변경 뒤 Telegraf·Alloy 반영) 추가.
- 2026-11-28: T-8(ASA 재구성 뒤 토폴로지 행) 추가.
- 2026-12-02: N-13(감지기 MAC flap IOS·NX-OS MAC_MOVE 원문) 추가.
- 2026-12-06: 6-1) Ansible 정기 작업 B-1~B-3(설정 백업)·B-4~B-5(변경 작업 전후 비교) 추가. B-1~B-3 PNET 확인.
