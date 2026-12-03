# Network NMS — 사건 단위 네트워크 로그 모니터링

네트워크 장비의 **Syslog·EEM·SNMP**를 한곳에 모은다. 관련 로그를 **하나의 장애 사건(Incident)** 으로 묶고, AI가 원인 후보와 영향 범위를 분석한 뒤 **Discord에 사건마다 메시지 1개**로 알린다. 자동 복구나 장비 설정 자동 변경은 하지 않는다.

> **상태 (2026-11-29): 개발 종료.** PNETLab 가상 토폴로지(14대)에서 만든 실습 프로젝트이며 실제 운영망 연동은 아니다. EEM v2는 장비에 적용한 것으로 **가정하고** 마무리했고, 장비 적용과 실기 시험(T1~T10)은 확인하지 않았다. 11-28 코어 불안정 이후 일부 장비의 수집이 안정적이지 않은 상태로 끝냈다. 실기 원문으로 확인하지 못한 규칙에는 `unverified_format`을 붙인다. 확인하지 못한 항목은 [CHECKLIST.md](CHECKLIST.md)에 있다.

## 무엇을 하는가

| 기능 | 내용 |
|---|---|
| 수집 | 장비 Syslog(UDP 514) → rsyslog(원본 보존) → Alloy → Loki. SNMP(30초) → Telegraf → InfluxDB |
| 사건 묶기 | 같은 링크 양쪽 로그, 같은 Port-channel 멤버, vPC peer-link, 한 장비의 여러 링크 동시 Down(장비 장애 후보, 미확정)을 토폴로지 표로 묶는다 |
| 사건 종류 | 링크·Port-channel 장애, 이중화 저하, vPC peer-link·keepalive, OSPF·BGP 이웃, HSRP 역할 변경, ASA failover·WAN 경로 전환, MAC flapping, 주소 충돌, CPU·메모리 과다, 장비 재부팅, 수집 경로 끊김, EEM 모의 시험 |
| 근거 | 사건마다 원본 로그, SNMP 인터페이스 상태·트래픽 변화, EEM 진단(장비가 남긴 show 결과)을 붙인다 |
| 상태 추적 | 감지 → 부분 복구 → 복구, 재발, 병합·재분류를 추적한다. 사건 ID가 바뀌어도 같은 Discord 메시지를 고친다 |
| AI 분석 | 같은 시각에 생긴 사건을 묶어 한 번 분석한다(GPT, 하루 상한). 결과는 추정으로 표시하고, 확인 명령은 읽기 전용만 제안한다 |
| 화면 | Grafana 대시보드 5개: 전체 현황(토폴로지 지도), 장비 상세, 로그·진단, 인터페이스 트래픽, 사건 이력(타임라인·AI 분석) |

분석 대상은 네트워크 장비뿐이다. 가상화 로그(ESXi·Storage)는 다른 파트가 보내며 Loki에 `source_kind=virtualization`으로 **저장만** 한다.

## 구성

```mermaid
flowchart LR
  subgraph DEV["네트워크 장비 (PNET, 14대)"]
    IOS["IOS: WAN1·2, Access 6대"]
    NX["NX-OS: CC1·2, SRV1·2"]
    ASA["ASAv11·12"]
  end
  DEV -- "Syslog UDP 514<br/>(EEM 진단 포함)" --> RS["rsyslog<br/>원본 파일 + JSONL"]
  RS -- "TCP 1514 RFC5424" --> AL[Alloy] --> LK[("Loki (14일)")]
  TG[Telegraf] -- "SNMP UDP 161, 30초" --> DEV
  TG --> IF[(InfluxDB)]
  RS -- "network-events.jsonl" --> IB["Incident Builder<br/>5초 타이머"]
  IF -. "SNMP 근거" .-> IB
  IB --> DB[("SQLite 상태")]
  DB --> AI["AI 분석기 (GPT)"]
  DB --> DC["Discord 알림기"]
  AI --> SUM["사건 이력 → Loki"]
  LK --> GF[Grafana]
  IF --> GF
  SUM --> GF
```

| 구성 요소 | 실행 방식 | 비고 |
|---|---|---|
| Loki 3.7, Alloy 1.22, Grafana 13.2, InfluxDB 2.7, Telegraf 1.40 | Docker Compose([compose.yaml](compose.yaml)) | 이미지 태그 고정. Loki는 호스트 포트 없음, Alloy·InfluxDB는 127.0.0.1만 |
| rsyslog, chrony(NTP 서버) | 호스트 서비스 | 설정 원본 [config/rsyslog/](config/rsyslog/), [config/chrony/](config/chrony/) |
| Incident Builder | `network-nms-incident.timer`(5초) | [scripts/incident_builder.py](scripts/incident_builder.py), Python 표준 라이브러리만 |
| AI 분석기·Discord 알림기 | 빌더 실행 뒤 `ExecStartPost`로 시작 | 실패해도 수집·사건 생성에 영향 없음 |

systemd 유닛 원본은 [config/systemd/](config/systemd/)에 있고, `/etc/systemd/system/`에 설치해 쓴다.

## 토폴로지

Collapsed Core 2-Tier 구조다. 연결 정보는 [config/topology-links.csv](config/topology-links.csv)에 있다(임시본, 전부 `verified=false`, 교체 절차는 [docs/topology-handoff.md](docs/topology-handoff.md)).

| 계층 | 장비 | 비고 |
|---|---|---|
| WAN Edge | WAN1, WAN2 (IOS) | ISP BGP, Vlan201·202 HSRP |
| Firewall | ASAv11(Active), ASAv12(Standby) | Failover, outside_a=Po2(WAN), Po1 서브인터페이스(INSIDE·DEV·GUEST·MGMT)로 CC |
| Core | CC1, CC2 (Nexus, vPC 10) | SVI·HSRP 게이트웨이(대표 Vlan210) |
| Access | 1F1·1F2·2F1·2F2·3F1·3F2 (IOS) | CC1·CC2로 vPC 업링크 4개씩 |
| Server SW | SRV1, SRV2 (Nexus, vPC 20) | 코어와 Double-sided vPC(L2), SRV1 E1/7에 NMS 서버 |

장비 목록·관리 IP·OS·EEM 형식은 [inventory.csv](inventory.csv)에 있다(인밴드 VLAN 255, 192.168.255.0/24, 서버 .254는 SRV1 E1/7). 주소를 바꾸면 예전 주소를 [config/inventory-history.csv](config/inventory-history.csv)에 남겨 과거 로그의 장비 이름을 유지한다. VRF 구역은 [config/vrf-zones.csv](config/vrf-zones.csv)에 있다.

## 빠른 시작

```bash
cp .env.example .env && chmod 600 .env     # 값 채우기 (Git에 올리지 않는다)
docker compose config --quiet && docker compose up -d
docker compose ps

# 새 서버에 설치할 때만: 호스트 설정 (원본 → 시스템 경로)
sudo cp config/rsyslog/10-remote.conf /etc/rsyslog.d/ && sudo rsyslogd -N1 && sudo systemctl restart rsyslog
sudo cp config/systemd/* /etc/systemd/system/ && sudo systemctl daemon-reload
sudo systemctl enable --now network-nms-incident.timer
```

- 운영 서버의 `/etc/rsyslog.d/10-remote.conf`에는 가상화 파트가 관리하는 ESXi 분기가 더 있다. 그래서 저장소 원본으로 덮어쓰지 않는다(가상화 수신 설정은 이 저장소에 두지 않음).
- Grafana: `http://<GRAFANA_BIND_IP>:3000` → `Network NMS` 폴더. 사건 표의 "✔ 완료하기"는 `scripts/close_web.py`(포트 3001, Grafana 로그인 필요)를 연다.
- 경로 시험(장비 연동 증거로 쓰지 않음): `logger -n 127.0.0.1 -P 514 -d -t nms-test 'NMS_PATH_TEST_고유값'`. 그 뒤 `tail /var/log/remote/network-events.jsonl`로 확인한다.
- AI·Discord 스크립트의 기본값은 dry-run이다. 운영 유닛에만 `--call`·`--send`가 들어 있다.

## 장비 설정 (생성기 → 문서 → 사람이 붙여 넣기)

장비 설정은 서버가 바꾸지 않는다. 생성기가 `inventory.csv`와 토폴로지 표로 설정 초안 문서를 만들고, 사람이 장비에 붙여 넣는다. 생성된 문서는 손으로 고치지 말고 생성기를 다시 실행한다.

| 문서 | 생성기 | 내용 |
|---|---|---|
| [SYSLOG_CONFIGS.md](docs/device-configs/SYSLOG_CONFIGS.md) | `scripts/syslog_configs.py` | 장비별 Syslog·NTP. 수신 확인은 `scripts/syslog_sources.py` |
| [SNMP_CONFIGS.md](docs/device-configs/SNMP_CONFIGS.md) | `scripts/snmp_configs.py` | 장비별 SNMPv2c와 Telegraf 후보 설정. community는 `<SNMP_COMMUNITY>`로 표기 |
| [EEM_CONFIGS.md](docs/device-configs/EEM_CONFIGS.md) | `scripts/eem_configs.py` | 장애 유형 분류표와 장비별 EEM 애플릿(v2) |

### EEM 진단 v2 (2026-11-27 설계, 장비 적용은 가정·실기 미확인)

장애가 나면 장비가 직접 상태를 읽어 한 줄 진단 로그를 보낸다. 서버는 이 줄을 사건의 근거로 붙인다.

- IOS: `NMSDIAG v2 trig=<유형> st=<상태> [if=<포트>] [키=값 ...] test=0|1`. 값을 못 꺼내면 `st=PARSEFAIL`을 보내고, show 원문은 `unix:nms-diag.txt`에 남긴다.
- NX-OS: `NMSDIAGV2<유형><상태><대상>`(영숫자만). show 원문은 `bootflash:nms-diag.log`에 남긴다.
- 복구 판정은 원본 로그 기준이다. EEM `st=UP`은 보조 근거다.
- 10분 하트비트를 보내며, 25분 동안 오지 않으면 "수집 경로 끊김" 사건이 된다. Discord로만 알리고 AI는 돌리지 않는다.
- `send log` 모의 시험(`test=1`)은 "EEM 모의 시험" 사건이 된다. Discord로만 알리고 AI는 돌리지 않는다.
- Nexus(vPC)를 쓰는 이유와 NX-OS용 설계를 따로 둔 이유, 시험 절차 T1~T10은 [EEM_CONFIGS.md](docs/device-configs/EEM_CONFIGS.md)에 있다.

## Grafana 대시보드

[scripts/grafana_dashboards.py](scripts/grafana_dashboards.py)가 inventory·토폴로지 표로 provisioning JSON([config/grafana/provisioning/dashboards/](config/grafana/provisioning/dashboards/))을 만든다. 화면에서 고친 내용은 저장되지 않으므로, 바꿀 때는 생성기를 고친 뒤 다시 실행한다.

| 대시보드 | 내용 |
|---|---|
| NMS 1. 전체 현황 | 토폴로지 지도(node graph, PNET 배치 고정. 장비 색 = SNMP 응답, 선 색 = 양쪽 포트 상태), 열린 사건, 최근 사건, 역할별 로그·오류 수 |
| NMS 2. 장비 상세 | 인터페이스 요약, 트래픽 상위 포트(사용률), 장비 처리량, CPU·메모리, 오류·드롭 |
| NMS 3. 로그·진단 | 수준별 비율, 이벤트 종류, 전체 Syslog, VRF 구간별 ASA 차단, NMSDIAG·미분류 |
| NMS 4. 인터페이스 트래픽 | 연결 링크별 트래픽(상대 장비·포트), Port-channel 멤버, 카운터 판정 |
| NMS 5. 사건 이력 | 사건 목록 → 요약, 타임라인(원본 로그와 "▶ NMS 판단", 판단을 누르면 근거 로그), AI 분석 |

변수 `environment=network|synthetic`으로 운영 데이터와 합성 시험 데이터를 바꿔 본다. 데이터가 없으면 0이 아니라 "데이터 없음"으로 표시한다. 바꾼 뒤에는 `python3 scripts/verify_dashboards.py network`와 `python3 scripts/verify_dashboards.py synthetic`으로 두 환경 모두 오류 0을 확인한다.

## 시험

```bash
python3 -m unittest discover -s tests        # 합성 테스트 497개 (외부 서비스 불필요)
python3 scripts/simulate.py                  # 장애 시나리오(scenarios/*.yaml) 재현 → 기대 결과 비교
python3 scripts/topology_check.py            # 토폴로지 표 검사
```

시뮬레이터는 합성 inventory([config/inventory.synthetic.csv](config/inventory.synthetic.csv), 192.0.2.0/24)와 `data/validation/` 아래 별도 SQLite만 쓴다. 운영 입력·출력 경로를 가리키면 실행을 거부한다.

## 디렉터리

| 경로 | 내용 |
|---|---|
| `scripts/` | 사건 처리기, 상태·AI·알림 작업기, 생성기(대시보드·Syslog·SNMP·EEM), 시뮬레이터, 검증 도구 |
| `tests/` | unittest. `tests/reference/`는 처리 구조 변경 전 고정 기준본, `ai_expectations.json`은 시나리오별 AI 기대 판단 |
| `config/` | Alloy·Loki·Grafana·rsyslog·Telegraf·chrony·systemd 원본, 토폴로지·별칭·VRF·AI·알림 설정 |
| `scenarios/` | 장애 시뮬레이터 시나리오 |
| `docs/` | 기술 상세, 설계·검증 기록. `docs/device-configs/`는 생성된 장비 설정, `docs/records/`는 작업 기록·트러블슈팅, `docs/eem/`은 EEM 초안 |
| `data/`, `backups/` | 런타임 데이터와 교체 전 백업 (Git 제외) |

## 문서

| 문서 | 내용 |
|---|---|
| [docs/technical-details.md](docs/technical-details.md) | 분류 규칙, 토폴로지 묶기, SNMP 근거, 상태 영속화, 처리 구조, AI·Discord, 대시보드 세부(예전 README 상세) |
| [CHECKLIST.md](CHECKLIST.md) | 실기 확인 항목 요약(`scripts/checklist_summary.py`로 생성) |
| [INTEGRATION_CHECKLIST.md](INTEGRATION_CHECKLIST.md) · [GRAFANA_CHECKLIST.md](GRAFANA_CHECKLIST.md) | 장비 연동·대시보드 확인 항목 원본 |
| [TROUBLESHOOTING.md](docs/records/TROUBLESHOOTING.md) | 구축 중 만난 문제와 해결(TS-001~) |
| [WORKLOG.md](docs/records/WORKLOG.md) | 날짜별 작업 기록. 무엇을 실기로 확인했고 무엇이 합성 시험뿐인지 구분 |
| [docs/stage1-eem-correlation.md](docs/stage1-eem-correlation.md) · [docs/eem/](docs/eem/) | EEM v1 설계·초안(기록용, 최신은 EEM_CONFIGS.md) |
| [docs/incident-classification-validation.md](docs/incident-classification-validation.md) · [docs/perf-2026-11-19.md](docs/perf-2026-11-19.md) | 분류 검증·처리 시간 측정 기록 |

## 보안·운영 원칙

- 비밀값(Grafana·InfluxDB 암호와 토큰, SNMP community, OpenAI 키, Discord webhook)은 `.env`에만 둔다. 출력·로그·AI payload·문서에 남기지 않는다.
- Discord 메시지는 `allowed_mentions`를 막아 @everyone이 울리지 않게 한다. 합성 사건은 `[SYNTHETIC]`로 표시한다.
- 운영 코드는 스테이징 복사본에서 운영 데이터 재생으로 비교한 뒤, 백업 → 원자적 교체 → 전체 테스트 → 타이머 확인 순서로 바꾼다.
- NetFlow·SPAN 기반 IP·포트별 통신 분석은 범위 밖이다(인터페이스 단위 트래픽만 본다).

## 남은 일 (개발 종료 시점에 하지 않은 것)

1. EEM v2를 CC1·1F1에 먼저 적용한다. 그다음 모의 시험(T1)과 반대편 장비 링크 시험(T2·T3)을 하고, 나머지 장비로 넓힌다.
2. 서버 판정 2단계: 포트별 flap, vPC split brain, BGP 피어 → ISP 이름, 수집 경로 끊김과 SNMP 무응답 구분.
3. 토폴로지 담당 팀원의 완성본으로 `topology-links.csv`를 교체한다(`verified=true`).
4. 실기 원문으로 `unverified_format` 규칙을 확정한다([CHECKLIST.md](CHECKLIST.md)).
