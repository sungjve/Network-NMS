# 실장비 확인 전체 체크리스트

실장비를 붙일 때 확인할 항목 전체를 한 장에 모은 요약이다. **이 파일은 `scripts/checklist_summary.py`가 세부 문서의 표로 만든다. 손으로 고치지 말고** 세부 문서에서 항목·상태를 고친 뒤 다시 실행한다. 확인 방법·기대 결과·고칠 파일은 세부 문서에 있다.

| 세부 문서 | 내용 |
|---|---|
| [INTEGRATION_CHECKLIST.md](INTEGRATION_CHECKLIST.md) | 장비 등록·수신(R), 로그 형식(F), EEM(E), 토폴로지(T), SNMP(S), 알림·AI(N) |
| [GRAFANA_CHECKLIST.md](GRAFANA_CHECKLIST.md) | Grafana 대시보드(G), No data 원인 표, 합성 환경 확인 절차 |
| [docs/eem/pnet-checklist.md](docs/eem/pnet-checklist.md) | PNET에서 EEM 형식을 장비별로 확인하는 세부 절차(E-1에서 사용) |
| [SYSLOG_CONFIGS.md](docs/device-configs/SYSLOG_CONFIGS.md) | 장비 14대별 Syslog·NTP 설정(관리 IP·VRF 기준, 초안, `scripts/syslog_configs.py`로 생성) |
| [SNMP_CONFIGS.md](docs/device-configs/SNMP_CONFIGS.md) | 장비 14대별 SNMP 읽기 설정과 Telegraf 후보(`config/telegraf/telegraf.conf.candidate`, 초안, `scripts/snmp_configs.py`로 생성) |
| [EEM_CONFIGS.md](docs/device-configs/EEM_CONFIGS.md) | 장비 14대별로 붙여 넣을 EEM 애플릿과 되돌리기 명령(초안, `scripts/eem_configs.py`로 생성) |

**상태 표기:** 미확인 = 아직 장비로 확인 안 함 · 확인 = 장비로 확인했고 변경 불필요 · 수정 완료 = 확인 결과에 맞춰 고침 · 진행 중 = 일부만 확인(합성 시험·운영 설치 등, 세부 문서의 상태 문구 참고)

## 진행 현황

| 구역 | 항목 수 | 확인 | 수정 완료 | 진행 중 | 미확인 |
|---|---|---|---|---|---|
| R 장비 등록·수신 | 13 | 5 | 0 | 1 | 7 |
| F 로그 형식 | 33 | 1 | 0 | 8 | 24 |
| E EEM | 20 | 0 | 0 | 4 | 16 |
| T 토폴로지·연쇄 장애 | 8 | 1 | 0 | 0 | 7 |
| S SNMP | 10 | 3 | 2 | 1 | 4 |
| N 알림·AI | 13 | 5 | 0 | 3 | 5 |
| G Grafana 대시보드 | 19 | 5 | 0 | 3 | 11 |
| **합계** | **121** | **23** | **2** | **20** | **76** |

## 권장 순서

1. **R 장비 등록·수신**: SYSLOG_CONFIGS.md로 장비 Syslog·NTP를 켜고 `scripts/syslog_sources.py`로 수신을 본 뒤 R-6(Alloy 장비 라벨)까지 끝낸다. 이름이 맞아야 뒤의 모든 확인이 된다.
2. **F 로그 형식 → E EEM**: 장비마다 실제 로그·EEM 출력 형식을 확인한다(unverified_format 해소).
3. **T 토폴로지**: 팀원 완성본 연결표를 반영하고 연쇄 장애 묶기를 확인한다.
4. **S SNMP**: 장비별 Telegraf 수집과 `device` 태그를 맞춘다.
5. **N 알림·AI**: 실제 사건 하나로 Discord 감지 → AI → 복구 흐름과 지연을 잰다.
6. **G 대시보드**: `python3 scripts/verify_dashboards.py network`로 오류 0을 확인한 뒤 G 항목을 본다.

## 전체 항목

### 1) 장비 등록·수신 확인 — [INTEGRATION_CHECKLIST.md](INTEGRATION_CHECKLIST.md)

| ID | 항목 | 상태 |
|---|---|---|
| R-1 | 토폴로지 장비 14대의 관리 IP(Syslog 송신 IP) | 확인(2026-11-21 14:57 관리 IP 14대 모두 수신, `scripts/syslog_sources.py`. ASAv12는 `logging standby`로 standby IP에서 보냄) |
| R-2 | 관리 IP가 UDP 514 필터 대역(192.168.255.0/24) 안인지 | 확인(2026-11-21 관리 IP 14대 모두 192.168.255.0/24, 가상화 전용 .250/.251과 겹치지 않음) |
| R-3 | 관리 IP 로그가 514 필터를 통과하는지(필터 적용 2026-11-19 14:29 이후 실수신 없음. 시험 장비 n9k-1은 2026-11-21 랩에서 빠지고 .1/.2는 WAN1/WAN2가 씀) | 확인(2026-11-21 14대 network-events.jsonl 수신, unexpected-514.log 변화 없음) |
| R-4 | 장비 시각 동기화(NTP) | 미확인 |
| R-5 | 장비 로그 시각 형식 `YYYY Mon DD HH:MM:SS UTC` | 진행 중(2026-11-21: NX-OS CC1·CC2·SRV1·SRV2 읽음. IOS `<pri>순번: *Nov 21 2026 05:55:11 UTC:`와 ASA `<pri>Nov 21 2026 05:55:36:`(시간대 없음)는 정규식과 달라 비어 있음 → 빌더는 서버 수신 시각을 씀. 읽으려면 10-remote.conf 정규식(rsyslog 재시작) 또는 빌더에서 원문 시각 해석) |
| R-6 | Loki 장비 라벨(`device`) | 확인(2026-11-21 15:56 Alloy 재시작(사용자 승인). 재시작 뒤 Loki `device=WAN1/WAN2` 확인, 가상화 6514 수신 계속. 나머지 장비는 다음 로그부터 이름 라벨) |
| R-7 | Incident Builder가 장비를 인식하는지 | 미확인 |
| R-8 | 인밴드 VLAN 255 전환(2026-11-28): 장비 14대가 기존 주소로 Vlan255에서 보내는지 | 미확인 |
| R-9 | access 쪽 업링크 Port-channel 번호 | 미확인 |
| R-10 | NX-OS `logging server … use-vrf default`·`ntp server … use-vrf default` 문법 | 미확인 |
| R-11 | 192.168.255.1 HSRP 가상 MAC(0000.0c9f.f0ff, 2026-11-28 서버 ARP) | 확인(주소표 변경으로 충돌 해소, 2026-11-28) |
| R-12 | WAN1·WAN2 수집 경로(ASA 경유, 2026-11-28 설계) | 미확인 |
| R-13 | 주소표 변경(2026-11-28: CC1 .2, CC2 .3, WAN1 .11, WAN2 .12, ASA .21·.22) 뒤 Telegraf·Alloy가 새 주소를 쓰는지 | 미확인(후보만 생성, 2026-11-28 09:21 빌더·inventory 운영 반영) |

### 2) 로그 형식 — [INTEGRATION_CHECKLIST.md](INTEGRATION_CHECKLIST.md)

| ID | 항목 | 상태 |
|---|---|---|
| F-1 | NX-OS 링크 장애·복구 원문(CC1/CC2/SRV) | 미확인(n9k-1은 확인) |
| F-2 | IOS 링크·line protocol 원문(WAN1/2, 1F1~3F2) — EEM I-6 | 미확인 |
| F-3 | IOS 관리자 shutdown과 장애의 구분 | 미확인 |
| F-4 | IOS·NX-OS Port-channel 원문 | 미확인 |
| F-5 | NX-OS vPC peer-link 메시지 코드·형식 | 미확인 |
| F-6 | HSRP 상태 변경 형식(CC1/CC2 SVI) | 미확인 |
| F-7 | ASA 인터페이스 line protocol(411001/411002)과 admin(411003/411004) | 미확인 |
| F-8 | ASA failover 메시지(104001/104002/103001/105005) | 미확인 |
| F-9 | OSPF·BGP 이웃 메시지(VRF 표기 포함) | 미확인 |
| F-10 | `(message repeated N times)` 접미어 | 미확인 |
| F-11 | IOS LACP 멤버 suspended(`%EC-5-L3DONTBNDL2`)와 재가입(`%EC-5-BUNDLE`) | 진행 중(2026-11-21 suspended 원문 PNET 1F1로 확인·규칙 추가. 재가입 원문 미확인) |
| F-12 | err-disable 원문(IOS `%PM-4-ERR_DISABLE`, NX-OS `%ETHPORT-2-IF_DOWN_ERROR_DISABLED`) | 미확인(2026-11-21 규칙 추가, unverified_format) |
| F-13 | vPC keep-alive 실패·복구 원문 | 미확인(2026-11-21 규칙 추가, unverified_format) |
| F-14 | 장비 재부팅 감지(IOS `%SYS-5-RESTART`, NX-OS 재시작 로그) | 진행 중(규칙·SNMP 경로 추가 2026-11-23, 실기 미확인) |
| F-15 | IOS OSPF 이웃 Down 원문(`%OSPF-5-ADJCHANGE: Process N, Nbr X on IF from FULL to DOWN`) | 미확인 |
| F-16 | IOS STP guard 원문(`%SPANTREE-2-ROOTGUARD_BLOCK`) | 미확인 |
| F-17 | 설정 작업 표시 창(`CONFIG_BEFORE` 300초, `CONFIG_AFTER` 120초)과 신호 목록(`CONFIG_SIGNALS`) | 진행 중(2026-11-21 Po11 생성·1F1 admin down 실원문으로 확인, 창 크기는 제안값) |
| F-18 | SVI 인터페이스 이름(Vlan10, Vl10) | 미확인(2026-11-23 추가) |
| F-19 | MAC flapping 원문(IOS `%SW_MATM-4-MACFLAP_NOTIF`, NX-OS `%L2FM-4-L2FM_MAC_MOVE`) | 미확인(2026-11-23 추가) |
| F-20 | 복구 로그가 없는 사건의 자동 종료(`POINT_KINDS` asa_failover·mac_flapping·device_restart, `POINT_QUIET` 15분. 15분 뒤 같은 종류 로그는 새 사건) | 미확인(2026-11-23 추가) |
| F-21 | SNMP CPU·메모리 임계값 사건(`cpu_high`·`memory_high`) | `scripts/resource_alerts.py` `THRESHOLDS`(제안값: NX-OS CPU 90/80, ASA·IOS CPU 80/70, 메모리 90/85), `WINDOW`, `MIN_SAMPLES` |
| F-22 | 표본 없음 처리: 장비·Telegraf가 멈춘 동안 CPU·메모리 사건이 열리거나 닫히지 않음 | 미확인(합성 시험만, 2026-11-23 추가) |
| F-23 | 재부팅 Syslog 원문(NX-OS·IOS·ASA) | 진행 중(2026-11-23 WAN2 IOS 재부팅: `%SYS-5-RESTART`·`COLDSTART` 원문 안 옴. 서버 로깅이 부팅 끝에 `%SYS-6-LOGGINGHOST_STARTSTOP ... started - reconnection`으로 다시 붙어 그 전 로그는 유실. NX-OS·ASA 미확인) |
| F-24 | SNMP sysUpTime 초기화로 재부팅 감지 | 진행 중(2026-11-23 WAN2(IOS) 재부팅 감지 확인: 부팅 추정 06:27:26Z, 장비 첫 up 로그 06:27:28Z. NX-OS·ASA 미확인. 운영 2일치 14대 오탐 0) |
| F-25 | 장비 장애 후보가 없는 단독 재부팅 사건 | 미확인(2026-11-23 추가. 운영 기록 재실행 시 기존 사건 변화 0) |
| F-26 | 장애 묶음당 AI 분석 1회 | 미확인(2026-11-23 추가. 실제 WAN2 사건 8건의 감지 시각으로 재현 시 호출 1회, 입력 6,725자·자름 없음) |
| F-27 | 부팅 직후 장비가 보고한 포트 Down을 재부팅 사건에 붙임 | 진행 중(2026-11-23 추가. 운영 기록 재실행: WAN2 링크 사건 5건 → 재부팅 사건으로 합쳐짐, 다른 사건 변화 없음, AI 추가 호출 0. WAN2 다섯 포트 미사용 사용자 확인 2026-11-23) |
| F-28 | ASA SLA 경로 추적 로그(622001) | 미확인(2026-11-25 추가) |
| F-29 | CC HSRP 구역 표시와 CC 로그 수준 | 미확인(2026-11-25 추가) |
| F-30 | ASA ACL 차단 로그(106023·106100) | 미확인(2026-11-25 추가) |
| F-31 | ASA 새 nameif와 SNMP ifName | 미확인(2026-11-25 추가) |
| F-32 | 주소 충돌(ARP collision·duplicate address) | 진행 중(2026-11-26 추가. ASA 형식 실기 확인, IOS 미확인) |
| F-33 | NX-OS 링크 Down 실제 형식 | 확인(2026-11-27 실기 원문으로 규칙 추가) |

### 3) EEM — [INTEGRATION_CHECKLIST.md](INTEGRATION_CHECKLIST.md)

| ID | 항목 | 상태 |
|---|---|---|
| E-1 | NX-OS N-1~N-11: msg의 공백·`=`·따옴표, 트리거 변수, cli 출력, 길이 제한, 실행 횟수 제한, 대체 형식(NMSDIAGV1 …) | 진행 중(2026-11-21 CC1: 애플릿 27개 적용, `event none` 시험 `NMSDIAGV1TEST` 서버 수신·v1_compact 해석. 링크·Po 애플릿 실제 실행, 소문자 x는 미확인) |
| E-2 | IOS I-0~I-7: `%HA_EM-<sev>-LOG: <애플릿>:` 형식, ratelimit, regexp, `$_cli_result` 개행, 길이 | 진행 중(2026-11-21 WAN1: `%HA_EM-5-LOG: NMS-DIAG-TEST: NMSDIAG v1 trig=TEST` 수신, `HA_EM_APPLET`과 일치(I-1), 따옴표·공백 msg 허용. EEM 줄만 시각이 `Nov 21 06:55:00.260`(연도·시간대 없음, debug 형식). ratelimit·regexp·$_cli_result는 실제 링크 Down 때 확인) |
| E-3 | ASA EEM 가능 여부 | 미확인 |
| E-4 | 원 장애 로그와 EEM 마커의 시간차(N-9) | 미확인 |
| E-5 | AI 첫 분석이 진단 대기로 늦어지는 정도 | 미확인 |
| E-6 | 1단계 확장 애플릿(2026-11-23): IOS `NMS-OSPF-DOWN`·`NMS-LACP-SUSP`, NX-OS `NMS-OSPF-DOWN`(마커) | 미확인(장비 미적용) |
| E-7 | 2단계 애플릿(2026-11-23): NX-OS `NMS-HSRP-LOST`(2026-11-25 `NMS-HSRP-CHANGE`로 바뀜, E-8)·`NMS-VPC-DOWN`·`NMS-MAC-MOVE`(마커), IOS `NMS-MAC-FLAP` | 미확인(장비 미적용) |
| E-8 | VRF 구성 EEM(2026-11-25): WAN `NMS-BGP-DOWN`·`NMS-HSRP-CHANGE`, CC `NMS-HSRP-CHANGE`(Active 상실·인계), OSPF 애플릿 제거 | 미확인(2026-11-25 추가) |
| E-9 | EEM 추가 포트(WLC·vDS) | 미확인(2026-11-26 추가) |
| E-10 | NX-OS EEM 증거 파일 | 미확인(2026-11-27 추가) |
| E-11 | NX-OS 링크 애플릿 중첩 패턴 | 대체됨(2026-11-27 EEM v2: E-17) |
| E-12 | IOS 링크 플랩 애플릿 | 대체됨(2026-11-27 EEM v2: 플랩은 서버가 포트별로 판정) |
| E-13 | ASA EEM(선택) | 미확인(2026-11-27 추가) |
| E-14 | EEM v2 하트비트·수집 경로 끊김 | 미확인(2026-11-27 추가) |
| E-15 | `send log` 모의 시험 | 미확인(2026-11-27 추가) |
| E-16 | IOS v2 값 추출·증거 파일 | 미확인(2026-11-27 추가) |
| E-17 | NX-OS v2 링크 패턴 | 미확인(2026-11-27 추가) |
| E-18 | CC HSRP 대표 그룹 원문 | 미확인(2026-11-27 추가) |
| E-19 | IOS 재부팅 표식 | 미확인(2026-11-27 추가) |
| E-20 | BGP v2 이웃·사유·prefix | 미확인(2026-11-27 추가) |

### 4) 토폴로지·연쇄 장애 — [INTEGRATION_CHECKLIST.md](INTEGRATION_CHECKLIST.md)

| ID | 항목 | 상태 |
|---|---|---|
| T-1 | 토폴로지 팀원 완성본 반영(52행 모두 `verified=false`) | 미확인 |
| T-2 | Access 업링크 포트 짝(e0/0↔E1/4 …) | 미확인 |
| T-3 | Peer-keepalive 포트, WAN1–WAN2 Port-channel 번호 | 미확인 |
| T-4 | 연쇄 장애 시간 창 | 미확인 |
| T-5 | 장비 장애 후보 기준 | 미확인 |
| T-6 | 장비 재시작 증거(후보 확정용) | 미확인 |
| T-7 | 깜빡임 기준 | 미확인 |
| T-8 | 2026-11-28 PNET 그림 반영 행(ASA 재구성): WAN e0/0·e0/3 ↔ ASA Ethernet0·3(Po2), ASA Ethernet1·2 ↔ CC E1/18·E1/19(CC Po30), ASA Ethernet4·5 Failover, SRV1 E1/7 ↔ NMS 서버 | 확인(사용자 2026-11-28: CC Po30, WAN e0/0-Eth0·e0/3-Eth3 짝 맞음. 장비 출력 증빙은 없어 verified=false 유지) |

### 5) SNMP — [INTEGRATION_CHECKLIST.md](INTEGRATION_CHECKLIST.md)

| ID | 항목 | 상태 |
|---|---|---|
| S-1 | 장비별 SNMP 수집 추가(지금은 n9k-1만) | 확인(2026-11-21 15:33 telegraf.conf를 SNMP_CONFIGS 후보로 교체·Telegraf 재시작(승인). 14대 30초 주기로 InfluxDB 기록, device 태그 = inventory 이름) |
| S-2 | IOS `ifName` 줄임 이름(Et0/0, Gi0/1, Po11) | 확인(2026-11-21 IOS ifName `Et0/0`·`Po11` → `normalize_interface()`가 Ethernet0/0·port-channel11로 정규화) |
| S-3 | 장비 CLI 카운터와 SNMP 값 대조(n9k-1부터) | 미확인 |
| S-4 | n9k-1 64비트 카운터 비정상(상위 32비트만 증가, E1/1은 2^63 초과) | 수정 완료 |
| S-5 | n9k-1 오류 카운터 쓰레기 고정값(ifInErrors=2902544388 등) | 확인(대책 미정) |
| S-6 | CC1/CC2/SRV(같은 NX-OS 가상 이미지)의 카운터 상태 | 미확인 |
| S-7 | SNMP 창·폴링·캐시 여유 | 미확인 |
| S-8 | 장애 때 SNMP 판정 흐름(snmp_not_yet_updated → consistent) | 미확인 |
| S-9 | ASA SNMP `ifName`이 nameif(`outside_a`, `inside_a`, `FO`, `STATE`, `mgmt`)이고 이름 없는 포트만 `GigabitEthernet0/6` 형식 | 수정 완료(2026-11-21 ASAv11 `show nameif`·`show failover`(FO=Gi0/4, STATE=Gi0/5) → `config/interface-aliases.csv`. SNMP 근거 조회·ASA 411001/2 규칙이 별칭을 씀) |
| S-10 | CPU·메모리 SNMP 값(2026-11-23 수집 항목 추가) | `scripts/snmp_configs.py` `resource_block()`, `scripts/grafana_dashboards.py` `cpu_mem_query()` |

### 6) 알림·AI — [INTEGRATION_CHECKLIST.md](INTEGRATION_CHECKLIST.md)

| ID | 항목 | 상태 |
|---|---|---|
| N-1 | Discord 메시지 생성·수정(합성 사건 1건) | 확인 |
| N-2 | Discord의 Grafana 링크 접근 | 미확인 |
| N-3 | 실제 장비 첫 사건 알림 | 미확인 |
| N-4 | 알림 지연 실측(기본 알림 10초 이내 요구) | 미확인 |
| N-5 | 재시도·포기 기준 | 확인(합성 시험) |
| N-6 | AI 연결(GPT 분석 작업기) | 운영 `--call` 전환(2026-11-19). 합성 3개 실호출 확인(기대값 위반 0건), 실장비 사건 미확인 |
| N-7 | 사건 이력·AI 결과 Loki 기록(source_kind=incident_summary, record=state/ai/evidence/open/unclassified) | 확인(2026-11-20: 운영 open·unclassified 줄, 합성 사건 state·ai·evidence 줄) |
| N-8 | 선택한 모델의 JSON 스키마 출력(Structured Outputs strict)과 `max_completion_tokens` 지원 | 확인(2026-11-19 합성 실호출 중 성공한 9회 모두 스키마 통과, 30초 타임아웃 1회 제외, gpt-5.5-2026-04-23) |
| N-9 | 입력 토큰 추정치 | 확인(2026-11-19 실측: 추정 대비 -27%~+16%, ±30% 안. 큰 사건일수록 적게 추정) |
| N-10 | 증거 수집 show 명령 문법·출력(NX-OS 10.5, IOL 15.2, ASA 9.1) | 진행 중(2026-12-01 NX-OS 13개 CC1·SRV1 확인. IOS·ASA 미확인) |
| N-11 | IOL SSH(`crypto key generate rsa`)와 ASA 9.1 enable 로그인 | 미확인 |
| N-12 | 수집 출력을 넣은 GPT 판단 | 진행 중(2026-12-01 실호출 2회: 스키마 ok·규칙 위반 0·확정 없음. 출력이 잘려 멤버 상태를 못 본 경우 있음) |
| N-13 | 감지기 MAC flap: IOS `SW_MATM-4-MACFLAP_NOTIF`("Host … in vlan N is flapping between port A and port B", Cisco 문서 형식)·NX-OS `L2FM_MAC_MOVE`("… moved from A to B", mac-move 알림을 켠 경우) 원문 | 미확인(NX-OS `L2FM_MAC_FLAP_DISABLE_LEARN`은 11-28~30 실제 원문 58건으로 확인, 포트 없음) |

### 6-1) Ansible 정기 작업 (2026-12-06) — [INTEGRATION_CHECKLIST.md](INTEGRATION_CHECKLIST.md)

| ID | 항목 | 상태 |
|---|---|---|
| B-1 | 정기 설정 백업 첫 PNET 실행(CC1·CC2·SRV1·SRV2 SSH, 1F1 telnet) | 확인(2026-12-06 16:42 PNET: 5대 ok, 49.9초, 해시·.env 비밀값 0건) |
| B-2 | IOS 1F1 telnet으로 긴 show running-config 받기(PNET 실기 확인 필요) | 확인(2026-12-06: 1F1 running이 end로 끝남, startup·version 분리) |
| B-3 | 매번 바뀌는 줄 목록(PNET 실기 확인 필요) | 확인(2026-12-06: NX-OS `!No configuration change since last restart` 추가 후 두 번째 실행 5대 same) |
| B-4 | 변경 작업 전후 비교(사용자 시험) — 2026-12-06 기능 꺼 둠, 켤 때 확인 | 미확인 |
| B-5 | `show mac address-table count` — 2026-12-06 기능 꺼 둠, 켤 때 확인·`show cdp neighbors` 출력 형식(PNET 실기 확인 필요) | 미확인 |

### 1. 확인 항목 — [GRAFANA_CHECKLIST.md](GRAFANA_CHECKLIST.md)

| ID | 항목 | 상태 |
|---|---|---|
| G-1 | 장비 이름 일치(Loki·SNMP·inventory) | 미확인 |
| G-2 | SNMP 응답 판정 기준 | 미확인 |
| G-3 | 실장비 ifName 표기와 Port-channel 멤버 매핑 | 미확인 |
| G-4 | counter_suspect 표시 | 확인(n9k-1: 24시간 suspect 6개·invalid 2개 인터페이스) |
| G-5 | CPU·메모리 | 미확인 |
| G-6 | 이벤트 종류 분류 | 미확인 |
| G-7 | 실장비 사건의 사건 이력 | 미확인 |
| G-8 | 표 변환 화면 | 미확인 |
| G-9 | 응답 속도 | 확인(n9k-1 65개, 수 초) |
| G-10 | NX-OS 카운터 ÷2^32 보정 | 미확인(2026-11-23 추가. CC1·CC2·SRV1 15분 차분 전부 2^32 배수) |
| G-11 | 시간 범위와 상관없는 "지금" 패널 | 미확인(2026-11-23 추가) |
| G-12 | VRF 구간별 ASA 차단 표 | 미확인(2026-11-25 추가) |
| G-13 | 토폴로지 지도(NMS 1) | 진행 중(2026-11-26 추가. 캡처로 확인: CC1–1F1 Po11 빨강 = 실제 down 포트 2개) |
| G-14 | 인터페이스 요약·상위 포트(NMS 2) | 미확인(2026-11-26 추가. CC1 84/47/36/1 표시) |
| G-15 | 로그 수준 색 | 확인(2026-11-26 캡처: CRIT·ERROR·WARN 색 표시) |
| G-16 | NMS 1 클릭 이동 | 확인(2026-11-26 캡처: 열린 사건 4건만, firewall critical·error 로그만) |
| G-17 | NMS 2~5 피드백 개편 | 확인(2026-11-26 캡처. 사건 요약의 상태·진행·루트 장비 행은 Grafana 13.2에서 맨 아래에 놓임) |
| G-18 | 지도 링크 정보·사용률 | 진행 중(2026-11-26 캡처로 선 클릭 메뉴 확인. 속도: IOL 10 Mbps, NX-OS 1000/10000) |
| G-19 | 사건 완료 버튼 | 진행 중(2026-11-30 브라우저 캡처로 버튼·페이지 확인, 클릭은 복사본에서만. 운영 사건에서 사용자의 첫 클릭 미확인) |
