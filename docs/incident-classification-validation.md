# Incident Builder 분류·통합·복구 검증

2026-11-18 KST · 새 Ubuntu의 PNET 시험 환경

## 구현 기준과 실제 처리 경로

| 단계 | 파일·함수 | 판단에 쓰는 정보와 결과 |
| --- | --- | --- |
| 입력 | `config/rsyslog/10-remote.conf` → `/var/log/remote/network.log`, `/var/log/remote/network-events.jsonl` | 원본과 구조화 입력 보존. Loki/Grafana 로그 수집 및 Telegraf/InfluxDB SNMP 저장은 별도 경로 |
| 읽기·재처리 방지 | `scripts/incident_builder.py`의 `ingest()` | JSONL을 바이너리로 읽어 완결된 줄만 반영. SQLite의 `records`와 `cursors`를 같은 트랜잭션으로 저장 |
| 정규화·분류 | `inventory()`, `event_time()`, `classify()`, `evaluate()` | `inventory.csv`의 네트워크 장비 IP를 이름으로 통합. NX-OS 코드·본문 패턴으로 이벤트를 판별. 명시 UTC 장비 시각을 우선하며 없으면 수신 시각 사용 |
| 연쇄 관계·복구 | `neighbor_inventory()`, `ospf_relation()`, `integrate()` | `config/incident-neighbors.csv`에서 장비·포트·VRF·프로세스·Neighbor와 확인 출처를 조회. 신뢰할 수 있는 관계로 묶고 대상별 상태를 갱신 |
| 저장·조회 | `main()`, `write_snapshot()` | `data/incidents/incident-snapshot.jsonl`에 사건, 같은 이름의 `.events.jsonl`에 분류 이벤트, `.unclassified.jsonl`에 미분류 집계. `.sqlite`에 레코드와 읽기 위치 보관. JSONL 각각을 원자적으로 교체 |
| 실행 | `config/systemd/network-nms-incident.{service,timer}` 및 설치된 단위 | 매분 정각, `AccuracySec=15s`. `systemctl list-timers network-nms-incident.timer`, `journalctl -u network-nms-incident.service`로 확인 |

각 증거는 `event_id`, `message_code`, `device`, `source_ip`, `kind`, `scope`, `state`, 중요도, 장비 원문 시각, 서버 수신 시각, 처리 시각, 원문과 JSONL의 파일 경로·장치 번호·inode·바이트 위치를 가진다. 패턴에서 읽거나 정상 시점 매핑으로 확인할 수 있는 경우 VRF·프로세스·Neighbor·Port-channel을 기록한다. `association`에 연결 이유, `association_candidates`에 같은 장비·인터페이스에서 시간 조건을 만족했으나 병합되지 않은 링크 사건 ID를 기록한다. 미분류 집계는 장비·코드·이유별 건수, 최초·최근 수신 시각, 최초 원문 예시와 위치를 제공한다. 시험 송신과 장비 목록 밖 주소는 별도 사유로 집계한다.

## 유형별 판별표

아래 코드와 메시지 형식은 합성 시험 또는 문서 기준이다. 실제 PNET 수신이 확인된 행은 별도로 표시했다.

| 유형 | 코드·판별 조건과 추출 필드 | 장애·회복 기준 및 정상 반례 | 검증 수준 |
| --- | --- | --- | --- |
| 물리 링크 | `ETHPORT-5-IF_DOWN_LINK_FAILURE` + `Interface Eth… is down (Link failure)`, `ETHPORT-5-IF_UP`; 인터페이스 | Link failure가 발생, 같은 포트 Up이 복구. 관리 shutdown과 설정 변경 Down은 별도 미분류 | 장애·회복 흐름 합성 통과. 실제 PNET에서 관리 Down·IF_UP 수신, 사건 0건 |
| Port-channel | `ETH_PORT_CHANNEL-5-PORT_DOWN/UP`의 `port-channelN: Ethernet… is down/up`; 멤버와 논리 포트. `ETHPORT-5-IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN`의 `No operational members`와 논리 포트 IF_UP | 멤버 상태는 관측 기록. 논리 포트 Down만 사건, 같은 논리 포트 Up이 회복 | 멤버 Down과 논리 Down/Up 합성 통과. 멤버 Up 실물 미확보 |
| STP | `STP-2-ROOTGUARD_BLOCK/UNBLOCK`, `STP-2-LOOPGUARD_BLOCK/UNBLOCK`; 인터페이스와 VLAN/인스턴스 | 같은 Guard·포트·인스턴스의 차단/해제. 일반 토폴로지 변경은 장애 트리거에서 제외 | Root Guard 합성 통과. Loop Guard 규칙 구현, 실물·별도 회귀 사례 미확보 |
| OSPF | `OSPF-5-ADJCHANGE/NBRSTATE`; 인터페이스·Neighbor, 명시 VRF·프로세스 혹은 고유 매핑 | DOWN이 장애, UP/FULL이 회복. 주소가 같아도 다른 문맥이면 자동 병합 안 함 | 합성 통과, PNET 인접 관계 실물 미확보 |
| BGP | `BGP-5-ADJCHANGE`의 `neighbor … Down/Up`; Peer 주소와 있으면 VRF | 같은 장비·Peer·VRF의 Down/Up. IP만으로 물리 포트 추정 안 함 | 합성 통과, 실물 미확보 |
| HSRP | `HSRP_ENGINE-5-GRPSTATECHANGE`; 인터페이스·그룹·이전/현재 역할 | Standby→Active 등 역할 전환은 관측. 이중 Active 또는 전체 Active 부재 판단은 양단 상태·지속 시간 필요 | 정상 전환 합성 통과 |
| VRRP / vPC / VXLAN NVE | 대상 OS의 원문과 `show vrrp brief`, `show vpc brief`, `show nve peers` 대조 필요. VRID·VLAN/VRF, Peer-link/keepalive, VNI·VTEP 확보 | 정상 Master 전환은 관측. 기능별 정상 역할·Peer·경로가 확인될 때 복구 | 분류 보류 |
| 재시작 | 부팅/리로드 원문과 수신 공백, `sysUpTime.0` 1.3.6.1.2.1.1.3.0 확보 | uptime 감소만으로 장비 재시작 확정 불가. 수집 서비스 재시작·카운터 순환을 확인하고 인터페이스·Peer 복귀 확인 | uptime 수집 설정 확인, 사건 규칙 보류 |
| 메모리 | `PLATFORM-2-MEMORY_ALERT/MEMORY_ALERT_RECOVERED`와 `Memory Status Alert`; 장비 메모리 범위 | 경보 및 같은 범위 해제. 장비 전체 알림 기준이며 개별 임계 단계·모듈 구분은 실제 로그 필요 | 합성 통과, 실물 미확보 |
| CPU 지속 과부하 | 모델별 지원 확인 후 CISCO-PROCESS-MIB `cpmCPUTotal5minRev` 후보(1.3.6.1.4.1.9.9.109.1.1.1.1.8, 인덱스 검증 필요) 또는 임계 EEM 로그 | 연속 초과와 하향 임계값·유지 시간을 측정해 정함. 단발 피크 제외 | OID 응답·기준선·복귀 조건 미검증, 구현 보류 |
| SNMP 수집 실패 | Telegraf 조회 성공/타임아웃/인증 오류와 마지막 성공 시각을 장비별로 확보. 별도 실패 OID가 아닌 수집기의 관측 | 1회 누락은 관측. 예비 기준 3회 연속 실패, 2회 연속 정상으로 회복. 장비/서비스 장애 판정은 다른 관측 자료 필요 | 현재 30초 조회 설정, 사건 연계 보류 |
| EEM 진단 | `EEM_ACTION-5-NOTIF: NMSDIAG <20자리 이벤트 ID>` 실험 규약 | 동일 장비의 정확한 선행 이벤트 ID로 관련 자료 추가. 진단은 장애·복구 상태를 바꾸지 않음 | 늦은 명시 참조 합성 통과. PNET 실측은 기존 수동 C2 로그 전달까지만 확인 |

메시지 참고: [Cisco NX-OS 9.3 시스템 메시지](https://www.cisco.com/c/en/us/td/docs/switches/datacenter/nexus9000/sw/93x/system_messages/n9k-syslog-9-3-10.pdf), [Cisco NX-OS 10.4 시스템 메시지](https://www.cisco.com/c/en/us/td/docs/switches/datacenter/nexus9000/sw/104x/system-messages/n9k-syslogs-10-4-1-f.pdf).

## 재처리·연쇄 장애·복구 기준

- 현재 JSONL에는 장비 시퀀스나 고유 송신 ID가 없다. **절대 입력 경로 + 파일시스템 장치 번호 + inode + 바이트 위치 + 원본 JSONL 바이트**를 SHA-256으로 해시해 20자리 ID로 쓴다. 같은 위치를 되읽으면 SQLite 고유 키가 중복을 막고, 같은 본문이 다른 위치에 도착하면 별도 원문과 관측으로 남는다. UDP 재송신, 다른 파일로 복사한 레코드, NX-OS의 반복 요약에서 같은 실제 발생을 복원할 수 없다.
- 동일한 파일의 끝에서 이어 읽으며 커서 앞 256바이트와 파일 길이를 확인한다. 동일 inode 덮어쓰기/절단을 탐지하면 실패 처리한다. 새 inode는 새 입력으로 읽고 기존 사건 기록은 SQLite에 남는다. 교체 직전에 이전 파일에 들어온 미수집 꼬리나 복사 후 잘라내기는 별도 순환 절차가 필요하다. 매 실행은 저장한 레코드 전체로 스냅샷을 재구성하므로 데이터가 커지면 보존·증분 사건 계산이 필요하다.
- OSPF와 링크의 초기 관계 창은 **장비 이벤트 시각 기준 ±120초**다. 장비·인터페이스 일치가 필수이며, 해당 포트 매핑이 있으면 하나로 확정되는 VRF·프로세스·Neighbor가 필요하다. 포트 매핑과 명시 VRF가 모두 없을 때는 기존의 명시 장비·포트 규칙을 쓴다. 이 경우 이유에 VRF 미확인을 표시한다. 현재 실제 Neighbor 매핑 파일은 헤더만 있다. 같은 시각의 다른 포트·장비·Peer는 독립적이다.
- 이벤트 시각으로 정렬하고 같은 시각은 저장 순서를 따른다. 먼저 수신된 Neighbor의 임시 사건은 관계가 확인되면 링크 사건으로 합치며 먼저 저장된 사건 ID를 유지한다. 병합 ID는 `merged_incident_ids`에 기록한다. 늦은 진단은 명시 ID가 맞으면 창 이후에도 붙는다. 분류 규칙·인벤토리를 바꾸거나 늦은 증거가 들어오면 투영 결과가 갱신된다. 이 출력은 불변의 알림 감사 원장이 아니다.
- 같은 미해결 대상의 Down은 증거·건수·최근 시각을 갱신한다. 복구에 시간 제한을 두지 않는다. 대상별 회복 기록이 0개면 `open`, 일부면 `partial_recovery`, 전부면 `recovered`다. 전체 복구 뒤 Down은 새 사건 ID를 부여한다. 원본 데이터에는 VRF나 프로세스가 없을 수 있으므로 서로 다른 문맥을 구분할 근거가 부족하면 고유 매핑이 필요하다.

## 대표 사건 추적

아래는 합성 입력이다. `data/validation/2026-11-18/synthetic/`의 `input.jsonl`, `partial.json`, `result.jsonl`에서 각각 재현할 수 있다.

| 장비 시각 UTC | 증거 | 사건·판단 |
| --- | --- | --- |
| 08:00:10 | Ethernet1/2 Link failure | `fd0c66b04f3ab916c0e5`의 링크 원인 후보. 수신 순서로는 첫 Neighbor보다 늦음 |
| 08:00:11, 08:00:12 | Neighbor 10.0.0.1/.2 Down | n9k-1·Ethernet1/2·lab VRF·프로세스 1 매핑이 일치해 같은 사건으로 병합 |
| 08:00:13 | 같은 링크 Down 재관측 | 새 레코드로 보존, 링크 Down 관측 2건 |
| 08:00:20, 08:00:21 | 링크 Up, Neighbor .1 Up | .2가 아직 Down이라 부분 복구 |
| 08:00:40 | EEM 진단, 수신은 08:15:40 UTC | 선행 이벤트 ID가 일치해 원 사건에 근거 추가 |
| 08:04:22 | Neighbor .2 Up | 120초 이후라도 같은 미해결 대상이라 전부 복구. 복구 증거 총 3개 |
| 08:04:25 | Ethernet1/2 Link failure 재발 | 별도 사건 `2ff5421efb08fb56c3e6`, 상태 open |

실제 수집본 재생 예시는 `%ETHPORT-5-IF_DOWN_ADMIN_DOWN: Interface Ethernet1/2 is down (Administratively down)`이다. 이어 IF_UP이 있었지만 선행 물리 링크 장애가 없어 두 로그는 장애 사건을 만들지 않았다. 비슷한 시각의 HSRP 정상 전환과 VRF 불일치는 합성 반례로 별도 시험했다.

## 검증 실행과 결과

명령은 `/root/Network_NMS`에서 실행한다. 상대 증빙 경로의 기준은 프로젝트 루트다.

| 시험 | 입력과 명령 | 기대 | 실제·상태·증빙 |
| --- | --- | --- | --- |
| 기준 실행 | 수정 전 `python3 -m unittest discover -s tests -v` | 기존 4개 통과 | 4/4 통과 |
| 최종 합성 단위·CLI | `python3 -m unittest discover -s tests -v` | 분류·오분류 방지·연쇄·독립 장애·복구·재발·역전·재처리 | 7/7 통과. `tests/test_incident_builder.py` |
| 대표 CLI 재생 | 아래 명령의 새 임시 경로 | 1차 사건 증거 8건·복구 이력 3건, 완전 복구 뒤 새 사건 1건. 재시작·커서 되감기에서 바이트 동일 | 통과. `data/validation/2026-11-18/synthetic/` |
| 실제 수신 파일 재생 | 아래 두 번째 명령을 같은 복사본과 상태 경로로 2회 실행 | 원본을 건드리지 않고 관리 Down과 수동 EEM에서 장애 0건, 2회차 신규 0 | 통과. 25건(등록 장비 IP 16), 오류 0, 미분류 집계 13그룹, 분류 이벤트 1건, 사건 0건. `data/validation/2026-11-18/pnet-replay/` |
| 정규 서비스 | `systemctl start network-nms-incident.service`, `journalctl -u network-nms-incident.service` | 기존 단위에서 실행·중복 없음 | 09:14 KST 수정 중 구문 오류 1회. 수정 후 09:15 정규 실행 25건 적재, 09:15:52 수동 실행 신규 0건 및 종료 0. 사건 0건 |
| PNET 실시간 장애·원복 | 아래 장비 시험 절차 | CLI → 원문 → JSONL → 사건이 동일한 링크·Neighbor와 시각을 증명 | 미실행. 실습 포트·VRF·인접 관계와 사용자 조작 필요 |
| 같은 시간 SNMP·Grafana 비교 | 실시간 시험 창에서 상태 시계열과 로그 비교 | 포트 상태 및 로그 도착 확인 | 미실행. 30초 SNMP 샘플 사이에 복구되면 상태 미관측으로 기록 |

```bash
python3 - <<'PY'
import runpy
import tempfile
from pathlib import Path
m = runpy.run_path("tests/test_incident_builder.py")
path = Path(tempfile.mkdtemp(prefix="nms-synthetic-"))
m["IncidentBuilderTest"]().assert_lifecycle_cli(path)
print(path)
PY

NMS_REPLAY_DIR=$(mktemp -d)
cp /var/log/remote/network-events.jsonl "$NMS_REPLAY_DIR/input.jsonl"
python3 scripts/incident_builder.py --input "$NMS_REPLAY_DIR/input.jsonl" --output "$NMS_REPLAY_DIR/result.jsonl"
python3 scripts/incident_builder.py --input "$NMS_REPLAY_DIR/input.jsonl" --output "$NMS_REPLAY_DIR/result.jsonl"
```

기존 기록의 24건은 당시 결과다. 이번 재생에서 장비 UTC 시각을 가진 16건의 **수신−발생 시각 차이**는 1.125~183.929초였다. 과거 로그 지연·시각 차이·초 단위 정밀도를 포함하므로 전송망 지연으로 해석할 수 없다. 실제 사건이 없어 장비→사건 생성 지연은 미측정이다. 새 사건에는 최초 관련 레코드를 적재한 UTC `created_at`이 있으므로 실시간 시험 때 장비→수신, 수신→사건 적재, 장비→사건 적재를 따로 산출한다. 기존 문서의 15초와 논의한 30초/최대 60초는 최초 관련 근거 수집 창 후보이며 자동 대기나 성능 목표로 적용하지 않았다. 현재 정규 실행은 1분 주기다.

## 다음 PNET 시험 — 관리망과 독립된 링크 단절 1회

1. 대상 포트는 **Ethernet1/1의 수집 경로와 mgmt0, 관리 접속·기본 경로를 제외한** 실습 링크다. 양단 콘솔을 유지하고 시험 포트·VRF·OSPF 프로세스·Neighbor를 `show interface <포트>`, `show ip ospf neighbors vrf <VRF>`, `show logging server`, `show clock`으로 확인한다. 대표 사례는 해당 L2 세그먼트에 실제 인접 관계 두 개가 있을 때 진행한다. 한 개만 확인되면 한 개 결과를 기록한다. 해당 매핑을 정상 상태에서 확인해 CSV에 출처와 함께 추가한다.
2. 사용자 조작으로 실습 링크의 **상대 장비** 콘솔에서 `configure terminal` → `interface <상대 실습 포트>` → `shutdown` → `end`를 실행한다. 이 조작이 PNET에서 관측 측 링크 신호를 내리는지는 가상 링크 동작에 따라 다르다. 로컬 shutdown의 Admin Down은 물리 장애로 분류하지 않는다. 상대 shutdown으로 carrier가 내려가지 않으면 콘솔을 유지한 상태에서 해당 실습 링크만 PNET에서 분리/재연결하는 시험으로 전환한다.
3. 관측 장비에서 `show interface <관측 실습 포트>`, `show ip ospf neighbors vrf <VRF>`, `show logging last 50`을 캡처한다. SNMP 상태 변화 확인을 원하면 30초 조회 주기와 OSPF 감지 시간을 고려해 필요한 시험 구간을 유지한다. 원복은 상대 포트 `no shutdown` 또는 분리한 실습 링크 재연결이고, 다시 같은 출력으로 Up 및 Neighbor 복귀를 확인한다.
4. 서버에서 같은 시간대의 `/var/log/remote/network.log`, 구조화 JSONL, `data/incidents/incident-snapshot.jsonl`을 대조한다. Grafana Explore에서 `{job="syslog",device="n9k-1"}`의 메시지 코드와 InfluxDB `snmp_interface`의 해당 `ifName` 및 `ifOperStatus`를 확인한다. CLI에서 사용한 정확한 포트·시각과 사건 ID를 기록한다. 가상 링크 특성상 링크 실패 로그 없이 Neighbor Down만 수집되면 그 결과를 별도 기록한다.

이 검증에서 확보한 새 패턴은 원문과 정상 복귀 조건을 먼저 확정한 뒤 분류표에 추가한다. AI·Discord 연결과 운영망 적용은 후속 검증이다.
