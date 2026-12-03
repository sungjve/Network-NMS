# Grafana 대시보드 실장비 확인 체크리스트

실제 장비를 연결한 뒤 NMS 대시보드 5개가 맞게 보이는지 확인하는 순서다. 대시보드 구성은 docs/technical-details.md "Grafana 대시보드" 절을 본다.
장비 등록·로그 형식·EEM·토폴로지·SNMP·알림 확인은 [INTEGRATION_CHECKLIST.md](INTEGRATION_CHECKLIST.md)에 있다. 이 문서는 그 항목들이 끝난 뒤에 쓴다.

- 대시보드: `http://192.168.0.8:3000` → `Network NMS` 폴더 → `NMS 1. 전체 현황` ~ `NMS 5. 사건 이력`
- 만드는 곳: `scripts/grafana_dashboards.py`(inventory·토폴로지 → `config/grafana/provisioning/dashboards/nms-*.json`). 화면에서 고친 내용은 저장되지 않는다.
- 합성 환경 확인: 2026-11-20 synthetic 환경에서 모든 패널 쿼리가 값을 돌려줬다(정상 31 · No data 1(CPU·메모리, 수집 미구성) · 오류 0).

## 0. 시작 전

| 확인 | 명령 / 위치 | 기준 |
|---|---|---|
| 장비 등록 끝남 | INTEGRATION_CHECKLIST.md R-1~R-6, S-1 | 관리 IP·Alloy 장비 라벨·Telegraf `device` 태그가 inventory 이름과 같음 |
| 대시보드가 최신 inventory로 생성됨 | `python3 scripts/grafana_dashboards.py --check` | `up to date`. 아니면 `python3 scripts/grafana_dashboards.py`를 실행하고 30초 기다림 |
| 쿼리 오류 없음 | `python3 scripts/verify_dashboards.py network` | 마지막 줄 `오류=0` |

`verify_dashboards.py`는 읽기 전용이다. 각 패널 쿼리를 Grafana API로 실행해 정상 / No data / 오류를 낸다. 표 변환(transformations)은 실행하지 않으므로 G-8은 브라우저에서 직접 본다.

## 1. 확인 항목

| ID | 항목 | 화면 | 확인 방법 | 기대 결과 | 다를 때 고칠 곳 | 상태 |
|---|---|---|---|---|---|---|
| G-1 | 장비 이름 일치(Loki·SNMP·inventory) | 1. 전체 현황 | "장비별 마지막 로그 수신"과 "SNMP 응답 상태"에 같은 장비가 같은 이름으로 나오는지 | 14대 모두 inventory 이름, 역할 `unknown` 없음 | R-6(Alloy 라벨), S-1(Telegraf `device` 태그), `inventory.csv` `role` → 생성기 다시 실행 | 미확인 |
| G-2 | SNMP 응답 판정 기준 | 1. 전체 현황 | 장비 하나의 SNMP를 막고(예: ACL) "응답 없음"으로 바뀌는 시간을 잼 | 폴링 30초 기준 2~3분 안 | `grafana_dashboards.py` `snmp_status_query()`의 120초(**제안값**) | 미확인 |
| G-3 | 실장비 ifName 표기와 Port-channel 멤버 매핑 | 4. 인터페이스 트래픽 | 장비 CC1에서 "Port-channel 멤버별 bps"에 Po11 멤버가 보이는지 | 멤버별 선 + Port-channel 합계 | `grafana_dashboards.if_names()`(E1/4 → Ethernet1/4·Eth1/4, Po11 → port-channel11·Port-channel11, e0/0 → Ethernet0/0). 실기 표기가 다르면(예: GigabitEthernet0/0) 추가 | 미확인 |
| G-4 | counter_suspect 표시 | 2. 장비 상세 | 카운터가 이상한 장비에서 "카운터 상태" 표와 bps 그래프 | 이상 표본은 0이 아니라 빈칸, 표에 counter_suspect·counter_invalid | 없음 | 확인(n9k-1: 24시간 suspect 6개·invalid 2개 인터페이스) |
| G-5 | CPU·메모리 | 2. 장비 상세 | Telegraf에 장비별 CPU·메모리 OID를 추가한 뒤 "CPU·메모리" 패널 | `snmp_system`의 cpu·mem 필드가 그래프로 나옴 | `config/telegraf/telegraf.conf`(Telegraf 재시작 필요, 승인 후). 지금은 "수집 미구성" 표시 | 미확인 |
| G-6 | 이벤트 종류 분류 | 3. 로그·진단 | "이벤트 종류별 로그 수"에서 NX-OS·IOS·ASA 메시지 코드가 나뉘는지 | `%FAC-SEV-MNEMONIC`별 막대 | `grafana_dashboards.EVENT_RE`. 실기 형식이 다르면(INTEGRATION_CHECKLIST F 항목) 정규식 수정 | 미확인 |
| G-7 | 실장비 사건의 사건 이력 | 5. 사건 이력 | 실제 사건(INTEGRATION_CHECKLIST N-3) 뒤 Discord 링크로 열기 | 감지 → 복구 줄, 관련 원본 로그, AI 결과 전문. 장비 장애 후보는 루트 장비가 후보 장비 | `scripts/incident_summary.py` | 미확인 |
| G-8 | 표 변환 화면 | 1, 5 | 브라우저에서 "최근 사건", "사건 목록", "장비별 마지막 로그 수신" 표 보기 | 사건마다 한 줄(최신 상태), 장비마다 한 줄 | `grafana_dashboards.latest_state_transform()`, 장비 표의 merge 변환 | 미확인 |
| G-9 | 응답 속도 | 2, 4 | 인터페이스가 많은 장비에서 24시간 · 인터페이스 All | 몇 초 안에 그려짐 | 느리면 인터페이스를 골라 보거나 기간을 줄임. Flux에는 저장소 단계로 내려가는 필터만 씀(`contains()`·행마다 `dict.get` 금지) | 확인(n9k-1 65개, 수 초) |
| G-10 | NX-OS 카운터 ÷2^32 보정 | 2, 4 | CC1에서 `show interface Ethernet1/1 counters`를 30초 간격 두 번 보고, 같은 시각 "In/Out bps" 값과 비교 | CLI 바이트 증가 × 8 / 30 ≈ 그래프 bps | `grafana_dashboards.high_word_fix()`, inventory `os=nxos` | 미확인(2026-11-23 추가. CC1·CC2·SRV1 15분 차분 전부 2^32 배수) |
| G-11 | 시간 범위와 상관없는 "지금" 패널 | 1, 5 | 과거 절대 시간 범위(예: 그래프 드래그)로 바꾼 뒤 1·5번 대시보드 | 열린 사건 수·최근 사건(7일)·장비별 마지막 로그(7일)·SNMP 응답 상태(현재)·사건 목록(14일)은 그대로, 그래프와 로그는 고른 범위 | 패널 `timeFrom`(`Board.add(time_from=)`) | 미확인(2026-11-23 추가) |
| G-12 | VRF 구간별 ASA 차단 표 | 3. 로그·진단 | F-30 시험 뒤 표 확인 | 출발 구역·목적 구역·차단 수 한 줄씩(Default/Dev/Guest/AWS/NMS/Internet), 주소 없음 | `grafana_dashboards.py` `go_zone_template()`, `config/vrf-zones.csv` | 미확인(2026-11-25 추가) |
| G-13 | 토폴로지 지도(NMS 1) | 1. 전체 현황 | 링크 하나 shutdown → 1분 안에 해당 선이 빨강, 장비 SNMP를 막으면 고리 빨강 | 선 색이 포트 상태와 맞음, 레이아웃이 ISP→WAN→ASA→코어→access·서버 | `grafana_dashboards.topology_map()`, node graph 고정 좌표(fixedx·fixedy, PNET 배치) | 진행 중(2026-11-26 추가. 캡처로 확인: CC1–1F1 Po11 빨강 = 실제 down 포트 2개) |
| G-14 | 인터페이스 요약·상위 포트(NMS 2) | 2. 장비 상세 | CC1에서 `show interface brief` 개수와 비교 | 전체·Link Up·Link Down·Admin Down이 CLI와 같음 | `iface_summary_query()`, `top_iface_query()` | 미확인(2026-11-26 추가. CC1 84/47/36/1 표시) |
| G-15 | 로그 수준 색 | 1·2·3 | 로그 패널 왼쪽 색 막대 | %FAC-0~2 critical, 3 error, 4 warning, 5~6 info | `LEVEL`, `SHORT` | 확인(2026-11-26 캡처: CRIT·ERROR·WARN 색 표시) |
| G-16 | NMS 1 클릭 이동 | 1 → 2·3·5 | 열린 사건 감지·부분 복구·합계, 역할별 로그 막대, 온라인 타일 클릭 | 이동한 화면이 해당 상태·역할·장비만 보여 줌 | `link_to()`, NMS 5 `status`·`lifecycle`, NMS 3 `role`·`level` | 확인(2026-11-26 캡처: 열린 사건 4건만, firewall critical·error 로그만) |
| G-17 | NMS 2~5 피드백 개편 | 2·3·4·5 | NMS 3 수준을 deny로 고른 뒤 Syslog, NMS 5 사건 선택 후 타임라인·AI 분석, NMS 4 CC1 연결 링크 표 | deny 줄만·ERROR 표시 없음, 타임라인에 원본 로그와 ▶ NMS 판단, AI 문장, 상대 장비·포트가 topology-links.csv와 같음 | `LEVEL`, `ai_readable()`, `link_traffic_query()`, `incident_list_transform()` | 확인(2026-11-26 캡처. 사건 요약의 상태·진행·루트 장비 행은 Grafana 13.2에서 맨 아래에 놓임) |
| G-18 | 지도 링크 정보·사용률 | 1·2·4 | NMS 1 토폴로지 선 클릭, NMS 4 장비별 연결 표에서 `show interface` 대역폭과 링크 속도 비교 | 포트 짝이 topology-links.csv와 같음, 링크 속도가 장비 BW와 같음 | `graph_positions()`·`topology_edges_query()` detail__포트, `port_rows()` util | 진행 중(2026-11-26 캡처로 선 클릭 메뉴 확인. 속도: IOL 10 Mbps, NX-OS 1000/10000) |
| G-19 | 사건 완료 버튼 | 1·5 | 열린 사건의 "✔ 완료하기" → 완료 페이지에서 완료 | 1분쯤 뒤 그 사건만 복구로 바뀌고 목록의 처리 열이 "-" | `close_button()`·`CLOSE_URL`, `scripts/close_web.py` | 진행 중(2026-11-30 브라우저 캡처로 버튼·페이지 확인, 클릭은 복사본에서만. 운영 사건에서 사용자의 첫 클릭 미확인) |

## 2. No data가 나올 때

No data가 곧 고장은 아니다. 아래에서 먼저 원인을 찾는다.

| 패널 | 정상적인 No data | 고장 의심 |
|---|---|---|
| 열린 사건 수, 미분류 로그 수 | 없음(1시간마다 다시 기록되므로 늘 값이 있어야 함) | "기록 없음" → AI 작업기(`network-nms-ai.service`) 또는 Loki push 주소(`config/ai.yaml` `loki_push_url`) |
| 최근 사건, 사건 이력 | 그 기간에 사건이 없음 | 사건이 있는데 비어 있음 → Loki 컨테이너 IP 변경(INTEGRATION_CHECKLIST N-7) |
| SNMP 패널 전부 | 그 장비가 SNMP 수집 대상이 아님 | 수집 대상인데 비어 있음 → Telegraf `device` 태그가 inventory 이름과 다름(S-1) |
| 이 장비의 최근 로그 | 그 기간에 로그 없음 | SNMP는 나오는데 로그만 비어 있음 → Alloy 장비 라벨(R-6) |
| Port-channel 멤버별 bps | 토폴로지 연결표에 없는 장비 | 연결표에 있는데 비어 있음 → ifName 표기(G-3) |
| NMSDIAG 진단 로그 | EEM 진단이 아직 나가지 않음 | 장애가 났는데 비어 있음 → INTEGRATION_CHECKLIST E 항목 |
| CPU·메모리 | 수집 미구성(G-5 전) | — |

## 3. 합성 환경으로 다시 보기

실장비 없이 화면을 확인할 때 쓴다. 운영 데이터는 건드리지 않는다(`data/validation/` 아래만 사용, OpenAI 호출 없음).

```bash
LOKI_IP=$(docker inspect network-nms-loki-1 --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}')
python3 scripts/dashboard_synthetic.py --loki-url http://$LOKI_IP:3100
python3 scripts/verify_dashboards.py synthetic --device CC1 --from now-1h
```

Grafana 상단 환경을 `synthetic`으로 바꾸면 같은 데이터가 보인다. 합성 데이터는 Loki 14일, InfluxDB `nms_synthetic` 7일 보존이다.

## 4. 결과 기록

항목을 확인하면 위 표의 상태를 `확인` 또는 `다름(내용)`으로 바꾸고, WORKLOG에 날짜·장비·`verify_dashboards.py` 요약 줄을 남긴다.

```
YYYY-MM-DD HH:MM KST  G-1 확인 — 14대 이름 일치, unknown 0
verify_dashboards.py network: 정상=__ No data=__ 오류=0 텍스트=2
```

## 갱신 기록
- 2026-11-20: INTEGRATION_CHECKLIST.md 7)에서 분리해 만듦. No data 원인 표, 합성 환경 확인 절차, 결과 기록 양식 추가.
