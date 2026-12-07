# Network NMS — 사건 단위 네트워크 모니터링과 L2 장애 자동 대응

네트워크 장비의 **Syslog·EEM·SNMP**를 한곳에 모으고, 흩어진 로그를 **하나의 장애 사건(Incident)** 으로 묶는다. 사건이 생기면 서버가 **Ansible로 장비에 접속해 읽기 전용 show 명령으로 진단**하고, **AI(GPT)** 가 원인 후보와 영향 범위를 정리해 **Discord에 사건마다 메시지 1개**로 알린다. 사용자 포트의 BPDU Guard 차단 한 가지만 **스스로 검증하며 자동 복구**하고, 나머지는 사람이 승인해야 바꾼다.

> **상태 (2026-12-06)** — PNETLab 가상 토폴로지(장비 14대)에서 만든 실습 프로젝트이며, 실제 회사망에 연동한 것은 아니다.
> - 운영 중: 수집, 사건 묶기, Ansible 진단, AI 분석, Discord 알림, Grafana 대시보드 6개, BPDU Guard 자동 복구와 승인 복구.
> - 2026-12-06 추가: 정기 설정 백업(PNET 5대 실행 확인, 매일 04:00 타이머는 아직 설치 안 함). 변경 작업 전후 비교는 만들었지만 실장비 미검증이라 꺼 둠.
> - 확인하지 못한 것: EEM v2는 장비에 적용한 것으로 **가정**했다(실기 시험 T1~T10 미확인). 실기 원문으로 확인하지 못한 분류 규칙에는 `unverified_format`을 붙였다. 토폴로지 연결 표는 임시본이다(`verified=false`). 목록은 [CHECKLIST.md](CHECKLIST.md)에 있다.

## 데모로 바로 보기 (Docker)

장비 없이도 Grafana 화면 6개를 그대로 열어 볼 수 있다. 운영 서버의 **2026-11-30 ~ 12-07 7일치** 데이터(장비 Syslog 47만 줄, 사건·AI 분석 기록, Ansible 작업 기록, SNMP 수치)를 이미지에 담은 읽기 전용 스냅샷이다.

```bash
curl -O https://raw.githubusercontent.com/sungjve/Network-NMS/main/demo/compose.yaml
docker compose up -d        # → http://localhost:3000 (로그인 없이 보기)
```

장비와 연결되지 않아 새 데이터는 들어오지 않는다. 자세한 내용은 [demo/README.md](demo/README.md).

## 한눈에 보기

| 단계 | 하는 일 | 근거 |
|---|---|---|
| 1. 수집 | 장비 Syslog(UDP 514) → rsyslog(원본 보존) → Alloy → Loki. SNMP(30초) → Telegraf → InfluxDB | |
| 2. 사건 묶기 | 같은 링크 양쪽, 같은 Port-channel 멤버, vPC peer-link, 한 장비의 여러 링크 동시 Down을 토폴로지 표로 묶어 사건 1건으로 만든다(5초마다) | 로그 여러 줄 → 사건 1건 |
| 3. 진단 | 장애 로그를 보면 감지기가 Ansible로 장비에 접속해 장애 종류별 show 명령을 실행한다. 사건이 생긴 뒤 증거 수집도 따로 돈다 | 자동 진단 1회 평균 17.6초 |
| 4. 분석 | 같은 시각 사건을 묶어 GPT로 한 번 분석한다(원인 후보·영향·먼저 할 일·확인 명령). 결과는 추정으로 표시한다 | |
| 5. 알림 | 사건마다 Discord 메시지 1개를 만들고 상태가 바뀌면 같은 메시지를 고친다 | |
| 6. 대응 | BPDU Guard 사용자 포트만 자동 복구(30초 대기 → 재가동 → 30초 확인). 루프 등은 진단만 하고 Grafana에서 사람이 승인한다 | 무인 복구 91.3초, 루프 판정 1.5초 |

수치는 2026-12-02 PNET 실측이다([docs/records/metrics-2026-12-02.md](docs/records/metrics-2026-12-02.md)). 분석 대상은 네트워크 장비뿐이고, 가상화 로그(ESXi·Storage)는 다른 파트가 보내며 Loki에 `source_kind=virtualization`으로 **저장만** 한다.

## 구성

```mermaid
flowchart LR
  subgraph DEV["네트워크 장비 (PNET, 14대)"]
    IOS["IOS: WAN1·2, Access 6대"]
    NX["NX-OS: CC1·2, SRV1·2"]
    ASA["ASAv11·12"]
  end
  DEV -- "Syslog UDP 514" --> RS["rsyslog<br/>원본 + JSONL"]
  RS --> AL[Alloy] --> LK[("Loki 14일")]
  TG[Telegraf] -- "SNMP 30초" --> DEV
  TG --> IF[(InfluxDB)]
  RS -- "network-events.jsonl" --> IB["Incident Builder<br/>5초 타이머"]
  RS -- "같은 파일" --> DT["감지기<br/>detector.py"]
  DT -- "Ansible show<br/>(BPDU Guard 복구만 변경)" --> DEV
  IF -. "SNMP 근거" .-> IB
  IB --> DB[("SQLite 상태")]
  DB --> EC["증거 수집<br/>evidence_collect.py"]
  EC -- "Ansible show" --> DEV
  DB --> AI["AI 분석 (GPT)"]
  DB --> DC["Discord 알림"]
  AI --> SUM["사건 이력 → Loki"]
  LK --> GF[Grafana]
  IF --> GF
  GF -- "완료·승인 버튼" --> CW["close_web.py"]
  CW -. "승인 요청 파일" .-> DT
```

| 구성 요소 | 실행 방식 | 비고 |
|---|---|---|
| Loki 3.7, Alloy 1.22, Grafana 13.2, InfluxDB 2.7, Telegraf 1.40 | Docker Compose([compose.yaml](compose.yaml)) | 이미지 태그 고정. Loki는 호스트 포트 없음, Alloy·InfluxDB는 127.0.0.1만 |
| rsyslog, chrony(NTP 서버) | 호스트 서비스 | 설정 원본 [config/rsyslog/](config/rsyslog/), [config/chrony/](config/chrony/) |
| Incident Builder | `network-nms-incident.timer`(끝난 뒤 5초) | [scripts/incident_builder.py](scripts/incident_builder.py), 표준 라이브러리만. 1회 약 26~30초 |
| AI 분석·Discord 알림·증거 수집 | 빌더 실행 뒤 `ExecStartPost`로 시작 | 실패해도 수집·사건 생성은 계속된다 |
| 감지기 | `network-nms-detector.service`(상시) | [scripts/detector.py](scripts/detector.py), Ansible은 Docker 이미지 `network-nms-ansible:1`([ansible/](ansible/)) |
| 완료·승인 복구 페이지 | `network-nms-close-web.service`(3001) | [scripts/close_web.py](scripts/close_web.py), Grafana 로그인(Admin·Editor)으로 확인 |

systemd 유닛 원본은 [config/systemd/](config/systemd/)에 있고 `/etc/systemd/system/`에 설치해 쓴다.

## L2 장애 3단 방어

| 단계 | 무엇이 | 어떻게 |
|---|---|---|
| 1. 차단 | 장비 | 사용자 포트에 BPDU Guard. 스위치가 들어오거나 루프가 생기면 포트가 err-disabled 된다 |
| 2. 판정 | 감지기 | 단일 포트는 30초 기다린 뒤 판정(장비를 뺄 시간). 같은 스위치 10초 안에 2포트 이상이면 루프로 보고 바로 판정한다(실측 1.5초) |
| 3. 복구 | Ansible | 단일 사용자 포트만 자동: 증거 저장 → 아직 막혀 있을 때만 `shutdown`/`no shutdown`(저장 안 함) → 5초 간격 6번 확인 → `recovered`/`reblocked` 판정. 루프·다른 원인은 Grafana "포트 승인 복구"에서 점검(변경 없음) 후 사람이 승인 |

안전장치: 최근 10분 안에 사람이 설정을 바꿨으면 자동 복구하지 않는다. 같은 포트는 30분에 1번만 시도한다. 다시 막히면(`reblocked`) 멈추고 Discord에 "현장 확인 필요"를 보낸다. 정지 스위치 파일 하나로 모든 작업을 멈출 수 있다. 장비 계정·비밀번호는 새로 만들지 않고 기존 계정을 `.env`에서 읽는다. 상세는 [docs/technical-details.md](docs/technical-details.md) "L2 장애 자동 대응과 Ansible".

## Ansible 정기 작업 (2026-12-06)

| 기능 | 하는 일 | 상태 |
|---|---|---|
| 정기 설정 백업 ([scripts/config_backup.py](scripts/config_backup.py)) | CC1·CC2·SRV1·SRV2(SSH)·1F1(telnet)에서 `show running-config`·`show startup-config`·`show version`만 읽는다. 비밀값(계정 해시, SNMP community, HSRP 키 등)을 `***`로 가린 뒤, 바뀌었을 때만 서버에 0600 파일로 남긴다(종류별 30개). 매번 바뀌는 시각 줄은 비교에서 뺀다. AI·Discord·Loki로 보내지 않는다 | PNET 실측: 5대 49.9초, 두 번째 실행은 5대 모두 "같음"으로 새 파일 없음. 매일 04:00 타이머([config/systemd/](config/systemd/))는 설치 안 함 |
| 변경 작업 전후 비교 ([scripts/change_verify.py](scripts/change_verify.py)) | 사람이 설정을 바꾸면 마지막 변경 10분 뒤 vPC·Port-channel·HSRP·CDP·MAC 수를 다시 읽어 작업 전과 다른 점만 Discord에 알린다. 되돌리지 않는다 | 가짜 장비 시험까지. 실장비 미검증이라 **꺼 둠**(config/verify.yaml `enabled: false`) |

실행: `python3 scripts/config_backup.py plan`(장비 접속 없음) · `run` · `show CC1`. 실패하거나 못 읽은 장비는 "변경 없음"이 아니라 unreachable/failed/missing으로 남긴다. 상세는 [docs/technical-details.md](docs/technical-details.md) "Ansible 정기 작업".

## Grafana 대시보드

[scripts/grafana_dashboards.py](scripts/grafana_dashboards.py)가 inventory·토폴로지 표로 provisioning JSON([config/grafana/provisioning/dashboards/](config/grafana/provisioning/dashboards/))을 만든다. 화면에서 고친 내용은 저장되지 않으므로, 바꿀 때는 생성기를 고친 뒤 다시 실행한다.

| 대시보드 | 내용 |
|---|---|
| NMS 1. 전체 현황 | 토폴로지 지도(장비 색 = SNMP 응답, 선 색 = 양쪽 포트 상태), 온라인 장비, 최근 주요 로그, 최근 사건 |
| NMS 2. 장비 상세 | 인터페이스 요약, 트래픽 상위 포트(사용률), CPU·메모리, 오류·드롭 |
| NMS 3. 로그·진단 | 수준별 비율, 이벤트 종류, 전체 Syslog, VRF 구간별 ASA 차단, NMSDIAG·미분류 |
| NMS 4. 인터페이스 트래픽 | 연결 링크별 트래픽(상대 장비·포트), Port-channel 멤버 균형, 카운터 판정 |
| NMS 5. 사건 이력 | 사건 목록(완료·승인 복구 버튼) → 요약, 타임라인(원본 로그와 "▶ NMS 판단"), AI 분석, Ansible 명령과 출력, 자동화 작업 표 |
| NMS 6. Ansible 작업 | 사건 ID별로 Ansible이 한 일: ① 처음 장애 로그 → ② 감지기 작업(결과·걸린 시간) → ③ 증거 수집 명령 → ④ AI 완료, 각 명령의 출력 |

NMS 6은 감지기 작업을 **작업을 일으킨 로그 줄의 event_id가 사건 근거에 있을 때만** 사건에 붙인다(시간이 가깝다는 이유로는 묶지 않음). 변수 `environment=network|synthetic`으로 운영 데이터와 합성 시험 데이터를 바꿔 본다. 데이터가 없으면 0이 아니라 "데이터 없음"으로 표시한다.

## 토폴로지

Collapsed Core 2-Tier 구조다. 연결 정보는 [config/topology-links.csv](config/topology-links.csv)에 있다(임시본, 교체 절차는 [docs/topology-handoff.md](docs/topology-handoff.md)).

| 계층 | 장비 | 비고 |
|---|---|---|
| WAN Edge | WAN1, WAN2 (IOS) | ISP BGP, HSRP |
| Firewall | ASAv11(Active), ASAv12(Standby) | Failover, outside=Po2(WAN), Po1 서브인터페이스로 코어 |
| Core | CC1, CC2 (Nexus, vPC 10) | SVI·HSRP 게이트웨이 |
| Access | 1F1·1F2·2F1·2F2·3F1·3F2 (IOS) | CC1·CC2로 vPC 업링크 4개씩 |
| Server SW | SRV1, SRV2 (Nexus, vPC 20) | 코어와 Double-sided vPC(L2), SRV1 E1/7에 NMS 서버 |

장비 목록·관리 IP·OS는 [inventory.csv](inventory.csv)에 있다(인밴드 VLAN 255, 192.168.255.0/24). 주소를 바꾸면 예전 주소를 [config/inventory-history.csv](config/inventory-history.csv)에 남겨 과거 로그의 장비 이름을 유지한다.

## 빠른 시작

```bash
cp .env.example .env && chmod 600 .env     # 값 채우기 (Git에 올리지 않는다)
docker compose config --quiet && docker compose up -d

# 새 서버에 설치할 때만: 호스트 설정 (원본 → 시스템 경로)
sudo cp config/rsyslog/10-remote.conf /etc/rsyslog.d/ && sudo rsyslogd -N1 && sudo systemctl restart rsyslog
sudo cp config/systemd/* /etc/systemd/system/ && sudo systemctl daemon-reload
sudo systemctl enable --now network-nms-incident.timer network-nms-detector.service network-nms-close-web.service
docker build -t network-nms-ansible:1 ansible/   # 감지기·증거 수집용 Ansible 이미지
```

- Grafana: `http://<GRAFANA_BIND_IP>:3000` → `Network NMS` 폴더.
- AI·Discord 스크립트의 기본값은 dry-run이다. 운영 유닛에만 `--call`·`--send`가 들어 있다. 자동 복구는 [config/remediation.yaml](config/remediation.yaml) `enabled`로 켜고 끈다.
- 운영 서버의 `/etc/rsyslog.d/10-remote.conf`에는 가상화 파트의 ESXi 분기가 더 있으므로 저장소 원본으로 덮어쓰지 않는다.

## 장비 설정 (생성기 → 문서 → 사람이 붙여 넣기)

서버는 BPDU Guard 복구의 세 줄 말고는 장비 설정을 바꾸지 않는다. 생성기가 `inventory.csv`와 토폴로지 표로 설정 초안 문서를 만들고 사람이 붙여 넣는다.

| 문서 | 생성기 | 내용 |
|---|---|---|
| [SYSLOG_CONFIGS.md](docs/device-configs/SYSLOG_CONFIGS.md) | `scripts/syslog_configs.py` | 장비별 Syslog·NTP. 수신 확인은 `scripts/syslog_sources.py` |
| [SNMP_CONFIGS.md](docs/device-configs/SNMP_CONFIGS.md) | `scripts/snmp_configs.py` | 장비별 SNMPv2c와 Telegraf 설정. community는 `<SNMP_COMMUNITY>`로 표기 |
| [EEM_CONFIGS.md](docs/device-configs/EEM_CONFIGS.md) | `scripts/eem_configs.py` | 장애 유형 분류표와 장비별 EEM 애플릿(v2, 장비 적용은 가정) |

## 시험

```bash
python3 -m unittest discover -s tests        # 합성 테스트 563개 (외부 서비스·장비 불필요)
python3 scripts/ansible_selftest.py          # 가짜 장비로 Ansible 경로 시험
python3 scripts/simulate.py                  # 장애 시나리오(scenarios/*.yaml) 재현 → 기대 결과 비교
python3 scripts/verify_dashboards.py network && python3 scripts/verify_dashboards.py synthetic
```

시뮬레이터는 합성 inventory([config/inventory.synthetic.csv](config/inventory.synthetic.csv), 192.0.2.0/24)와 별도 SQLite만 쓰고, 운영 입력·출력 경로를 가리키면 실행을 거부한다. 운영 코드는 스테이징 복사본에서 운영 데이터 재생으로 결과를 비교한 뒤 백업 → 원자적 교체 → 전체 시험 순서로 바꾼다. 검증 수준(합성 시험 / PNET 장비 시험 / 운영망 시험)은 [WORKLOG](docs/records/WORKLOG.md)에 구분해 남긴다.

## 디렉터리

| 경로 | 내용 |
|---|---|
| `scripts/` | 사건 처리기·상태·AI·알림·사건 이력, 감지기·증거 수집·승인 복구 페이지, 생성기(대시보드·Syslog·SNMP·EEM), 시뮬레이터, 검증 도구 |
| `ansible/` | Ansible 이미지(Dockerfile)와 플레이북(수집, telnet 수집, 포트 복구, 설정 백업 SSH·telnet) |
| `tests/` | unittest. `tests/reference/`는 처리 구조 변경 전 고정 기준본, `tests/ansible_fake/`는 가짜 장비 |
| `config/` | Alloy·Loki·Grafana·rsyslog·Telegraf·chrony·systemd 원본, 토폴로지·별칭·VRF, AI·알림·수집 명령·자동 복구 설정 |
| `scenarios/` | 장애 시뮬레이터 시나리오 |
| `docs/` | 기술 상세와 설계·검증 기록(아래 표) |
| `data/`, `backups/` | 런타임 데이터와 교체 전 백업 (Git 제외) |

## 문서

| 지금 기준 문서 | 내용 |
|---|---|
| [docs/technical-details.md](docs/technical-details.md) | 분류 규칙, 토폴로지 묶기, SNMP 근거, 상태 영속화, 처리 구조, AI·Discord, 대시보드, 감지기·자동 복구·NMS 6, 정기 설정 백업·변경 비교 |
| [docs/ansible-design.md](docs/ansible-design.md) | Ansible 설계(접속 방식, 장비별 사전 설정, 결정 사항, 켜는 순서) |
| [docs/records/metrics-2026-12-02.md](docs/records/metrics-2026-12-02.md) | 실측 수치(측정·재생·가정 구분) |
| [CHECKLIST.md](CHECKLIST.md) | 실기 확인 항목 요약(원본은 [INTEGRATION_CHECKLIST.md](INTEGRATION_CHECKLIST.md)·[GRAFANA_CHECKLIST.md](GRAFANA_CHECKLIST.md), `scripts/checklist_summary.py`로 생성) |
| [docs/records/WORKLOG.md](docs/records/WORKLOG.md) · [TROUBLESHOOTING.md](docs/records/TROUBLESHOOTING.md) | 날짜별 작업 기록, 구축 중 만난 문제와 해결 |

| 설계·검증 기록 (지난 시점 자료) | 내용 |
|---|---|
| [docs/stage1-eem-correlation.md](docs/stage1-eem-correlation.md) · [docs/eem/](docs/eem/) | EEM v1 설계·장비별 초안 (최신은 EEM_CONFIGS.md) |
| [docs/incident-classification-validation.md](docs/incident-classification-validation.md) · [docs/perf-2026-11-19.md](docs/perf-2026-11-19.md) | 분류 검증, 초기 처리 시간 측정 |
| [docs/topology-handoff.md](docs/topology-handoff.md) | 토폴로지 완성본 교체 절차 |
| `docs/ai-dryrun-samples-2026-11-19/` · `docs/notify-samples-2026-11-19.json` | AI·Discord 초기 출력 예시 |

## 보안·운영 원칙

- 비밀값(Grafana·InfluxDB 암호와 토큰, SNMP community, OpenAI 키, Discord webhook, 장비 계정)은 `.env`에만 둔다. 출력·로그·AI payload·문서에 남기지 않는다. 수집한 show 출력의 비밀값은 저장 전에 가린다.
- Ansible은 config/collect.yaml의 show 명령만 실행한다(running-config·tech-support 금지). 예외는 정기 설정 백업의 세 명령(`show running-config`·`show startup-config`·`show version`, 2026-12-06 승인)뿐이고 플레이북 assert로 막는다. 설정을 바꾸는 것은 BPDU Guard 포트 복구 플레이북 하나뿐이다.
- 승인 복구 페이지는 자격증명을 받지 않고 요청 파일에 한 줄만 쓴다. 실행은 감지기가 다시 검증한 뒤에만 한다.
- Discord 메시지는 `allowed_mentions`를 막는다. 합성 사건은 `[SYNTHETIC]`로 표시한다.
- NetFlow·SPAN 기반 IP·포트별 통신 분석은 범위 밖이다(인터페이스 단위 트래픽만 본다).

## 남은 일

1. EEM v2 장비 적용과 실기 시험(T1~T10), `unverified_format` 규칙 확정([CHECKLIST.md](CHECKLIST.md)).
2. ASAv11/12 진단 접속 방법 결정(지금은 "로그인 정보 없음"으로 끝남).
3. 토폴로지 담당 팀원의 완성본으로 `topology-links.csv` 교체(`verified=true`).
4. 새 장비 온보딩(1F3). 정기 설정 백업 타이머 설치 여부 결정, 변경 작업 전후 비교 실장비 시험(INTEGRATION_CHECKLIST B-4·B-5) 뒤 켜기, 의심 단말 위치 추적(보류).
5. 사건 처리기 속도 3단계(사건 조립을 두 번 도는 부분).
