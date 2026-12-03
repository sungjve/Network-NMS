# Network_NMS — 통합 로그 모니터링 시스템

## 프로젝트 목적
네트워크 장비의 Syslog·EEM·SNMP를 한곳에 모으고, 관련 이벤트를 "하나의 장애 사건(Incident)"으로 묶어
AI가 원인 후보·영향 범위를 분석한 뒤 Discord로 사건 단위 알림을 보낸다. 자동 복구는 하지 않는다.

## 수집 대상 — 분석은 네트워크 장비만
토폴로지: Collapsed Core 2-Tier (PNETLab). 분석 대상은 아래 네트워크 장비뿐이다.
가상화 로그(ESXi·Storage 등)는 Loki에 `source_kind=virtualization`으로 **저장만** 한다. Incident Builder 입력, 사건 분석, AI, Discord 대상이 아니다. 수신 설정(Alloy `loki.source.syslog "virtualization"`, TCP 6514)은 가상화 파트가 담당한다. 우리는 수정하거나 재시작하지 않는다. Alloy 재시작 시점은 가상화 파트와 맞춘다.

| 계층 | 장비 | 종류 | 비고 |
|---|---|---|---|
| ISP | ISP1, ISP2 | ISP 라우터(실습용) | 선택 수집. 기본은 제외 |
| WAN Edge | WAN1, WAN2 | L3 WAN 스위치 (IOS 계열, e0/x 포트) | 상호 Port-channel 2링크 |
| Firewall | ASAv11(Active), ASAv12(Standby) | ASAv | Failover Gi0/4, State Sync Gi0/5 |
| Core | CC1, CC2 | Nexus, vPC Domain 10 | SVI+HSRP 게이트웨이, Po1 Peer-link(E1/1-3), L3 Peer-keepalive |
| Access | 1F1,1F2,2F1,2F2,3F1,3F2 | L2 Access (IOS 계열) | Po11~16 / vPC11~16, 각 4업링크(CC1 2, CC2 2) |
| Server SW | SRV1, SRV2 | Nexus, vPC Domain 20 | Po200 Peer-link(E1/1-3), 코어와 Double-sided vPC Po20/vPC20 (L2 trunk) |

분석 제외: ESXi1·ESXi2·STORAGE(가상화 파트, Loki 저장만), PC·AP(단말).
CC↔SRV Double-sided vPC 구간은 L2 trunk뿐이다(L3/OSPF/ECMP 없음). 이 구간에서 OSPF 연쇄를 가정하지 않는다.

## 아키텍처 (확정)
- 로그: 장비 Syslog·EEM → rsyslog(호스트, 514) → Alloy(127.0.0.1:1514, RFC5424) → Loki(3100) → Grafana(3000)
- 수치: Telegraf(SNMP, UDP 161, 30초) → InfluxDB OSS 2.x(8086, Flux) → Grafana
- 분석: rsyslog 구조화 JSONL(/var/log/remote/network-events.jsonl) → scripts/incident_builder.py(systemd 5초 타이머, 2026-11-19부터. --quiet-unchanged, LogLevelMax=notice)
- 가상화 로그(가상화 파트 담당, 2026-11-19 추가): 가상화 장비 → Alloy TCP 6514(RFC5424, 네트워크 장비용 514/1514와 다른 포트) → Loki(`source_kind=virtualization`). rsyslog와 Incident Builder를 거치지 않는다. 같은 포트를 같이 쓰는 대신 포트를 나눈 것은 가상화 파트 팀원이 결정했다.
- 알림: scripts/notify_discord.py(network-nms-notify.service, 빌더 실행마다 ExecStartPost로 시작, --send, 2026-11-19). 사건마다 Discord 메시지 1개를 만들고 같은 메시지를 고친다. allowed_mentions 차단. 합성 inventory로는 운영 경로 사용을 거부한다(docs/technical-details.md "Discord 알림 작업기").
- AI: scripts/ai_analyze.py(network-nms-ai.service, 빌더 실행마다 ExecStartPost로 시작, 2026-11-19 `--call` 운영 전환, 사용자 승인). 모델 gpt-5.5-2026-04-23·상한은 config/ai.yaml(하루 50회, 초과 시 다음 날로 미루고 Discord에 한도 초과 표시), 키는 OPENAI_API_KEY만(출력·로그·payload 금지). 프롬프트·스키마를 바꾸면 tests/ai_expectations.json 기대값으로 점검하고 합성 실호출은 사용자 허락 후에만 한다(docs/technical-details.md "GPT 분석 작업기").
- 사건 이력: scripts/incident_summary.py(AI 작업기가 실행마다 호출, 2026-11-20). Loki `source_kind=incident_summary`에 record=state/ai/evidence/open/unclassified, 라벨 environment=network|synthetic. 보낸 항목은 SQLite `loki_sync`에 두어 중복·누락이 없다.
- Grafana: 대시보드 5개(nms-overview/device/logs/traffic/incidents)는 scripts/grafana_dashboards.py가 inventory·synthetic inventory·topology-links.csv로 만든 provisioning JSON이다. 손으로 고치지 말고 생성기를 고친 뒤 다시 실행한다(inventory·토폴로지가 바뀌어도 다시 실행, 테스트가 불일치를 잡는다). 변수 environment=network|synthetic, 가상화 로그 제외, 데이터 없음은 0이 아니라 noValue/빈칸(docs/technical-details.md "Grafana 대시보드"). 대시보드를 바꾸면 `scripts/verify_dashboards.py`로 두 환경 모두 오류 0을 확인한다. 2026-11-26 왓탭식 개편: NMS 1 토폴로지 지도(nodeGraph, `topology_map()`이 inventory·topology-links·interface-aliases로 노드·엣지·SNMP ifName→엣지 지도를 만든다. 위치는 노드 프레임 `fixedx`·`fixedy`로 고정(`graph_positions()`, PNET 그림 배치), 선 클릭 시 detail__포트), 장비 응답 타일, 역할별 장비 수, 최근 주요 로그 / NMS 2 인터페이스 요약·상위 포트·전체 처리량 / 로그 패널은 `LEVEL`(Syslog 심각도→level 색, ASA ACL 차단은 `deny`)·`SHORT`(장비+메시지). 2026-11-26 NMS 2~5 피드백 개편(docs/technical-details.md "왓탭식 화면 개편"): 접힌 행은 `Board.row(collapsed=True)` + `fold()`. 화면 확인은 Grafana API로 임시 대시보드를 올려 Firefox Marionette로 캡처했다(스크래치패드 shot.py).
- Docker Compose 서비스명: alloy, loki, grafana, telegraf, influxdb
- 시간: 저장 UTC, 화면 Asia/Seoul

## 실제 코드 구조 (2026-11-19 확인)
- SQLite 테이블: `records`(원본 레코드), `cursors`(스트림별 읽기 위치 + 256B anchor), 사건 상태 `incident_state`·`incident_alias`·`incident_state_log`(scripts/incident_state.py, 2026-11-19). 스냅샷은 records만으로 재계산하고 상태 테이블은 결과에 섞지 않는다. analysis_hash가 바뀌면 AI 재분석(2026-11-23부터 `ai_ready_at` 전까지만), notify_hash가 바뀌면 알림 갱신(docs/technical-details.md "사건 상태 영속화"). AI는 시각 묶음(`ai_group`, `AI_GROUP_GAP_SEC` 90 / `AI_GROUP_MAX_SEC` 300)마다 대표 사건 1번만 부르고 나머지는 대표 결과를 공유한다(docs/technical-details.md "AI 묶음 분석"). 테스트 중 사건 단위 AI 흐름을 보는 파일은 `AI_GROUP_GAP_SEC = 0`으로 두고, 묶음 시각은 test_ai_burst.py가 본다.
- 사건은 매 실행마다 records 전체에서 결정적으로 재계산한다. 결과는 사건 / .events.jsonl / .unclassified.jsonl / .diagnostics.jsonl 네 JSONL을 원자적으로 교체해서 남긴다.
- EEM 진단: `NMSDIAG v1 trig=.. [if=..] [part=k/n] [out=..]`(및 기존 hex20, 영숫자 대체 형식)을 NX-OS `%EEM_ACTION-*-NOTIF`와 IOS `%HA_EM-*-LOG: <애플릿>:`(unverified_format)에서 파싱. 장비·trig·if·시간 창(-5~+60초) 후보 1개일 때만 연결, 사건 `diagnostics` 필드. inventory.csv에 os/eem_mode/role 컬럼(빈 source_ip 행은 무시). 장비에 붙여 넣을 애플릿은 docs/device-configs/EEM_CONFIGS.md(scripts/eem_configs.py가 inventory `diag_format`·topology 포트로 생성, 초안·미적용). EEM 형식이나 포트가 바뀌면 생성기를 다시 실행한다(테스트가 서버 파서 해석과 불일치를 잡는다).
- 분류 규칙은 classify()에 하드코딩된 if-elif와 정규식이다. YAML 규칙 파일은 없다. 2026-11-23 1단계 확장: 설정 작업 신호(`CONFIG_SIGNALS`)는 config_change 관찰 이벤트 → `annotate()`가 사건에 `config_activity`(-300~+120초, 있을 때만 analysis_hash에 포함), IOS `SYS-5-RESTART`는 device_restart 관찰 → 장비 장애 후보 `restart_evidence`·confirmed. 매분 반복되는 설정 경고(CDP duplex/native VLAN mismatch)는 이벤트로 만들지 않고 미분류 reason `config_warning`으로 묶는다(events.jsonl 폭증 방지). SVI(Vlan10)도 정규화한다. 2단계(2026-11-23): mac_flapping(장비·VLAN당 1건), 복구 로그가 없는 종류(`POINT_KINDS` asa_failover·mac_flapping)는 `close_quiet_points()`가 15분간 새 로그가 없으면 `closed_by`와 함께 recovered로 닫는다. EEM trig HSRP·VPC·MAC이 각 사건 종류에 붙는다(`DIAG_TRIG_KINDS`). EEM 생성기는 역할별 목록(`NXOS_MARKERS`, `IOS_BY_ROLE`)으로 애플릿을 고르고, BGP는 `BGP_ROLES`가 비어 있어 꺼져 있다. 3단계(2026-11-23): `scripts/resource_alerts.py`가 SNMP CPU·메모리 5분 평균을 장비 종류별 기준(발생/해제 이력, `THRESHOLDS`)으로 매분 판정해 발생·해제만 SQLite `resource_records`에 저장하고, 빌더가 이 기록을 이벤트(`cpu_high`·`memory_high`)로 사건에 넣는다(`--snmp-source`가 있으면 켜짐, `--resource-alerts off`). 표본 부족·InfluxDB 장애는 판정하지 않는다(docs/technical-details.md "SNMP CPU·메모리 임계값 사건"). 재부팅(2026-11-23): Syslog `RESTART_SIGNALS`(NX-OS System ready·VDC_ONLINE, IOS RESTART·COLDSTART, ASA 199002, 전부 unverified_format)와 SNMP sysUpTime 감소(`uptime_resets()`, `uptime_last`)가 모두 `device_restart` 관찰을 만든다. 장비 장애 후보가 가져가지 않은 재부팅(`lone_restarts()`)은 `assemble()`이 active로 바꿔 integrate를 한 번 더 돌려 별도 `device_restart` 사건(POINT_KINDS, 15분 조용하면 종료)으로 만든다. 단독 재부팅 사건에는 그 장비의 부팅 직후 포트 Down(`boot_ports()`·`attach_boot_ports()`, -60초~+5분)을 상태 계산 제외 대상으로 붙인다. POINT_KINDS 사건은 `POINT_QUIET`이 지난 뒤 새 이벤트가 오면 옛 사건을 다시 열지 않고 새 사건이 된다.
- 장비 목록은 inventory.csv(source_kind=network, environment=test 제외)에 있다. 2026-11-21부터 source_ip는 관리 IP(192.168.255.0/24)다. 2026-11-28부터 OOB망을 없애고 인밴드로 바꿨다: 서버 .254는 SRV1 E1/7(VLAN 255 access)에 붙고, 장비마다 `interface Vlan255`, default VRF(관리 VRF 없음). 같은 날 주소표 변경: CC1 .2, CC2 .3, WAN1 .11, WAN2 .12, ASAv11 .21, ASAv12 .22(SRV·access 그대로, .1은 게이트웨이 VIP). 예전 주소의 과거 로그는 config/inventory-history.csv(source_ip, device, valid_until)로 받은 시각 기준 예전 이름을 쓴다(`INVENTORY_HISTORY`·`devices_at()`, 운영 inventory일 때만 기본 적용, SNMP 파생 이벤트는 `historic_source_ip()`). WAN은 VLAN 255에 닿는 L2 경로가 없어 e2/3 유지, ASA는 보류(INTEGRATION_CHECKLIST R-8~R-12). PNET 시험 장비 n9k-1은 빠졌고 그 주소 .1/.2는 WAN1/WAN2가 쓴다. 테스트는 운영 inventory에 특정 장비가 있다고 가정하지 말고 자체 inventory 파일을 쓴다. 장비에 붙여 넣을 Syslog·NTP 설정은 docs/device-configs/SYSLOG_CONFIGS.md(`scripts/syslog_configs.py`가 inventory로 생성, 초안·미적용), 장비별 수신 확인은 `python3 scripts/syslog_sources.py`(읽기 전용). 장비별 인터페이스 별칭은 config/interface-aliases.csv(ASA nameif→포트, `--interface-aliases`, 분류 fingerprint에 포함)다. SNMP는 docs/device-configs/SNMP_CONFIGS.md와 config/telegraf/telegraf.conf.candidate(`scripts/snmp_configs.py`가 생성, community 값은 문서에 쓰지 않고 `<SNMP_COMMUNITY>`). 2026-11-21부터 운영 telegraf.conf의 [[inputs.snmp]] 14개는 이 생성기의 결과다(필드 목록은 첫 블록이 틀, 2026-11-26 ifHighSpeed 추가). inventory가 바뀌면 다시 생성하고, 후보를 telegraf.conf에 반영하려면(같은 inode에 `cat`으로 덮어쓰기) Telegraf 재시작 승인이 필요하다.
- Neighbor 매핑은 config/incident-neighbors.csv에 있다(현재 헤더만 있음).
- VRF 구역(2026-11-25): config/vrf-zones.csv(VLAN·ASA nameif → 구역). HSRP 대상 `vrf_zone`, ASA 622001 → `wan_path_switch`, ASA ACL 차단(106023·106100)은 미분류 `vrf_policy_log` + Grafana 구역 쌍 표(주소·포트 분석 안 함, 사용자 결정). docs/technical-details.md "VRF 구성 반영". 주소 충돌(ASA 405001·IOS DUPADDR) → `address_conflict`(POINT_KINDS), EEM 추가 포트는 config/eem-extra-ports.csv. vPC keep-alive만 있으면 peer-link 장애로 판정하지 않음(2026-11-26). EEM은 VRF 구성 기준(OSPF 애플릿 없음, WAN BGP·HSRP 켬, CC HSRP 상실·인계), IOS HSRP STATECHANGE도 분류. 2026-11-27 EEM 고도화: 장애 유형 분류표(EEM_CONFIGS.md `TAXONOMY`), NX-OS `IF_DOWN_INITIALIZING`·`NONE`·`PORT_SUSPENDED`도 링크 장애, NX-OS 애플릿은 `bootflash:nms-diag.log`에 증거, IOS `NMS-LINK-FLAP`, STP 분쟁은 조건부·ASA EEM은 선택 블록.
- event_id = sha256(파일 identity + offset + 원문) 앞 20자리. 서버가 계산하므로 장비는 알 수 없다.
- 합성 테스트 353개(tests/test_incident_builder.py 7 + test_eem_correlation.py 17 + test_ios_and_alnum_formats.py 14 + test_topology_links.py 14 + test_topology_chain.py 17 + test_simulate.py 16 + test_snmp_evidence.py 20 + test_counter_suspect.py 8 + test_incident_state.py 17 + test_topology_winner.py 4 + test_ospf_link_order.py 5 + test_processing_structure.py 22 + test_run_hourly.py 4 + test_notify_discord.py 19 + test_ai_gate_diag.py 4 + test_alloy_device_labels.py 4 + test_ai_analyze.py 32 + test_incident_summary.py 7 + test_grafana_dashboards.py 13 + test_dashboard_tools.py 6 + test_checklist_summary.py 4 + test_eem_configs.py 7 + test_syslog_configs.py 7 + test_snmp_configs.py 6 + test_detection_gaps.py 8 + test_interface_aliases.py 6 + test_stage1_detection.py 8 + test_stage2_detection.py 8 + test_stage3_resources.py 13 + test_restart_detection.py 9 + test_ai_burst.py 7 + test_vrf_zones.py 6 + test_address_conflict.py 4 + test_nxos_link_variants.py 3 + test_eem_v2.py 7): `python3 -m unittest discover -s tests -v`
- SNMP 근거: 운영 타이머는 `--snmp-source influx --snmp-bucket network-snmp`로 실행한다(2026-11-19). 사건마다 직전 5분·이후 2분 IF-MIB 수치를 Flux로 읽어 `snmp_evidence`에 붙인다. 데이터가 없으면 missing이고 0으로 채우지 않는다. InfluxDB 장애는 unavailable로만 표시한다. 합성 SNMP는 bucket `nms_synthetic`(보존 7일)에만 쓰고, 시나리오마다 `sim_run=<실행ID>.<시나리오>` 태그를 붙여 builder `--snmp-tag`로 걸러 읽는다. 운영 n9k-1(NX-OS 가상) Ethernet 카운터는 장비가 비정상 값을 보낸다(32비트 0/고정, 64비트 증가량이 2^32 배수, 오류 카운터 쓰레기 값). E1/1은 2^63을 넘어 Telegraf(influx_uint_support=false, 일부러 유지)가 int64 최댓값으로 잘라 저장하므로 counter_invalid다. 증가량이 2^32 배수인 필드는 counter_suspect로 bps·오류 증가량을 내지 않는다(2026-11-19 13:31). Telegraf는 32비트 ifIn/OutOctets와 오류·드롭 카운터도 수집한다. n9k-1 오류 카운터는 쓰레기 고정값이라 증가 0이 정상 근거가 아니다.
- Loki 보존: compactor retention 켬, 14일(336h, 2026-11-19). 이전 설정은 backups/loki.yaml.pre-retention-2026-11-19.
- 장애 시뮬레이터: `python3 scripts/simulate.py` (scenarios/*.yaml, 기대 결과 비교 리포트). inventory.synthetic.csv와 data/validation/<날짜>/simulate/<실행ID>/ 아래 별도 SQLite만 쓴다. `--loki`는 운영 Loki에 source_kind=synthetic으로 기록하므로 실행 전에 사용자 확인. ASA 411001/411002·Failover 규칙은 unverified_format.
- 토폴로지 연결 정보: config/topology-links.csv(53행, 2026-11-28 PNET 그림 반영: ASA outside_a=Po2(Ethernet0·3)↔WAN e0/0·e0/3, ASA Po1(Ethernet1·2)↔CC Po30(E1/18·19, bundle 열은 CC 쪽 Po30), Failover Ethernet4·5, SRV1 E1/7↔NMS 서버(외부 peer `NMS`, Grafana 노드). ASA 한 자리 포트 Ethernet0~7은 `ASA_ETHERNET`으로 정규화. 처리 구조 기준본 비교는 tests/reference/topology-links-2026-11-26.csv 고정본. 전부 verified=false, 임시본 — 토폴로지 담당 팀원의 완성본으로 교체 예정, docs/topology-handoff.md), 검사: `python3 scripts/topology_check.py`. incident_builder가 실행할 때 읽어 같은 링크·같은 bundle·장비 장애 후보(미확정)로 사건을 묶는다(`--topology`, CSV 오류 시 기능만 끔). 새 kind: redundancy_degraded, vpc_peer_link_down, device_failure_candidate, hsrp_role_change. 로직에 CSV 값을 하드코딩하지 않는다(docs/technical-details.md "토폴로지 연쇄 장애 묶기").
- 합성 시험 inventory: config/inventory.synthetic.csv(192.0.2.0/24, environment=synthetic). incident_builder는 이 inventory로 운영 입력·출력·상태 경로를 쓰면 실행을 거부한다(synthetic_guard).
- NMSDIAG 형식: v1 / v1_space / v1_compact / v2 / v2_compact(장비별 inventory `diag_format`, 2026-11-27부터 IOS v2·NX-OS v2_compact) + 기존 hex20. v2 = 한 줄 key=value(`trig`·`st`·`test` + 값, `parse_nmsdiag_v2`), 하트비트 침묵 → `collection_path_lost`(`heartbeat_paths()`, 10분/25분), `test=1` → `eem_test`, 두 종류는 `incident_state.AI_SKIP_KINDS`(Discord만). IOS LINK/LINEPROTO/HA_EM 규칙은 `unverified_format`(docs/technical-details.md "실기 확인 전 규칙" 참조).
- 사건 ID: 토폴로지 병합의 대표 사건과 링크+OSPF 병합의 ID는 (가장 이른 이벤트 시각, event_id)로 정한다(2026-11-19). 도착 순서와 무관하다. 같은 루트 이벤트의 중복 수신본끼리만 도착 순서가 남는다.
- 처리 구조(2026-11-19 운영 반영, docs/technical-details.md "처리 구조"): 분류 캐시(record_events, unclassified_groups, builder_meta), SNMP 캐시(snmp_evidence_cache)와 단일 pushdown Flux(사건당 약 20ms), 인덱스. 출력은 이전 구현(tests/reference/)과 같다. 한계: 사건 1만 건 수준에서 매 실행 8~9초(docs/perf-2026-11-19.md). 대책 후보는 B2 사건 동결과 조립 최적화. 실행 통계는 builder_meta run_stats 한 행이며, `--run-stats`로 조회한다. AI 시작 가능 표시는 incident_state.ai_ready_at(SNMP가 snmp_not_yet_updated를 벗어나고 진단이 pending이 아닌 첫 시점, 또는 감지 후 60초).
- UDP 514 출발지 필터(2026-11-19 14:29 적용): 192.168.255.0/24와 127.0.0.1만 network.log·network-events.jsonl·Alloy 1514로 보내고, 나머지는 /var/log/remote/unexpected-514.log에 남긴다(매시간 logrotate 타이머, 50M×10). rsyslogd AppArmor가 /etc 밖 경로 읽기를 막으므로, 스크래치 경로에서 -N1 검사할 때는 바이너리 복사본을 쓴다.
- 운영 타이머가 저장소의 scripts/incident_builder.py와 inventory.csv를 직접 실행한다. 큰 변경은 스테이징 복사본에서 검증한 뒤 원자적으로 교체한다. 스테이징 스크립트는 ROOT가 스크래치패드라 .env를 못 읽는다. 실제 InfluxDB로 검증할 때는 INFLUX_TOKEN을 환경변수로 넘긴다.

## 현재 상태 (2026-11-27)
- 운영 중(PNET 14대, 2026-11-21부터): Syslog → Loki, SNMP 14대 → InfluxDB(ifHighSpeed 포함), 5초 빌더, Discord `--send`, AI `--call`, Grafana 대시보드 5개. 초기 시험 장비 n9k-1은 빠졌다(기록은 docs/technical-details.md 앞부분).
- 실기 원문으로 확인한 것: NX-OS 링크 Down 변형·PORT_SUSPENDED, IOS HSRP STATECHANGE, ASA 405001, WAN2 재부팅 흐름. 나머지 규칙은 `unverified_format`(CHECKLIST.md).
- EEM v2(2026-11-27): 서버 파서·생성기·inventory 반영, **장비에는 아직 미적용**. 다음은 CC1·1F1 적용 → T1 모의 시험 → T2·T3 반대편 링크 시험(EEM_CONFIGS.md, 체크리스트 E-14~E-20).
- 미완료: 서버 판정 2단계(포트별 flap, split brain, BGP 피어 → ISP 이름, 경로 끊김과 SNMP 분리), 토폴로지 완성본 교체(docs/topology-handoff.md), 실장비 사건에서의 GPT 판단 확인.
- 문서: README.md는 Git 공개용 개요, 상세는 docs/technical-details.md(코드·문서의 `README "절"` 참조도 여기). 새 기능 상세는 technical-details에 쓰고 README는 개요만 맞춘다.

## 범위 밖 (구현하지 말 것)
- 서버·ESXi·스토리지 로그의 분석·사건화·AI·Discord 알림, 가상화 로그 수신 설정 변경, 가상화 플랫폼 설정 (가상화 로그를 Loki에 저장하는 것은 가상화 파트 설정으로 허용)
- NetFlow·sFlow·SPAN·softflowd, IP/포트/서비스별 통신 분석, Top Talker
- 자동 복구, 장비 설정 자동 변경, 메시지 브로커, 모니터링 서버 HA, 기존 Graylog 변경

## 작업 규칙
1. 코드를 바꾸기 전에 관련 파일을 먼저 읽고, 변경 계획을 짧게 말한 뒤 진행한다.
2. 테스트를 먼저 쓰고 구현한다. 변경 후 전체 테스트를 실행하고 결과를 보여준다. 기존 테스트 254개는 계속 통과해야 한다.
3. 원본 로그·records·데이터 볼륨은 삭제하거나 수정하지 않는다. 운영 SQLite로 실험하지 말고 분리된 경로에 복사본을 만들어 재생한다.
4. 같은 시각이라는 이유만으로 이벤트를 병합하지 않는다. 후보가 2개 이상이면 붙이지 말고 association_candidates로 남긴다.
5. 수집 실패·데이터 없음을 정상값 0이나 장비 고장으로 표시하지 않는다.
6. AI·Discord 실패가 수집·저장·사건 생성을 막으면 안 된다.
7. 비밀값(API 키, Webhook, SNMP 자격증명)은 .env에만 둔다.
8. 장비 명령은 NX-OS / IOS / ASA를 구분해서 제안만 한다. 장비에 직접 접속하거나 설정하지 않는다.
   문법이 확실하지 않으면 "PNET 실기 확인 필요"로 표시한다.
9. 작업이 끝나면 docs/records/WORKLOG.md에 날짜·변경 파일·검증 명령·결과·남은 문제를 기록한다.
   검증 수준은 "합성 시험 / PNET 장비 시험 / 운영망 시험"으로 구분한다.
10. 실제로 실행·확인하지 않은 것은 "완료"라고 쓰지 않는다. 문서와 코드가 다르면 먼저 보고한다.
11. 실기 확인이 필요한 항목(unverified_format, verified=false, 제안값 상수, "PNET 실기 확인 필요")이 새 기능에서 생기면 INTEGRATION_CHECKLIST.md에 계속 추가한다(Grafana 대시보드 항목은 GRAFANA_CHECKLIST.md). 항목마다 확인 방법, 기대 결과, 확인 후 바꿀 파일·상수 위치, 상태(미확인/확인/수정 완료)를 적는다. 체크리스트를 고치면 `python3 scripts/checklist_summary.py`로 최상단 CHECKLIST.md(전체 요약)를 다시 만든다(테스트가 불일치를 잡는다).
