# 작업 기록

실제로 수행한 결과만 적는다. 계획은 `README.md`의 다음 단계에 둔다.

## 2026-11-17 (Asia/Seoul)

| 단계 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| 환경 확인 | `rsyslog-1` Ubuntu 24.04, 8 CPU, RAM 31GiB, 루트 여유 23GiB. `ens35`는 현재 `192.168.0.12/24`. NTP 동기화 정상 | `hostname`, `ip -brief address`, `timedatectl`, `df -hT` | 완료 |
| 기존 서비스 | rsyslog UDP 514·5514 사용. Docker 29.1.3, Compose 2.40.3 실행 중, 기존 컨테이너 없음. UFW 비활성 | `ss -lntup`, `docker compose ls`, `ufw status` | 완료 |
| 기존 규칙 | UDP 514는 `network.log`, UDP 5514는 `virtualization.log`에 저장. 기존 rsyslog 문법 검사 통과 | `/etc/rsyslog.d/10-remote.conf`, `rsyslogd -N1` | 완료 |
| 프로젝트 파일 | `/root/Network_NMS`에 Compose, Alloy, Loki, Grafana, rsyslog 후보 설정 생성. `.env` 암호 생성, Git 제외 | `docker compose config --quiet` 통과 | 완료 |
| 이미지와 서비스 | Loki `3.7.0`, Alloy `v1.22.0`, Grafana `13.2.1` 이미지를 받아 Compose로 실행. Loki 3100은 내부 전용, Alloy 1514는 loopback, Grafana 3000은 `192.168.0.12`에 게시 | `docker compose ps`, Grafana `/api/health` 200 | 완료 |
| rsyslog 적용 | 기존 파일을 `backups/10-remote.conf.pre-network-nms-2026-11-17`에 보존. UDP 514의 기존 파일 기록을 유지하고 JSONL 파일 및 TCP 1514 전달 추가. UDP 5514 규칙 유지 | `rsyslogd -N1` 통과, 서비스 `active` | 완료 |
| 서버 시험 로그 | UDP 514로 보낸 A7·A8 두 건이 원본 파일, 유효한 JSONL, Loki, Grafana Loki 데이터 소스에서 각각 조회됨 | `scripts/verify_grafana.py` 각 1건, JSONL 파싱 각 1건 | 서버 자체 시험 성공 |
| 영속성 | 컨테이너 세 개를 강제 재생성한 후에도 A7·A8과 Grafana Loki 데이터 소스 조회 성공 | `docker compose up -d --force-recreate`, 검증 스크립트 각 1건 | 완료 |
| 재생성 후 신규 입력 | 재생성 뒤 보낸 A9가 Grafana에서 1건 조회됨 | `scripts/verify_grafana.py NMS_PATH_TEST_20261117_A9` | 서버 자체 시험 성공 |
| 현재 수집 주소 | 같은 서버에서 `192.168.0.12:514/UDP`로 보낸 A10이 Grafana에서 1건 조회됨. `source_ip`와 임시 `device`는 `192.168.0.12` | `scripts/verify_grafana.py NMS_PATH_TEST_20261117_A10` | 서버 자체 시험 성공 |
| 디스크 | 이미지 설치 후 루트 파일시스템 여유 약 20GiB | `df -hT /` | 확인 |

위 표의 `192.168.0.12`는 주소 변경 전 당시의 실제 결과다.

### 주소 변경 및 재검증

| 변경 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| Grafana 주소 | `.env`의 바인딩 IP를 `192.168.0.8`로 변경하고 Grafana 컨테이너만 재생성. 이전 A10 로그가 새 주소의 데이터 소스에서 조회됨 | `ss -lntup`, `docker compose ps grafana`, `scripts/verify_grafana.py NMS_PATH_TEST_20261117_A10` | 완료 |
| 수집 주소 | `ens35` NetworkManager 프로필을 DHCP에서 `192.168.255.254/24`, 게이트웨이 없음으로 변경하고 `nmcli device reapply ens35` 성공. 기존 프로필은 `backups/ens35-netplan-pre-192.168.255.254-2026-11-17.yaml`에 보존 | `ip -brief address`, `ip -4 route`, `nmcli device show ens35` | 완료 |
| 접속 경로 | `ens33`의 `192.168.0.8/24`와 기본 경로 `192.168.0.1` 유지. Grafana `/api/health` 200, NTP 동기화 정상 | `ip route get 192.168.0.23 from 192.168.0.8`, `timedatectl`, HTTP 확인 | 완료 |
| 새 주소 서버 시험 | 같은 서버에서 `192.168.255.254:514/UDP`로 보낸 B1이 JSONL과 Grafana 데이터 소스에서 각 1건 조회됨 | `scripts/verify_grafana.py NMS_MGMT_IP_TEST_20261117_B1` | 서버 자체 시험 성공 |

가상화 로그의 Loki 연결은 아직 수행하지 않았다. SNMP·NetFlow 정보는 미정이다. `inventory.csv`의 loopback 행은 서버 시험 전용이다. Loki 보존 기간과 파일 순환 정책은 미정이다.

### PNET NX-OS 로그 미수신 조사

| 확인 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| Ubuntu 방화벽 | UFW `inactive`; iptables `INPUT ACCEPT`, nftables에 호스트 UDP 514 입력 차단 규칙 없음. 방화벽 설정은 변경하지 않음 | `ufw status verbose`, `iptables -S`, `nft list ruleset` | 차단 근거 없음 |
| 수신 대기 | rsyslog가 `0.0.0.0:514/UDP`와 `[::]:514/UDP`에서 수신 대기 | `ss -lunp` | 정상 |
| 패킷 관측 | `ens35`에서 25초 동안 ICMP 또는 목적지 UDP 514 패킷 0건 | `tcpdump -ni ens35 -c 12 'icmp or udp dst port 514'` | 외부 패킷 미관측 |
| NX-OS 설정 정보 | 사용자가 `mgmt0 192.168.255.1/24`, VRF `management`, `show logging server`: `Logging server: disabled` 제공 | 사용자 장비 출력 | 원격 Syslog 미설정 확인 |
| 장비 식별 준비 | `inventory.csv`에 예상 송신 IP `192.168.255.1` → `n9k-1` 추가, Alloy에 `device=n9k-1`, `environment=virtual` 매핑 적용. 직접 합성 RFC 5424 메시지 B2가 Grafana에서 해당 라벨로 1건 조회됨 | Alloy `validate` 통과, `scripts/verify_grafana.py NMS_NXOS_MAP_TEST_20261117_B2` | 합성 매핑 시험 성공 |

이 단계에서는 NX-OS 장비 로그가 아직 수신되지 않았다. 이후 검증 결과는 아래 표와 `TROUBLESHOOTING.md`의 TS-004에 기록한다.

### NX-OS 원격 로깅 활성화 후 통신 조사

| 확인 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| NX-OS 원격 로깅 | 사용자가 `logging server 192.168.255.254 6 use-vrf management` 적용. `show logging server`에 enabled, severity information, VRF management, port 514 표시 | 사용자 장비 출력 | 장비 설정 확인 |
| ARP | 서버가 `192.168.255.1`에 브로드캐스트 ARP 요청 시 `50:15:66:02:8c:00`에서 응답 수신. NX-OS ARP 표에도 서버 `192.168.255.254` → `0050.56b7.83ff` 등록 | 양쪽 ARP 결과, `tcpdump -ni ens35 -e` | 양방향 ARP 확인 |
| ICMP | NX-OS의 echo request 5건이 서버 `ens35`에 도착하고 서버 echo reply 5건이 나가는 것을 캡처. NX-OS는 5건 모두 timeout으로 보고. 서버에서 NX-OS로 보낸 echo request도 응답 없음 | 서버 tcpdump와 사용자 ping 출력 | 실패 위치 미확정 |
| 초기 Syslog 관측 | 첫 조사 시점에는 서버 `network.log`에 10:06 KST 이후 새 로그가 없었음 | 당시 파일 수정 시각과 내용 | 이후 실제 로그 수신 |
| NX-OS 측 캡처 | 서버에서 NX-OS로 ping 5건을 보냈으나 사용자 `ethanalyzer local interface mgmt display-filter icmp`에는 패킷이 표시되지 않음. 서버에서도 5건 모두 응답 없음 | 사용자 NX-OS 캡처 출력, 서버 `ping -I ens35` | 서버→NX-OS 유니캐스트 전달 경로 조사 필요 |
| 추가 UDP 캡처 | 서버 `ens35`에서 NX-OS 출발 UDP 514를 55초간 관측했으나 0건. 같은 기간 NX-OS 시험 이벤트 발생 여부는 확인되지 않음 | 당시 `tcpdump -ni ens35 'udp dst port 514 and src host 192.168.255.1'` | 당시 미관측; 이후 파일·Grafana에서 수신 확인 |

### 실제 NX-OS 로그 수신 및 시각 분리

| 확인 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| 장비 이벤트 | 사용자가 `end` → `configure terminal` → `end`를 수행. NX-OS `show logging last 10`에 2026 Nov 17 02:15:51 장비 로그 표시 | 사용자 장비 출력 | 장비 발생 확인 |
| rsyslog 원본 | `192.168.255.1`에서 온 `%VSHD-5-VSHD_SYSLOG_CONFIG_I` 한 건이 11:15:57 KST에 `/var/log/remote/network.log`와 JSONL에 기록됨. 원문에 `2026 Nov 17 02:15:51 UTC` 포함 | 두 파일의 실제 레코드 | **실제 장비 수신 성공** |
| Grafana | Grafana의 Loki 데이터 소스 조회에서 `device=n9k-1`, `source_ip=192.168.255.1`인 같은 로그 확인 | `scripts/verify_grafana.py VSHD_SYSLOG_CONFIG_I`의 해당 스트림 | **실제 장비 경로 성공** |
| 장비 시각 필드 | 기존 실제 수신분의 `event_time`은 서버 수신 시각으로 해석됨. NX-OS 원문의 장비 시각을 새 JSONL 필드 `device_time_text`로 추출하도록 rsyslog 설정 변경 | `rsyslogd -N1` 통과, 서비스 active | 설정 완료; 신규 실제 로그 검증 대기 |
| 시각 필드 서버 시험 | loopback으로 보낸 NX-OS 형식의 C1이 JSONL에서 `device_time_text=2026 Nov 17 02:15:51 UTC`, 별도 `received_at`으로 기록되고 Grafana에서 조회됨 | `NMS_NXOS_TIME_TEST_20261117_C1`, `scripts/verify_grafana.py` 1건 | **서버 자체 시험 성공** |

실제 장비 로그는 설정 변경 전에 도착했으므로 그 JSONL 레코드에는 `device_time_text`가 없다. 원문과 Loki 본문에 장비 시각은 보존돼 있다. NX-OS 시각 필드 변경 전 설정은 `backups/10-remote.conf.pre-device-time-2026-11-17`에 보존했다. UFW는 계속 inactive이며 방화벽 설정은 변경하지 않았다. ping 실패는 남아 있지만 UDP Syslog 한 방향 수신은 성공했다. ESXi·가상화 플랫폼 설정은 변경하지 않았다.

### SNMP 수집 경로 구축

| 확인 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| 자원·포트 | 루트 여유 약 20GiB, 가용 RAM 약 28GiB. UDP 161과 TCP 8086의 기존 수신 서비스 없음 | `df -hT /`, `free -h`, `ss -lunp` | 설치 전 확인 |
| 설정 | InfluxDB OSS `2.7.12`, Telegraf `1.40.3` 고정. Telegraf는 SNMPv3 `noAuthNoPriv`, 사용자 `nms-monitor`, NX-OS `192.168.255.1:161/UDP` 조회 설정. `.env`에 로컬 암호·토큰 생성 | `docker compose config --quiet`, Telegraf 설정 로드 | 설정 완료 |
| InfluxDB | `network-snmp` 버킷 생성, `127.0.0.1:8086/health` 200, API 버킷 조회 200 | InfluxDB API | 완료 |
| Grafana | InfluxDB Flux 데이터 소스 `network-influxdb` 추가. 데이터 소스 health 200, `datasource is working. 3 buckets found`. 기존 Loki 데이터 소스도 유지 | Grafana API | 완료 |
| 서버 내부 지표 | Telegraf `inputs.internal` 지표가 InfluxDB에 기록됨. Grafana `/api/ds/query`로 `internal_agent` 7개 프레임, 총 7개 행 조회 | InfluxDB Flux API, Grafana query API | **서버 내부 경로 성공** |
| InfluxDB 영속성 | InfluxDB 컨테이너 강제 재생성 후 기존 `network-snmp` 버킷과 재생성 전 수집 지표가 그대로 조회됨 | `docker compose up -d --force-recreate --no-deps influxdb`, Flux API | 완료 |
| 실제 SNMP | Telegraf `sysUpTime` 조회가 timeout. `ens35`에서 `192.168.255.254 → 192.168.255.1:161/UDP` 요청 2건, 응답 0건 캡처 | Telegraf 로그, `tcpdump -ni ens35` | **실제 장비 수집 미검증** |

SNMP 사용자 설정의 NX-OS 적용 여부를 사용자에게 확인 요청했다. 현재 결과는 Telegraf→InfluxDB→Grafana 경로의 서버 내부 검증과 장비 SNMP 수집 실패를 구분한다. InfluxDB 8086은 호스트 loopback에만 게시하고 Grafana는 Compose 내부 네트워크로 접속한다.

### NX-OS SNMPv3 사용자 적용 후 재검증

| 확인 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| NX-OS 사용자 | 사용자가 `snmp-server user nms-monitor` 적용. `show snmp user`에 `Auth no`, `Priv no`, `network-operator`로 표시 | 사용자 장비 출력 | 설정 확인 |
| NX-OS 수신 카운터 | 사용자가 보낸 `show snmp`에는 `0 SNMP packets input`, `SNMP protocol: Enabled` 표시 | 사용자 장비 출력 | 요청 수신 미확인 |
| 서버 전송 | `ens35`에서 약 1분간 SNMPv3 discovery 요청 5건이 서버 MAC `00:50:56:b7:83:ff`에서 NX-OS MAC `50:15:66:02:8c:00`으로 전송되는 것을 확인. 같은 캡처에 응답 없음 | `tcpdump -nne -i ens35 'host 192.168.255.1 and udp port 161'` | 요청 송신 확인, 응답 미관측 |
| 지표 | Telegraf timeout 지속, InfluxDB `snmp_system` 행 0건 | Telegraf 로그, Flux 조회 | **실제 장비 SNMP 수집 미완료** |

NX-OS `ethanalyzer`에서 UDP 161 요청 수신 여부를 사용자에게 확인 요청했다. InfluxDB 재생성 직후 Telegraf 출력에 일시적인 connection reset이 1건 기록됐으나 이후 InfluxDB API와 Grafana 데이터 소스 조회는 정상이다. ping 실패와 동일한 전달 경로가 원인일 가능성은 있으나 장비 측 패킷 캡처로 확인하기 전에는 단정하지 않는다.

### NX-OS Ethernet1/1 경로 시험

| 확인 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| 장비 설정 | 사용자가 `interface e1/1`, `no switchport`, `ip address 192.168.255.1/24`, `no shutdown` 적용. 기존 mgmt0에도 `192.168.255.1/24`가 설정돼 있음 | 사용자 NX-OS 설정 출력과 기존 mgmt0 출력 | 중복 IP 정리 필요 |
| 서버 ARP | 기존 `50:15:66:02:8c:00` 대신 새 `50:02:8c:00:1b:08` MAC이 `192.168.255.1`에 응답. 새 MAC에서 서버로 ICMP 요청이 들어오고 서버의 응답이 나가는 것을 캡처 | `ip neigh`, `tcpdump -nne -i ens35` | 새 경로의 장비→서버 통신 확인 |
| 서버→장비 | 서버 ICMP 요청과 SNMPv3 discovery 요청이 새 MAC으로 나가나 응답이 없음. Telegraf `sysUpTime` timeout 지속, InfluxDB SNMP 지표 0건 | `ping -I ens35`, Telegraf `--test`, tcpdump, Flux 조회 | 실제 SNMP 미완료 |

NX-OS `Ethernet1/1`의 링크 상태·VRF와 PNET Cloud 연결, 새 포트에 사용할 별도 미사용 관리 IP를 사용자에게 확인 요청했다. 서버 `192.168.255.254`는 변경하지 않았다. 기존 Syslog 수신 경로도 변경하지 않았다.

### Ethernet1/1 별도 주소로 SNMP 재시험

| 확인 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| 장비 포트 | 사용자 `show interface ethernet1/1 status`에서 `connected routed`, `show ip interface brief vrf default`에서 `192.168.255.2 protocol-up/link-up/admin-up` 확인 | 사용자 장비 출력 | 확인 |
| 서버 ARP·ping | 서버에서 `.2`가 새 MAC `50:02:8c:00:1b:08`에 매핑됐으나 일반 ping 3건은 응답 없음 | `ip neigh`, `ping -I ens35` | 일반 유니캐스트 실패 |
| Telegraf 대상 | `config/telegraf/telegraf.conf` 조회 대상 `.1` → `.2` 변경 후 컨테이너 재생성. 시험에서 UDP 161 discovery 요청 2건이 새 MAC으로 송신됐지만 응답 0건, `sysUpTime` timeout | `docker compose config --quiet`, `--force-recreate telegraf`, Telegraf `--test`, tcpdump | 실제 장비 지표 미수집 |
| 전달 경로 진단 | 서버의 `.2` 이웃 MAC을 시험 중 브로드캐스트로 설정했을 때 ICMP 2/2 응답. 즉시 이웃 항목을 삭제. 같은 방식의 일회성 Telegraf 시험은 SNMP timeout | Python `ip neigh replace`·`ping`·`ip neigh del`, Telegraf `--test` | 유니캐스트 전달 문제 근거 강화; SNMP 원인 추가 확인 필요 |

현재 Telegraf는 `.2`를 정상적인 ARP/유니캐스트 경로로 조회한다. 시험용 브로드캐스트 이웃 항목은 남기지 않았다. 사용자에게 변경 후 NX-OS `show snmp` 수신 카운터와 `.254` ping 결과를 요청했다. Syslog는 기존 mgmt0 `.1` 경로를 유지한다.

### 포트그룹 변경 후 경로 복구 및 SNMP 방식 수정

| 확인 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| ICMP | 사용자가 포트그룹을 변경했다고 알림. 서버에서 `192.168.255.2`로 ping 3/3 성공 | `ping -I ens35` | 양방향 ICMP 성공 |
| SNMPv3 패킷 | 서버 discovery 요청에 NX-OS가 엔진 ID Report 응답. 이어 `nms-monitor` 사용자의 `sysUpTime` GET 요청에는 응답이 없고 Telegraf timeout | `tcpdump -nne -i ens35`, Telegraf `--test` | 네트워크 경로 복구; 실제 지표 없음 |
| 호환성 원인 | Cisco NX-OS 공식 문서에서 SNMPv3 `noAuthNoPriv` 미지원 확인. 초기 방식 안내가 잘못됐음을 사용자에게 정정 | [Cisco SNMP 문서](https://www.cisco.com/c/en/us/td/docs/switches/datacenter/nexus9000/sw/106x/config-guides/sys-mgmt/cisco-nexus-9000-series-nx-os-system-management-configuration-guide-release-106x/m-configuring-snmp.html) | 원인 확인 |
| 방식 전환 | 사용자가 SNMPv2c 선택. 로컬 `.env`에 읽기 전용 community 생성, Telegraf v2c 설정 및 재생성. NX-OS에는 아직 community 적용 확인 전 | `docker compose config --quiet`, Telegraf 설정 로드 | 서버 준비 완료; 장비 적용 대기 |
| 기존 Syslog 보존 | Grafana Loki에서 조회 범위를 6시간으로 넓혀 실제 NX-OS 로그 2건 조회 | Grafana Loki 데이터 소스 API | 확인 |

SNMP community 원문은 작업 기록에 남기지 않는다. 실제 SNMP 수집 성공은 장비 설정 후 InfluxDB `snmp_system`과 Grafana 조회로 별도 기록한다.

### 실제 NX-OS SNMP 수집 성공

| 확인 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| NX-OS 설정 | 사용자가 SNMPv2c 읽기 전용 community 적용 완료를 알림 | 사용자 응답 | 장비 적용 확인 |
| Telegraf 직접 조회 | `snmp_system`에서 `source=192.168.255.2`, `device=n9k-1`, `sysName=n9k-1`, `sysUpTime=1103736` 확인 | `docker compose run --rm --no-deps telegraf --test --config /etc/telegraf/telegraf.conf` | **실제 장비 SNMP 조회 성공** |
| InfluxDB 저장 | `network-snmp` 버킷에 실제 `snmp_system`의 `sysUpTime=1102803` 기록 확인, 시각 2026-11-17 04:49:30 UTC | InfluxDB Flux API | **실제 장비 지표 저장 성공** |
| Grafana 조회 | Grafana InfluxDB 데이터 소스 쿼리 HTTP 200, `snmp_system` 1프레임·1행, 값 `1102803` 확인 | Grafana `/api/ds/query` | **실제 장비 지표 화면 경로 성공** |

초기 SNMPv3 `noAuthNoPriv` 설정은 Cisco NX-OS 미지원으로 실패했다. 사용자 선택에 따라 SNMPv2c로 전환해 성공했다. Syslog 경로는 mgmt0 `.1`을 유지한다. 인터페이스 카운터와 NetFlow는 아직 구현·검증하지 않았다.

### SNMP 인터페이스 상태·카운터 수집

| 확인 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| IF-MIB 설정 | Telegraf `snmp_interface` 표에 `ifName`, `ifAdminStatus`, `ifOperStatus`, `ifHCInOctets`, `ifHCOutOctets` 숫자 OID 추가. 전체 표 대신 지정 열만 조회 | Telegraf SNMP 플러그인 설정, `docker compose config --quiet` | 설정 완료 |
| 직접 조회 | Telegraf `--test`에서 Ethernet1/1 `ifAdminStatus=1`, `ifOperStatus=1`, `index=436207616`과 원시 64비트 카운터 수신 | 시험 출력 | **실제 장비 SNMP 조회 성공** |
| InfluxDB | `network-snmp` 버킷에 Ethernet1/1의 네 필드가 `snmp_interface`로 저장됨. 2026-11-17 06:28:01 UTC의 관리·운영 상태는 각각 `1` | InfluxDB Flux API | **실제 장비 저장 성공** |
| Grafana | InfluxDB 데이터 소스 쿼리 HTTP 200, Ethernet1/1 네 필드가 각각 프레임으로 조회됨. 상태 필드 둘 다 `1` | Grafana `/api/ds/query` | **실제 장비 화면 경로 성공** |
| 카운터 신뢰도 | 64비트 바이트 카운터가 `2433816232722432` 및 `1150303911018496`처럼 비정상적으로 크고 하위 32비트가 0. 임시 32비트 OID 시험은 입출력 모두 0. 장비 CLI 값은 사용자에게 요청 | Telegraf `--test`, 수치 분해 | **속도·사용률 검증 대기** |

추가로 InfluxDB의 연속된 Ethernet1/1 `ifHCInOctets` 원시값 두 개는 `2573230871150592 → 2596647032848384`였고 하위 32비트는 모두 0, 상위 32비트는 `599127 → 604579`였다. 상위 32비트가 실제 바이트 수처럼 증가한다는 것은 추정이며 장비 CLI 대조 전에는 보정하지 않는다. 임시 32비트 카운터 필드는 시험 뒤 설정에서 제거했다. 현재 실행 중인 수집은 64비트 원시 값과 상태만 저장한다. 수치 검증 전까지 원시 값을 트래픽 속도로 변환하지 않는다. NetFlow는 아직 구축하지 않았다.

### Ethernet1/1 카운터 대조 및 Grafana 패널

| 확인 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| 장비 CLI 대조 | 사용자 NX-OS `show interface ethernet1/1 counters`에서 `InOctets=631044`, `OutOctets=415825` 확인. 가까운 다음 SNMP 표본의 원시값은 `2711344134488064`와 `1785954775859200`; 상위 32비트는 각각 `631284`, `415825` | 사용자 CLI 출력, InfluxDB Flux 조회 | **원시값이 CLI의 2^32배인 패턴 확인** |
| 속도 계산 | n9k-1 Ethernet1/1의 원시값만 `2^32`로 나눠 `derivative(unit: 1s)`와 8배로 bps 계산. InfluxDB Flux API에서 RX·TX 데이터 각 13행 조회 | Flux 쿼리 | **보정 쿼리 검증** |
| Grafana 대시보드 | `Network NMS` 폴더에 UID `nms-n9k1-e11`의 운영 상태·RX/TX 패널 프로비저닝. Grafana API에서 대시보드 HTTP 200, 상태 패널 1행, 속도 패널 2프레임·32행 조회 | `/api/dashboards/uid/nms-n9k1-e11`, `/api/ds/query` | **실제 지표 화면 검증** |

원시 SNMP 카운터는 수정하지 않았고 보정은 PNET `n9k-1` Ethernet1/1 대시보드 쿼리에만 적용했다. 값이 2^32배로 반환되는 장비 내부 원인은 확인되지 않았다. 다른 장비에 이 공식을 일반화하지 않는다. NetFlow는 아직 구축하지 않았다.

### NetFlow v9 서버 수집 경로 시험

| 확인 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| 장비 기능 조사 | 사용자 제공 `n9k-1`은 C9300v/NX-OS 10.5(2). `show feature | include netflow` 출력이 없고 `show flow exporter`는 잘못된 명령으로 표시됨. Cisco 가상 장비 지원 기능 목록에 NetFlow가 없음 | 사용자 CLI 출력, Cisco 10.5 Nexus 9000v 안내 | **이 장비의 실제 NetFlow 미검증** |
| 서버 수집기 | `telegraf-netflow`가 `192.168.255.254:2055/UDP`에서 대기. `network-flow` 버킷은 SNMP와 분리 | `docker compose ps`, `ss -lunp` | 서버 준비 완료 |
| 보존 기간 | `network-flow`의 InfluxDB OSS 2.x 버킷 보존 기간을 무제한에서 604800초(7일)로 변경 | `/api/v2/buckets/{id}` 조회 결과 | 완료 |
| 첫 시험 오류 | 동시에 전송한 서로 다른 시험 레코드 2건 중 InfluxDB에 마지막 500바이트 레코드만 조회됨. 동일 시각·태그의 시계열 필드가 덮임 | 시험 NetFlow v9 전송, InfluxDB Flux 조회 | TS-007 참조 |
| 수정 후 시험 | Telegraf converter로 흐름 5개 항목을 InfluxDB 태그로 변환하고 재생성. **수신 대기 확인 후** loopback에서 NetFlow v9 템플릿과 레코드 2건 전송. InfluxDB에서 `198.51.100.10 → 203.0.113.20`, 1000바이트와 `198.51.100.11 → 203.0.113.21`, 500바이트를 각각 조회 | `scripts/send_netflow_v9_test.py`, InfluxDB Flux 결과 2행 | **서버 자체 시험 성공** |
| Grafana 조회 | Grafana InfluxDB 데이터 소스 API HTTP 200, 수정 후 시험 레코드 1000바이트·500바이트를 각각 조회 | `/api/ds/query` 결과 | **서버 자체 시험 성공** |

실제 네트워크 장비의 NetFlow 패킷·InfluxDB 저장·Grafana 조회는 아직 확인되지 않았다. 지원 exporter의 모델·버전·송신 IP가 필요하다.

### 두 번째 PNET NX-OS 후보 확인

사용자가 별도 `switch` 장비의 `show version`을 제공했다. 이 장비도 Nexus 9000v **C9300v**이며 NX-OS는 **9.3(8)**이다. `show feature | include netflow` 출력은 없었다. [Cisco Nexus 9000v 9.3(x) 안내](https://www.cisco.com/c/en/us/td/docs/switches/datacenter/nexus9000/sw/93x/nx-osv/configuration/guide/b-cisco-nexus-9000v-guide-93x/m_cisco_nexus_9000v_9x.html)는 지원 목록에 없는 기능을 미지원으로 취급하도록 안내하고, 목록에 NetFlow가 없다. [Cisco 9.3(x) 플랫폼별 NetFlow 지원 목록](https://www.cisco.com/c/en/us/td/docs/switches/datacenter/nexus9000/sw/93x/system-management/b-cisco-nexus-9000-series-nx-os-system-management-configuration-guide-93x/b-cisco-nexus-9000-series-nx-os-system-management-configuration-guide-93x_chapter_0100011.html)에도 C9300v가 없다. **두 번째 후보도 실제 NetFlow 송신 성공으로 기록하지 않는다.**

### 초기 범위 조정 및 NetFlow 비활성화

| 확인·변경 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| 기존 실행 경로 | 변경 전 `telegraf-netflow`가 실행 중이고 `192.168.255.254:2055/UDP`에서 수신. 기본 Compose 서비스 목록에도 포함 | `docker compose ps`, `ss -lunp`, `docker compose config --services` | 확인 |
| Grafana 패널 | 프로비저닝된 대시보드는 SNMP Ethernet1/1 상태·속도 패널만 포함. Grafana API에서 `netflow`·`flow` 대시보드 검색 결과 없음 | 대시보드 JSON, `/api/search` | NetFlow 0 표시 없음 |
| NetFlow 실행 중지 | `telegraf-netflow`에 `future-netflow` 프로필을 추가하고 컨테이너 중지·제거. 기본 `docker compose config --services`에서 제외 | Compose 설정 검사, `docker compose stop`·`rm` | 완료 |
| 저장 데이터 보존 | `network-flow` 버킷의 시험 `in_bytes` 데이터가 변경 전후 유지됨. 7일 자동 만료를 막기 위해 보존 기간을 0초(무제한)로 변경. 버킷과 데이터는 삭제하지 않음 | InfluxDB OSS 2.x API `/api/v2/buckets`, Flux 조회 | 완료 |
| 유지 범위 | rsyslog·Alloy·Loki·Grafana·InfluxDB·SNMP Telegraf의 실행 구성을 변경하지 않음. NetFlow 설정과 시험 스크립트는 보존 | Compose 설정 비교, 파일 확인 | 완료 |

현재 Syslog·SNMP·Grafana는 실제 장비 수집이 확인된 범위다. EEM, Python 사건 통합, AI, Discord는 아직 구현되지 않았다. 인터페이스 전체 RX/TX는 SNMP 카운터로 계산하며 IP·포트·서비스별 통신 분석은 현재 미지원이다. 코어–서버실 SPAN 분석과 softflowd·NetFlow는 후속 확장으로만 기록한다.

추가 검증에서 Flux CSV의 반복 헤더를 제외하고 `netflow` 측정값만 세면 시험 `in_bytes` 데이터는 **3행**이었다(초기 시험 500바이트 1행, 수정 후 1000·500바이트 각 1행). 처음 확인 스크립트의 4행 출력에는 반복 헤더 1행이 포함되어 있었으므로 이를 실제 데이터 수로 사용하지 않는다.

### NX-OS EEM 준비와 Ubuntu NTP 서버

| 확인·변경 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| NX-OS EEM | 사용자 `n9k-1` 출력: `evmed` disabled, `show running-config eem`에 사용자 정책 없음 | 사용자 CLI 출력 | EEM 시험 전 |
| NX-OS 시간 | `show clock`에 UTC 시각과 `No NTP peer/server configured` 경고 | 사용자 CLI 출력 | 장비 동기화 미확인 |
| 로그 경로 | 장비 `show logging server`: `192.168.255.254`, VRF default, UDP 514, No errors found. Ubuntu rsyslog UDP 514 수신 대기 | 사용자 CLI 출력, `ss -lunp` | 준비 확인 |
| Ubuntu 기존 시간 | Ubuntu 24.04 `systemd-timesyncd`가 외부 `ntp.ubuntu.com` 계열 소스에 동기화. UDP 123 서버 없음 | `timedatectl timesync-status`, `ss -lunp` | 변경 전 확인 |
| 경로 | Ubuntu `ens35=192.168.255.254/24`, 기본 VRF 장비 주소 `.2` ping 2/2 성공. 기존 관리 VRF `.1` ping 0/2 및 ARP 실패 | `ip -br`, `ping`, `ip neigh` | NTP는 기본 VRF 경로 선택 |
| Chrony 설치 | Ubuntu 저장소 `chrony 4.5-1ubuntu4.2` 설치. 패키지 설치 과정에서 `systemd-timesyncd` 제거·Chrony 서비스 활성화 | `apt-get install -y chrony`, `systemctl is-active chrony` | 완료 |
| 관리망 NTP 제공 | 프로젝트 원본 `config/chrony/10-network-nms.conf`를 `/etc/chrony/conf.d/`에 설치. `bindaddress 192.168.255.254`, `allow 192.168.255.0/24` 설정 | `chronyd -p`, `ss -lunp`: `.254:123/UDP`, `chronyc accheck .2`: Access allowed | 완료 |
| 시간 응답 | Chrony 외부 동기화 `Leap status: Normal`, `NTPSynchronized=yes`. 로컬 `.254` NTP 질의에 48바이트 응답, mode 4, stratum 3, UTC 전송 시각 반환. 후속 burst 뒤 root dispersion 약 0.0002초 | `chronyc tracking`, Python NTP 질의, `chronyc sources -v` | **서버 자체 시험 성공** |

사용자가 NX-OS에 `ntp server 192.168.255.254 use-vrf default`를 적용했다. 직후 `show ntp peers`에는 서버가 configured로 보였지만 `show ntp status`는 `No session`이었다. 이어 서버 `ens35` 캡처에서 `.2 → .254:123` NTPv4 요청 2건과 `.254 → .2:123` 응답 2건을 확인했고, `chronyc clients -n`의 `.2` 수신 카운터는 5건·drop 0건까지 증가했다. **양방향 NTP 패킷 전달은 성공**, NX-OS 최종 동기화 상태는 장비 측 후속 출력으로 확인 대기다. EEM 정책·실제 EEM Syslog도 아직 적용·수신하지 않았다. 가상화 플랫폼 설정은 변경하지 않았다.

### NX-OS NTP 동기화 확인

사용자 후속 출력에서 `show ntp peer-status`는 `*192.168.255.254`(동기화 대상으로 선택), stratum `2`, poll `16`, reach `377`, VRF `default`를 표시했다. `show clock`은 `Time source is NTP`였다. Ubuntu `chronyc clients -n`은 `.2` 요청 27건, drop 0건을 기록했고 외부 소스에 동기화된 상태를 유지했다. **실제 장비 NTP 동기화 성공**으로 판정한다. `show ntp status`의 `Distribution : Disabled / No session`은 Cisco 문서상 NTP 설정의 CFS 배포 상태이므로 시간 동기화 실패를 뜻하지 않는다. [Cisco Nexus NTP 검증](https://www.cisco.com/c/en/us/support/docs/switches/nexus-9000-series-switches/221746-configure-network-time-protocol-on-nexus.html), [Cisco NTP 배포 상태 명령](https://www.cisco.com/en/US/docs/switches/datacenter/sw/5_x/nx-os/system_management/command/reference/sm_cmd_show.pdf)

### EEM 첫 앱렛 명령 거부

사용자가 NX-OS에서 `feature evmed`, `event manager applet NMS-EEM-TEST`, `event none`을 실행했다. `action 1.0 syslog priority notifications msg "NMS_EEM_TEST_20261117_C1"`은 네 번 모두 `% Invalid command`로 거부됐다. 이어 `event manager run NMS-EEM-TEST`는 출력 없이 끝났고 서버 원본 로그·구조화 이벤트 파일에서 C1 문구는 발견되지 않았다. **EEM Syslog 수신 성공 아님**. Cisco 10.5 문서는 `msg`를 영숫자 문자열로 설명하므로 밑줄이 원인일 가능성을 추정했고, 밑줄 없는 `NMSEEMTEST20261117C2`로 장비 재시험을 요청했다. [Cisco NX-OS EEM 명령 형식](https://www.cisco.com/c/en/us/td/docs/switches/datacenter/nexus9000/sw/105x/config-guides/sys-mgmt/cisco-nexus-9000-series-nx-os-system-management-configuration-guide-release-105x/m-configuring-eem-10x.html)

### 실제 NX-OS EEM 시험 로그 수집

사용자가 `action 1.0 syslog priority notifications msg NMSEEMTEST20261117C2`를 **따옴표 없이** 적용하고 `event manager run NMS-EEM-TEST`를 실행했다. 장비 `show logging last 20`에서 `2026 Nov 17 08:06:59`의 `%EEM_ACTION-5-NOTIF: NMSEEMTEST20261117C2`를 확인했다. 서버 `/var/log/remote/network.log`와 JSONL에서 송신 IP `192.168.255.2`, 원문 장비 시각 `08:07:00 UTC`, 수신 시각 `17:07:01 KST`, 중요도 `notice`로 각각 1건 확인했다. Grafana Loki 데이터 소스 API에서 C2 마커 1건을 조회했다. **실제 장비 EEM 수동 시험 → rsyslog → Alloy → Loki → Grafana 성공**. 장비 로그 시각과 서버 수신 시각의 약 2초 차이는 표시 정밀도와 전달 지연을 포함한다.

최초 C2 로그의 Loki `device` 라벨은 `192.168.255.2`였다. 장비 목록에 `.2`를 추가하고 Alloy 매핑을 `.1|.2 → n9k-1`로 변경했다. Alloy 검증과 컨테이너 재생성이 성공했으며 기존 C2 로그는 계속 조회된다. 새 라벨의 실제 장비 이벤트 검증은 재실행 결과 대기다. C1은 따옴표와 밑줄을 모두 포함했고 C2는 둘 다 제거했으므로 C1 오류의 단일 원인은 특정하지 않는다. 자동 장애 감지 EEM 정책·사건 통합은 아직 구현되지 않았다.

재생성 후 Alloy TCP 1514에 RFC 5424 **합성 시험 메시지** `NMSALLOYMAPTEST20261117D1`을 직접 보냈다. Grafana Loki 데이터 소스에서 1건 조회됐고 라벨은 `device=n9k-1`, `source_ip=192.168.255.2`였다. 이는 새 장비명 매핑의 서버 측 검증일 뿐 실제 장비의 두 번째 EEM 수신 증거는 아니다.

이후 실제 장비에서 C2 앱렛이 다시 실행됐다. 서버 원본 로그는 `17:12:08 KST`에 `%EEM_ACTION-5-NOTIF: NMSEEMTEST20261117C2 (message repeated 1 time)`을 추가로 기록했다. Grafana Loki 데이터 소스에서 C2가 총 2건 조회됐으며 두 번째 실제 로그의 라벨은 `device=n9k-1`, `source_ip=192.168.255.2`였다. **실제 장비의 새 매핑까지 검증 완료**.

### Incident Builder 첫 단계

| 확인·변경 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| 입력 점검 | 실제 JSONL 24건 중 Ethernet1/2의 `IF_DOWN_CFG_CHANGE`, `IF_DOWN_ADMIN_DOWN`, `IF_UP`과 EEM 수동 시험을 확인. OSPF 또는 `IF_DOWN_LINK_FAILURE` 실물 로그는 없음 | `/var/log/remote/network-events.jsonl` | 실제 장애 연계 검증 전 |
| 처리기 | `scripts/incident_builder.py` 구현. 장비명은 `inventory.csv`에서 확인, 같은 장비·인터페이스·120초 이내의 링크 실패와 OSPF Down만 연결. 관리·설정 Down은 제외, 결과는 원자적 스냅샷 갱신 | 코드 확인 | 구현 완료 |
| 관계 검증 | 합성 이벤트에서 링크 실패 1건과 해당 인터페이스의 OSPF Neighbor Down 2건이 한 사건으로 연결. 같은 시각의 다른 인터페이스·장비 Neighbor Down 2건은 별도 사건. `NBRSTATE`의 `DOWN,` 문장부호 수정 후 시험 통과 | `python3 -m unittest discover -s tests -v` | **합성 규칙 시험 성공** |
| 실제 데이터 | 실제 JSONL 24건을 처리한 결과 사건 0건. 설정 변경 Down을 링크 장애로 만들지 않음 | `python3 scripts/incident_builder.py`, 결과 파일 0바이트 | **실제 입력 처리 성공, 실제 장애 상관관계 미검증** |
| 실행 | 프로젝트의 systemd 서비스·타이머 원본을 `/etc/systemd/system/`에 설치. 1분 타이머 active, 일회 실행 `Result=success`, `ExecMainStatus=0` | `systemctl`, `journalctl` | 실행 완료 |
| 기본 수집 | rsyslog·Chrony active, Compose 기본 5개 서비스 정상. UDP 2055는 계속 닫힘 | `systemctl`, `docker compose ps`, `ss` | 영향 없음 |

Incident Builder는 전체 JSONL을 매분 재처리하는 초기 구현이다. 입력 파일이 커지기 전 증분 처리와 순환 정책이 필요하다. AI·Discord 연결과 실제 링크 장애·OSPF 연계 검증은 아직 수행하지 않았다. 사건 0건은 수집 장애가 아니라 현재 파일에 링크 실패·OSPF Down이 없다는 결과다.

### 시험 환경과 운영망 범위 정정

사용자가 현재는 **PNET 시험 환경에서 제작 중**이며 운영 환경 토폴로지는 아직 구성 중이라고 명확히 했다. 이 기록에서 '실제 장비 로그' 또는 '실제 장비 SNMP'라고 쓴 항목은 서버에서 합성한 데이터가 아닌 **PNET 가상 NX-OS 장비가 직접 송신한 데이터**를 뜻한다. 운영망 장비 연동이나 운영 토폴로지 검증은 수행하지 않았다. OSPF 이웃·링크 장애를 실제 토폴로지에서 연계하는 시험은 준비될 때까지 보류한다. Incident Builder의 상관관계 검증은 현재 합성 이벤트만 통과했다. PNET Syslog·SNMP·EEM·NTP 검증 결과는 시험 환경 결과로 유지한다.

### Incident Builder 이벤트 분류 확장 — 합성 검증

사용자와 합의한 1단계로 NX-OS 메시지 코드 기반 분류를 링크·OSPF에서 BGP `ADJCHANGE`, STP Root/Loop Guard 차단, 플랫폼 메모리 경보까지 확장했다. 대응하는 인터페이스 Up, OSPF/BGP Up, STP Guard 해제, 메모리 경보 해제를 `recovered` 상태로 분류한다. 같은 장비·대상이며 120초 이내인 선행 장애에만 복구 증거를 붙인다. BGP 이웃, STP 인터페이스·인스턴스, 메모리 영역은 다른 사건과 시간만으로 병합하지 않는다. 원문·장비 시각·수신 시각·Syslog 중요도를 이벤트에 유지한다. 관리자 설정 변경·수동 EEM 시험은 계속 제외한다.

`python3 -m unittest discover -s tests -v` 결과 **4개 테스트 모두 통과**: 기존 링크+OSPF 관계, BGP·STP Guard·메모리 및 복구 5종, 다른 장비·대상의 복구 분리, 미지원/무관 메시지의 오분류 방지. `python3 scripts/incident_builder.py`로 **실제 PNET 수신 JSONL 24건**을 다시 읽은 결과 `invalid_json=0`, `incidents=0`, 결과 파일 0줄이었다. 이는 실제 장애가 없던 입력에 대한 결과이며 BGP·STP·메모리 장애가 PNET 장비에서 송신됐다는 증거는 아니다. `network-nms-incident.timer`와 `rsyslog`는 active, 처리 서비스 최종 결과는 `success`, 종료 코드는 0으로 확인했다.

STP 일반 토폴로지 변경의 실제 Syslog 코드·문장과 CPU 과부하 판정 기준은 아직 확보하지 못했다. 현재 분류한 STP Guard 차단은 일반 토폴로지 변경의 대체물이 아니다. CPU 단발성 상승도 장애로 취급하지 않는다. 이 두 종류는 PNET 장비 메시지 또는 SNMP/EEM 기준을 확보한 뒤 별도 검증한다. 30~60초 이벤트 수집 대기, 사건 확정, AI·Discord 전송은 아직 구현하지 않았다.

### 2026-11-18 Incident Builder 재처리·복구 검증

- 기준 테스트 4/4 통과. 설치된 systemd 타이머 1분 주기(`AccuracySec=15s`), 기존 사건 스냅샷 0건 및 기존 읽기 위치 저장소 없음 확인.
- SQLite 레코드·커서, 미분류 집계, Port-channel·HSRP 관측, OSPF 매핑 및 대상별 부분·완전 복구·재발 추적 구현. 최종 7/7 통과. 별도 합성 재생에서 커서를 되감아도 사건 및 복구 이력이 바이트 단위로 동일했다.
- 별도 복사본 25건 재생은 분류 이벤트 1건, 미분류 13그룹, 사건 0건, 2회차 신규 0건. 수정 중 09:14 KST 타이머 1회 구문 오류를 고쳤고 09:15 정규 실행과 이후 수동 재실행은 성공했다. PNET 실시간 장애·원복 미실행.
- 증빙은 `data/validation/2026-11-18/`, 절차와 제약은 [분류·통합·복구 검증](../incident-classification-validation.md)에 기록.

## 2026-11-19 (Asia/Seoul) — 1단계 EEM 진단 ↔ 사건 연결 — **합성 시험**

검증 수준: **합성 시험**과 실제 PNET 수신 로그 복사본 재생만 했다. PNET 장비 시험과 운영망 시험은 하지 않았다. 장비에는 아무것도 적용하지 않았다.

**운영 보호.** 운영 타이머(`network-nms-incident.service`)는 저장소의 `scripts/incident_builder.py`와 `inventory.csv`를 그대로 실행한다. 그래서 사용자와 합의해 코드·inventory·테스트를 스크래치패드의 스테이징 복사본에서 작성하고 검증했다. 기록 시점 기준으로 **저장소의 `scripts/`, `tests/`, `inventory.csv`는 바꾸지 않았다**. 운영 타이머와 `data/incidents/`, `/var/log/remote/`도 건드리지 않았다(읽기 전용 복사만 함). 저장소 반영은 사용자 승인 뒤에 한다.

| 단계 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| 설계서 위치 | 루트 `stage1-eem-correlation.md`를 CLAUDE.md 경로에 맞춰 `docs/stage1-eem-correlation.md`로 옮김 (사용자 승인) | `ls docs` | 완료 |
| inventory 변경안 | 컬럼 `os,eem_mode,role`을 뒤에 추가. n9k-1 = nxos/marker/core (사용자 지정). 토폴로지 14대(SW13·14, ASAv11·12, CC1·2, 1F1~3F2, SRV1·2)는 관리 IP를 몰라 `source_ip`를 비움. ISP·ESXi·STORAGE·PC·AP는 넣지 않음 | `data/validation/2026-11-19/inventory.staged.csv` | 스테이징만, 저장소 미반영 |
| 테스트 먼저 | 신규 `tests/test_eem_correlation.py` 16개(설계서 5장 13개 + 8b 완전 분할 수신, 형식 오류·C2 미분류, inventory 빈 IP·eem_mode). 구현 전 실행에서 기존 7개 통과, 신규 16개 실패(error 14, fail 2) | `python3 -m unittest discover -s tests` (스테이징) | 확인 |
| 구현 | `parse_nmsdiag()`(v1 + 기존 hex20, `(message repeated N time)` 접미사 무시), `normalize_interface()`(e/Et/Eth/Ethernet, Po/Port-channel. 기존 `canonical_interface`는 별칭으로 둠), `DIAG_TRIG_KINDS` 상수, 장비·trig·if·시간 창(-5~+60초) 매칭(후보 1개일 때만 `eem_auto_match`, 2개 이상은 `association_candidates`, 0개는 orphan), 사건 `diagnostics{expected,eem_mode,status,items}`, `.diagnostics.jsonl`, 10초 중복 처리(`duplicate_of`, 원본 레코드 보존), `eem_modes()`, 빈 IP 행 무시. `evaluate()`·`build()` 인터페이스는 유지하고 4-튜플 `analyze()`를 추가함 | 스테이징 `scripts/incident_builder.py` | 합성 시험 통과 |
| 전체 테스트 | **23/23 통과**(기존 7 + 신규 16), 1.06초 | `python3 -m unittest discover -s tests -v` (스테이징) | 합성 시험 통과 |
| 운영 복사본 재생 A | 운영 SQLite를 `sqlite3` backup API(`mode=ro`)로 복사 + 빈 입력: `total_records=25 invalid_json=0 events=1 incidents=0 unclassified_groups=13 diagnostics=0 diag_orphans=0`. 2회차 출력 4종 sha256 동일. 미분류 결과가 운영 스냅샷과 바이트 동일 | `data/validation/2026-11-19/sqlite-replay/` | 확인 |
| 운영 복사본 재생 B | `/var/log/remote/network-events.jsonl` 복사본(sha256 원본과 같음)을 새 상태로: 1회차 `new_records=25`, 결과는 A와 같음. 2회차 `new_records=0`, 출력 바이트 동일 | `data/validation/2026-11-19/jsonl-replay/` | 확인 |
| 구 코드 비교 | 같은 JSONL 복사본을 현재 저장소 코드로 재생. 사건은 바이트 동일(0건). events·unclassified는 입력 경로에서 나오는 `event_id/source_ref/processed_at`만 다르고 나머지는 같음 | `data/validation/2026-11-19/baseline-old-code/`, `README.txt` | 확인 |
| EEM 문서 | `docs/eem/README.md`, `nxos.md`, `ios.md`, `asa.md`, `pnet-checklist.md` 작성. 확인되지 않은 문법에는 "PNET 실기 확인 필요" 표시 | 문서 | 초안 |

운영 복사본에는 `NMSDIAG` 메시지가 없어서 진단 0건, orphan 0건이 나왔다. 기존 PNET 수동 시험 `NMSEEMTEST20261117C2` 2건은 설계대로 미분류(`EEM_ACTION-5-NOTIF`, `unsupported_code_or_message_shape`)로 남았다. 진단 매칭이 실제 장비 로그로 동작하는지는 **미검증**이다.

### 남은 문제

1. ~~저장소 반영 대기~~ → 아래 "저장소 반영"에서 처리함.
2. **관리 IP 14대 미확보:** 비어 있는 동안 해당 장비 로그는 `source_not_in_network_inventory`로 미분류된다.
3. **NX-OS v1 메시지 문법 위험:** C1(따옴표 + 밑줄)은 거부, C2(영숫자)는 성공했다. v1의 공백과 `=`를 쓸 수 있는지 모른다. 안 되면 설계서 2.1 형식을 바꿔야 한다(`docs/eem/pnet-checklist.md` N-1·N-2).
4. **NX-OS 트리거 인터페이스 변수, cli 출력의 syslog 전송, 메시지 길이 제한**이 확인되지 않았다(N-3~N-6). 그때까지 `if=` 없는 marker로 운영하고, 후보가 둘 이상이면 연결하지 않는다.
5. **IOS 진단은 지금 사건에 붙을 수 없다:** (a) IOS `%LINK-3-UPDOWN` 링크 장애 분류가 없고, (b) IOS EEM 출력 형식 `%HA_EM-*-LOG`(추정)를 파싱하지 않는다. 실기 형식을 확보한 뒤 분류 규칙을 추가해야 한다(I-1, I-6).
6. IOS 출력이 한 줄로 잘리면 `part`가 없어 `truncated`를 감지하지 못한다.
7. 시간 창 -5~+60초는 제안값이다. 사건의 **최초** 시각을 기준으로 하므로, 부분 복구 중 재발해서 다시 실행된 EEM은 `out_of_window` orphan이 된다. 2단계 PNET 측정 후 조정한다.
8. `pending`/`missing` 판정 기준 시각은 적재된 레코드의 최신 `received_at`이다. 재생 결과를 결정적으로 유지하려고 이렇게 했다. 새 로그가 없으면 `pending`이 그대로 유지된다. 장비 시각과 서버 시각이 어긋나면 판정도 어긋난다.
9. 모호한 진단의 이벤트 ID가 `association_candidates`에 들어가고, OSPF 사건은 이 필드에 링크 사건 ID도 넣는다. 그래서 한 목록에 두 종류의 ID가 섞일 수 있다. 소비자는 `.diagnostics.jsonl`의 `candidate_incident_ids`로 구분해야 한다.
10. VPC·HSRP 사건 kind, ASA 진단, 사건 상태 영속화(현재 재계산 방식), 레코드가 늘수록 커지는 전체 재처리 비용은 후속 과제다.

### 저장소 반영 (사용자 승인 후)

- 10:06:42 KST에 스테이징 `scripts/incident_builder.py`, `inventory.csv`, `tests/test_eem_correlation.py`를 임시 파일 + `mv`로 원자적으로 교체했다. 교체 전 저장소 스크립트와 기존 테스트가 스테이징 시작 시점과 같은지 `cmp`로 확인했다. `tests/test_incident_builder.py`는 바꾸지 않았다.
- 저장소에서 `python3 -m unittest discover -s tests -v` 실행: **23/23 통과**.
- 다음 정규 타이머 실행(10:07:00): `new_records=0 total_records=25 invalid_json=0 events=1 incidents=0 unclassified_groups=13 diagnostics=0 diag_orphans=0`, `Result=success`, 종료 코드 0. `data/incidents/incident-snapshot.diagnostics.jsonl`(0줄)이 새로 생겼다. 타이머·유닛 파일은 바꾸지 않았다.
- CLAUDE.md의 코드 구조·테스트 수(23)·현재 상태를 갱신했다.

### 2026-11-19 1단계 후속 — NX-OS 영숫자 대체 형식, IOS 규칙 — **합성 시험, 실기 형식 미검증**

실제 장비 로그 없이 할 수 있는 남은 문제만 처리했다. 규칙은 일반적인 IOS·NX-OS 형식을 가정해서 만들었다. 그래서 IOS 규칙으로 만든 이벤트에는 `unverified_format: true`를 남겼다. 다시 고쳐야 할 정규식 위치는 README "실기 확인 전 규칙"에 적었다.

| 단계 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| inventory | `diag_format` 컬럼 추가(기존 8개 컬럼 값은 그대로). NX-OS(n9k-1, CC, SRV) = `v1_compact`(PNET에서 통과가 확인된 것이 영숫자뿐), IOS = `v1`, ASA = 빈 값 | `data/validation/2026-11-19/stage1b-replay/inventory.staged.csv` | 스테이징 |
| 테스트 먼저 | 신규 `tests/test_ios_and_alnum_formats.py` 14개. 구현 전 실행: 기존 23개 통과, 신규 13개 실패(형식 오류 거부 1개는 기존 코드도 통과하는 부정 테스트) | `python3 -m unittest discover -s tests` (스테이징) | 확인 |
| 구현 | `DIAG_V1_SPACE`(`NMSDIAGV1 LINK ETH1x4`), `DIAG_V1_COMPACT`(`NMSDIAGV1LINKETH1x4`). `x`/`X`를 `/`로 되돌림. `diag_formats()`, 진단 행 `expected_format`·`format_mismatch`, 진단 항목 `format`. IOS `%LINK-3-UPDOWN` 장애/복구, `%LINEPROTO-5-UPDOWN`은 보조 근거(`supporting`, 사건을 만들지 않음), `%HA_EM-*-LOG: <애플릿>: NMSDIAG ...` 파싱(`eem_applet`). `eem_modes()`는 공통 함수 `device_values()`로 정리 | 스테이징 `scripts/incident_builder.py` (+/- 99줄) | 합성 시험 통과 |
| 전체 테스트 | **37/37 통과**(기존 23 + 신규 14) | `python3 -m unittest discover -s tests -v` (스테이징) | 합성 시험 통과 |
| 운영 복사본 재생 | `/var/log/remote/network-events.jsonl` 재복사(오전 복사본과 같음): `invalid_json=0 events=1 incidents=0 unclassified_groups=13 diagnostics=0 diag_orphans=0`. 2회차 바이트 동일. 오전 1단계 재생과 내용 같음(경로 유래 필드 제외) | `data/validation/2026-11-19/stage1b-replay/` | 확인 |
| 저장소 반영 | 처음 교체 명령은 auto mode 권한 분류기에서 거부됐다(명시 승인 없음). 사용자 승인 후 10:21:50 KST에 `scripts/incident_builder.py`, `inventory.csv`, `tests/test_ios_and_alnum_formats.py`를 원자적으로 교체했다. 교체 전 저장소 파일이 스테이징 시작 시점과 같은지 `cmp`로 확인. 저장소 테스트 **37/37 통과**. 다음 정규 타이머 실행(10:22:00) `invalid_json=0 incidents=0 diagnostics=0`, `Result=success`, 종료 코드 0 | `journalctl -u network-nms-incident.service` | 완료 |
| 문서 | README "실기 확인 전 규칙"(정규식 이름·반영 후 줄 번호·확인 항목), `docs/eem/README.md`·`nxos.md`·`ios.md` 갱신, 체크리스트 N-11 추가 | 문서 | 작성 |

### 남은 문제 (추가분)

1. ~~저장소 반영 승인 대기~~ → 10:21 반영 완료. 직전 버전은 스크래치패드 `stage2/incident_builder.prev.py`, `inventory.prev.csv`에 있다. 임시 경로라 재부팅하면 지워질 수 있다.
2. IOS 형식 3종과 NX-OS 대체 형식(소문자 `x`, 공백)은 모두 실기 미검증이다(체크리스트 I-1, I-6, N-1, N-11).
3. 대체 형식은 마커 전용이다(`part`/`out` 없음). NX-OS가 영숫자만 받으면 진단 상태는 최대 `marker_only`다.
4. `LINEPROTO`만 내려가고 `LINK-3-UPDOWN`이 없는 경우(가상 링크에서 carrier가 유지되는 경우)는 사건이 생기지 않는다. 실기에서 확인한 뒤 규칙을 다시 정한다.
5. IOS 장비 로그는 NX-OS 형식의 `device_time_text`가 없어 서버 수신 시각을 쓴다. 진단 시간 창 판정에 전달 지연이 섞인다.
6. `GigabitEthernet` 등 `Ethernet`/`Port-channel` 이외의 인터페이스 이름은 정규화하지 않는다.

## 2026-11-19 토폴로지 연결 정보 파일 — **합성 시험, 연결 정보 미검증(verified=false)**

실제 장비에는 연결하지 않았다. 연결 정보의 출처는 토폴로지 그림(`topology_diagram`)과 사용자 대조 확인(`user_confirmed`)이다. 모든 행은 `verified=false`다. show 명령(CDP neighbors 등) 증빙이 생기면 행 단위로 `true`로 바꾼다.

| 단계 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| `config/topology-links.csv` | 52행(물리 링크 1개 = 1행, 범위 표기는 풀어서 씀). Access 업링크 24, Core·Server Peer-link 6 + Keepalive 2(포트 unknown), DC vPC20 4, WAN interlink 2(bundle=unknown), ISP 4, WAN–ASA 4, ASA HA 2, ASA–Core 4. 인터페이스 이름은 원문 그대로. Access 범위 안의 포트 짝(e0/0↔E1/4, e0/1↔E1/5)은 순서대로라고 가정하고 note에 적음 | 파일 | 작성, 미검증 |
| `config/inventory.synthetic.csv` | 14대, 192.0.2.0/24(RFC 5737 문서용) IP, `environment=synthetic`. os/eem_mode/role은 설계서 3장 기준, `diag_format`은 운영 inventory와 같은 기준(nxos=v1_compact, ios=v1). ISP·서버·ESXi·STORAGE·PC·AP는 넣지 않음. 운영 `inventory.csv`는 바꾸지 않음(`cmp` 확인) | 파일 | 작성 |
| `scripts/topology_check.py` | 1단계 `normalize_interface`로 비교. 오류: 중복 링크, 포트 중복 사용, 한쪽 끝만 있는 bundle(멤버 1개 / 멤버 포트 unknown / 비vPC bundle의 상대 장비가 서로 다름), inventory에 없는 장비(ISP1·ISP2 제외), vPC 쌍 불일치(한쪽 peer만, 멤버 수 불균형, 하위 장비 여러 대, keepalive 없음). WAN `bundle=unknown`은 경고 | `python3 scripts/topology_check.py` → `errors=0 warnings=2`, 종료 코드 0 | 확인 |
| 링크 수 요약 | CC1·CC2 각 19(Access 12 + Peer-link 3 + DC 2 + ASA 2) + keepalive 1, Access 각 4, SRV 각 5(DC 2 + Peer-link 3) + keepalive 1, SW13·SW14 각 6, ASAv11·12 각 6, ISP1·2 각 2 — 예상과 같음 | 위 명령 출력 | 확인 |
| 합성 inventory 보호 장치 | `--inventory` 옵션은 이미 있었다. 다만 지금 코드는 합성 inventory를 넘겨도 출력 경로를 지정하지 않으면 운영 `data/incidents/`에 쓴다. 그래서 `synthetic_guard()`를 추가했다. 합성 inventory로 운영 입력·출력·상태 경로를 쓰거나, 합성 행과 일반 행이 섞여 있으면 `parser.error`로 거부한다(디렉터리 생성 전에) | 스테이징 `scripts/incident_builder.py` | 합성 시험 통과 |
| 테스트 | 신규 `tests/test_topology_links.py` 14개. 구현 전 보호 장치 테스트 1개 실패. 스테이징 전체 **51/51 통과**(기존 37 + 신규 14) | `python3 -m unittest discover -s tests -v` (스테이징) | 합성 시험 통과 |
| 저장소 반영 | 처음 교체 명령은 auto mode 권한 분류기에서 거부됐다. 사용자 승인 후 10:34:59 KST에 `scripts/incident_builder.py`, `tests/test_topology_links.py`를 원자적으로 교체했다(교체 전 `cmp` 확인). 저장소 테스트 **51/51 통과**. 다음 정규 타이머 실행(10:35:00) `invalid_json=0 incidents=0`, `Result=success`, 종료 코드 0 | `journalctl -u network-nms-incident.service` | 완료 |

### 남은 문제

1. ~~보호 장치 반영 승인 대기~~ → 10:34 반영 완료. **현재 `topology-links.csv`는 임시본이다.** 토폴로지 담당 팀원이 완성본을 넘겨주면 교체한다(절차: `docs/topology-handoff.md`).
2. 모든 링크가 미검증이다. Access 업링크의 포트 짝 순서, Peer-keepalive 포트, WAN Port-channel 번호를 모른다.
3. ASA `Gi0/x`와 IOS `GigabitEthernet`은 1단계 정규화 대상이 아니다. 비교할 때는 원문을 소문자로 바꿔 쓴다(`Gi0/0`과 `GigabitEthernet0/0`을 같은 포트로 보지 않음).
4. 이 파일은 아직 Incident Builder의 사건 판정에 쓰이지 않는다. 연결 정보로 사건을 묶는 기능은 별도 설계가 필요하다(규칙 4: 근거를 사건에 기록).
- 토폴로지 완성본 반영 절차: [docs/topology-handoff.md](../topology-handoff.md) (현재 `config/topology-links.csv`는 임시본)

## 2026-11-19 토폴로지 기반 연쇄 장애 묶기 — **합성 시험**

실제 장비에는 연결하지 않았다. `config/topology-links.csv`(임시본, 전부 `verified=false`)를 실행할 때 읽어 사건을 묶는다. 장비명·포트·bundle 번호는 코드에 넣지 않았다. 테스트는 저장소 CSV 대신 테스트 안에서 만든 실습 모양 토폴로지를 쓴다. 장비 이름을 바꾼 토폴로지로도 같은 결과가 나오는지 확인했다.

| 단계 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| 테스트 먼저 | 신규 `tests/test_topology_chain.py` 17개. 요청한 6가지(CC1 E1/4 단일 Down, 1F1 업링크 4개 전부 Down, Po1 Peer-link Down, CC1 전체 Down, 같은 시각 무관한 3F2 장애 분리, 부분 복구) + 양쪽 끝 로그, vPC 한쪽만 Down, 시간 창 밖 같은 bundle, vPC 메시지 단독, 이름 바꾼 토폴로지, verified=true, 토폴로지 없음, 깨진 토폴로지, HSRP 2개. 구현 전: 기존 51개 통과, 신규 17개 실패 | `python3 -m unittest discover -s tests` (스테이징) | 확인 |
| 구현 | `build_topology()`/`load_topology()`(CSV를 링크·bundle·vPC peer·장비별 링크로 색인), `correlate_topology()`(120초 안의 같은 링크 / 같은 bundle / 장비 장애 후보 병합, 이전 ID 유지), `topology_summary()`(멤버 포트 기준 bundle `down`/`redundancy_degraded`/`recovered`, 판정 목록, 장비 후보 `confirmed: false`, verified=false 표시). 새 kind: `redundancy_degraded`, `vpc_peer_link_down`, `device_failure_candidate`, `hsrp_role_change`(사건화). vPC·HSRP 메시지는 `unverified_format`. 진단 매칭은 사건의 target별 장비·인터페이스 기준으로 바꿈(여러 장비가 묶인 사건 대응). target에 `device` 추가. `--topology` 옵션. CSV 오류 시 `topology=invalid`로 기능만 끄고 계속 실행. `topology_check.py`는 같은 포트 비교 함수를 씀 | 스테이징 `scripts/incident_builder.py` (+/- 320줄) | 합성 시험 통과 |
| 전체 테스트 | **68/68 통과**(기존 51 + 신규 17) | `python3 -m unittest discover -s tests -v` (스테이징) | 합성 시험 통과 |
| 운영 복사본 재생 | 오전 복사본과 같은 25건: `invalid_json=0 incidents=0 diagnostics=0 topology=52_links`. 2회차 바이트 동일. 직전 재생과 내용 같음(경로 유래 필드 제외). 운영 장비 n9k-1은 토폴로지에 없어 영향 없음 | `data/validation/2026-11-19/topology-chain-replay/` | 확인 |
| 문서 | README "토폴로지 연쇄 장애 묶기", "실기 확인 전 규칙"에 vPC·HSRP 추가(줄 번호 대신 상수 이름·분기 조건), `docs/topology-handoff.md`에 `bundle`/`vpc_id`/`vpc_peer_link`의 의미 추가 | 문서 | 작성 |
| 저장소 반영 | 사용자 승인 후 10:55:13 KST에 `scripts/incident_builder.py`, `scripts/topology_check.py`, `tests/test_topology_chain.py`를 원자적으로 교체했다(교체 전 `cmp` 확인). 저장소 테스트 **68/68 통과**, `topology_check.py` errors=0. 다음 정규 타이머 실행(10:56:00) `invalid_json=0 incidents=0 topology=52_links`, `Result=success`, 종료 코드 0 | `journalctl -u network-nms-incident.service` | 완료 |

### 남은 문제

1. ~~저장소 반영 승인 대기~~ → 10:55 반영 완료. 직전 버전: 스크래치패드 `stage4/incident_builder.prev.py`(임시 경로).
2. 장비 장애 후보 기준(링크 3개 이상, 50% 이상, 상대 장비 2대 이상, 120초)은 제안값이다. PNET 실장애 시험으로 조정한다. 재시작 증거(reload, uptime 초기화) 분류가 없어서 후보는 확정되지 않는다.
3. NX-OS vPC 메시지 코드와 복구 문구, HSRP 문장 형식은 실기 미검증이다.
4. ASA 로그는 분류하지 않는다. 그래서 CC1 전체 장애 때 ASA 쪽 링크 2개는 Down으로 관측되지 않는다(17/19).
5. HSRP 사건은 CC1 장애 후보와 묶지 않는다(HSRP peer와 vPC peer가 같다는 보장이 없음). 별도 사건으로 남는다.
6. 진단 trig `VPC`, `HSRP`는 사건 kind가 생겼지만 1단계 규칙대로 아직 `unsupported_trig`다. 연결하려면 별도로 결정해야 한다.
7. Port-channel 로그만 있고 멤버 포트 로그가 없으면 bundle 상태는 `members_not_observed`다. 멤버 상태를 추정하지 않는다.

## 2026-11-19 장애 시뮬레이터, ASA 규칙 — **합성 시험(실기 형식 미검증)**

실제 장비에는 연결하지 않았다. 시뮬레이터가 만드는 IOS·ASA·NX-OS vPC 로그 형식은 추정(`unverified_format`)이다. 운영 Loki에는 아직 push하지 않았다.

| 단계 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| 테스트 먼저 | 신규 `tests/test_simulate.py` 16개(시나리오 파일 존재·기대 결과, 전체 시나리오 통과, CC1 전체 장애에서 ASA 링크 관측, 틀린 기대 결과 FAIL, OS별 형식, Port-channel 자동 로그, 시각 오차·지연·순서·중복, EEM 형식, 죽은 장비 무송신, 운영 경로·inventory 거부, Loki 라벨, Loki 실패 보고, ASA 라인·관리 Down·Failover, Gi 정규화). 구현 전: 모듈이 없어 신규 파일 전체 실패, Gi 단언 1개 실패 | `python3 -m unittest discover -s tests` (스테이징) | 확인 |
| **기존 테스트 1줄 수정** | `tests/test_topology_links.py`의 `port_key("Gi0/0") == "gi0/0"`(ASA 이름은 정규화하지 않는다는 이전 한계를 적은 단언)을 `"GigabitEthernet0/0"`으로 바꿨다. ASA 로그의 `GigabitEthernet0/2`를 토폴로지 `Gi0/2`와 맞추려면 정규화가 필요하다. 다른 단언은 바꾸지 않았다 | 스테이징 테스트 | 사용자 확인 필요 |
| builder | `GIGABIT` 정규화. ASA `411001/411002` 라인 프로토콜을 링크 장애·복구로, `104001/104002/103001/105005`를 `asa_failover`로 분류(둘 다 `unverified_format`). 관리 Up/Down(411003/411004)은 분류하지 않음 | 스테이징 `scripts/incident_builder.py` | 합성 시험 통과 |
| `scripts/simulate.py` | 시나리오 YAML(PyYAML 6.0.1, 시스템 패키지) → OS별 JSONL. 실제 rsyslog 레코드와 같은 필드 구성. `incident_builder`를 별도 `--input/--output/--state`, 합성 inventory로 실행하고 기대 결과와 비교한 리포트(`report.json`)를 남김. `--loki`는 Loki push API로 `source_kind=synthetic` 라벨을 붙여 직접 보냄 | 스테이징 | 합성 시험 통과 |
| 시나리오 8개 | `cc1_e1_4_single`, `1f1_uplinks_all_down`, `po1_peer_link_down`, `cc1_total_down`, `cc1_total_down_noisy`(시각 오차·지연·순서 섞임·중복 30%·EEM), `unrelated_failures_separate`, `partial_recovery`, `asa_failover`. 각 파일에 기대 사건 수·kind·상태 등을 적음 | `scenarios/` (스테이징) | 작성 |
| 시뮬레이터 실행 | **8/8 PASS**. CC1 전체 장애에서 CC1 장비 후보 링크 **19/19**(ASA 쪽 2개 포함, 이전 17/19). 잡음 시나리오: 진단 18건 attached, 중복 6건 duplicate, orphan 0 | `data/validation/2026-11-19/simulate/staged-check/report.json` | 합성 시험 통과 |
| 전체 테스트 | **84/84 통과**(기존 68 + 신규 16, 기존 1줄 수정 포함) | 스테이징 | 합성 시험 통과 |
| 운영 복사본 재생 | 25건: `invalid_json=0 incidents=0`, 2회차 바이트 동일, 직전 재생과 내용 같음 | `data/validation/2026-11-19/simulate-builder-replay/` | 확인 |
| Loki 도달성 | 호스트에서 `172.18.0.2:3100` 연결됨. `/loki/api/v1/labels` 200, `/ready`는 503 `Ingester not ready: waiting for 15s after being ready`. push는 하지 않음 | 읽기 요청만 | 확인 |
| 저장소 반영 | 사용자 승인 후 11:10:24 KST에 `scripts/incident_builder.py`, `tests/test_topology_links.py`(1줄 수정)를 원자적으로 교체하고 `scripts/simulate.py`, `scenarios/` 8개, `tests/test_simulate.py`를 추가했다(교체 전 `cmp` 확인). 저장소 테스트 **84/84 통과**, 저장소에서 시뮬레이터 실행 8/8 PASS(`data/validation/2026-11-19/simulate/post-swap/`). 다음 정규 타이머 실행(11:11:00) `invalid_json=0 incidents=0 topology=52_links`, `Result=success`, 종료 코드 0. `data/incidents/`에 새 파일 없음 | `journalctl -u network-nms-incident.service` | 완료 |

### 남은 문제

1. ~~저장소 반영 승인 대기~~ → 11:10 반영 완료. 운영 Loki push(`--loki`)는 아직 하지 않았다. 별도로 승인받는다.
2. Loki `/ready` 503의 원인은 확인하지 않았다. 조회 API는 정상이다.
3. 시나리오의 포트·bundle 이름은 임시 토폴로지 기준이다. 팀원 완성본이 들어와 포트가 바뀌면 시나리오의 포트 지정과 기대값도 함께 고쳐야 한다(`device_down`, `bundle_down` 기반 시나리오는 영향이 적다).
4. ASA Failover는 단발 사건이라 계속 `open`으로 남는다. ASAv11 장비 후보와 ASAv12 Failover 사건을 묶지 않는다.
5. IOS·ASA 원문의 앞부분(PRI, 시퀀스 번호, 시각 형식)은 추정이다. 실제 장비에서는 rsyslog가 다르게 파싱할 수 있다.

### 2026-11-19 11:12 KST 시뮬레이터 → 운영 Loki push (사용자 승인)

- 명령: `python3 scripts/simulate.py --loki --loki-url http://172.18.0.2:3100 --run-id loki-push`. 시나리오 8/8 PASS, Loki push 8/8 성공(합계 135줄, `loki_failed=0`). 리포트는 `data/validation/2026-11-19/simulate/loki-push/report.json`.
- Grafana 데이터 소스 `network-loki`(프록시 API)로 `{source_kind="synthetic"}` 조회: 36개 스트림, **135줄 모두 조회**. 라벨은 `job=synthetic`, `source_kind=synthetic`, `environment=synthetic`, `scenario`, `device`. `cc1_total_down`에서 ASA `411002` 2줄(Gi0/2, Gi0/3)도 확인.
  - 처음 조회에서는 132줄이었다. `partial_recovery`의 복구 이벤트 3줄이 기준 시각보다 30~31초 뒤로 찍혀 아직 조회 범위 밖이었다. 범위를 넓혀 다시 조회해 9줄 모두 확인.
- 운영 스트림 `{source_kind="network"}`의 최근 15분은 0줄이었고, 합성 IP(192.0.2.x)는 섞이지 않았다. 합성 로그는 rsyslog·운영 JSONL을 거치지 않으므로 운영 사건 생성 입력에도 들어가지 않는다.
- 검증 수준: **합성 시험**(Loki 저장·Grafana 조회 경로만 확인. 장비 로그 형식은 미검증).
- 남은 문제: 합성 로그가 운영 Loki에 남는다. 보존·삭제 정책은 운영 로그와 같다(현재 자동 삭제 없음). 지울 필요가 생기면 Loki 삭제 API 설정이 따로 필요하다. 이번에는 삭제하지 않았다.

## 2026-11-19 Loki 보존 확인, 사건 SNMP 근거 — **합성 시험**(실제 장비 연결 없음)

### Loki 보존 14일 확인 (보고만 함, 변경 없음)

- `config/loki/loki.yaml`의 `compactor`에는 `working_directory: /loki/compactor`만 있다. `limits_config`, `retention_period`는 없다.
- 실행 중인 Loki의 `/config`(읽기 전용 GET): `compactor.retention_enabled: false`, `limits_config.retention_period: 0s`, `table_manager.retention_deletes_enabled: false`. **14일 보존은 꺼져 있다**(자동 삭제 없음). 설계 문서(Notion)의 14일 값은 이 서버에서 직접 확인하지 못했고, 저장소 문서에는 보존 기간이 없다.
- 변경안은 사용자 승인 대기다. 적용하지 않았다.

### InfluxDB 실제 SNMP 형식 (읽기 전용 Flux 조회)

| 항목 | 실제 값 |
|---|---|
| org / bucket | `network-nms` / `network-snmp`(보존 무제한). 그 밖에 `network-flow`, `_monitoring`, `_tasks` |
| measurement | `snmp_interface`, `snmp_system`(+ Telegraf `internal_*`) |
| `snmp_interface` fields | `ifAdminStatus`, `ifOperStatus`, `ifHCInOctets`, `ifHCOutOctets` (정수) |
| `snmp_interface` tags | `device`(n9k-1), `environment`(virtual), `ifName`(65개, 예: `Ethernet1/1`), `index`(예: 436207616), `source`(192.168.255.2), `source_kind`(network), `sysName`(n9k-1, 일부 시리즈는 빈 값) |
| `snmp_system` | field `sysUpTime`, 같은 tag(ifName·index 제외) |
| 수집 주기 | 약 30초(최근 2시간 22~39초) |

- **오류·드롭 카운터(ifInErrors 등)는 운영에서 수집하지 않는다**(Telegraf 설정에 없음).
- **64비트 카운터 포화:** `ifHCInOctets`·`ifHCOutOctets`가 2026-11-17 10:39:01Z(19:39 KST)부터 `9223372036854775807`(int64 최댓값)에 고정돼 있다(5193개 중 4691개). 현재 운영 데이터로는 bps를 계산할 수 없다. 원인 조사와 수정은 하지 않았다.
- **현재 SNMP 수집 실패:** 02:25:05Z(11:25 KST) 이후 n9k-1 샘플이 없다. Telegraf 로그에 `request timeout (after 1 retries)`가 반복된다. 장비·PNET 쪽 확인이 필요하다(장비 접속은 하지 않음).

### 구현·검증 (스테이징)

| 단계 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| 테스트 먼저 | 신규 `tests/test_snmp_evidence.py` 17개: Syslog·SNMP 상태 일치, SNMP 공백(전체 → missing, 일부 → gaps), 카운터 리셋, Syslog는 Down인데 SNMP는 아직 up(조회 지연 45초 → `snmp_not_yet_updated`, 이후 `consistent_delayed`), 멤버 1개 Down일 때 Po 트래픽 유지, Po 대상일 때 멤버 포함, 오류 카운터 없음 → missing, int64 포화 → counter_invalid, 합성 형식 = 운영 tag·field, SNMP 끔 → 미부착, Flux 질의·CSV 파싱(가짜 서버), InfluxDB 장애에도 사건 생성, CLI 장애 처리, 합성 inventory의 운영 bucket 거부, 시뮬레이터 SNMP 시나리오·파일, 운영 bucket 거부, InfluxDB 쓰기 형식 | 구현 전 실행: 신규 실패, 기존 84 통과 | 확인 |
| builder | `SnmpInfluxSource`(Flux, 토큰 비출력), `SnmpFileSource`(line protocol), `interface_evidence()`, `snmp_interfaces()`, `attach_snmp()`(첫 실패 뒤에는 나머지를 `unavailable`로 표시하고 계속). `--snmp-source/--snmp-bucket/--snmp-file/--influx-url/--influx-org/--snmp-window/--snmp-after/--snmp-poll`, 기본은 끔 | 스테이징 | 합성 시험 통과 |
| 시뮬레이터 | `snmp_lines()`: 시나리오의 실제 포트·장비 상태를 따라 ifOperStatus, 64비트 카운터(bundle 쪽 고정 속도를 살아 있는 멤버가 나눠 받음), Down 직전 오류, 남은 멤버 드롭을 생성. 죽은 장비는 조회하지 않음. 옵션: 주기, 위상, 조회 지연, 공백, 카운터 리셋, 오류 카운터 생략. `write_influx()`는 `nms_synthetic`만 허용 | 스테이징 | 합성 시험 통과 |
| 시나리오 | 추가: `snmp_member_down_po_traffic`, `snmp_poll_lag`(지연 + 리셋 + 오류 카운터 없음) | `scenarios/` (스테이징) | 작성 |
| 전체 테스트 | **101/101 통과**(기존 84 + 신규 17) | 스테이징 | 합성 시험 통과 |
| 시뮬레이터 실행 | `--snmp`로 10/10 PASS(4.5초). CC1 전체 장애: 인터페이스 28개(대상 20개 모두 `consistent`·`stopped`, bundle 8개 `maintained`) | `data/validation/2026-11-19/simulate/staged-snmp-check/` | 합성 시험 통과 |
| 운영 복사본 재생 | SNMP 끔(기본): 25건, 사건 0, 2회차 바이트 동일, 직전 재생과 같음 | `data/validation/2026-11-19/snmp-builder-replay/` | 확인 |
| 실제 데이터 읽기 확인 | `network-snmp`에서 n9k-1 Ethernet1/1 근거를 계산해 봄(사건 없음, 읽기 전용): `counter_invalid: true`, bps 전부 None, 오류 4개 `missing`, 실제 3분 수집 공백이 `gaps`에 표시됨 | 위 조회 | 확인 |
| 저장소 반영·InfluxDB 쓰기 | 아래 "승인 후 적용" 참조 | — | 완료(격리 수정은 대기) |

### 남은 문제

1. 저장소 반영 승인 대기(스테이징: `/tmp/claude-0/-root/0e031f3f-3aa8-4048-a3a4-afc3126dacc2/scratchpad/stage6/`). `nms_synthetic` bucket 생성과 `--influx` 쓰기, 운영 타이머의 SNMP 근거 켜기(unit 변경)는 각각 따로 승인받는다.
2. Loki 보존이 꺼져 있다(변경안 제시함).
3. 운영 64비트 카운터 포화, 오류·드롭 카운터 미수집, 현재 n9k-1 SNMP timeout. 셋 다 Telegraf·장비 쪽 조치가 필요하다(이번 범위 밖, 장비 접속 안 함).
4. IOS·ASA의 실제 `ifName` 표기(`Et0/0` 등)는 확인하지 않았다. 비교는 정규화해서 한다.
5. SNMP 근거는 사건 시각 기준 창 안의 데이터만 본다. 운영 타이머(1분 주기)에서 사건 직후에는 이후 120초 데이터가 아직 없어 `after_window_complete: false`, `snmp_not_yet_updated`가 나올 수 있다. 사건은 매 실행 다시 계산되므로 다음 실행에서 채워진다.

### 2026-11-19 승인 후 적용 ("다 해")

| 항목 | 실제 결과 | 증빙 | 상태 |
| --- | --- | --- | --- |
| 1. 저장소 반영 | 11:30:57 KST에 `scripts/incident_builder.py`·`scripts/simulate.py`를 원자적으로 교체하고 `tests/test_snmp_evidence.py`, 시나리오 2개를 추가(교체 전 `cmp` 확인). 저장소 테스트 **101/101**. 11:31 타이머 실행 success | `journalctl` | 완료 |
| 2. InfluxDB 합성 bucket | `nms_synthetic` 생성(보존 604800초 = 7일, org network-nms). `simulate.py --snmp --influx --base-time now`: 첫 실행은 **8/10**. 원인은 모든 시나리오가 같은 bucket·거의 같은 시각·같은 시리즈에 써서 데이터가 섞인 것(설계 실수, 파일 방식에서는 드러나지 않음). 섞인 데이터는 합성 bucket에만 있고 7일 뒤 만료되므로 지우지 않음 | `data/validation/2026-11-19/simulate/influx-snmp/report.json` | 문제 발견 |
| 2a. 격리 수정 (스테이징) | 합성 InfluxDB 쓰기에만 `sim_run=<실행ID>.<시나리오>` 태그를 붙이고(`tag_lines()`), builder `--snmp-tag KEY=VALUE`로 걸러 읽음. 운영 스키마·운영 조회는 변경 없음. 테스트 3개 추가, 스테이징 **104/104**. 실제 InfluxDB 재실행 **10/10 PASS**, `sim_run` 값 10개. `network-snmp`에는 `sim_run`·synthetic 데이터 없음. 스테이징 첫 실행의 401은 스테이징 ROOT에 `.env`가 없어서였고(사건은 `unavailable`로 계속 처리됨), 토큰을 환경변수로 넘겨 다시 실행 | `data/validation/2026-11-19/simulate/influx-snmp-isolated-2/report.json`, 스테이징 `/tmp/claude-0/-root/0e031f3f-3aa8-4048-a3a4-afc3126dacc2/scratchpad/stage7/` | 완료(아래) |
| 3. Loki 보존 14일 | `backups/loki.yaml.pre-retention-2026-11-19`에 보관. `retention_enabled: true`, `delete_request_store: filesystem`, `retention_delete_delay: 2h`, `compaction_interval: 10m`, `limits_config.retention_period: 336h`. `-verify-config` 통과, 11:32:36 `docker compose up -d --force-recreate loki`, 약 15초 뒤 응답. 실행 설정 `retention_period: 2w` 확인. 재시작 뒤 11-17 운영 로그 29줄, 합성 로그 135줄 조회됨. 시작 직후 `empty ring` 오류 1회(이후 정상 조회) | Loki `/config`, Grafana 데이터 소스 조회 | 완료 |
| 4. 운영 타이머 SNMP 근거 | `backups/network-nms-incident.service.pre-snmp-2026-11-19`에 보관. `ExecStart`에 `--snmp-source influx --snmp-bucket network-snmp` 추가(저장소 원본 = 설치본), `daemon-reload`. 11:34 실행 `snmp=influx:network-snmp snmp_unavailable=0`, success | `systemctl cat`, `journalctl` | 완료. 사건 0건이라 실제 조회는 아직 없음 |

남은 문제(추가):
1. ~~격리 수정(2a) 반영 대기~~ → 아래 반영 완료.
2. systemd 환경에서 `.env` 토큰을 읽어 InfluxDB를 조회하는 경로는 첫 운영 사건이 생길 때 처음 실행된다.
3. 운영 n9k-1 SNMP timeout(11:25 KST부터), 64비트 카운터 포화, 오류·드롭 카운터 미수집은 그대로다.

### 2026-11-19 11:44 KST 격리 수정 반영, PNET 중단

- 사용자 승인 후 11:44:53 KST에 `scripts/incident_builder.py`(`--snmp-tag`), `scripts/simulate.py`(`tag_lines`, `sim_run` 태그), `tests/test_snmp_evidence.py`(+3)를 원자적으로 교체했다(교체 전 `cmp` 확인). 저장소 테스트 **104/104**. 11:45 타이머 실행 `snmp=influx:network-snmp snmp_unavailable=0`, success.
- 저장소 경로에서 `simulate.py --snmp --influx --base-time now` 실행: **10/10 PASS**(토큰은 저장소 `.env`에서 읽음). 리포트 `data/validation/2026-11-19/simulate/repo-influx-check/report.json`. 검증 수준은 **합성 시험**.
- **PNET 중단:** 사용자 확인으로 PNET이 내려가 있고 지금 켤 수 없다. 11:25 KST경부터 n9k-1 SNMP timeout, 신규 Syslog 없음과 시기가 맞는다. 수집기(rsyslog·Telegraf·Loki·InfluxDB) 쪽 변경과는 무관하다. PNET이 복구되면 먼저 확인할 것: Telegraf timeout 해소, `snmp_interface` 샘플 재개, NTP 재동기화(`show clock`), Syslog 도착.

### 2026-11-19 11:50 KST 다음 단계 전 전체 시험 — **합성 시험** + 운영 상태 읽기 점검

| 시험 | 결과 | 증빙 |
| --- | --- | --- |
| 전체 단위·합성 테스트 | **104/104 통과** | `python3 -m unittest discover -s tests -v` |
| 토폴로지 검사 | 52링크, errors=0, warnings=2(SW13–SW14 bundle 번호 미정), verified=true 0 | `python3 scripts/topology_check.py` |
| 시뮬레이터(파일 SNMP) | **10/10 PASS** | `data/validation/2026-11-19/simulate/final-file/report.json` |
| 시뮬레이터(InfluxDB `nms_synthetic`, `sim_run` 격리) | **10/10 PASS**, 쓰기 실패 0 | `data/validation/2026-11-19/simulate/final-influx/report.json` |
| 운영 복사본 재생 2회(저장소 코드, 운영 inventory·토폴로지, `network-snmp`) | 25건, invalid 0, 사건 0, snmp_unavailable 0, 2회차 바이트 동일. 입력 sha256은 원본과 같음 | `data/validation/2026-11-19/final-replay/` |
| 운영 타이머 | active. 최근 15분 15회 실행, 실패 0 | `journalctl -u network-nms-incident.service` |
| 컨테이너 | alloy, grafana, influxdb, loki(17분 전 재시작), telegraf 모두 Up | `docker compose ps` |
| Loki 보존 | `retention_enabled: true`, `retention_period: 2w` | Loki `/config` |
| InfluxDB bucket | `network-snmp`(무제한), `network-flow`(무제한), `nms_synthetic`(7일) 외 시스템 bucket | `/api/v2/buckets` |
| 디스크 | 루트 39G 중 20G 사용, 여유 17G(56%) | `df -h /` |
| PNET n9k-1 SNMP | 11:22~11:32 KST에 수집 공백 3회(184·270·146초). **11:32 KST 이후 수집 정상**, Telegraf timeout 없음, 192.168.255.2:22 응답. `sysUpTime` 약 49시간이라 장비 재부팅은 아님. 64비트 카운터는 여전히 int64 최댓값에 고정 | InfluxDB 읽기 조회, Telegraf 로그 |

Loki push 시험은 운영 Loki에 기록이 남으므로 이번에는 하지 않았다(11:12 KST 1회 확인 결과 유지). PNET 실장애 주입 시험은 하지 않았다.

## 2026-11-19 13:08 KST n9k-1 SNMP 카운터 포화 조사 (읽기 전용, 변경 없음)
검증 수준: PNET 장비 시험(읽기 전용 SNMP GET). 설정·코드·데이터는 바꾸지 않았다.

방법
- InfluxDB `network-snmp` 읽기 조회: 최근 1시간 최신값, 40분 증가량, E1/1 7일 이력.
- 운영 Telegraf 컨테이너 안에서 임시 설정(/tmp/probe.conf)으로 `telegraf --test`를 30초 간격으로 2회 실행했다. 출력 플러그인을 쓰지 않으므로 InfluxDB에는 기록하지 않았다. 읽은 값: ifHCIn/OutOctets, ifIn/OutOctets(32비트), ifHCInUcastPkts, ifInUcastPkts, ifIn/OutErrors, ifIn/OutDiscards, ifHighSpeed. 실행 후 임시 설정은 삭제했다.

결과
1. **저장 단계의 잘림(Telegraf).** 장비는 E1/1에 2^63 이상의 값을 보낸다(hcIn 9858755355297710080u, hcOut 16929491275737952544u). `outputs.influxdb_v2`의 `influx_uint_support`가 기본값 false라서, Telegraf가 이 값을 int64 최댓값(9223372036854775807)으로 잘라 저장한다. E1/1은 2026-11-17 10:39:01Z에 상위 32비트가 약 330만에서 0x80000000 이상으로 한 번에 뛰었다. 꾸준히 늘어나서 넘친 것이 아니다.
2. **장비 카운터 자체가 비정상(n9k-1, NX-OS 가상 장비).** 이쪽이 근본 원인이다.
   - Ethernet 포트의 32비트 ifIn/OutOctets는 0이거나 고정값이다.
   - 64비트 값은 하위 32비트가 32비트 카운터와 같아 RFC 2863 관계는 지킨다. 하지만 하위 32비트는 움직이지 않고, 증가량은 항상 2^32의 정확한 배수다. 예: E1/2 hcIn 증가량 678×2^32, E1/3 hcOut 1393×2^32.
   - ifInErrors가 2902544388(0xAD015004)처럼 큰 값에 고정돼 있고, E1/3 ifHCInUcastPkts는 0x24001b0008000a00이다. 실제 카운터라기보다 쓰레기 값으로 보인다.
   - mgmt0만 정상이다(HC = 32비트 = 972 / 18546).
   - 상위 32비트를 바이트 수로 해석하면 수십~수천 bps가 나온다. 하지만 E1/1은 누적량과 증가율이 맞지 않아 신뢰할 수 없다. 이 해석은 추정이다.
3. 오류·드롭 카운터는 지금 수집해도 n9k-1에서는 의미 없는 고정값이 나온다.

판단
- `influx_uint_support=true`만 켜면 잘림은 없어지지만 비정상 값이 그대로 들어온다. 또 기존 int 필드와 uint 필드가 충돌해 현재 shard의 쓰기가 거부될 수 있다. 단독으로 적용하지 않는다.
- PNET의 CC1/CC2/SRV1/SRV2도 같은 NX-OS 가상 이미지라면 같은 문제가 있을 가능성이 높다(PNET 실기 확인 필요). IOS(IOL) 장비는 별도로 확인해야 한다.
- 현재 builder는 int64 최댓값만 counter_invalid로 본다. E1/2~E1/4처럼 잘리지 않은 비정상 값은 정상으로 통과한다(아래 남은 문제).

남은 문제(적용은 승인 후)
- builder: 증가량이 0이 아닌 2^32 배수이고 하위 32비트가 고정이면 `counter_suspect`로 표시하고 bps를 내지 않는다(스테이징 → 승인 → 교체).
- telegraf: 32비트 ifIn/OutOctets, 오류·드롭 필드를 새 필드로 추가한다. 기존 필드 타입은 바꾸지 않는다. 컨테이너 재시작이 필요하다.
- PNET 확인(사용자): n9k-1 `show version`, `show interface ethernet1/1-4 counters`, `show interface ethernet1/1 counters errors` 값과 SNMP 값을 비교한다.

## 2026-11-19 13:31 KST counter_suspect 판정 + Telegraf 필드 추가 (운영 교체)
검증 수준: 합성 시험 + 운영 데이터 읽기 재생. PNET 실장애 시험은 하지 않았다.

변경 파일 (스테이징 scratchpad/stage8에서 검증한 뒤 13:31:50 KST에 원자적으로 교체, 사용자 승인 "둘다 교체 하자")
- scripts/incident_builder.py: 0이 아닌 증가량이 2^32의 정확한 배수인 필드를 `counter_suspect`로 판정한다. 해당 필드는 bps·오류 증가량을 내지 않고, `counter_suspect_fields`에 이름을 남기며, 근거 상태는 partial이 된다. 기존 `counter_invalid`(int64 최댓값)는 그대로다.
- scripts/simulate.py: SNMP 옵션 `counter_hiword: [장비]` 추가.
- tests/test_counter_suspect.py (8개, 새 파일), scenarios/snmp_counter_hiword.yaml (새 파일), README.md.
- config/telegraf/telegraf.conf: 새 필드 ifInOctets, ifOutOctets(32비트), ifIn/OutErrors, ifIn/OutDiscards 추가. 기존 필드와 `influx_uint_support=false`는 그대로다. `docker compose restart telegraf`로 적용했다.
- 백업: backups/pre-counter-suspect-2026-11-19/

검증 명령과 결과
- `python3 -m unittest discover -s tests`: 112개 OK (스테이징, 운영 교체 후 모두).
- `simulate.py`: 파일 모드 11/11 PASS, `--influx`(nms_synthetic) 11/11 PASS.
- 운영 n9k-1 실제 데이터로 비교(읽기 전용, 장애 가정 시각 = 2분 전):
  - 기존 빌더: E1/2 450Gbps "increased", E1/3·E1/4 송신 1.1~1.4Tbps.
  - 교체 빌더: E1/2·E1/3·E1/4 `counter_suspect`, E1/1 `counter_invalid`, mgmt0 정상 bps.
- 운영 입력 복사본(sha 091bea55deccebc7)을 network-snmp로 2회 재생: 사건 0건, 두 결과 동일, 운영 출력과 같음.
- Telegraf 후보 설정을 `--test`로 사전 실행: 태그 동일, 새 필드 정상. 재시작 후 InfluxDB에 새 필드 기록 확인, 4분 동안 sysUpTime 8회 수집, `E!` 로그 없음.
- 운영 타이머: 교체 이후 실행이 모두 success, snmp_unavailable=0.

남은 문제
- n9k-1의 오류 카운터는 쓰레기 고정값이다(예: ifInErrors=2902544388). 증가량 0은 "오류 없음"의 근거가 아니다. 고정값인 쓰레기 값은 suspect로 판정되지 않는다.
- PNET에서 확인 필요: n9k-1 `show version`, `show interface ethernet1/1-4 counters`, `show interface ethernet1/1 counters errors`를 SNMP 값과 비교. CC1/CC2/SRV1/SRV2(같은 이미지라면)와 IOS 장비의 카운터 상태.

## 2026-11-19 13:53 KST 사건 상태 영속화 (운영 교체)
검증 수준: 합성 시험 + 운영 데이터 복사본 재생. AI·Discord 작업기는 아직 없다.

설계(사용자 승인): 스냅샷은 records만으로 계속 재계산한다. 실행 사이에 유지할 값만 같은 SQLite의 incident_state / incident_alias / incident_state_log에 둔다. analysis_hash(AI 재분석 판단: 영향 대상 구성·깜빡임·재발·토폴로지 판정·진단·SNMP 판정, status와 대상별 현재 상태는 제외)와 notify_hash(analysis_hash + status + 대상별 현재 상태)를 쓴다. orphaned는 "재분류됨"으로 수정하고, 감지 알림은 먼저 보낸 뒤 AI 결과로 같은 메시지를 수정한다.

변경 파일 (스테이징 scratchpad/stage9 → 13:53:50 KST 교체, 사용자 승인)
- scripts/incident_state.py (새 파일): 해시, reconcile, AI·알림 작업기용 함수.
- scripts/incident_builder.py: 스냅샷을 쓴 뒤 같은 잠금 안에서 SAVEPOINT로 reconcile을 실행한다. 실패하면 롤백하고 `state=error`만 출력한다. 출력 줄에 `state=ok state_changes= ai_due= notify_due=`를 추가했다.
- tests/test_incident_state.py (17개, 새 파일), README.md "사건 상태 영속화".
- 백업: backups/pre-incident-state-2026-11-19/. 운영 SQLite는 빌더 잠금을 잡고 sqlite backup API로 복사했다(records 26건, integrity ok).

검증 명령과 결과
- `python3 -m unittest discover -s tests`: 129개 OK (스테이징, 교체 후 저장소 모두). 기존 재실행·커서 되감기 바이트 동일성 테스트도 통과.
- 요청한 테스트: 부분 복구 → 복구에서 AI 재분석 0회·알림 2회, 복구 후 재발에서 재분석 1회.
- simulate.py 11/11 PASS.
- 운영 입력 복사본(sha 091bea55deccebc7)을 network-snmp로 재생: 첫 실행·재실행·커서 되감기 모두 state_changes=0. 스냅샷 동일. 사건·진단 JSONL은 운영본과 바이트 단위로 같다. events·unclassified는 event_id·source_ref·processed_at만 다르다(복사본 파일 identity 때문, 설계대로).
- 교체 후 타이머 13:54 / 13:55: success, `state=ok state_changes=0 ai_due=0 notify_due=0`. 운영 SQLite 테이블: records, cursors, incident_state, incident_alias, incident_state_log. records 26건 그대로.

남은 문제
- 토폴로지 병합의 대표 사건이 발생 시각이 아니라 도착 순서로 정해진다(analysis_hash는 루트를 쓰지 않아 영향 없음). 다음 작업에서 고친다.

## 2026-11-19 14:03 KST 토폴로지 병합 대표 사건 = 가장 이른 이벤트 (운영 교체)
검증 수준: 합성 시험 + 운영 데이터 복사본 재생.
- 변경: scripts/incident_builder.py `correlate_topology`. 대표 사건과 장비 장애 후보 정렬 기준을 도착 순서(`_index`)에서 (가장 이른 이벤트 시각, incident_id = 루트 event_id)로 바꿨다. tests/test_topology_winner.py(4개, 새 파일), README.md.
- 백업: backups/pre-topology-winner-2026-11-19/ (운영 SQLite는 빌더 잠금 안에서 backup API로 복사, integrity ok).
- 검증: 133개 OK (스테이징, 교체 후 저장소 모두). 시나리오 11개 × 무작위 도착 순서 20가지에서 사건 ID나 루트가 달라진 시나리오는 교체 전 7개, 교체 후 1개(cc1_total_down_noisy: 같은 루트 이벤트의 중복 수신본 중 어느 것이 ID가 되는지만 달라지고, 50회 모두 루트·종류·상태·해시는 같음). simulate 11/11(기본, shuffle+중복). 운영 복사본 재생 시 사건·진단 파일이 운영본과 같음. 14:04 타이머 success, state=ok.

## 2026-11-19 14:10 KST 가상화 로그 범위 정리와 경로 확인 (확인만, 설정 변경 없음)
- CLAUDE.md 범위 수정(사용자 지시): 가상화 로그는 `source_kind=virtualization`으로 Loki에 저장만 한다. Incident Builder 입력·사건 분석·AI·Discord 대상이 아니다. 수신 설정은 가상화 파트 담당이다. 포트를 나눈 것(TCP 6514)은 가상화 파트 팀원이 결정했다.
- 확인한 실제 상태
  - 가상화 파트 변경(13:48~13:59 KST, 우리가 한 것 아님): /etc/rsyslog.d/10-remote.conf에서 virtualization ruleset을 빼서 30-virtualization.conf(새 파일)로 옮겼다. UDP 5514 → /var/log/remote/virtualization.log + omfwd 127.0.0.1:6514. compose.yaml에 127.0.0.1:6514 게시, config.alloy에 `loki.source.syslog "virtualization"`을 추가했다.
  - rsyslog는 13:59:32 KST, **Alloy 컨테이너는 13:59:30 KST에 이미 다시 만들어졌다**(13:58 확인 시점에는 재시작 전이었다). Loki에 최근 15분 `source_kind=virtualization` 10,054줄. 우리는 Alloy·rsyslog를 재시작하지 않았다.
  - virtualization.log 유입 약 0.3MB/분. /etc/logrotate.d/virtualization(daily, maxsize 100M, rotate 14)이 있다. 디스크 여유 17G.
- 경로 판정
  - 정상 경로(UDP 5514 → virtualization_logs ruleset)는 network-events.jsonl이나 1514에 쓰지 않는다. **들어갈 경로 없음.**
  - 위험 경로: UDP 514의 network_logs ruleset은 출발지를 거르지 않는다(모든 주소에서 수신, UFW inactive). 가상화 장비가 실수로 기본 포트 514로 보내면 network-events.jsonl, network.log, Loki `source_kind=network`(잘못된 라벨)에 들어가고, 빌더 records(SQLite, 삭제하지 않음)에 쌓인다. 빌더는 인벤토리에 없는 출발지를 classify에서 버리므로 사건·AI·Discord로는 가지 않고 unclassified(source_not_in_network_inventory)로만 남는다. 다만 빌더가 매분 전체 records를 다시 계산하므로 양이 많으면 처리 시간이 늘어난다.
  - 저장소의 config/rsyslog/10-remote.conf는 가상화 파트 변경 전 내용(5514 ruleset 포함)이라 /etc와 다르다. 30-virtualization.conf는 저장소에 없다. README "가상화 로그는 기존 UDP 5514…" 문단도 예전 내용이다.
- 변경안(미적용, 승인 대기): network_logs ruleset에서 출발지로 거른다. 관리망 대역(예: 192.168.255.0/24)과 시험용 127.0.0.1만 기존 경로로 보내고, 나머지는 /var/log/remote/unexpected-514.log에만 남긴다(버리지 않음).

## 2026-11-19 14:14 KST 링크+OSPF 병합 ID = 가장 이른 이벤트 (운영 교체)
검증 수준: 합성 시험 + 운영 데이터 복사본 재생.
- 변경: scripts/incident_builder.py `preserve_earlier_id`와 호출부. 비교 기준을 도착 순서(`_index`)에서 (이벤트 시각, event_id)로 바꿨다. tests/test_ospf_link_order.py(5개, 새 파일). tests/test_incident_builder.py `test_cli_replay_and_lifecycle`의 ID 단언을 새 규칙으로 고쳤다(OSPF가 먼저 도착해도 더 이른 링크 Down이 ID가 되고, 예전 OSPF ID는 근거 이벤트로 남음). README.md.
- 백업: backups/pre-ospf-order-2026-11-19/.
- 검증: 138개 OK (스테이징, 교체 후 저장소 모두). lifecycle 8줄 전체 순열 40,320개 중 결과가 달라지는 순서: 교체 전 26,880개, 교체 후 0개. simulate 11/11(기본, shuffle+중복). 운영 복사본 재생 시 사건·진단 파일이 운영본과 같음. 14:14 / 14:15 타이머 success, state=ok.

## 2026-11-19 14:20 KST UDP 514 출발지 필터 준비 (미설치) + 저장소 rsyslog 동기화
검증 수준: 설정 문법 검사 + 분리된 rsyslogd 동작 시험. 운영 rsyslog 설정·재시작 없음.
- 514 출발지 현황(network-events.jsonl 전체, network.log, 60초 캡처): 127.0.0.1(7, 경로 시험), 192.168.255.1(2, n9k-1 mgmt0), 192.168.255.2(15, n9k-1 Ethernet1/1), 192.168.255.254(1, 호스트 자체 시험), 192.168.0.12(1, 2026-11-17 10:00 호스트 옛 주소에서 보낸 nms-test 시험 로그). 60초 캡처에는 패킷이 없었다(PNET 꺼짐). 필터를 켜면 192.168.0.12만 unexpected-514.log로 간다. n9k-1(.1, .2)은 그대로 통과한다.
- 후보 파일(config/rsyslog/proposed/): 10-remote.conf(= /etc 현재본 + `network_logs` 맨 앞 필터, 192.168.255.0/24·127.0.0.1 외에는 unexpected-514.log에 쓰고 stop), logrotate-unexpected-514.conf(size 50M, rotate 10, compress), nms-logrotate-unexpected-514.service/.timer(매시간).
- 검사: 운영 /etc 설정 묶음 복사본에 대해 `rsyslogd -N1`: 현재본·후보 모두 "End of config validation run", exit 0. rsyslogd AppArmor 프로필이 스크래치 경로 읽기를 막아서 같은 바이너리의 복사본으로 검사했다(cmp 동일). 분리된 rsyslogd(포트 25514, 출력은 스크래치, omfwd는 파일로 대체해 Loki로 가지 않음)로 보낸 결과: 127.0.0.1·192.168.255.254 → network.log/jsonl/fwd, 127.0.0.2·::1 → unexpected-514.log. AppArmor `/var/log/** rw`로 새 파일 쓰기 허용. logrotate: 60M 파일은 순환, 10M 파일은 유지.
- 주의: IPv6 출발지(예: ::1)는 필터에 걸린다(사용자 기준 대역에 없음).
- 저장소 동기화(운영 파일 변경 없음): config/rsyslog/10-remote.conf를 /etc/rsyslog.d/10-remote.conf와 같게 했다. README 가상화 문단을 현재 구성으로 고쳤다. 30-virtualization.conf 사본은 두지 않는다(가상화 파트 관리). 백업: backups/pre-repo-rsyslog-sync-2026-11-19/.
- 남은 일: 설치(파일 복사, timer enable)와 rsyslog 재시작은 가상화 파트와 시점을 맞춘 뒤 사용자 승인을 받아 한다.

## 2026-11-19 14:25 KST records 증가에 따른 처리 시간 추정 (확인만)
- 현재: records 26건(11-17 25건, 11-19 1건), 매분 실행 1초 미만. PNET 꺼짐, 장비는 n9k-1 하나.
- 합성 측정(스크래치, 새 레코드 없는 매분 실행, SNMP 없음, 토폴로지 포함, 사건 약 10%): 1k 0.22s / 5k 0.71s / 20k 3.46s / 50k 20.5s / 100k 78.6s(340MB). 대략 t ≈ 2.0e-5·N + 7.7e-9·N². 제곱 항은 integrate의 부분 복구 사건 검색(이벤트마다 전체 사건을 훑음)과 correlate_topology의 사건 쌍 비교에서 나온다(cProfile).
- SNMP 근거: 운영 InfluxDB에서 사건 하나당 n9k-1 조회 중앙값 505ms(인터페이스 전체 8,840 포인트). 매분 실행마다 모든 사건을 다시 조회하므로, 사건 120건이면 SNMP 조회만 약 60초다.
- 추정(사건 수는 가정): 현재 속도는 2주·한 달 모두 1초 미만. 실습 보통(500건/일, 사건 5건/일)은 2주 약 36s, 한 달 약 77s. 실습 많음(2000건/일, 사건 20건/일)은 2주 약 147s, 한 달 약 330s. 가상화 로그가 514로 잘못 들어오면(약 55만 건/일) 약 4시간 안에 60초를 넘는다.
- 60초를 넘으면 실행이 겹치지 않고 밀린다(oneshot, 잠금). 그만큼 사건 반영이 늦어진다. 대책은 나중에 정한다.

## 2026-11-19 14:29 KST UDP 514 출발지 필터 운영 적용
검증 수준: 운영 시험(필터에 걸리는 출발지만 사용).
- 사용자 승인 "514 필터는 지금 ㄱㄱㄱㄱ". 백업: backups/pre-514-filter-2026-11-19/etc_rsyslog.d_10-remote.conf.
- 설치: /etc/rsyslog.d/10-remote.conf(필터), /etc/nms/logrotate-unexpected-514.conf, /etc/systemd/system/nms-logrotate-unexpected-514.{service,timer}(enable --now, 다음 실행 15:00). `rsyslogd -N1` 통과, `logrotate -d` 오류 없음. 14:29:24 `systemctl restart rsyslog`.
- 확인: UDP 514·5514(v4/v6) 수신 중. 127.0.0.2 → 514 시험 1건은 unexpected-514.log에만 기록되었고, network-events.jsonl은 0바이트 증가(운영 입력에 시험 레코드를 넣지 않으려고 127.0.0.1 경로 시험은 하지 않음). 재시작 뒤 virtualization.log 계속 증가, Loki 최근 1분 virtualization 1,060줄. rsyslog 오류·denied 0건. n9k-1(192.168.255.1/.2) 실제 수신 확인은 PNET 복구 뒤 한다.
- 저장소: config/rsyslog/10-remote.conf = /etc 설치본. logrotate 설정은 config/rsyslog/, 타이머는 config/systemd/로 옮겼다(proposed/ 삭제). README·CLAUDE.md 갱신.

## 2026-11-19 15:05 KST 처리 구조 A + B1 + C 구현과 5초 타이머 준비 (스테이징, 운영 미적용)
검증 수준: 합성 시험 + 운영 데이터 복사본 재생.
- 사용자 결정: A(SNMP 조회 개선과 캐시) + B1(분류 캐시) + C(인덱스). B2 사건 동결은 보류. 실행은 5초 타이머이고, 변화 없는 실행은 출력하지 않는다(요약만). 5초를 넘긴 실행은 경고하고 연속 횟수를 센다. AI 최초 분석은 SNMP가 snmp_not_yet_updated를 벗어난 첫 시점과 감지 후 60초 중 먼저 오는 때다. 빌더는 표시만 하고, 호출은 다음 단계 작업기가 한다.
- 스테이징(scratchpad/stage12) 변경
  - scripts/incident_builder.py: interface_pattern, 단일 pushdown Flux, SnmpCache, classify_record / merge_unclassified / assemble, 분류 캐시(record_events, unclassified_groups, builder_meta), 인덱스, --quiet-unchanged / --summary-interval / --slow-threshold / --run-stats.
  - scripts/incident_state.py: detected_at, ai_ready_at(열 추가 마이그레이션), snmp_gate_open, ai_due 조건.
  - tests/test_processing_structure.py(22개), tests/reference/(변경 전 빌더 고정본).
  - config/systemd/network-nms-incident.{service,timer}: 5초, LogLevelMax=notice, --quiet-unchanged.
  - README "처리 구조".
- 검증
  - 160개 OK. 기존 138개와 재실행·되감기 동일성 포함. 캐시를 다시 만든 결과 = 증분 결과 = records 전체 재계산 결과(바이트 단위). 새 인덱스 구현 = 고정 기준본(무작위 80개 × 토폴로지 있음/없음, 시나리오 11개 × 순서 섞기 5회, lifecycle 순서 섞기 30회, 같은 bundle 밀집 입력).
  - simulate 11/11. topology_check errors=0.
  - 운영 입력 복사본 재생: 재실행·되감기 후 동일, quiet 모드는 출력 없음, 매 실행 0.17초.
  - 운영 SQLite 복사본 + 운영 입력(읽기만)으로 새 빌더 실행: 출력 4종이 운영과 바이트 단위로 같음. classify_cache=built, incident_state에 ai_ready_at 열 추가, records 26건 그대로.
  - systemd-run 임시 유닛으로 LogLevelMax=notice 확인: <5>·<4>만 남고 info·무접두어·systemd Starting/Finished는 빠짐.
  - SNMP 쿼리(n9k-1, 읽기 전용): 504ms → 20ms, 같은 인터페이스의 데이터 동일.
- 성능 측정: docs/perf-2026-11-19.md(사용자 요청으로 10만 건 일부와 프로파일링 전에 중단). 한계: 사건 1만 건 수준에서 매 실행 8~9초로 5초 타이머를 넘긴다. 대책 후보는 B2 사건 동결과 사건 조립 단계 최적화. 현재 실습 규모(일 수십~수백 건)에서는 해당하지 않는다.
- 정리: 측정용 스크래치 데이터(약 950MB)와 백그라운드 측정 작업을 정리했다.

## 2026-11-19 15:05 KST 처리 구조 A + B1 + C와 5초 타이머 운영 교체
검증 수준: 운영 시험(읽기·복사본 시험 포함).
- 사용자 승인 후 순서대로 진행: 백업 → 교체 → 테스트 → 5초 타이머 확인 → 느린 실행 경고 확인. 백업: backups/pre-5s-timer-2026-11-19/(운영 SQLite는 잠금 안에서 복사, integrity ok, /etc 유닛 포함).
- 교체(15:05:15): scripts/incident_builder.py, scripts/incident_state.py, tests/test_processing_structure.py, tests/reference/, README.md, config/systemd/network-nms-incident.{service,timer}. /etc/systemd/system에 유닛을 설치하고 daemon-reload, 타이머를 재시작했다.
- 테스트: 저장소 160개 OK.
- 5초 타이머(15:05:56~15:06:56): 60초 동안 12회 실행, 실패 0(Result=success). 실행 시간 평균 33ms·최대 163ms(빌더 내부 측정), 프로세스 전체 약 0.2초. journal에는 교체 직후 분류 캐시를 만든 실행 1줄만 PRIORITY 5로 남았다. 그 뒤 변화 없는 실행과 systemd Starting/Finished 줄은 없다.
- 느린 실행 경고: 운영 SQLite·입력 복사본을 systemd-run(LogLevelMax=notice)으로 실행. `--slow-threshold 0` 2회 → PRIORITY 4 `slow_run … consecutive=1`, `consecutive=2`. 기본 기준 1회 → PRIORITY 5 `slow_streak_end consecutive=2`. 통계: slow_total=2, slow_max_consecutive=2. 운영 통계는 0 그대로이고 복사본은 삭제했다.
- 실행 통계 저장 방식: builder_meta의 `run_stats` 한 행을 실행마다 덮어쓴다(현재 요약 창, 누적·연속 slow 횟수). 실행마다 행이 쌓이지 않는다.

## 2026-11-19 15:15 KST 실행 통계 시간 요약(run_hourly) 운영 교체
검증 수준: 합성 시험 + 운영 시험.
- 사용자 선택 "시간 요약만 추가": 실행마다 행을 쌓지 않는다. 현재 시간대 집계는 run_stats 안에 두고, 시간이 바뀌면 run_hourly 1행(runs, avg_ms, max_ms, failed, slow)을 쓰고 30일 지난 행을 지운다(한 시간에 한 번). 실패 수는 예외로 끝난 실행(별도 연결, 최선)과 state=error.
- 변경: scripts/incident_builder.py, tests/test_run_hourly.py(4개), README.md. 백업: backups/pre-run-hourly-2026-11-19/.
- 검증: 스테이징·저장소 모두 164개 OK. 운영 SQLite 복사본에서 출력 4종이 운영과 바이트 단위로 같음. 교체(15:15:27) 뒤 타이머 success, 분류 캐시 rebuilt 1회(코드 지문 변경), 10분 요약 줄 `summary runs=121 changed=1 avg_ms=26 max_ms=163 slow=0` 확인.

## 2026-11-19 15:30 KST Discord 알림 작업기 구현 (스테이징, 운영 미설치, dry-run 기본)
검증 수준: 합성 시험(로컬 가짜 Discord 서버). 실제 Discord로는 보내지 않았다.
- 스테이징(scratchpad/stage14): scripts/notify_discord.py(새 파일). scripts/incident_state.py: notify_ready, (종류, notify_hash)별 재시도, 감지·복구는 계속 시도, 나머지는 3회 실패 후 포기, notify_failed_key / notify_next_retry_at 열. scripts/incident_builder.py: run_hourly notify_sent / notify_failed / notify_gave_up, record_notify. config/notify.yaml, config/systemd/network-nms-notify.service, 빌더 서비스 ExecStartPost(-, --no-block). tests/test_notify_discord.py(18개). README "Discord 알림 작업기".
- 사용자 추가 요구 반영: allowed_mentions {"parse": []}, [SYNTHETIC] 접두어, 상태별 색, Grafana Explore 링크(config grafana_url, 없으면 생략), PATCH 404 → 사건 ID를 넣은 새 메시지와 새 ID 저장, 감지·복구 15분 간격 계속 재시도, 갱신은 3회 후 포기, run_hourly 집계, embed 길이 제한(앞 8개 + "외 N개").
- 구현 중 추가: 환경변수 DISCORD_WEBHOOK이 있으면(빈 값이어도) .env를 읽지 않는다(저장소 테스트가 진짜 webhook을 쓰지 않도록). 합성 inventory로 --send를 하려면 --allow-synthetic-send가 필요하다. 장비 장애 후보 사건 제목은 후보 장비로 쓴다(CC1 전체 Down의 루트가 이웃 2F1 포트였음). Grafana 링크에 후보 장비를 포함하고 LogQL에 맞는 이스케이프를 쓴다.
- 검증: 182개 OK. 합성 시나리오 3개를 가짜 Discord로 보낸 요청과 dry-run 기록이 같다. 결과는 docs/notify-samples-2026-11-19.json.
  - CC1 E1/4: POST 주황 → PATCH 초록.
  - 1F1 업링크: POST 빨강 → PATCH 노랑 → PATCH 초록.
  - CC1 전체 Down: POST 빨강 "장비 장애 후보 — CC1 (미확정)".
- 관찰: 1F1 시나리오가 완전 복구될 때 분석 v1 → v2. 원인은 복구가 아니라 EEM marker 장비의 진단 상태가 pending(감지 후 60초 이내)에서 missing으로 바뀐 것이다(설계대로 analysis_hash에 포함). AI를 붙이면 AI 시작(최대 60초)과 진단 창 종료(60초)가 겹쳐 사건당 AI가 1회 더 불릴 수 있다. 개선 후보: AI 시작 조건에 "진단 pending이 아님"을 추가.

## 2026-11-19 15:40 KST Discord 실제 전송 시험 (합성 시나리오 1건)
검증 수준: 운영 Discord 채널 전송 시험(합성 사건). 운영 사건·상태 DB는 쓰지 않았다.
- 사용자 승인. 스크래치 임시 파이프라인(합성 inventory)에서 stage14 작업기를 `--send --allow-synthetic-send`로 실행했다. webhook은 .env에서 읽어 환경변수로만 넘겼고, 출력에는 남기지 않았다.
- 시나리오 CC1 E1/4 단일 Down → 복구(사건 2b4aeea4f41f4d28c8d2).
  1. 감지: POST 성공, message_id 1572861693934182533 저장.
  2. 복구: 같은 메시지를 PATCH, 성공, message_id 그대로.
  3. 다시 실행하면 due=0, 보낸 것 없음.
- 확인 필요(사용자): 채널에 "[SYNTHETIC] 감지 → 복구" 메시지 1개(주황 → 초록), 멘션 없음, Grafana 링크 동작.
- 작업기 운영 설치는 하지 않았다(다음 승인 대상, 설치해도 dry-run 기본).

## 2026-11-19 15:35 KST [자율 진행 1단계] AI 시작 조건 보강 + 알림 작업기 코드 반영 (운영 교체)
검증 수준: 합성 시험 + 운영 데이터 복사본 재생.
- 사용자 지시(2026-11-19): AI 분석 단계 전까지는 승인 없이 진행하고 마지막에 한 번 보고. 규칙: 백업 → 교체 → 전체 테스트 → 타이머 확인. 실패하면 되돌리기. 데이터 삭제·초기화, 장비·가상화 파트 변경, rsyslog/Alloy/Loki 재시작은 하지 않는다.
- AI 최초 분석 = (SNMP가 snmp_not_yet_updated를 벗어남 AND 진단이 pending 아님) 또는 감지 후 60초. scripts/incident_state.py `ai_gate_open()`. tests/test_ai_gate_diag.py(4개): 진단 pending이면 대기, 진단 수신 시 즉시, 1F1 업링크 시나리오에서 AI 호출 2회 → 1회, 진단 미대상 장비는 기다리지 않음.
- 기존 테스트 수정 1건: tests/test_incident_state.py CliStateTest의 첫 실행 기대값 `ai_due=1` → `ai_due=0`. 합성 inventory에서 CC1은 marker 장비라 감지 직후 진단이 pending이고, 새 규칙에서는 AI가 기다리는 것이 맞다. notify_due=1(감지 알림은 즉시)은 그대로.
- 함께 반영(stage14 작업기 코드, 아직 실행 안 됨): scripts/notify_discord.py, config/notify.yaml, tests/test_notify_discord.py, incident_state 알림 재시도 정책과 열(notify_failed_key, notify_next_retry_at), 빌더 run_hourly 알림 칸과 record_notify. 저장소 config/systemd의 network-nms-incident.service(ExecStartPost)와 network-nms-notify.service는 갱신했지만 /etc 설치는 3단계에서 한다(그 사이 저장소와 /etc가 잠시 다름). 작업기가 변화 있을 때만 <5>로 출력하도록 고쳤다(LogLevelMax=notice).
- 백업: backups/pre-ai-gate-notify-code-2026-11-19/.
- 검증: 스테이징 186개 OK. 운영 SQLite 복사본 실행에서 출력 4종이 바이트 단위로 같고, 작업기 dry-run은 would_send=0. 교체(15:35:28) 뒤 저장소 186개 OK. 타이머는 30초 동안 6회 실행, failed 0, slow 0, Result=success. journal에는 분류 캐시 rebuilt 1줄과 10분 요약만 남았다.

## 2026-11-19 15:45 KST [자율 진행 2단계] 실장비 연동 체크리스트 작성
검증 수준: 문서 작업(코드 변경 없음).
- docs/integration-checklist.md: 1) 장비 등록·수신, 2) 로그 형식, 3) EEM, 4) 토폴로지·연쇄 장애, 5) SNMP, 6) 알림·AI 순서로 정리했다. 항목마다 확인 방법, 기대 결과, 확인 후 바꿀 곳, 상태를 적었다. 출처는 incident_builder.py의 unverified_format·제안값 상수, incident_state.py 제안값, docs/eem/*, topology-handoff.md, README, WORKLOG.
- 새로 찾은 항목: R-6 Alloy `loki.relabel "network"`의 장비 라벨 규칙이 n9k-1 IP뿐이다. 새 장비는 Loki에서 device=<IP>가 되어 Discord의 Grafana 링크에 로그가 보이지 않는다. Alloy 설정 변경과 재시작이 필요하므로 하지 않고 보고한다. S-1 Telegraf는 n9k-1만 수집하고, device 태그를 inventory 이름과 같게 둬야 한다.
- CLAUDE.md 작업 규칙 11 추가: 새 기능에서 실기 확인 항목이 생기면 integration-checklist.md에 계속 추가한다.

## 2026-11-19 15:39 KST [자율 진행 3단계-1] 알림 작업기 운영 설치 (dry-run)
검증 수준: 운영 시험.
- 백업: backups/pre-notify-install-2026-11-19/(/etc 유닛, 운영 SQLite).
- 설치(15:38:48): /etc/systemd/system/network-nms-notify.service(dry-run), network-nms-incident.service(ExecStartPost=-/usr/bin/systemctl start --no-block network-nms-notify.service). daemon-reload.
- 테스트: 저장소 186개 OK.
- 확인: 10초 동안 빌더 2회·작업기 2회 실행, 둘 다 Result=success, 실패 0. data/notify/dry-run.jsonl 생성(운영 사건 0건이라 내용 없음).
- 처음에 `systemctl show -p ExecMainStartTimestamp`가 비어 있어 작업기가 안 도는 줄 알았다. 작업 대기열(list-jobs)과 상태 폴링으로 실행을 확인했다. 실행 여부는 이 방법으로 본다. 작업기 오류 출력은 LogLevelMax=notice라 <5>/<4>/<3> 줄만 남는다.

## 2026-11-19 15:42 KST [자율 진행 3단계-2] 알림 작업기 실제 전송(--send) 전환
검증 수준: 운영 시험(운영 사건 0건이라 실제 전송은 아직 없음).
- 전환 전 확인(운영 환경)
  - 작업기에 합성 inventory로 운영 경로를 주면 `--send --allow-synthetic-send`를 줘도 거부(exit 2).
  - 빌더에 합성 inventory로 운영 경로를 주면 거부(exit 2).
  - 운영 inventory 합성 행 0, 192.0.2.x 0. 운영 incident_state 0행. records 중 192.0.2.x 0.
- 변경: config/systemd/network-nms-notify.service ExecStart `--send`(합성 허용 옵션 없음, 운영 inventory). tests/test_notify_discord.py 유닛 기대값을 "--send 있음, --allow-synthetic-send 없음, --inventory 없음"으로 수정. README.
- 백업: backups/pre-notify-send-2026-11-19/.
- 검증: 스테이징 186개 OK, 교체(15:42:39) 뒤 저장소 186개 OK. 15초 동안 빌더 3회·작업기 3회 실행, 둘 다 success, run_hourly 현재 시간대 failed 0, notify_sent 0 / notify_failed 0.
- 남은 확인: 실제 장비 사건의 첫 알림(integration-checklist N-3, N-4).

## 2026-11-19 16:00 KST Alloy 장비 라벨 규칙 생성 스크립트 (R-6, 적용 안 함)
검증 수준: 합성 시험 + 문법 검사. 운영 config.alloy는 바꾸지 않았고 Alloy도 재시작하지 않았다.
- scripts/alloy_device_labels.py(새 파일): inventory.csv의 source_kind=network 행으로 `loki.relabel "network"` 안의 IP별 device/environment 규칙을 만들어 config/alloy/config.alloy.candidate에만 쓴다. 블록 밖(가상화 수신기 등)은 그대로 복사한다. 라이브 설정 경로로 출력하려 하면 거부한다. 같은 결과를 다시 넣어도 같은 결과가 나온다.
- tests/test_alloy_device_labels.py(4개). 전체 190개 OK.
- 현재 inventory로 만든 후보: n9k-1(.1|.2)과 server-test 규칙. 운영 설정과 의미가 같다(정규식 표기와 표시 주석만 다름). `alloy fmt` OK. missing_ip는 토폴로지 14대. 확인용 후보 파일은 지웠다.
- docs/integration-checklist.md R-6에 적용 절차를 적었다: IP 입력 → 생성 → diff → fmt → 백업 → 적용 → 재시작(가상화 파트와 시점 합의, 승인 후) → 확인.

## 2026-11-19 16:05 KST GPT 분석 작업기 설계·구현 (스테이징, dry-run만, 승인 대기)
검증 수준: 합성 시험(가짜 OpenAI·Loki 서버). 실제 API 호출은 하지 않았다. 운영에는 설치하지 않았다.
- 스테이징(scratchpad/stage18)
  - scripts/ai_analyze.py(새 파일): 대상은 ai_due이고 pending인 사건. dry-run이 기본으로 data/ai/dryrun/<사건>-v<버전>.json(system prompt, payload, 응답 스키마, 추정 입력 토큰)을 쓴다. --call이면 Chat Completions json_schema strict로 호출하고, 결과를 검증해 ai_results에 저장한 뒤 ai_finish를 기록하고 Loki(source_kind=incident_summary)에 남긴다. 하루 호출 상한, 실행당 상한, 모델 미설정·키 없음이면 호출 거부.
  - incident_state: notified_ai_status 열. AI 최종 실패도 같은 메시지를 갱신한다.
  - notify_discord: ai_summary()가 AI 칸에 원인 후보 1~2개와 읽기 전용 확인 명령 3개까지 쓴다. 실패하면 "AI 분석 실패 — 기본 정보로 판단".
  - config/ai.yaml(model 비어 있음), config/systemd/network-nms-ai.service(dry-run), 빌더 ExecStartPost에 AI 작업기 추가.
  - tests/test_ai_analyze.py(14개). 전체 204개 OK.
- 구현 중 고친 것: payload 크기 상한에서 원본 로그가 먼저 잘리던 순서를 바꿔, EEM 출력 → EEM 항목 → 토폴로지 세부 → 로그 → 영향 대상 순으로 줄인다. 상한을 지킬 수 없으면 over_limit로 표시한다.
- 합성 dry-run 3건(docs/ai-dryrun-samples-2026-11-19/): CC1 E1/4 약 1,300 토큰, 1F1 업링크 약 2,900 토큰, CC1 전체 Down 약 3,800 토큰(줄임 표시 있음). 추정치는 문자 수 기반이다. API 키 문자열 없음을 확인했다.
- 체크리스트 N-6~N-9 추가·갱신.

## 2026-11-19 18:50 KST GPT 분석 작업기 운영 설치 (dry-run) · 모델 선택

- 모델: 사용자 예산 "100회 약 10달러" 기준으로 `gpt-5.5-2026-04-23`(날짜 고정 스냅샷) 선택. `/v1/models` 조회(토큰 비용 없음, 키 미출력)로 이 키에서 사용 가능함을 확인했다. 가격은 공개 목록 기준 입력 $5 / 출력 $30 per 1M(공식 가격표 재확인 필요). 추론형이라 `max_output_tokens` 1500 → 3000(숨은 추론 포함), `reasoning_effort: low`. 호출당 최악 약 $0.11, 보통 약 $0.05로 예상.
- 코드 추가(스테이징, 테스트 먼저): `reasoning_effort` 설정(비우면 파라미터 생략), `ai_results.usage`에 응답한 정확한 모델명·finish_reason 기록. 테스트 2개 추가, 전체 206개 OK.
- `loki_push_url`: `http://172.18.0.2:3100/loki/api/v1/push`(Loki 컨테이너 IP, 체크리스트 N-7).
- 사본 재생: 운영 SQLite 사본에서 빌더 → AI dry-run → 알림 dry-run. `notified_ai_status` 열·`ai_results` 테이블 생성, records 26건 유지, due 0.
- 백업: backups/pre-ai-worker-2026-11-19/(변경 파일, /etc 빌더 유닛, SQLite 백업 API 사본).
- 교체: scripts/ai_analyze.py·incident_state.py·notify_discord.py, config/ai.yaml, AI·빌더 유닛(저장소·/etc), tests/test_ai_analyze.py, README(GPT 분석 작업기 절, 현재 구현 범위 표). 체크리스트는 운영 쪽이 최신이라 교체하지 않고 N-6·N-7만 갱신. data/ai/dryrun 생성. daemon-reload, systemd-analyze verify 문제 없음.
- 전체 테스트 206개 OK. 타이머: 5초 실행 계속, AI 유닛이 빌더 뒤에 실행됨(12초 동안 InvocationID 3~4개), 실패 유닛 없음. 운영 사건 0건이라 dry-run 파일 0개, ai_results 0행.
- 유닛은 아직 dry-run(`--call` 없음). CLAUDE.md 테스트 수 206, AI 줄 추가. dry-run 샘플 3건의 model·max_output_tokens 표시 갱신(payload 동일).
- 실호출 시험 준비: 스크래치 `ai-trial/run_trial.py`(합성 3개, 스크래치 경로·설정, Loki push 끔, 시나리오당 1회). dry-run 모드 확인: 3개 모두 AI 시작 가능, 추정 입력 1,218 / 2,123 / 3,632 토큰. 키 문자열이 어떤 파일에도 없음, 운영 data/ai·ai_results 변화 없음. **실제 호출은 사용자 허락 대기.**

## 2026-11-19 19:05 KST GPT 실호출 시험 (합성 3건, 사용자 허락)

- 실행: 스크래치 `ai-trial/run_trial.py --call`(스크래치 경로, Loki push 끔, 시나리오당 1회). 운영 data/ai·ai_results 변화 없음, 키 문자열 노출 없음.
- CC1 E1/4 단일: ok, `gpt-5.5-2026-04-23`, 입력 1,282(추정 1,218), 출력 1,623, 약 $0.055.
- 1F1 업링크 전체: ok, 입력 2,521(추정 2,123), 출력 2,263, 약 $0.081.
- CC1 전체 Down: **실패 TimeoutError**(timeout_sec 30). 상태는 pending·재시도 예정이라 Discord 칸은 "분석 대기"(최종 실패 아님, 설계대로).
- 품질: 스키마 통과. 사실/추정 분리, 미검증 토폴로지·EEM pending·SNMP 없음 명시, 장비 장애 후보 미확정, 단일 멤버를 전체 장애로 보지 않음, 설정 변경 제안은 changes_config=true로 표시. reasoning_tokens 0.
- 발견: (1) 30초 타임아웃이 큰 사건에 부족. (2) 답이 길다(사실 11~13개, 명령 10~13개, 출력 1.6~2.3천 토큰으로 상한 3000에 가까움). (3) 명령 한 칸에 `;`로 여러 명령을 묶어 Discord에서 잘림. 수정안은 사용자 승인 대기.

## 2026-11-19 19:25 KST 실호출 시험 후속 수정 (사용자 승인) · 운영 교체

- 테스트 먼저(4개 추가, 전체 210개 OK): 프롬프트 분량 제한(사실 8 / 원인 3 / 누락 6 / 명령 6 / 복구 4, 명령은 항목당 하나), `timeout_sec` 30 → 90, AI 유닛 `TimeoutStartSec=300`(2건 × 90초 + 여유), Discord AI 칸에서 `;`·줄바꿈으로 묶인 명령을 나눠 읽기 전용만 3개 표시, AI 칸에 "영향:" 줄 추가(원인 후보와 함께 표시).
- 백업 backups/pre-ai-trial-fix-2026-11-19/ → 교체(ai_analyze.py, notify_discord.py, ai.yaml, AI 유닛 저장소·/etc, tests) → daemon-reload, verify 문제 없음 → 전체 테스트 210개 OK → 타이머·AI 유닛 정상 실행, 실패 유닛 없음. 유닛은 여전히 dry-run.
- 종단 시험 준비: 스크래치 `ai-trial/run_e2e.py`(합성 CC1 전체 Down → 실제 Discord 감지 메시지 → GPT 1회 → 같은 메시지에 AI 칸 수정). 실행은 권한 확인에서 막혀 사용자 확인 대기.

## 2026-11-19 19:40 KST Discord + GPT 종단 시험 (합성 CC1 전체 Down, 사용자 허락)

- 스크래치 `ai-trial/run_e2e.py`: 감지 메시지 전송(+3초) → AI 시작 조건 대기 → GPT 1회 성공(+84초, 호출 18.2초) → 같은 메시지 PATCH로 AI 칸 수정. ai_status=success, notified_state=updated.
- 사용량: 입력 5,016, 출력 1,278 토큰, 약 $0.063. 분량 제한 지켜짐(사실 8 / 원인 3 / 누락 6 / 명령 6 / 복구 4), 묶인 명령 0개. 이전 시험의 30초 타임아웃 문제 해소.
- 입력 토큰 추정(문자 수 기반)이 이 사건에서 실제보다 약 30% 적게 나옴 → 체크리스트 N-9 경계. 비용 판단에는 영향 작음, 필요하면 계수 보정.
- 키·webhook 문자열 노출 없음, 운영 데이터·Loki 변화 없음. 채널에 [SYNTHETIC] 메시지 1개가 감지 상태로 남음.
- 운영 유닛은 여전히 dry-run. `--call` 켜기는 사용자 결정 대기.

## 2026-11-19 20:50 KST AI 판단 품질 개선 (사용자 피드백) · 전후 비교 · 운영 교체

- 요구: 확신 기준(확정=직접 증거만 / 높음=독립 근거 여럿 / 중간=단일 출처·일부 누락 / 낮음=시간 일치뿐), 원인과 영향(결과 이벤트) 구분, 주 원인 1개 + 필요 시 대안 1개, 운영자 언어(내부 필드명 금지), 실행 가능한 장비에서 OS별 명령(장애 후보는 콘솔/PNET 먼저), 단정형, "추정"은 Discord 꼬리말 1회, 미검증 경고는 주의 칸 1회, Discord AI 칸 형식(원인/영향/먼저 할 일).
- 구현(테스트 먼저):
  - 프롬프트 재작성, 응답 스키마 v2: cause_candidates(확신 확정/높음/중간/낮음, basis, undetermined), derived_events, caution, first_actions 추가.
  - payload에 devices(OS, 역할, 이 사건에서 로그를 보냈는지, 장애 후보 여부, 장애 후보 쪽으로 잃은 링크 수) 추가. 크기 상한에서는 로그·대상 뒤에 줄이고, 줄일 때 후보·역할별 대표(예: 남은 vPC peer)를 남김.
  - enforce(): 직접 증거(재시작/관리자 shutdown 로그, EEM 출력)가 없으면 "확정"을 "높음"으로 낮추고 adjustments에 기록(운영자 표시에는 안 나옴), 목록 상한 적용.
  - judge_problems(): 운영자 규칙 점검기(내부 필드명, "추정" 반복, 모호한 표현, OS 문법, 장애 후보에서 명령, 시나리오 기대값). tests/ai_expectations.json에 CC1 전체 Down / CC1 E1/4 단일 / 1F1 업링크 전체의 예상 판단.
  - Discord: AI 칸 "원인 (확신) — 근거 / 미확정 / 대안 / 영향 + 결과 이벤트 연결 / 먼저 할 일 1)~3)", 꼬리말에 "AI 분석은 추정이며 확정이 아님"(AI 결과가 있을 때만), 주의 칸 문구를 "토폴로지 연결 미검증 — 임시 연결표 기준으로 묶음"으로.
- 교체 1: backups/pre-ai-judgment-2026-11-19/ → 교체 → 217개 OK → 타이머 정상.
- 전후 비교(GPT 3회, 약 $0.19, Discord는 CC1 전체 Down 1건만 전송):
  - CC1 전체 Down: 전 확신 낮음·원인 3개·규칙 위반 12건 → 후 "코어 CC1 장비 단위 장애(확신 높음)", 세부 원인 미확정, 위반 0건. 입력 5,695 / 출력 1,600, $0.077.
  - 1F1 업링크 전체: 전 확신 낮음·위반 8건 → 후 "Access 1F1 장비 단위 장애(확신 높음)", Po11 Down은 결과로 연결, 1F1 콘솔 먼저, 위반 0건. $0.061.
  - CC1 E1/4 단일: 전 위반 4건 → 후 2건. 모델이 "확정"을 냈고 코드가 "높음"으로 낮춤(기대는 중간). "단절은 확인되지 않았다"는 점검기 오탐. $0.054.
- 후속 수정(테스트 2개 추가, 219개 OK): 조정 메모가 Discord 미확정 줄에 섞이던 버그 수정(adjustments로 분리), 점검기의 부정문 오탐 수정, 프롬프트 보강(링크 Down 로그는 사건 증명이지 원인 증명이 아님, 장비 한 대 로그만 있으면 "중간", derived_events는 운영자에게 중요한 순서로·같은 종류는 묶기, basis 80자·action 40자). 교체 2: backups/pre-ai-judgment2-2026-11-19/ → 219개 OK → 타이머 정상. 보강 프롬프트의 실호출 확인은 사용자 허락 대기.
- 운영 유닛은 여전히 dry-run.

## 2026-11-19 21:05 KST 판단 개선 확인 호출 · 하루 상한 표시 · 운영 `--call` 전환 (사용자 승인)

- 확인 호출 2회(Discord 전송 없음, 스크래치 경로): CC1 E1/4 단일 → 확신 중간, 위반 0건, 입력 2,404 / 출력 953, 약 $0.041. CC1 전체 Down → 확신 높음, peer-link Down이 첫 결과 이벤트, 위반 0건, 입력 5,884 / 출력 1,213, 약 $0.066. 합계 약 $0.106. 두 결과 모두 기대값과 맞아 사용자 지시대로 운영 전환 진행.
- 하루 상한 표시(테스트 먼저, 3개 추가): 상한에 걸리면 남은 사건을 `ai_last_error=daily_cap`, 다음 KST 0시 재시도로 미룸(시도 횟수 증가 없음). 알림 쪽은 이를 "capped"로 보고 같은 메시지를 한 번 고쳐 AI 칸에 "오늘 AI 분석 한도 초과 — 기본 정보로 판단"을 표시(실제 Discord 요청 본문까지 테스트). 다음 날 분석이 성공하면 다시 결과로 고침. 하루 50회는 그대로.
- AI 유닛 `ExecStart`에 `--call`, 유닛 테스트도 `--call` 확인으로 변경. 전체 222개 OK.
- 사본 리허설: 운영 SQLite 사본에서 `--call` 실행 → due=0, 오류 없음(운영 사건 0건이라 호출 없음).
- 백업: backups/pre-ai-call-2026-11-19/(incident_state.py, notify_discord.py, ai_analyze.py, test_ai_analyze.py, AI 유닛 저장소·/etc 사본, SQLite). 교체 → daemon-reload, verify 문제 없음 → 전체 테스트 222개 OK → 타이머 확인: 0.25초 간격 관찰에서 빌더 5초마다 실행, 매번 약 0.4초 뒤 AI·알림 유닛 실행 후 0.3~0.4초에 종료. 경고·오류 로그 없음, 실패 유닛 없음. (이전의 "실행 횟수가 적다"는 관찰은 종료 후 InvocationID가 비워지는 것을 느린 간격으로 본 표본 부족이었음.)
- README(GPT 절: 운영 전환, 하루 상한, 판단 기준), CLAUDE.md(테스트 222개, AI 줄), 체크리스트 N-6·N-8 갱신.
- 되돌리기: backups/pre-ai-call-2026-11-19/의 파일을 제자리로 복사하고 /etc 유닛 복원 후 daemon-reload.

## 2026-11-19 21:15 KST 운영 스크립트 종단 확인 (합성 1F1 업링크 전체 Down, 사용자 요청)

- 스크래치 경로 + 운영 스크립트(`--call` 전환 후 버전)로 실행. 감지 메시지 전송(+1초) → AI 시작 조건 충족 후 GPT 1회 성공(+79초) → 같은 메시지 수정(+80초). ai_status=success, notified_state=updated.
- 입력 3,741 / 출력 1,155 토큰, 약 $0.053. 기대값 점검 결과는 보고에 기록. 운영 사건 데이터·Loki 변화 없음.

## 2026-11-20 09:00~10:10 KST Grafana 대시보드 5개 · 사건 이력 Loki 기록 · Discord 링크 (사용자 요청, 단계별 승인 없이 진행)

- 요구사항: 사용자 메시지의 화면 5개(저장소에 별도 요구사항 문서는 없음). 공통: provisioning JSON, 기존 Loki·InfluxDB, Asia/Seoul, 변수 environment(network/synthetic)·device·interface, 가상화 로그 제외, No data·수집 실패·counter_suspect를 0과 구분.
- 시작 전 확인: Loki에 `source_kind=incident_summary` 줄 **없음**(운영 사건 0건, 합성 시험은 Loki 기록을 꺼 두었음). → 사건 이력 기록 추가.
- 구현(테스트 먼저 작성·통과 확인):
  - `scripts/incident_summary.py`(신규): AI 작업기 실행마다(dry-run·--call 모두) 바뀐 것만 Loki로. record=state/ai/evidence/open/unclassified, 라벨 environment·incident_id·device(장비 장애 후보는 후보 장비). open·unclassified는 1시간마다 재전송. 보낸 항목은 SQLite `loki_sync`. 잠금 안에서 준비, 잠금 밖에서 전송, 성공 후 기록. 기존 ai_analyze의 부분 push(push_loki)는 이 모듈로 통합.
  - `scripts/notify_discord.py`: `incident_dashboard_uid`가 있으면 Grafana 링크를 사건 이력 대시보드(var-environment, var-incident_id, 장애 5분 전~now)로. `config/notify.yaml`에 `incident_dashboard_uid: nms-incidents`.
  - `scripts/grafana_dashboards.py`(신규): inventory·synthetic inventory·topology-links.csv → `config/grafana/provisioning/dashboards/nms-{overview,device,logs,traffic,incidents}.json`. 역할은 LogQL label_format 템플릿·Flux dict로, Port-channel 멤버는 Flux if-chain으로 생성.
  - 테스트: test_incident_summary.py 7, test_grafana_dashboards.py 8, test_notify_discord.py +1. 전체 238개 OK.
- 구현 중 고친 것(Grafana API 실측):
  - Flux `import`가 변수 선언 뒤에 있어 장비·인터페이스 변수가 비었음 → import 먼저.
  - 인터페이스 필터 `contains()`가 저장소로 내려가지 않아 시간 초과 → `=~ /^${interface:regex}$/`(All = `.*`).
  - Port-channel 패널의 행마다 `dict.get`이 하루치 한 장비에 62초 → if-chain으로 0.07초.
  - bps·오류 행 수가 하루 34만 → `aggregateWindow(v.windowPeriod)`.
  - "열린 사건 수"가 두 값으로 나옴(`| json`이 모든 필드를 라벨로 만들어 줄마다 다른 시계열) → `| json v="필드" | unwrap v`.
  - 장비 장애 후보 사건의 루트 장비가 이웃(ASAv12)으로 기록됨 → 후보 장비(CC1), 첫 로그 장비는 first_log_device.
- 운영 교체 1: backups/pre-dashboards-2026-11-20/ → 사본 리허설(가짜 수신기로, 운영 Loki 중복 방지: 2줄 후 0줄) → 교체 → 전체 테스트 OK → 타이머·유닛 정상. 운영 Loki에 network open(0건)·unclassified(25건) 줄 기록 확인. Grafana가 대시보드 5개 로드.
- 운영 교체 2(위 마지막 두 수정): backups/pre-dashboards-fix-2026-11-20/ → 교체 → 238개 OK → 타이머 정상, 경고 없음.
- systemd 경고: 08:35(snap 갱신·apt-daily 무렵)부터 "unit file changed on disk, daemon-reload" 경고가 5초마다 났음. NMS 유닛 파일은 저장소와 동일했고 바뀐 것이 없어 `systemctl daemon-reload`만 실행(서비스 재시작 없음) → 경고 0.
- 합성 검증(`data/validation/2026-11-20/dashboards/`, sim_run=dash-094137): A CC1 E1/4 Down→60초 뒤 복구(now-30m), B 1F1 업링크 전체 Down(now-20m), C CC1 전체 Down(now-10m)을 한 입력·한 SQLite로 처리. Loki source_kind=synthetic 65줄, InfluxDB nms_synthetic 5,914점. AI는 새 호출 없이 2026-11-19 실호출 결과를 재사용(usage.replayed_from).
  - 관찰: A의 복구 로그를 B·C 뒤에 늦게 넣자 CC1 E1/4 상태가 다시 계산되어 B의 사건 ID가 바뀌고 옛 ID는 superseded·alias로 남음(설계대로. 실제로는 복구 로그가 20분 늦게 올 때만 생김).
  - Grafana API(/api/ds/query) 결과: synthetic 정상 31·No data 1(CPU·메모리, 수집 미구성)·텍스트 2·오류 0. network 정상 22·No data 10(사건 0건 관련 7, NMSDIAG 2, Port-channel 1 — 모두 예상)·텍스트 2·오류 0. 변환(transformations)은 브라우저에서만 실행되므로 API로는 확인하지 않음(체크리스트 G-8).
  - 값 확인: 열린 사건 감지 2·부분 복구 0·합계 2, A 이력 감지(분석 대기) → 복구(분석 완료·확신 중간), C 루트 CC1·확신 높음, 합성 SNMP는 수집이 끝난 지 약 10분이라 "응답 없음". 실장비 n9k-1 24시간 카운터 판정: counter_suspect 6개·counter_invalid 2개 인터페이스, 리셋 1건 → bps 그래프에서 빈칸.
- 문서: README "Grafana 대시보드" 절·현재 구현 범위 표, CLAUDE.md(테스트 238개, 사건 이력·Grafana 줄), 체크리스트 7) G-1~G-9 추가와 N-2·N-7 갱신.
- 재시작: Grafana·rsyslog·Alloy·Loki·Telegraf·InfluxDB 모두 재시작하지 않음(대시보드는 파일 프로비저닝이 30초마다 다시 읽음).

## 2026-11-20 10:20 KST 대시보드 검증 도구 저장소 반영 (사용자 승인 "가자")

- `scripts/verify_dashboards.py`(신규): 모든 패널·변수 쿼리를 Grafana /api/ds/query로 실행해 정상 / No data / 오류 표와 요약(오류 있으면 종료 코드 1). 읽기 전용, 관리자 암호는 .env에서만 읽고 출력하지 않음, .env가 없으면 거부.
- `scripts/dashboard_synthetic.py`(신규): 합성 시나리오 3개를 한 파이프라인으로(복구 로그는 시간 순서대로 도착). data/validation 아래만 사용(운영 경로 거부), OpenAI 호출 없음, `--ai-replay`로 이전 실호출 결과 재사용 선택.
- 테스트 test_dashboard_tools.py 6개(보간 형식, 판정, 모든 대시보드 변수 치환, 운영 경로 거부, 복구 분할, OpenAI 미호출). 전체 244개 OK.
- 교체: 새 파일 3개만(되돌리기 = 삭제), SQLite 백업 backups/pre-dashboard-tools-2026-11-20/ → 교체 → 244개 OK → 타이머·유닛 정상.
- 운영 경로에서 실행: network 정상 22·No data 10·오류 0·텍스트 2, synthetic(CC1, 최근 3시간) 정상 31·No data 1·오류 0·텍스트 2 — 09:50 검증과 같음. 합성 투입 스크립트는 이번에 실행하지 않음(데이터는 09:41 투입분이 남아 있음).
- README "Grafana 대시보드" 절에 검증 도구, CLAUDE.md 테스트 244개·검증 규칙, 체크리스트 7) 머리말에 검증 방법 추가.

## 2026-11-20 10:30 KST 대시보드 체크리스트 분리 (사용자 요청)

- `docs/grafana-checklist.md`(신규): integration-checklist.md 7)의 G-1~G-9를 옮기고, 시작 전 확인(생성기 --check, verify_dashboards.py), No data 원인 표, 합성 환경 확인 절차, 결과 기록 양식을 추가.
- integration-checklist.md 7)은 새 문서 안내만 남김(같은 내용을 두 곳에 두지 않음). README·CLAUDE.md(미완료 항목, 규칙 11)·verify_dashboards.py 참조를 새 파일로 고침.

## 2026-11-20 10:45 KST 체크리스트 최상단 이동 · 전체 요약 생성 (사용자 요청)

- 이동: docs/integration-checklist.md → `INTEGRATION_CHECKLIST.md`, docs/grafana-checklist.md → `GRAFANA_CHECKLIST.md`(저장소 최상단, README·WORKLOG처럼 대문자). 이전 파일 사본: backups/pre-checklist-move-2026-11-20/. 문서 안 상대 링크(docs/eem/pnet-checklist.md, docs/topology-handoff.md)와 CLAUDE.md·README·config/ai.yaml·scripts(alloy_device_labels.py, verify_dashboards.py) 참조를 새 경로로 고침. WORKLOG의 예전 기록은 그때 경로 그대로 둠.
- 전체 요약: `CHECKLIST.md`(신규)를 `scripts/checklist_summary.py`(신규)가 두 세부 문서의 표에서 생성 — 세부 문서 안내, 구역별 진행 현황(55개: 확인 8 · 수정 완료 1 · 진행 중 1 · 미확인 45), 권장 순서, 전체 항목(ID·항목·상태). 손으로 고치지 않고 세부 문서를 고친 뒤 다시 실행.
- 상태 정정: N-7(사건 이력 Loki 기록, 2026-11-20 확인), N-8(성공한 실호출 9회 스키마 통과, 타임아웃 1회 제외), N-9(토큰 추정 -27%~+16%)를 미확인 → 확인.
- 테스트 test_checklist_summary.py 4개(요약 일치, ID 중복 없음, 최상단 위치·링크, 상태 분류). 전체 248개 OK.
- CLAUDE.md 규칙 11에 "체크리스트를 고치면 checklist_summary.py 실행", 테스트 수 248, README 참고 문서에 체크리스트 3개 추가.

## 2026-11-21 장비별 EEM 설정 파일 (사용자 요청)

- `EEM_CONFIGS.md`(신규, 최상단): 장비 14대별 EEM 애플릿과 되돌리기 명령. `scripts/eem_configs.py`(신규)가 inventory(os·eem_mode·diag_format)와 topology-links.csv(포트·bundle, `unknown` 자리표시 제외)로 생성.
  - NX-OS CC1·CC2(포트 19 + Po 8 = 27개), SRV1·SRV2(포트 5 + Po 2 = 7개): `v1_compact`, 포트마다 애플릿(`event syslog pattern "IF_DOWN_LINK_FAILURE: Interface EthernetX/Y is down"` → `msg NMSDIAGV1LINKETHXxY`, Po는 `IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN` → `NMSDIAGV1POPOn`). 따옴표 없는 영숫자 메시지(n9k-1 C2 통과 형식).
  - IOS SW13·SW14·1F1~3F2: `v1`, 애플릿 1개(ios.md 초안: regexp로 인터페이스 추출, show 출력 포함).
  - ASA: 적용 없음(eem_mode none). 시험 장비 n9k-1: 수집 경로 시험(NMSDIAGV1TEST) + Ethernet1/1 애플릿.
  - "실기 확인 필요" 표(패턴 따옴표·정규식, 소문자 x, 인터페이스 변수, 실행 횟수 제한, IOS ratelimit·regexp·출력 길이·애플릿명 접두어)와 적용 순서.
- 발견: docs/eem/nxos.md 초안 1·2의 `msg "NMSDIAG v1 trig=..."`가 inventory `diag_format=v1_compact`와 달랐음 → nxos.md에 주의 문구, docs/eem/README.md에 새 파일 안내.
- 테스트 test_eem_configs.py 6개(생성 일치, NX-OS 메시지가 서버 파서에서 그 포트·port-channel로 해석, IOS 메시지·HA_EM 접두어, inventory 형식 준수, 진단 명령만 포함, 애플릿 이름·되돌리기). 전체 254개 OK. 검증 수준: 합성 시험(서버 파서 해석만). 장비 적용·PNET 실기 확인은 하지 않음.
- CHECKLIST.md 세부 문서 표, README 참고 문서, CLAUDE.md(EEM 줄, 테스트 254개) 갱신.

## 2026-11-21 14:50 KST 관리 IP inventory 반영 · 장비별 Syslog 설정 파일 (사용자 요청)

- 배경: 사용자가 OOB 관리망(192.168.255.0/24, management-sw)을 구성(Notion "관리망(OOB) 구성"). 서버에서 15개 주소(.1 .2 .11 .12 .21 .22 .31 .32 .101~.106 .150) ping·ARP 확인. 그전 .101 ping 실패는 ARP 무응답(가상화 구간 문제, 가상화 파트가 수정).
- `inventory.csv`: 14대 source_ip를 관리 IP로 채움. n9k-1 행(.1/.2) 삭제 — 같은 주소를 WAN1(SW13)/WAN2(SW14)가 씀. 장비 이름은 토폴로지·EEM과 같은 SW13/SW14 유지(notes에 WAN1/WAN2).
- 재생(운영 SQLite를 잠금 아래 backup API로 복사, 같은 26건): 이전·새 inventory 모두 사건 0, 상태 변경 0, AI·알림 대상 0. 차이는 11-17 n9k-1 기록이 SW13/SW14 이름의 미분류(unsupported_code_or_message_shape)로 바뀌는 것뿐.
- `SYSLOG_CONFIGS.md`(신규, 최상단) + `scripts/syslog_configs.py`(신규): 장비별 Syslog·NTP(서버 192.168.255.254, chrony가 이미 NTP 제공). WAN `vrf MGMT`+Ethernet2/3, access Vlan255, Nexus `use-vrf management`+mgmt0, ASA `logging host mgmt`(Active만, `logging trap notifications`, `logging standby`). 되돌리기·확인 명령·"실기 확인 필요" 표 포함. 장비에는 적용하지 않음.
- `scripts/syslog_sources.py`(신규, 읽기 전용): network-events.jsonl에서 장비별 수신 여부·줄 수·장비 시각 읽힘(R-5)·마지막 메시지, inventory에 없는 출발지.
- EEM_CONFIGS.md: 수집 경로 시험 장비를 n9k-1 → CC1(시험 애플릿만). 대시보드 nms-overview.json 재생성(n9k-1 역할 매핑 빠짐). Alloy 후보 `config/alloy/config.alloy.candidate` 생성(missing_ip 없음) — **적용 안 함**, R-6은 Alloy 재시작이 필요하므로 가상화 파트와 시점 합의·사용자 승인 대기.
- 테스트: 운영 inventory의 n9k-1을 가정하던 4개(test_incident_builder lifecycle CLI, test_eem_correlation inventory, test_ios_and_alnum diag_format, test_alloy_device_labels)를 고침(lifecycle은 자체 inventory 사용). test_syslog_configs.py 6개 추가. 전체 260개 OK.
- 체크리스트: R-1 진행 중, R-2 확인, R-3 문구를 관리 IP 기준으로. CHECKLIST.md 재생성(세부 문서 표에 SYSLOG_CONFIGS.md).
- 교체: 백업 backups/pre-mgmt-inventory-2026-11-21/ → 교체 → 전체 테스트 260 OK → 타이머 5초 주기 정상(실패 0, 최대 60ms). 서버 재시작 없음.
- 14:57 사용자가 SYSLOG_CONFIGS.md를 14대에 적용. `syslog_sources.py`: 14대 모두 수신. NX-OS는 장비 시각 읽음, IOS(`순번: *Nov 21 2026 hh:mm:ss UTC`)·ASA(`Nov 21 2026 hh:mm:ss`, 시간대 없음)는 device_time_text 비어 있음 → 수신 시각 사용. 실제 줄 모양(IOS 순번·`*` 접두어, ASA 접두어)으로 IOS LINK/LINEPROTO·ASA 411002 분류를 확인(사건 생성 정상). R-1·R-3 확인, R-5 진행 중으로 갱신, CHECKLIST.md 재생성.
- 15:06 첫 링크 시험(사용자): 1F1 e0/0 shutdown(Po11 멤버, 상대 CC1 E1/4 가정). 수신: 1F1 `%LINK-5-CHANGED ... administratively down`(미분류, 장애로 안 잡음 — F-3 기대대로), 6초 뒤 `%EC-5-L3DONTBNDL2: Et0/1~0/3 suspended: LACP currently not enabled on the remote port` + LINEPROTO down 3개. 06:06:50에 Et0/1~0/3 line protocol이 막 up된 직후라, shutdown 때문이 아니라 상대(CC 쪽) Po11에서 LACPDU가 오지 않아 묶이지 못한 것으로 보임(사용자 확인 대기). CC1·CC2는 이 시각 로그 0줄(PNET 가상 링크는 반대편이 down되지 않음). 빌더 사건 0건: IOS LINEPROTO는 보조 근거, EC-5-L3DONTBNDL2는 규칙 없음 → 1F1 업링크 전부 suspended를 놓침(F-4 후보, 코드 변경 안 함). 15:08 e0/0 up.
- 15:15 CC1 출력(사용자): Port-channel은 Po1(peer-link, LACP, Eth1/1·1/2)만 있음, Po11·vPC 11 없음("Number of vPCs configured: 0"). vPC keep-alive Suspended (UNUSABLE VRF), peer status "peer link is down", role none established. → 1F1 Et0/1~0/3 suspended의 원인은 CC 쪽에 Po11(LACP)이 없는 것. 시험용 shutdown과 무관. 토폴로지 임시 연결표(Po11 등)와 실제 설정이 다름. 장비 설정은 사용자 담당이라 제안만 함.

## 2026-11-21 15:20 KST SNMP 설정 파일 · Telegraf 후보 (사용자: "다음 단계로")

- 15:12 Po11 생성(사용자, CC1·CC2) 중 `ETH_PORT_CHANNEL-5-CREATED` 1초 뒤 `IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN`을 빌더가 port_channel_down 사건(0b6820a2df10d1eb5342)으로 잡고 Discord 알림 — 설정 작업 오탐. Po11 멤버는 vPC keepalive Suspended(UNUSABLE VRF)로 down 유지. 사용자 결정: 토폴로지 쪽에서 고치므로 빌더 규칙은 지금 바꾸지 않음.
- `scripts/snmp_configs.py`(신규) → `SNMP_CONFIGS.md`(최상단) + `config/telegraf/telegraf.conf.candidate`. 장비: SNMPv2c RO, ACL NMS-SNMP(서버 .254만), community는 `<SNMP_COMMUNITY>` 자리 표시(값은 .env). ASA는 Active에만 `snmp-server host mgmt ... poll`. 후보: 기존 head 그대로 + 장비 14대마다 기존 [[inputs.snmp]] 블록(agents=관리 IP, device=inventory 이름). 다시 생성해도 같음(idempotent). Telegraf 1.40.3이 후보를 읽는 것 확인.
- 발견: 운영 telegraf.conf는 아직 192.168.255.2를 device=n9k-1로 조회(지금 .2는 SW14). 후보 적용(Telegraf 재시작)은 승인 대기.
- 테스트 test_snmp_configs.py 5개. 체크리스트 S-1 진행 중, CHECKLIST.md 세부 문서 표에 SNMP_CONFIGS.md.

## 2026-11-21 15:27 KST 장비 이름 SW13→WAN1, SW14→WAN2 (사용자 요청)

- inventory.csv·inventory.synthetic.csv·topology-links.csv(임시본)·scenarios/asa_failover.yaml·eem_configs.py 설명·테스트 고정값·docs(eem, topology-handoff, stage1)·CLAUDE.md·체크리스트를 WAN1/WAN2로. 생성 파일(대시보드 nms-overview/traffic, EEM·SYSLOG·SNMP_CONFIGS.md, Telegraf·Alloy 후보, CHECKLIST.md) 재생성. WORKLOG 과거 기록은 그대로 둠.
- 테스트 test_topology_links 합성 inventory 역할 판정 접두어 "SW" → "WAN".
- 재생: 운영 SQLite 복사본 2개에 이전·새 설정 → 열린 사건 0b6820a2df10d1eb5342의 analysis_hash·notify_hash 동일(AI 재분석·Discord 수정 없음).
- 교체: 백업 backups/pre-wan-rename-2026-11-21/(25개) → 교체 → 전체 265 OK → 타이머 정상(실패 0). 저장소에 SW13/SW14는 WORKLOG 과거 기록에만 남음.
- 참고: 팀원 완성본 토폴로지 파일도 WAN1/WAN2 이름이어야 함(docs/topology-handoff.md 장비명 목록 갱신됨).
- 15:28 SNMP 시험 조회(사용자가 CC1에 SNMP_CONFIGS 블록 적용 후, 후보 설정으로 `telegraf --test`, InfluxDB에 쓰지 않음): CC1 응답 — sysName=CC1, 인터페이스 89행(Ethernet1/x·Vlan·mgmt0). **NX-OS mgmt0(management VRF)으로 SNMP 응답 확인**(2026-11-17 n9k-1 때 우려 해소). 나머지는 미적용: IOS 8대 connection refused(에이전트 꺼짐), NX-OS 3대·ASA 2대 request timeout.
- 15:35 SNMP 재시험(사용자가 14대 모두 적용): 후보 설정 `telegraf --test`에서 14대 모두 응답, 오류 0. 인터페이스 행: CC 89, SRV 68, access 23, WAN 17, ASA 11. sysName이 장비 이름과 같음(ASAv12는 Failover 복제로 `ASAv11`, device 태그는 inventory 기준이라 무관). IOS ifName 줄임 이름은 정규화 확인(S-2 확인). 발견: ASA ifName은 nameif(outside_a·inside_a·FO·STATE·mgmt) → 토폴로지 Gi0/x와 연결 안 됨(S-9 추가, 미구현). 운영 반영(Telegraf 재시작)은 승인 대기.
- 15:33 Telegraf 운영 반영(사용자 승인): 백업 backups/pre-telegraf-snmp-2026-11-21/telegraf.conf → 후보를 같은 inode에 `cat`으로 덮어씀 → `docker compose restart telegraf`. 로그: `Loaded inputs: internal snmp (14x)`, 오류 없음. 첫 주기에만 "Collection took longer than expected"(30초) 경고 1회, 이후 없음.
- 확인: InfluxDB network-snmp에 14대 모두 30초 주기 기록(3분간 ifOperStatus 행: access 92, CC 356, SRV 272, WAN 68, ASA 22/33). CC1 port-channel11·Ethernet1/4·1/5 ifOperStatus=2(down) — 토폴로지 이름과 SNMP ifName 일치. 열린 사건 0b6820a2df10d1eb5342의 snmp_evidence는 missing 유지(장애 06:12, SNMP 수집 시작 06:33으로 근거 창 밖) — 다음 사건부터 채워짐.
- 참고: 교체 전 이전 설정이 06:30~06:33에 192.168.255.2(지금 WAN2)를 device=n9k-1로 수집한 34행이 InfluxDB에 남음(데이터 삭제 금지 규칙으로 그대로 둠, 대시보드 장비 목록은 inventory 기준이라 표시 안 됨).
- S-1 확인. CLAUDE.md에 telegraf.conf가 생성기 결과임을 적음.

## 2026-11-21 15:49 KST 놓치던 장애 감지 규칙 추가 (사용자 요청 "2번")

- 배경: 15:06 1F1 업링크 4개가 LACP suspended(`%EC-5-L3DONTBNDL2`)로 모두 끊겼는데 사건 0건(물리 링크는 up이라 LINK-3-UPDOWN 없음, LINEPROTO는 보조 근거). vPC keep-alive·err-disable도 규칙 없음.
- `incident_builder.py` classify(): IOS `EC-5-L3DONTBNDL1/2` → interface_link_failure(active, `bundle_suspended`; L3DONTBNDL2는 실기 원문이라 unverified 아님), `EC-5-BUNDLE` → 복구(unverified), IOS `PM-4-ERR_DISABLE`·NX-OS `ETHPORT-2-IF_DOWN_ERROR_DISABLED` → interface_link_failure(`err_disabled`, unverified), NX-OS VPC keep-alive → 새 종류 `vpc_keepalive_down`(scope vpc-keepalive:<domain>, unverified, peer-link 분기보다 먼저).
- `notify_discord.py`: 장비 장애 후보가 그 사건의 로그를 직접 보냈으면(`device_reported_events`) 제목을 "연결 링크 대부분 장애(장비는 응답 중) — <장비>"로, 토폴로지 줄에 "장비가 직접 로그를 보냄(장비는 살아 있음)". `vpc_keepalive_down` 라벨(notify·incident_summary).
- 재생(운영 SQLite 복사본, 오늘 기록): 기존 사건 0b6820a2df10d1eb5342 그대로 + 새 사건 12f0286302f7d3f1ae9e(1F1 Et0/0~0/3, Po11 4/4 down, 장비 장애 후보 1F1·장비가 직접 보고). 지금도 1F1 업링크는 실제로 끊긴 상태라 정상 감지.
- 테스트 test_detection_gaps.py 7개(실기 원문 4줄 분류, Po11로 사건 1건·재가입 복구, admin down 비장애 유지, err-disable 2종, keep-alive 생성·복구, Discord 제목). 전체 272 OK.
- 교체: 백업 backups/pre-detection-gaps-2026-11-21/ → 교체 → 272 OK → 타이머 정상(실패 0). 15:48 새 사건 Discord 감지 전송 → AI 분석 성공 → 메시지 갱신(sent=1 ×2).
- 체크리스트 F-11~F-14 추가(F-14 재부팅은 미구현), README 실기 확인 전 규칙 표 3줄.
- 15:53 EEM 적용(사용자): 12대 설정 변경 로그 확인, CC1 `show running-config eem`에 애플릿 27개(포트 19 + Po 8). 시험 애플릿 NMS-DIAG-TEST는 별도 절이라 빠져 있어 추가 후 `event manager run` → 서버 `%EEM_ACTION-5-NOTIF: NMSDIAGV1TEST` 수신(1초), 빌더 진단 `diag_format=v1_compact`, `format_mismatch=false`, trig=TEST orphan(설계대로). CC1 관리망 기준 NX-OS EEM → Syslog → 빌더 경로 확인. 링크·Po 애플릿은 실제 Down 때 확인 예정.
- 15:55 IOS EEM 시험(사용자, WAN1): `<189>550: Nov 21 06:55:00.260: %HA_EM-5-LOG: NMS-DIAG-TEST: NMSDIAG v1 trig=TEST` 수신. 서버 진단 diag_format=v1(inventory와 일치), trig=TEST orphan(설계대로). `HA_EM_APPLET` 형식 확인(pnet-checklist I-1), IOS는 따옴표·공백 msg 허용. EEM 줄만 시각 형식이 다름(연도·UTC 없음, msec) — IOS 시각은 원래 수신 시각을 쓰므로 영향 없음. E-1·E-2 진행 중으로 갱신.

## 2026-11-21 15:56 KST Alloy 장비 라벨 적용 R-6 (사용자 승인 "알로이 재시작 하자")

- 확인: 가상화 rsyslog 전달(6514)도 디스크 큐(`nms-virtualization-fwd`, saveOnShutdown)라 재시작 중 로그는 큐에 남음. 후보는 `loki.relabel "network"` 블록만 다름(테스트), `alloy fmt` OK. relabel regex는 전체 일치라 `.1`이 `.11`/`.101`과 섞이지 않음.
- 적용: 백업 backups/config.alloy.pre-r6-2026-11-21-1556 → 같은 inode에 `cat` → `docker compose restart alloy`(15:56:36). 로그: 1514(network)·6514(virtualization) listening, error 0.
- 확인: 재시작 뒤 Loki network 스트림 `device=WAN1`(192.168.255.1)·`device=WAN2`(.2), 가상화 최신 줄 06:58:29Z(계속 수신). 그 전 줄은 이전 라벨(IP·n9k-1) 그대로(Loki 데이터 수정 안 함). R-6 확인.

## 2026-11-21 16:05 KST ASA 인터페이스 별칭 S-9 (사용자: ASAv11 `show nameif` 제공)

- `config/interface-aliases.csv`(신규): ASAv11·ASAv12 outside_a/b→Gi0/0·0/1, inside_a/b→Gi0/2·0/3, mgmt→Management0/0(show nameif, ASAv12는 Failover 복제 가정), FO→Gi0/4·STATE→Gi0/5(토폴로지 기준, show failover 확인 필요).
- `incident_builder.py`: `load_interface_aliases()`, `snmp_ifname()`(별칭 먼저, 그다음 normalize_interface). SNMP 근거 조회(Influx Flux 패턴에 별칭 추가, 파일 소스·점 필터)와 ASA 411001/411002 인터페이스 해석이 별칭을 씀. 별칭은 장비별(CC1의 outside_a는 해석 안 함). `--interface-aliases` 옵션, 분류 fingerprint에 별칭 파일 포함.
- 확인: 운영 InfluxDB에서 ASAv11 Gi0/0·0/2·0/4·Management0/0 조회 → outside_a·inside_a·FO·mgmt 점 반환. 재생(운영 SQLite 복사본): state_changes 0, 열린 사건 2건 hash 동일.
- 테스트 test_interface_aliases.py 6개, 전체 278 OK. 교체: 백업 backups/pre-interface-aliases-2026-11-21/ → 교체 → 278 OK → 타이머 정상(실패 0). S-9 수정 완료.
- 16:10 ASAv11 `show failover`(사용자): Failover LAN Interface FO GigabitEthernet0/4, Stateful link STATE GigabitEthernet0/5 확인 → interface-aliases.csv FO·STATE 줄 출처를 show failover로(대응 값은 그대로). Primary-Active, Secondary-Standby Ready, mgmt Not-Monitored(Notion 설계와 일치). 마지막 Failover 03:27:44 UTC.

## 2026-11-21 16:15 KST Notion 연동 절차 페이지 (사용자 요청)

- Notion "네트워크 모니터링 시스템" 아래 새 페이지 "Network_NMS 완성 토폴로지 연동 절차 (장비 명령 모음)": 서버 상태 확인 → 토폴로지 완성본 반영 → (IP·이름 변경 시) inventory·생성기·Telegraf/Alloy 반영 → 장비별 ①Syslog·NTP ②SNMP ③EEM ④저장 블록(같은 블록 장비끼리 묶음: CC1·CC2, SRV1·SRV2, WAN1·WAN2, access 6대, ASAv11) → 수신 확인 → 장애 시험 표(0~7, 체크리스트 ID) → 기록.
- 장비 블록은 저장소 생성기(syslog_configs·snmp_configs·eem_configs) 출력으로 만들고 읽어 대조함. **사용자 요청으로 SNMP community 실제 값을 Notion 페이지에 넣음**(저장소 문서·WORKLOG에는 계속 자리 표시만). 페이지 상단에 공유 범위 주의 문구.

## 2026-11-23 09:55 KST SNMP CPU·메모리 수집 준비 (사용자: 장비 상세 대시보드 CPU 칸이 비어 있음)

- 원인: Telegraf에 CPU·메모리 OID가 처음부터 없었음(대시보드는 "수집 미구성" 표시로 설계). 같은 화면의 bps·오류 패널 범례에 Et0/x가 보인 것은 CC2로 바꾼 직후 패널 로딩 중(Cancel 버튼)이라 이전 장비 그래프가 남은 것 — 같은 쿼리를 CC2로 직접 실행하면 Ethernet1/x만 나옴, InfluxDB에 CC2의 Et0/x 없음.
- PNET 시험 조회(telegraf --test, 저장 안 함): NX-OS CISCO-PROCESS-MIB cpmCPUTotal 5s/1m/5m·cpmCPUMemoryUsed/Free(KB) 응답(CPU 1분 약 55~70%, 행 2개 index 22/48). ASA cpmCPUTotal(약 20%) + CISCO-ENHANCED-MEMPOOL "DP System memory". IOS(IOL)는 CISCO-PROCESS-MIB·MEMORY-POOL·CEMP·HOST-RESOURCES 모두 응답 없음, OLD-CISCO-CPU-MIB busyPer/avgBusy1/avgBusy5만 응답(값 0 — 장비 `show processes cpu`와 대조 필요).
- `snmp_configs.py`: OS별 CPU·메모리 블록(`## BEGIN/END cpu/memory` 표시, 템플릿에서 제거해 다른 장비로 번지지 않음). NX-OS → snmp_resource(cpu_5sec/1min/5min, mem_used/free), ASA → snmp_resource(CPU) + snmp_mempool(pool 태그), IOS → snmp_system 필드 cpu_5sec/1min/5min. 후보 14대 시험 조회 오류 0.
- 대시보드 nms-device "CPU·메모리": CPU 1분 평균(여러 행 평균)과 메모리 사용률(used/(used+free)), 0~100%, 데이터 없으면 "CPU·메모리 표본 없음". Flux 문법 운영 InfluxDB에서 확인.
- 테스트: test_snmp_configs +1(OS별 블록·템플릿 누수 없음), test_grafana_dashboards CPU 패널 기대값 갱신. 전체 279 OK. 교체: 백업 backups/pre-cpu-memory-2026-11-23/ → 교체 → 279 OK → 타이머 정상. **Telegraf 후보 반영(재시작)은 승인 대기** — 그전까지 CPU 패널은 "표본 없음".
- 09:57 Telegraf 반영(사용자 승인): 백업 backups/pre-telegraf-cpu-2026-11-23/telegraf.conf → 같은 inode에 cat → restart. `Loaded inputs: internal snmp (14x)`, 오류·지연 경고 없음. 대시보드 CPU·메모리 쿼리로 최근 3분: CC1 CPU 62.5%/메모리 73.0%, SRV1 61.0/72.3, ASAv11 19.0/58.3, WAN1·1F1 CPU 0.0(메모리 없음). verify_dashboards network: 정상 23, No data 9, 오류 0. S-10 진행 중(CLI 대조 남음).

## 2026-11-23 10:45 KST 감지 확장 1단계 (사용자: "1단계 진행, VRF는 OSPF 기준")

- 설정 작업 표시: NX-OS VSHD_SYSLOG_CONFIG_I·ETH_PORT_CHANNEL CREATED·IF_DOWN_CFG_CHANGE·IF_DOWN_ADMIN_DOWN, IOS SYS-5-CONFIG_I·LINK-5-CHANGED(admin down), ASA 111008/111010 → config_change 관찰 이벤트(사건 안 만듦). `annotate()`가 사건 시각 -300~+120초의 같은 장비 설정 로그를 `config_activity`(가까운 3건)로 붙임. Discord 주의 칸 "설정 작업과 시간이 겹침 — <장비> <코드> 로그가 장애 N초 전 … 설정 변경 때문일 수 있음", AI payload에 context 줄. 있을 때만 analysis_hash에 포함.
- 재부팅 근거(F-14): IOS SYS-5-RESTART → device_restart 관찰. 장비 장애 후보의 같은 장비 -60초~+30분 → restart_evidence·confirmed=true, Discord 제목 "(재부팅 확인)", AI 직접 근거.
- 놓치던 IOS 형식 2건 수정: OSPF ADJCHANGE "from FULL to DOWN"(이전에는 NX-OS "went DOWN"만), STP guard facility SPANTREE(이전에는 STP만). SVI(Vlan10/Vl10) 정규화 — OSPF over SVI가 이전에는 버려졌음.
- Duplex mismatch: 처음엔 관찰 이벤트로 만들었으나 재생에서 events 11,653건(WAN1·WAN2 매분)으로 events.jsonl이 커져, 미분류 reason `config_warning`(CDP duplex/native VLAN mismatch)으로 변경. 재생 events 120건, 실행 0.2~0.8초.
- EEM 확장(EEM_CONFIGS.md 재생성): IOS WAN·access `NMS-LACP-SUSP`(L3DONTBNDL2 → show etherchannel summary, trig=LINK if), IOS WAN `NMS-OSPF-DOWN`(→ show ip ospf neighbor, trig=OSPF if), NX-OS core `NMS-OSPF-DOWN`(마커 NMSDIAGV1OSPF). 역할별: OSPF = wan·core, LACP = access·wan. 애플릿 수 WAN 3, access 2, CC 28, SRV 7. 장비 미적용.
- 테스트: test_stage1_detection.py 8개(실원문 Po11 설정 표시, 먼 설정은 안 붙음, duplex config_warning, 재부팅 확인·Discord 제목·AI 직접 근거, IOS OSPF·SPANTREE·NX-OS SVI, 새 EEM 메시지 해석·역할, 실원문 1F1 suspended + LACP 진단 연결, hash). 기존 4개 기대값 갱신(admin down은 이제 config_change 관찰, SVI 정규화, 참조 구현 비교는 1단계 추가분 제외). 전체 287 OK.
- 재생(운영 SQLite 복사본): 열린 사건 2건에 config_activity(Po11: CFG_CHANGE 0초·CREATED -1초, 1F1: admin down -6초·CONFIG_I -8초) → state_changes 2.
- 교체: 백업 backups/pre-stage1-detection-2026-11-23/ → 교체 → 287 OK → 타이머 정상(실패 0). 10:44 AI 재분석 2건 성공, Discord 수정 전송. systemd "unit file changed on disk" 경고: 파일은 저장소와 같고 11-19 이후 변경 없음 → daemon-reload만.
- 체크리스트: F-14 진행 중, F-15~F-18, E-6 추가(E-3은 기존 ASA 항목). README 실기 확인 전 규칙 3줄. 검증 수준: 합성 시험 + 실원문 재생(설정 작업 표시). 남은 것: 새 EEM 애플릿 장비 적용, F-14~F-18 실기 확인, BGP(같은 방식으로 추가 가능).

## 2026-11-23 11:35 KST 감지 확장 2단계 (사용자: 토폴로지 완성까지 서버 쪽 계속)

- MAC flapping(L2 루프 의심): IOS `SW_MATM-4-MACFLAP_NOTIF`, NX-OS `L2FM_MAC_MOVE*` → 새 종류 `mac_flapping`, scope `Vlan<id>`(루프면 MAC 여러 개가 움직이므로 장비·VLAN당 1건), `mac`·`flap_ports`, unverified_format.
- 복구 로그가 없는 사건 자동 종료: 이전에는 asa_failover가 영원히 "장애 중"으로 남는 구조였음. `close_quiet_points()` — 대상 종류(`POINT_KINDS` asa_failover·mac_flapping)로만 된 사건은 마지막 로그 뒤 15분(`POINT_QUIET`, 제안값) 동안 새 로그가 없으면 recovered + `closed_by`. 기준 시각은 최신 수신 시각이라 재생 결정적. Discord 설명에 "복구 로그가 없는 종류라 15분간 새 로그가 없어 자동 종료". 링크 등 다른 종류는 영향 없음(테스트).
- 진단 연결: `DIAG_TRIG_KINDS`에 HSRP → hsrp_role_change, VPC → vpc_peer_link_down·vpc_keepalive_down, MAC → mac_flapping(새 trig). 기존 테스트 1개 기대값 변경(HSRP 진단이 unsupported_trig → no_incident).
- EEM 생성기: 역할별 목록으로 정리. NX-OS 마커 core = OSPF·HSRP·VPC·MAC, server-sw = VPC·MAC. IOS access = LINK·LACP·MAC(`show mac address-table address $mac`), wan = LINK·LACP·OSPF. BGP 애플릿(`show ip bgp summary`)은 "선택" 절에만, `BGP_ROLES` 비어 있음. 애플릿 수 CC 31, SRV 9, access 3, WAN 3. 장비 미적용.
- 테스트 test_stage2_detection.py 7개. 전체 294 OK. 재생(운영 SQLite 복사본): events 120, state_changes 0(열린 사건 영향 없음).
- 교체: 백업 backups/pre-stage2-detection-2026-11-23/ → 교체 → 294 OK → 타이머 정상(실패 0).
- 체크리스트 F-19(MAC 원문), F-20(자동 종료 15분), E-7(2단계 애플릿) 추가. README 실기 확인 전 규칙 1줄. 검증 수준: 합성 시험.

## 2026-11-23 13:05 KST 감지 확장 3단계: SNMP CPU·메모리 임계값 사건 (사용자: "1번으로 진행" — 빌더가 InfluxDB 판정)

- 새 파일 `scripts/resource_alerts.py`: 매분 InfluxDB(Flux 1회, 14대)에서 cpu_1min·mem_used/free를 읽어 매 분 경계의 직전 5분 평균을 OS별 기준과 비교. 기준(제안값, F-21): NX-OS CPU 90↑/80↓, ASA·IOS CPU 80↑/70↓, 메모리 90↑/85↓(발생/해제 이력). 메모리 = used/(used+free), ASA는 "DP System memory" 풀만. 발생·해제만 SQLite `resource_records`(결정적 record_id), 현재 상태 `resource_state`, 판정 위치 `resource_meta`.
- `incident_builder.py`: `--resource-alerts on|off`(기본 on, `--snmp-source`가 있을 때만 새 판정). 저장 기록은 항상 이벤트(kind `cpu_high`·`memory_high`, scope cpu/memory, `SNMP-4-CPU_HIGH` 등)로 사건에 들어가 재계산이 InfluxDB 없이 같음. 판정 실패는 SAVEPOINT로 되돌리고 사건 처리는 계속(`resources=error`). 실행 줄에 `resources=ok|idle|unavailable|off|error resource_records=N`. `load_sibling()`으로 형제 모듈 로드.
- 데이터 없음 원칙: 창 안 폴링 시각 3개 미만이면 판정 안 함(열지도 닫지도 않음). InfluxDB 장애 시 저장·판정 위치 이동 없음, 복구 후 최대 60분 따라잡기. 새 분이 없으면 조회 안 함. IOS CPU(S-10, 값 0)는 판정하되 `unverified_format`.
- `notify_discord.py`·`incident_summary.py`: 라벨 "CPU 과부하", "메모리 과다 사용".
- 근거 수치(운영 InfluxDB 6시간, 읽기 전용): NX-OS CPU 1분 평균 62~64%(최고 81%), 메모리 약 73%. ASA CPU 약 19%, 메모리 약 58%. IOS 8대 CPU 0. 폴링 30초.
- 테스트 test_stage3_resources.py 13개(발생·해제 1회씩, 평소값 오탐 없음, 이력, 표본 없음/부족, OS별 메모리 계산, IOS unverified, 저장·장애·따라잡기·idle, 재생 동일, Discord 제목, line protocol 이스케이프, Flux 필드, CLI 파일 소스·재생·InfluxDB 장애·off). 전체 307 OK.
- 실데이터 확인: 운영 InfluxDB 최근 65분 6,500행 0.3초, 판정 기록 0(오탐 0). 재생(운영 SQLite 복사본, 스테이징 빌더): state_changes 0, 열린 사건 2건 ID·내용 동일, 분류 캐시는 코드 변경으로 1회 rebuilt. 매분 판정 실행 0.34 → 0.41초.
- 교체: 백업 backups/pre-stage3-resources-2026-11-23/ → 교체(resource_alerts.py 먼저, builder 마지막) → 307 OK → 타이머 정상(실패 0, 13:03 resources=ok, evaluated_to 04:02Z).
- 체크리스트 F-21(임계값 실부하), F-22(표본 없음 처리) 추가, README "SNMP CPU·메모리 임계값 사건" 절과 실기 확인 전 규칙 1줄, CLAUDE.md. 검증 수준: 합성 시험 + 운영 수치 재생(오탐 0). 실제 과부하 사건은 아직 없음.
- 남은 것: 인터페이스 오류·드롭 증가 임계값(NX-OSv 오류 카운터가 쓰레기 값이라 PNET에서 의미 있는지 먼저 확인), 기준값 조정(F-21), IOS CPU S-10.

## 2026-11-23 13:35 KST 재부팅 감지 확장 (사용자: "2번 진행" — NX-OS 재부팅 로그)

- 확인: 지금까지 받은 NX-OS 로그(network-events.jsonl)에 재부팅 원문 없음(11-21 연동 뒤 재부팅 없음). IOS·ASA도 RESTART·COLDSTART·199002 없음. 11-21 SNMP 설정 때 IOS SNMP-5-COLDSTART가 찍히지 않음(설정 작업 오탐 걱정 적음).
- `incident_builder.py`: `RESTART_SIGNALS`·`RESTART_TEXT`·`restart_signal()` — IOS SYS-5-RESTART(기존)·SNMP-5-COLDSTART, NX-OS `%ASCII-CFG-2-CONF_CONTROL: System ready`(facility 하이픈 때문에 `NXOS_SYSTEM_READY`로 따로 읽음)·`%VDC_MGR-2-VDC_ONLINE`, ASA 199002 Startup completed → device_restart 관찰, 모두 unverified_format.
- `resource_alerts.py`: 같은 Flux 조회에 sysUpTime 추가. `uptime_resets()` — 값 감소(32비트 TimeTicks 한 바퀴 제외) → restart 기록(부팅 추정 = 표본 시각 - 가동시간, record_id = 장비·표본 시각). 장비별 마지막 표본 `uptime_last`(긴 장애 뒤 복귀도 감지, 겹치는 조회창 중복 없음). 이벤트 device_restart(`SNMP-5-UPTIME_RESET`, raw에 "SNMP 에이전트만 다시 시작돼도 같은 값").
- `notify_discord.py`: 근거가 SNMP뿐이면 "재부팅 확인(SNMP 가동시간 초기화)", Syslog 근거가 있으면 기존 "재부팅 로그 확인".
- 테스트 test_restart_detection.py 5개(원문 5종·비슷한 비재부팅 3종, 초기화 1건·중복 없음, 정상 증가·32비트 wrap, 38분 장애 뒤 복귀, SNMP 근거로 후보 확인·Discord·AI payload). 전체 312 OK.
- 실데이터: 운영 InfluxDB 2일치 sysUpTime 77,125건(14대) 오탐 0, 가동 49시간. 재생(운영 SQLite 복사본): state_changes 0, 열린 사건 2건 동일, uptime_last 14대 채워짐.
- 교체: 백업 backups/pre-restart-detection-2026-11-23/ → 교체 → 312 OK → 타이머 정상(실패 0, 운영 uptime_last 14, evaluated_to 04:32Z).
- 체크리스트 F-14 갱신, F-23(재부팅 Syslog 원문), F-24(sysUpTime) 추가. README·CLAUDE.md. 검증 수준: 합성 시험 + 운영 수치 재생(오탐 0). 실제 재부팅은 미시험.
- 남은 것: 단독 재부팅(장비 장애 후보가 안 생기는 경우, 예: 링크가 적은 WAN·ASA)은 아직 사건을 만들지 않음 — 관찰로만 남음.

## 2026-11-23 15:20 KST 단독 재부팅 사건

- 장비 장애 후보가 가져가지 않은 `device_restart`(Syslog·SNMP)를 별도 사건으로 만든다: `lone_restarts()` → `assemble()`이 해당 이벤트를 active로 바꿔 integrate를 한 번 더 돌림(재부팅 이벤트는 토폴로지 링크를 건드리지 않아 다른 사건은 그대로). `POINT_KINDS`에 device_restart 추가(15분 조용하면 자동 종료).
- POINT_KINDS 공통 수정: `POINT_QUIET`이 지난 뒤 같은 종류 이벤트가 오면 닫힌 옛 사건을 다시 열지 않고 새 사건을 만든다(asa_failover·mac_flapping에도 적용).
- Discord 제목 "장비 재부팅 — 장비명", SNMP 신호뿐이면 "(SNMP 가동시간 초기화만 확인)". incident_summary 라벨 추가.
- 테스트 3개 추가(315개 통과). 운영 SQLite 복사본 재실행: 사건 2건 출력 동일, state_changes 0. 백업 backups/pre-lone-restart-2026-11-23/. 교체 후 classify_cache=rebuilt 1회, 타이머 정상, Traceback 0.
- INTEGRATION_CHECKLIST F-20 갱신, F-25 추가(ASAv12 또는 WAN2 Stop → Start로 확인). 실기 미확인.

## 2026-11-23 15:50 KST AI 묶음 분석(장애 묶음당 1회)

- 계기: 사용자가 WAN2를 재부팅(06:27Z)하자 사건 8건(WAN2 인터페이스 5, ASA Failover 2, 장비 재부팅 1)이 생겼고, AI가 11회 호출됨(정상 9, stale 2). 사건마다 따로 분석하고 analysis_hash가 바뀔 때마다 재분석했기 때문. 사용자 요청: 알림은 많아도 되지만 AI 분석은 한 번.
- `incident_state.py`: `ai_group` 열 추가(자동 마이그레이션). `assign_groups()`가 새 사건을 마지막 사건이 90초 안에 감지된 묶음에 넣고(대표 감지 후 300초까지), 대표만 묶음이 90초 조용해지면 `ai_ready_at`(늦어도 300초). 나머지 사건은 `ai_due` 대상이 아니고, 대표 결과(analyzed_hash·상태)를 `copy_outcome()`으로 받음. `ai_ready_at` 뒤에는 analysis_version을 올리지 않음(재분석·stale 없음).
- `ai_analyze.py`: 대표 입력에 `same_burst_incidents`(사건당 로그 6줄) 추가, 크기 상한 때 먼저 줄임. 프롬프트 16번(묶음을 원인 1개로 정리). 직접 증거 판정에 묶음 로그 포함.
- `notify_discord.py`: AI 칸 첫 줄 "같은 시각 사건 N건을 묶어 한 번 분석(대표 사건 … 기준)".
- 검증: 테스트 322개 통과(test_ai_burst.py 7개 추가, 재분석을 기대하던 테스트 6개를 새 규칙으로 수정, 사건 단위 AI 흐름 테스트는 GAP 0). 실제 WAN2 사건 8건의 감지 시각으로 재현: 호출 1회(06:30:05, 대표 ASAv11 asa_failover), 입력 6,725자 자름 없음. 운영 SQLite 복사본 재실행: 사건 출력 동일, state_changes 0, ai_due 0, notify_due 0.
- 교체: 백업 backups/pre-ai-burst-2026-11-23/ → 교체 → 322 OK → 타이머·AI·알림 서비스 정상, ai_group 열 생성 확인, 교체 후 AI 호출 0(대기 0). 유료 호출 시험은 하지 않음.
- INTEGRATION_CHECKLIST F-26 추가(다음 재부팅 시험에서 AI 1회 확인). 단일 사건 첫 분석은 최소 90초 늦어짐.
- WAN2 재부팅 관찰(같은 시험): IOS 재부팅 Syslog 원문은 안 옴(로깅이 부팅 끝에 재연결) → F-23 진행 중으로 기록. SNMP sysUpTime 초기화는 감지(부팅 추정 06:27:26Z, 첫 up 로그 06:27:28Z) → F-24 IOS 확인. 부팅 직후 WAN2가 Eth0/3·1/3·2/0·2/1·2/2를 down으로 보고(EEM 출력 notconnect)해 링크 장애 사건 5건이 열린 채 남음 — 미사용 포트의 부팅 시 상태 보고로 보임, 사용자 확인 필요.

## 2026-11-23 16:05 KST 부팅 직후 포트 Down을 재부팅 사건에 붙임

- 사용자 선택: WAN2 재부팅 직후 장비가 보고한 포트 Down(Eth0/3·1/3·2/0·2/1·2/2, notconnect)을 재부팅 사건에 붙이기.
- `incident_builder.py`: `BOOT_PORT_BEFORE/AFTER`(재부팅 신호 -60초~+5분, 제안값). 단독 재부팅 사건이 생길 때 그 장비 자신의 링크·Port-channel Down(`boot_ports()`)은 사건을 만들지 않고 `attach_boot_ports()`가 근거(`port_state_at_boot`)·영향 대상(`boot_report`, counts_for_status=false)으로 붙임. 장애 후보가 재부팅을 가져간 경우는 적용 안 함.
- Discord 영향 대상 "(부팅 직후 장비가 보고, 미사용 포트일 수 있음 · 상태 계산 제외)". AI 프롬프트 16번 추가(이 로그는 원인·영향으로 세지 않음). 프롬프트 번호 정리: 묶음 규칙 16→15번, 분량 15→17번.
- 검증: 테스트 323개 통과(test_restart_detection 1개 추가). 운영 기록 재실행: WAN2 링크 사건 5건 → 재부팅 사건으로 합쳐짐(merged), 다른 사건 변화 없음, AI 대기 0. EEM 진단(Eth0/3 notconnect)은 붙을 사건이 없어 diag_orphans 2→3.
- 교체: 백업 backups/pre-boot-ports-2026-11-23/ → 교체 → 323 OK → 분류 캐시 재생성, Discord "합쳐짐" 수정 5건 + 재부팅 사건 갱신 1건 전송, AI 호출 0, 서비스 정상.
- INTEGRATION_CHECKLIST F-27 추가. 그 포트들이 실제 미사용인지는 사용자 확인 대기.

## 2026-11-23 16:25 KST Grafana 빈 패널 정리

- 사용자: WAN2 다섯 포트(Eth0/3·1/3·2/0·2/1·2/2) 미사용 확인 → F-27 기록. Grafana 스크린샷 5장(시간 범위 11-23 01:56~05:46 KST 절대 범위)의 빈 패널 수정 요청.
- 원인 1(시간 범위): "SNMP 응답 상태"는 경과를 now()로 계산해 과거 범위에서 전부 "응답 없음 10.4 hours", "최근 사건"·"사건 목록"은 범위 안에서 상태가 기록된 사건만 보여 11-21에 열린 사건 2건이 사라짐(열린 사건 수는 2). → 패널 상대 시간 고정: 열린 사건 수·최근 사건(7일)·장비별 마지막 로그(7일)·SNMP 응답 상태(현재, 24h)·사건 이력 4패널(14일). 그래프·로그 패널은 대시보드 범위를 따름.
- 원인 2(NX-OS 카운터): CC1·CC2·SRV1 Ethernet·port-channel ifHC*Octets 차분이 15분 동안 전부 2^32 배수(÷2^32 = 30초 124~9,000바이트, mgmt0만 정상) → counter_suspect로 빠져 그래프가 점만 찍힘. network 환경 inventory os=nxos 장비에 한해 ÷2^32 보정(`high_word_fix()`), 카운터 상태 표에 "2^32 단위(NX-OS, ÷2^32 보정해 그림)". IOS·ASA·합성·빌더 판정은 그대로. GRAFANA_CHECKLIST G-10(CLI 대조).
- 원인 3(라벨): 11-21 장비 이름 라벨 이전 Loki 로그는 device=IP라 장비 표에서 unknown 역할로 따로 나오고 "이 장비의 최근 로그"에 안 나옴 → inventory IP→이름 Go 템플릿(`go_name_template()`)으로 맞춤.
- 미분류 사유 패널: JSON 대신 "미분류 N건(M묶음) · 매분 설정 경고 · 형식 미지원 · 메시지 코드 없음 · inventory 밖 장비" 한 줄.
- 대시보드 오류 아님(실제 상태): 3F1 등 access 업링크 Po11~16과 CC Po11이 SNMP oper down(멤버 포트는 CDP·LACP 수신 중 = LACP 미성립, 토폴로지 작업 중). IOS CPU 0(S-10), IOS 메모리 MIB 무응답.
- 발견: CC1·CC2·SRV1·SRV2·access 6대(10대) Syslog가 11-21 15:47~15:53(SNMP 설정 시점) 이후 0건. rsyslog·unexpected-514·virtualization 로그 어디에도 없음. SNMP는 응답. 장비 쪽 logging 확인 필요(사용자).
- 검증: 테스트 324개 통과(test_grafana_dashboards 1개 추가). Grafana /api/ds/query로 수정 쿼리 실행: CC2 bps 시리즈 40개·분당 표본, 7일 장비 표 2초, IP 라벨 통합 확인. 백업 backups/pre-grafana-now-panels-2026-11-23/ → 교체 → Grafana 프로비저닝 30초 재적재 확인(재시작 없음) → verify_dashboards 정상 31·No data 1(1F1 6시간 로그 없음, 정상)·오류 0.

## 2026-11-25 17:10 KST VRF 구성 반영(구역 지도·ASA 경로 추적·정책 로그 표)

- 입력: 팀 문서 "최종 프로젝트 VRF 통신 정책"(Claude Docs), Notion "VRF용 명령어 정리"(사용자가 적용 완료라고 함). 사용자 결정: ACL 차단 로그는 VRF 구간 단위만(사건·알림 없음, 주소·포트 분석 안 함).
- 추가/변경: config/vrf-zones.csv(새, verified=false), scripts/incident_builder.py(`load_vrf_zones`·`vlan_zone`, HSRP `vrf_zone`, ASA 622001 → `wan_path_switch`, `POLICY_LOG_CODES` → 미분류 `vrf_policy_log`, `--vrf-zones`·fingerprint), scripts/grafana_dashboards.py("VRF 구간별 ASA 차단 (정책 로그)" 표, SNMP 응답 상태 빈 데이터 join 오류 수정), config/interface-aliases.csv(inside_a/b 삭제, INSIDE·DEV·GUEST·AWS → Gi0/2), config/topology-links.csv(ASA Gi0/3 ↔ CC E1/19 2행 삭제, 52 → 50), scenarios 3개·EEM_CONFIGS.md 재생성, tests/test_vrf_zones.py(6)·관련 테스트 기대값.
- 검증(합성 시험): 테스트 330개 통과. 운영 기록 복사본 재실행: 사건 7건 출력 동일, 미분류 묶음 변화 없음, state_changes 0. 백업 backups/pre-vrf-zones-2026-11-25/ → 교체 → 330 OK → 빌더 topology=50_links·오류 0. verify_dashboards network·synthetic 오류 0(synthetic "SNMP 응답 상태"의 기존 빈 데이터 join 오류도 수정).
- 발견(운영): 2026-11-25 10:24 KST부터 관리망 192.168.255.0/24 전체가 응답 없음(14대 SNMP 마지막 01:24~01:25Z, Syslog 마지막 10:24:48, ping 전부 실패, 서버 ens35는 UP). PNET·management-sw 쪽으로 보임. NMS는 이 수집 중단을 알리지 못함 → 다음 후보(수집 중단 감시).
- 발견(문서 대조): CC1은 11-25 10:20 AUTHPRIV-3은 보냈지만 VRF 작업 중 수준 5 로그 0건(F-29). ASA는 clear configure all 뒤 관리 인터페이스·logging·SNMP 재설정 필요 가능성(관리망 복구 후 확인). 문서의 관리 IP 계획(NMS .10 등)은 inventory와 다름(바꾸지 않음).
- 체크리스트: INTEGRATION F-28~F-31, GRAFANA G-12 추가. 실기 미확인.

## 2026-11-25 17:45 KST VRF 구성 기준 EEM 정비

- 요청: VRF까지 반영한 토폴로지에서 생길 장애를 정리하고 EEM을 맞추기.
- 근거: VRF 문서 + 실제 수신 로그(OSPF 0건, WAN2 BGP 이웃 198.51.100.5·203.0.113.5, WAN2 HSRP Vlan201/202 `state Speak -> Standby`).
- scripts/eem_configs.py: OSPF_ROLES 비움(OSPF 애플릿 제거), BGP_ROLES={wan}, IOS `NMS-HSRP-CHANGE`(WAN, `show standby brief`), NX-OS `NMS-HSRP-LOST` → `NMS-HSRP-CHANGE`(`from Active|to Active`), "VRF 구성에서 예상 장애와 진단" 8개 시나리오 표. EEM_CONFIGS.md 재생성(장비 미적용 초안).
- scripts/incident_builder.py: IOS HSRP `%HSRP-5-STATECHANGE` 분류(실기 원문 형식). Active 상실만 사건, 인계는 관찰(preempt 이유 없음).
- 검증(합성 시험): 테스트 331개 통과(stage2 IOS HSRP·진단 연결 1개 추가, stage1·stage2 역할 기대값 수정). 운영 기록 복사본 재실행: 사건 7건 동일, 이벤트 167→169(WAN2 HSRP 관찰 2건), 미분류 묶음 60→59, state_changes 0. 백업 backups/pre-eem-vrf-2026-11-25/ → 교체 → 331 OK, 빌더 오류 없음.
- 체크리스트: INTEGRATION E-8 추가. 실기 미확인(PNET 다운 중).

## 2026-11-25 18:10 KST 노션 최신화 + IOS EEM 정규식 문자 묶음 변경

- 노션 갱신: 허브 "네트워크 모니터링 시스템"(현재 상태·완료 기준표·관련 문서), "구현 절차 및 작업 기록"(11-20~11-25 행), "사건 분석 고도화 계획과 검증 기록"(11-20~11-25 표), "완성 토폴로지 연동 절차(장비 명령 모음)"(VRF 기준 EEM·ASA·시험표 7~10), "트러블슈팅"(TS-001~007), "관리망(OOB) 구성"(VRF IP 계획 차이·ASA 재설정·PNET 다운), 팀 "네트워크 진행사항 보고" NMS 부분만. 새 페이지 "Network_NMS 작업 정리 (2026-11-22 ~ 11-25)".
- 발견: 노션이 코드 블록의 `[^ ]`(캐럿+공백)를 각주 문법으로 읽어 공백을 지움 → 기존 장비 명령 모음 페이지의 IOS 애플릿 정규식이 `([^]+)`로 깨져 있었음(장비 미적용 상태). 
- scripts/eem_configs.py: IOS regexp의 `([^ ]+)`를 `([A-Za-z0-9/.-]+)`로 변경(LACP·HSRP·MAC·OSPF). EEM_CONFIGS.md 재생성, 테스트 331 통과. 노션 페이지도 같은 값으로 고치고 다시 읽어 확인. 백업 backups/pre-eem-vrf-2026-11-25/*.pre-charclass.

## 2026-11-26 11:45 KST PNET 재연결 수신 확인 + WAN Po1 반영

- PNET 복구 후 사용자가 14대 Syslog·SNMP 재설정(EEM 제외). 확인: ping 15/15(.150 포함), SNMP 14/14, Syslog 14/14(access 5대는 logging 설정이 빠져 있다가 재설정 후 11:36 수신, WAN1·WAN2는 11:38 수신).
- WAN1 show run: logging 설정 없음, 관리 포트 e2/3이 VRF MGMT 없이 글로벌 → logging도 vrf 없이 안내(문서 SYSLOG_CONFIGS·노션은 아직 vrf MGMT 기준, 사용자 결정 대기). WAN 간 Port-channel = Po1(e0/1-2 LACP), iBGP Vlan203(AS 65010), eBGP ISP1 AS65001·ISP2 AS65002, HSRP 201/202 WAN1 Active.
- config/topology-links.csv: WAN1-WAN2 bundle unknown → Po1(경고 2 → 0). scripts/simulate.py: bundle_down에 device 필터(CC Po1과 WAN Po1 이름 중복), scenarios/po1_peer_link_down.yaml에 device: CC1. 빌더는 두 Po1을 별개 그룹으로 처리함을 확인. 테스트 331 통과. 백업 backups/topology-links.csv.pre-wan-po1-2026-11-26, simulate.py·시나리오 백업.
- 관찰: CC·SRV vPC peer-keepalive 수신 실패(domain 10·20) — NMS가 "vPC Peer-link 장애"로 오분류(사용자 지시: 매번 보고, 수정은 지시 후). ASA 메모리 86%(321006, 미분류). 1F1 시각 +107초(NTP는 사용자가 나중에 설정).

## 2026-11-26 11:55 KST 토폴로지 그림 대조 + keepalive 오분류 수정 + WAN Syslog 글로벌

- 사용자 PNET 그림(access 아래 단말 제외)과 config/topology-links.csv 대조: ISP·WAN·ASA·CC·access 업링크·CC↔SRV·SRV peer-link·관리망 포트 모두 일치. 차이: ① vPC Peer-keepalive 전용 링크가 CC·SRV 모두 그림에 없음(keepalive 실패와 일치) ② ASA Gi0/3 ↔ CC E1/19 선은 그림에 있음(VRF 문서상 shutdown이라 연결표에서는 계속 제외) ③ 9800CL Gi2→CC1 E1/20, Gi3→CC2 E1/20(분석 대상 아님).
- 사용자 "고칠꺼 고쳐줘": scripts/incident_builder.py — keep-alive 메시지만 있을 때 peer-link 그룹에는 묶되 `vpc_peer_link_down` 판정은 peer-link 메시지가 있을 때만(`vpc_keys`에 kind). tests/test_detection_gaps.py 1개 추가(실제 11-26 CC 원문). 운영 재실행: 바뀐 것은 keepalive 사건 2건(CC2·SRV2)만 → vpc_keepalive_down, Discord 2건 수정, AI 재호출 0.
- WAN 관리 포트 글로벌: scripts/syslog_configs.py `WAN_VRF=""`(vrf 없이), SYSLOG_CONFIGS.md·SNMP_CONFIGS.md 재생성, inventory.csv WAN 비고 수정(분류 캐시 재생성), 노션 장비 명령 모음 WAN 블록 수정. telegraf 후보는 운영 파일과 동일.
- 테스트 332 통과. 백업 backups/pre-keepalive-fix-2026-11-26/.
- 관찰: 11:43 ASAv12 105005 "Lost Failover communications" INSIDE·DEV·GUEST(곧 105009 Testing Passed) → asa_failover 사건. ASAv11 405001 ARP 충돌: 192.168.213.5(Dev 연결 VLAN HSRP 가상 IP)를 5000.0b00.1b08과 HSRP 가상 MAC 0000.0c9f.f0d5가 동시에 응답. ASA 메모리 2GB < 권장 4GB(321008), 86%(321006).

## 2026-11-26 12:45 KST VRF 구성 기록(11/24~25) 반영: 주소 충돌 사건 + EEM 추가 포트

- 입력: 노션 "VRF 구성 기록 (11/24~25)". NMS에 쓸 것: 문제 #6·#7(다른 팀 장비가 HSRP 게이트웨이 MAC 사용 → Dev DHCP 실패), #9(WLC CC1 E1/20 + vDS L2 우회), 장애 대응 표(이미 HSRP·Failover·622001로 커버).
- scripts/incident_builder.py: ASA 405001 ARP response/request collision(실기 원문 11-21·11-26) + IOS %IP-4-DUPADDR(unverified) → `address_conflict`(POINT_KINDS, 장비·IP당 1건), conflict_ip·new_mac·old_mac·hsrp_virtual_mac·vrf_zone. notify·summary 라벨 "주소 충돌(ARP)".
- config/eem-extra-ports.csv(새): CC1·CC2 E1/20(9800CL), SRV1 E1/6(vDS). scripts/eem_configs.py `read_extra_ports()`로 NX-OS 링크 애플릿 추가, 시나리오 표 9·10행. EEM_CONFIGS.md 재생성(장비 미적용).
- 검증: tests/test_address_conflict.py 4개(실제 원문), 전체 336 통과. 운영 재실행: 기존 사건 변화 없음, address_conflict 5건 추가(11-21 .252 2건·11-26 11:43 1건은 recovered, 12:31 192.168.213.5 2건 open). 교체 후 Discord 5건 전송, 서비스 정상. 백업 backups/pre-address-conflict-2026-11-26/.
- 체크리스트: F-32, E-9 추가. 192.168.213.5 충돌은 계속 발생 중(HSRP 가상 MAC ↔ 5000.0b00.1b08).
- 2026-11-26 12:55: config/eem-extra-ports.csv에 SRV1 E1/7, SRV2 E1/6·E1/7 추가(사용자: 원래 있어야 하는데 아직 미연결, 대칭 가정). EEM_CONFIGS.md 재생성, 테스트 통과.
- 2026-11-26 13:05: 노션 최신화 — 장비 명령 모음(CC E1/20·SRV E1/6·E1/7 애플릿, 개수, 시험표 11·12, 11-26 변경 요약·keepalive 제안), 작업 정리(제목 ~11-26, 6-1 PNET 재연결 표), 트러블슈팅 TS-008~010, 구현 기록·고도화 계획 11-26 행, 허브 현재 상태, 관리망 WAN 글로벌 경고·keepalive 제안, 팀 진행사항 NMS 완료일.
- 2026-11-26 13:15: Grafana 로그 최신이 위로 — NMS 5 "관련 원본 로그" Ascending→Descending, "선택한 사건 — 상태 변화" 표 기록 시각 내림차순. 다른 로그 패널은 이미 Descending. tests/test_grafana_dashboards.py 1개 추가(모든 logs 패널 Descending), 337 통과, verify_dashboards 오류 0.

## 2026-11-26 14:50 KST Grafana 왓탭식 개편(토폴로지 지도·응답 타일·인터페이스 요약·로그 수준 색)

- 요청: 왓탭 NMS 화면(토폴로지, 그룹 네비게이터, ICMP HealthCheck, 로그 검색)처럼 보기 편하게.
- scripts/grafana_dashboards.py: `topology_map()`(inventory·topology-links·interface-aliases → 노드 16·엣지 30·SNMP ifName→엣지 354), NMS 1 "네트워크 지도" 행(역할별 장비 수, nodeGraph layered 토폴로지: 장비 고리 = SNMP 응답, 선 = 양쪽 포트 ifOperStatus, 최근 주요 로그 0~4, 장비 응답 타일), NMS 2 맨 위(인터페이스 요약·상위 포트 8·전체 처리량), 로그 `LEVEL`(심각도→level 색)·`SHORT`(장비+메시지), NMS 3 수준별 로그 수. flux_rows는 한글을 그대로(ensure_ascii=False, Flux는 \u 이스케이프 불가).
- scripts/incident_builder.py: ASA-3-106014(Deny inbound icmp)도 POLICY_LOG_CODES(정책 로그, VRF 차단 표에도).
- 검증: Grafana API로 임시 대시보드 업로드 → Firefox Marionette 캡처(스크래치패드 shot.py, 비밀번호는 스크립트 안에서만) → 레이아웃 3회 조정 → 임시 대시보드 삭제. 테스트 338 통과(test_grafana_dashboards 1개 추가, 기존 1개 기대값 수정), verify_dashboards network 오류 0·synthetic 오류 0. 백업 backups/pre-whatap-dashboards-2026-11-26/.
- 관찰: CC1–1F1 Po11 선 빨강(실제 down 포트 2개). ICMP 핑은 수집하지 않음(Telegraf inputs.ping 추가·재시작은 승인 필요).
- 체크리스트: GRAFANA G-13~G-15.

## 2026-11-26 15:35 KST NMS 1 전체 현황 사용자 피드백 8개 반영

- 요청: 장비 수 유지, 토폴로지를 PNET 그림과 맞춤, 최근 주요 로그 가독성(폭), 응답 상태를 작게(온라인 여부만)·로그와 자리 교체, 열린 사건 색이 너무 빨강·클릭 시 사건 목록, 최근 사건 날짜/시각 분리·AI 요약 넓게·확신 좁게, 역할별 로그 수 빨강·오류 수 초록 문제, 로그 수 클릭 시 로그 화면.
- scripts/grafana_dashboards.py: canvas 토폴로지(`canvas_positions`·`canvas_options`·`canvas_status_query`, nodeGraph 쿼리 함수 삭제), "온라인 상태" 타일(→NMS 2), 최근 주요 로그 24폭, "열린 사건 (누르면 목록)"(초록/주황, →NMS 5 `var-status`), `recent_incidents_transform()`(날짜·시각 분리, 폭), 역할별 로그 수 파랑·오류 수 초록/주황/빨강(→NMS 3 `var-role`·`var-level`), "SNMP 응답 상태 (현재)" 표 삭제. NMS 5 변수 status·lifecycle(병합·재분류 사건은 기본 숨김), 사건 목록 시각 YYYY/MM/DD HH:mm. NMS 3 변수 role·level(이벤트 차트·수준 차트·Syslog 공통 필터).
- 검증: 임시 대시보드 업로드 → Firefox 캡처로 배치·클릭 이동 확인(열린 사건 → 진행 중 4건만, firewall critical·error 로그만) → 임시 대시보드 3개 삭제. tests/test_grafana_dashboards.py 기대값 2개 교체(canvas·링크·변수), 전체 338 통과, verify_dashboards network 오류 0·synthetic 오류 0. 운영 Grafana 반영 확인(API로 새 패널 제목). 타이머 정상. 백업 backups/pre-overview-rework-2026-11-26/.
- 체크리스트: GRAFANA G-13 수정(canvas), G-16 추가.

## 2026-11-26 16:10 KST NMS 2~5 사용자 피드백 반영

- 요청: NMS 2(링크 다운 빨강 불필요·순서, 처리량/용량, 선 그래프, CPU·메모리 블록, 운영 상태만, 포트 선택, 오류·드롭 정리, 로그 시간순), NMS 3(왼쪽 위 원 그래프·전체/위험/안전·AI 호출 수, VRF 표 축소·클릭 시 로그, ASA deny는 error 아닌 별도 수준, 빈 공간 없이), NMS 4(2번과 안 겹치게, 판단 위임), NMS 5(상태 변화 이유·원본 로그·AI JSON 읽기 어려움).
- 원인 확인: 장비 전체 처리량은 포트 평균을 내고 in/out이 한 줄로 합쳐졌음(쿼리 오류), 13:57 NX-OS 카운터 튐 1표본이 축을 차지. CC1 E1/16 오류 69,315,841은 한 폴링의 카운터 이상. ASA 차단은 실데이터 106014(심각도 3)라 error로 보였음. NMS 5 사건 목록 열 순서는 organize indexByName이 바뀐 이름을 써서 섞였음. Grafana는 모르는 level 값이면 Loki detected_level로 표시(deny가 ERROR).
- scripts/grafana_dashboards.py: NMS 2·3·4·5 재구성(README "왓탭식 화면 개편" 2026-11-26 피드백 문단), `LEVEL`에 deny와 detected_level 동기화, NMS 1 주요 로그·역할별 오류 수에서 차단 제외, `Board.row(collapsed)`·`fold()`·`extra`, 새 쿼리 `port_rows`·`top_ports_query`·`device_throughput_query`·`oper_state_query`·`error_ports_query`·`errors_trend_query`·`link_neighbors`·`link_traffic_query`·`ai_readable`·`incident_list_transform`, 안 쓰는 함수 9개 삭제.
- scripts/verify_dashboards.py: 접힌 행 안 패널도 점검, custom 변수는 기본값으로 채움(전에는 `$level`이 글자 그대로 남아 NMS 3 일부가 No data로 보였음).
- 검증(운영망 데이터): 임시 대시보드 업로드 → Firefox 캡처 5회 조정(원 그래프 instant→range 합, deny 표시, 사건 요약 transpose) → 임시 대시보드 5개 삭제. tests/test_grafana_dashboards.py 1개 추가·기대값 수정, 전체 339 통과, verify_dashboards network 오류 0·synthetic 오류 0(No data는 NMSDIAG·오류 증가 없음). 운영 Grafana 반영 확인. 타이머 정상. 백업 backups/pre-dashboards-2to5-2026-11-26/.
- 남은 것: 링크 사용률(%)은 ifHighSpeed 수집이 필요(Telegraf 변경·재시작 승인). 사건 요약 표에서 상태·진행·루트 장비 행이 맨 아래(Grafana 13.2 transpose). 체크리스트 G-17.

## 2026-11-26 16:25 KST 링크 속도 수집(Telegraf 재시작) + NMS 1 지도 링크 툴팁

- 요청: "바꾸고 재시작해"(ifHighSpeed 수집, 사용자 승인), NMS 1 토폴로지 선을 누르면 어떤 링크인지 알려주던 기능(node graph)을 위치는 유지한 채 되살리기.
- Telegraf: config/telegraf/telegraf.conf 첫 블록(틀)에 ifHighSpeed 추가 → scripts/snmp_configs.py 후보 생성(14블록 모두, 재실행 동일) → 컨테이너에서 `telegraf --test --input-filter snmp`(14대 모두 응답, 504행) → 같은 inode에 덮어쓰기 → `docker restart network-nms-telegraf-1` → InfluxDB에 14대 ifHighSpeed 기록 확인. 경고 2개는 기존 버전 안내. 백업 backups/pre-ifhighspeed-2026-11-26/(권한 600). SNMP_CONFIGS.md·telegraf.conf.candidate 재생성.
- scripts/grafana_dashboards.py: `port_rows()`에 링크 속도·사용률(-1 = 속도 없음), NMS 2·4 표에 사용률·링크 속도 열(`util_columns()`). 지도: `topology_map()` 엣지에 포트 짝, 선마다 이름표 요소, `canvas_overrides()`(엣지 필드 이름 = "A ↔ B (Po)", 링크 = 포트 짝 → NMS 4, 장비 → NMS 2), 글자를 필드에 묶고 값 매핑으로 이름 표시(canvas 툴팁은 글자에 묶인 필드의 링크만 보여 줌), tooltip enabled. node graph는 위치 고정 불가(Grafana 13.2 layered·force·grid)라 쓰지 않음.
- 검증(운영망 데이터): 임시 대시보드 + Firefox 마우스 올리기 캡처(shot_hover.py)로 툴팁 확인(Po11: CC1 E1/4 ↔ 1F1 e0/0, CC1 E1/5 ↔ 1F1 e0/1), 운영 화면에서도 확인. 테스트 1개 추가, 전체 340 통과, verify_dashboards network·synthetic 오류 0. 임시 대시보드 삭제. 백업 backups/pre-map-tooltip-util-2026-11-26/.
- 남은 것: 아래쪽 이름표 일부가 겹침(CC1·CC2 → access 선이 교차), IOL 포트 속도 10 Mbps 기준 사용률. 체크리스트 G-18.

## 2026-11-26 16:45 KST NMS 1 토폴로지 node graph 복귀 + 고정 좌표

- 요청: "원래 노드 그래프로 돌리고 자동 배치를 우리가 손보자".
- 조사: Grafana 13.2 layered 배치 = MSAGL Sugiyama, layerDirection LR 고정(번들 9176*.js). 시도 ①짝 링크를 배치에서 빼고 노드 표시 ②서버 스위치를 코어 왼쪽 열로 — 마지막 열 높이 문제가 남음. 번들 1594*.js·6540*.js에서 노드 프레임 `fixedx`·`fixedy` 필드(값이 모두 있으면 hasFixedPositions, 자동 배치 안 함)를 찾아 채택, 우회책은 되돌림.
- scripts/grafana_dashboards.py: canvas 코드 삭제, `graph_positions()`(원점 중심, 위→아래 역할 행, access 왼쪽·서버 오른쪽), `topology_nodes_query()`에 fixedx·fixedy, `topology_edges_query()`에 detail__포트(포트 짝), 장비 이름 → NMS 2 링크, 패널 18x24·온라인 타일 6x16. 메뉴 항목 이름 displayName은 node graph 메뉴에 반영되지 않아 뺌.
- 검증(운영망 데이터): 임시 대시보드 캡처 7회 → 선 클릭 캡처(CC1 → 1F1, Po11, down 포트 2, CC1 E1/4 ↔ 1F1 e0/0, CC1 E1/5 ↔ 1F1 e0/1), 운영 화면에서도 확인, 임시 대시보드 삭제. 테스트 기대값 교체(canvas → node graph), 전체 340 통과, verify_dashboards network·synthetic 오류 0. 백업 backups/pre-nodegraph-fixed-2026-11-26/.

## 2026-11-26 16:55 KST NMS 1 토폴로지에 사이트 이름

- 요청: 토폴로지 ISP 옆 빈 공간에 "라파 대구 계명대" 이름만 작게.
- scripts/grafana_dashboards.py: `SITE_LABEL`(fixedx -560, fixedy -330, ISP1 왼쪽) 노드를 노드 프레임에 추가, noderadius 1(원 없이 이름만), 고리·mainstat 없음. 장비 수·온라인·상태 집계에는 들어가지 않음(노드 프레임만).
- 검증: 임시 대시보드 캡처로 위치 확인 후 삭제, tests/test_grafana_dashboards.py 기대값 1줄 추가, 전체 340 통과, verify_dashboards network·synthetic 오류 0. 백업 backups/pre-site-label-2026-11-26/.

## 2026-11-26 17:45 KST NMS 5 판단 줄 클릭 → 근거 원본 로그

- 요청: 타임라인의 NMS 판단(ERROR 등으로 보이는 줄)을 누르면 그 판단의 원본 로그가 아래 창에 보이게.
- scripts/incident_summary.py: `evidence_lines()`(사건 근거 중 최근 8줄, 오래된 것부터, "MM/DD HH:MM:SS 장비 %FAC-..." KST), state 줄에 `evidence_lines`·`evidence_total`. state_key는 그대로(재전송 없음).
- scripts/grafana_dashboards.py: 판단 쿼리에 `log_1..log_8` 추출, 문구 "근거 로그 N건 — 줄을 누르면 …", `keep level, detected_level, log_N`·`drop log_N=""`, 원본 로그 쿼리도 `keep`, 타임라인 enableLogDetails 켬.
- 검증: tests/test_incident_summary.py에 먼저 실패하는 기대값(evidence_lines) 추가 → 구현 후 통과, tests/test_grafana_dashboards.py 기대값 3줄. 전체 340 통과, verify_dashboards network·synthetic 오류 0. 임시 대시보드에서 판단 줄 클릭 캡처(상세 창에 log_1·log_2만, 빈 칸 없음) 후 삭제. 운영 교체 후 network-nms-ai.service Result=success. 백업 backups/pre-decision-evidence-2026-11-26/.
- 한계: 교체 전 판단 줄에는 근거가 없음(다음 상태 변화부터). 관찰: network-nms-ai/notify 유닛 NeedDaemonReload=yes 경고는 11-20부터 있던 것(유닛 파일 11-19 이후 변경 없음, 이번 작업과 무관, reload는 하지 않음).

## 2026-11-26 18:05 KST NMS 1 역할별 막대가 하나만 보이던 문제

- 발견: 발표용 캡처 중 "역할별 로그 수"·"역할별 오류 로그 수"가 막대 1개(1655, 73)만 표시. Loki 쿼리는 역할 5개를 반환(API 확인). NMS 3 원 그래프와 같은 Grafana 13.2 동작(여러 시리즈 instant 쿼리 → 하나만 그림).
- scripts/grafana_dashboards.py: range 쿼리([$__interval]) + reduce 변환(seriesToRows, sum) + 막대는 Total 열(모든 역할이 같은 눈금), 클릭 링크 var-role=${__data.fields.Field}. step=$__range는 쿼리 오류라 쓰지 않음.
- 검증: 임시 대시보드 캡처(firewall 1848, wan 1682, core 1412, server-sw 79, access 28, 막대 길이 비례), 전체 340 통과, verify_dashboards network·synthetic 오류 0. 백업 backups/pre-role-bars-2026-11-26/.

## 2026-11-27 10:10 KST EEM 고도화 — 장애 유형 분류와 명령 재설계

- 요청: 토폴로지에서 생길 장애 유형을 분류하고 유형에 맞게 EEM을 설계·명령 고도화, 노션 정리.
- 근거: Loki 7일 장비별 메시지 코드 집계와 원문 샘플(장비 접속 없음). 발견: CC 쪽 실제 링크 Down은 `IF_DOWN_INITIALIZING`·`IF_DOWN_NONE`·`PORT_SUSPENDED`(분류기·EEM 모두 `IF_DOWN_LINK_FAILURE`만 기다림), CC1 `STP-2-DISPUTE_*` 각 2,385번/7일(Po11~16), vPC keep-alive 실패 지속, ASA 209005·209006·733100·105003/105004. EEM 경로는 실제로 확인됨(CC1 NMSDIAGV1TEST, WAN2 NMS-LINK-DOWN 실장애 출력).
- scripts/incident_builder.py: `NXOS_PEER_DOWN_CODES`(IF_DOWN_INITIALIZING·IF_DOWN_NONE, 이더넷만, down_reason), `NXOS_SUSPENDED`(PORT_SUSPENDED → 링크 장애, bundle_suspended). tests/test_nxos_link_variants.py 3개를 먼저 작성(실패 확인 후 구현).
- scripts/eem_configs.py → EEM_CONFIGS.md: `TAXONOMY`(7분류 21유형)·적용 우선순위, NX-OS 링크 패턴 `(IF_DOWN_(LINK_FAILURE|INITIALIZING|NONE|ERROR_DISABLED)|PORT_SUSPENDED)`와 `nxos_evidence()`(bootflash:nms-diag.log), Port-channel·vPC·HSRP 증거, IOS `NMS-LINK-FLAP`(occurs 3 period 120), 조건부 `NMS-STP-DISPUTE`, 선택 ASA 4개(disk0 파일), IOS 링크 regexp 문자 클래스 통일. tests/test_eem_configs.py 1개 추가·허용 명령 확장, test_stage2 기대값.
- 운영 재생(복사본, SNMP 없이 old/new 비교): 사건 29 → 29, 바뀐 것 2건(9c4c… 1F1 e0/1에 CC1 E1/5 추가, 0b68… CC Po11 port_channel_down → device_failure_candidate 1F1 partial_recovery, 설정 작업 표시), 미분류 73 → 71, ai_due 0. 운영 교체 후 같은 결과 확인, AI·알림 작업기 success.
- 검증: 전체 344 통과. 체크리스트 E-10~E-13(미확인), F-33(확인). 백업 backups/pre-eem-redesign-2026-11-27/. 장비 적용은 아직 없음(검증 수준: 합성 + 운영 재생).
- 2026-11-27 10:20: IOS `NMS-LINK-DOWN` regexp `([^,]+)`도 `([A-Za-z0-9/.-]+)`로 통일(노션 각주 문법 회피, TS-006), EEM_CONFIGS.md 재생성. 노션 새 페이지 "EEM 고도화 — 장애 유형 분류와 장비별 적용 (2026-11-27)"(분류표·변경점·우선순위·대표 명령·E-10~13, 14대 전체 명령 첨부 EEM_CONFIGS_2026-11-27.txt), 다시 읽어 명령 블록 원문 확인. "장비 명령 모음" 페이지 맨 위에 새 페이지 안내. 전체 344 통과.

## 2026-11-27 10:50 KST EEM 설계 v2 검토 보고서(코드 변경 없음)

- 요청: 사용자 설계안 "EEM 설계 v2 — 고도화안"을 검토해 육하원칙 보고서로 정리, 명령은 부록으로, 피드백 후 구현.
- 대조 결과: parse_nmsdiag는 trig/if/part/out만 받고 모르는 키가 있으면 메시지 전체를 버림(v2 그대로면 전부 버려짐), 압축 표식은 NMSDIAGV1만. DIAG_TRIGS에 LACP·ERRDIS·BOOT·HB 없음. 서버는 이미 원본 Up 로그로 사건을 닫음(EEM st=UP은 보조 근거 제안). NX-OS HSRP 패턴은 서버 가정 형식(`Interface Vlan210 IPv4 Grp 210 state changed from ...`)과 다름 → `IPv4` 포함 수정안. NX-OS 링크 패턴 `[^A]`는 11-21 실제 `(Channel membership update in progress)`도 잡고 노션에서 깨짐 → `(down .[BD-Z]|suspended)` 제안(실제 원문 5종 대조). 하루 네트워크 로그 약 1,286줄 대비 하트비트 4,608줄.
- 노션: "EEM 설계 v2 — 검토 보고서 (2026-11-27, 피드백 대기)"(육하원칙 요약, 검증 결과, 생애주기×분류 표, 유형별 육하원칙 카드 A~G, 구현 순서, T1~T10, 결정 항목 8개, 부록 명령). 코드·장비 변경 없음.

## 2026-11-27 11:20 KST EEM v2 구현(검토 보고서 결정 반영)

- 결정(사용자): 하루 2만 줄 허용, 복구는 원본 로그 기준 + EEM 보조, 하트비트 10분, 수집 경로 끊김 Discord 알림, 모의 시험은 Discord만(AI 안 함), CC 대표 HSRP 210, NX-OS는 Nexus를 쓰는 이유가 드러나게(문서에 vPC 이유와 포트별 애플릿 이유·Python 다음 단계 기술, 생성기는 포트별 방식).
- scripts/incident_builder.py: `parse_nmsdiag_v2`(key=value, 모르는 키 보관), `DIAG_V2_COMPACT`, `diag_event()`(HB → heartbeat 관찰, test=1 → eem_test 사건), `heartbeat_paths()`·`path_event()`(25분 침묵 → collection_path_lost, 하트비트는 이벤트 목록에서 뺌), `last_seen()`(st=UP은 사건 마지막 이벤트+60초까지), DIAG_TRIG_KINDS LACP·ERRDIS·BOOT, DIAG_FORMATS v2·v2_compact, POINT_KINDS eem_test, 진단 행 st·values(v2만).
- scripts/incident_state.py: `AI_SKIP_KINDS`(eem_test·collection_path_lost → ai_status skipped, 재분석·AI 묶음 제외). notify_discord·incident_summary: 라벨 "EEM 모의 시험"·"수집 경로 끊김", AI 칸 "AI 분석 안 함".
- scripts/eem_configs.py → EEM_CONFIGS.md: v2 경로(IOS 공통 5 + access 3 / WAN 3, NX-OS 포트·Po·HSRP GAIN/LOSS(hsrp_rep)·VPC-PL·MAC·HB scheduler 10분, 조건부 VPC-KA·STP, ASA 선택), 설계안 수정(문자 클래스, NX-OS 링크 `(down .[BD-Z]|suspended)`, HSRP `IPv4` 형식), v2 개요 절(결정·Nexus 이유·생애주기 표·모의 시험). inventory: hsrp_rep 열, diag_format v2/v2_compact.
- 검증: tests/test_eem_v2.py 7개(설계안 예시 12줄·압축 표식 9개·생성 메시지 전부 값/NA/PARSEFAIL 파싱·진단 연결·모의 시험 AI skip·하트비트 판정), 기존 테스트 v2 기대값. 전체 351 통과. 운영 재생(복사본): 사건 29건 처리 시각 외 동일, 진단 3건은 inventory v2로 형식 불일치 표시. 운영 교체 후 빌더·AI·알림 정상. 체크리스트 E-14~E-20 추가, E-11·E-12 대체됨. 백업 backups/pre-eem-v2-2026-11-27/. 장비 적용 없음(합성 + 운영 재생).

## 2026-11-27 문서 정리 — Git 공개 준비 (코드·운영 변경 없음)

- 이유: 사용자가 저장소를 Git에 올릴 예정. PNET은 다른 작업 중이라 장비 시험은 보류.
- README.md: 날짜별 상세가 쌓인 394줄을 공개용 개요로 새로 씀(기능, mermaid 구성도, 토폴로지, 빠른 시작, 장비 설정 생성기, EEM v2 요약, 대시보드, 시험, 디렉터리, 문서 목록, 보안 원칙, 남은 일). 이전 본문은 스크래치패드 README.pre-restructure.md에도 사본.
- docs/technical-details.md(새 파일): 예전 README의 상세 절(실기 확인 전 규칙 ~ EEM v2)을 그대로 옮김. 머리말에 n9k-1 서술은 초기 기록(2026-11-21 제외)이라고 적음. 상대 링크 3개 경로 수정. 코드·문서의 `README "절"` 참조는 이 문서를 가리킨다고 명시.
- CLAUDE.md·GRAFANA_CHECKLIST.md·INTEGRATION_CHECKLIST.md: `README "…"` → `docs/technical-details.md "…"`. CLAUDE.md "현재 상태"를 2026-11-27 기준으로 새로 씀. CHECKLIST.md 재생성(--check up to date).
- 코드 안 문자열의 README 참조(eem_configs.py 1곳, grafana_dashboards.py 1곳)는 생성물이 바뀌어 운영 교체가 필요하므로 고치지 않음(technical-details 머리말로 대응).
- docs/eem/*.md 5개, docs/stage1-eem-correlation.md: "기록용 — 최신은 EEM_CONFIGS.md(v2)" 안내 추가.
- .env.example(새 파일, 변수 이름만), .gitignore 보강(.env.* 제외·.env.example 허용, *.sqlite, config 백업 사본 *.bak*, __pycache__).
- 확인: 비밀값 8개가 .env 밖 파일에 없음(GRAFANA_BIND_IP 사설 IP만 문서에 있음), 데이터소스는 `$INFLUX_TOKEN` 참조. 상대 링크 전부 존재. 테스트 351개 OK.
- 발견: 운영 /etc/rsyslog.d/10-remote.conf에는 가상화 파트의 ESXi 분기(6줄)가 더 있어 저장소 원본과 다름 → README에 "덮어쓰지 않음" 명시. systemd·chrony 원본은 설치본과 같음.
- 참고: Git 루트가 /root(홈 디렉터리 전체)다. Network_NMS를 올리려면 이 폴더에서 별도 `git init`이 필요하다(커밋은 하지 않음).

## 2026-11-27 Notion — EEM v2 감지 장애·장비 실행 명령 정리
- EEM v2 검토 보고서 아래에 하위 페이지 'EEM v2 — 감지하는 장애와 장비가 실행하는 명령' 추가. IOS·NX-OS별 감지 장애, 반응 로그, 장비가 실행하는 show, 서버로 보내는 값, EEM 없이 서버가 잡는 것, 보류 항목, 시험 주의. 출처: EEM_CONFIGS.md(생성기 출력). 장비 미적용 명시.

## 2026-11-28 08:58 수집 경로 변경 관찰 (변경 없음, 확인만)
- 사용자: 로그 수집을 OOB망에서 SRV1 아래쪽(서버 쪽, PNET 그림의 SRV1 E1/7 'NMS')으로 옮기고 VRF 없이 default로 합치기로 함.
- 관찰: ASA 로그가 새 출발지 192.168.210.1(Primary=ASAv11)·192.168.210.2(Secondary=ASAv12)에서 2026-11-27 20:59부터 들어오는데, rsyslog 출발지 필터(192.168.255.0/24만) 때문에 unexpected-514.log로만 감(1,440줄, 버려지지는 않음). Loki·사건 처리에는 안 들어감.
- SNMP: 최근 30분 응답은 WAN1(08:55)·WAN2·SRV2뿐, 08:58 기준 192.168.255.x 14대 ping 모두 무응답. Syslog는 192.168.255.2(WAN2)만 계속 들어옴.
- ens35 ARP: 192.168.255.1 = 00:00:0c:9f:f0:ff(HSRP 가상 MAC, 그룹 255) → .1이 이제 게이트웨이 VIP로 보임(inventory는 .1=WAN1).
- 서버 경로: 192.168.210.0/24 등 다른 대역은 기본 경로(ens33 192.168.0.1)로 나가므로, 인밴드 SNMP에는 ens35 쪽 정적 경로가 필요할 수 있음.
- 다음: 장비별 최종 출발지 IP 확정 후 inventory·rsyslog 필터·Alloy 라벨·Telegraf·SYSLOG/SNMP 생성기·서버 경로 반영(재시작·경로 변경은 승인 필요).

## 2026-11-28 인밴드 VLAN 255 전환 — 장비 설정 초안 (장비 미적용)
- 사용자 결정: 모든 장비에 `interface vlan 255`, 기존 192.168.255.x 주소 유지, 서버 192.168.255.254 유지, VRF 없이 default. 기존 OOB 설정 삭제는 사용자가 노션 문서로 직접. ASA는 보류.
- scripts/syslog_configs.py: 인밴드 모드. `trunk_bundles()`(topology-links.csv의 vpc_peer_link·access_uplink·dc_vpc bundle → `switchport trunk allowed vlan add 255`), `vlan_lines()`(NX-OS `feature interface-vlan`·vlan 255·SVI /24, SRV1 E1/7 서버 access 포트, IOS vlan 255·Po·SVI), NX-OS `use-vrf default`·source Vlan255. WAN(e2/3)·ASA는 그대로. 문서 머리말·적용 순서(SRV1부터)·실기 확인 표 갱신. SYSLOG_CONFIGS.md 재생성.
- scripts/snmp_configs.py: 실기 확인 표 NX-OS 줄을 인밴드 기준으로(명령·Telegraf 변경 없음, telegraf.conf.candidate == 운영본). SNMP_CONFIGS.md 재생성.
- tests/test_syslog_configs.py: NX-OS default VRF·SVI 주소, 허용 줄 목록(VLAN 255 관련 줄만 추가, `allowed vlan 255`(add 없는 덮어쓰기)·`use-vrf management` 금지), `test_vlan255_trunks_follow_topology` 추가. 전체 352개 OK(합성 시험).
- INTEGRATION_CHECKLIST R-8~R-12(인밴드 수신, access Po 번호, use-vrf default 문법, .1 HSRP VIP 충돌, WAN 경로), CHECKLIST.md 재생성. CLAUDE.md 장비 목록 문단·테스트 수, README 테스트 수.
- 서버 쪽(inventory·rsyslog 필터·Alloy·Telegraf·경로)은 주소가 같아 변경 없음.
- 백업: backups/*.pre-inband-2026-11-28 (syslog_configs.py, SYSLOG_CONFIGS.md, test_syslog_configs.py, snmp_configs.py, INTEGRATION_CHECKLIST.md).

## 2026-11-28 09:21 주소표 변경 반영 — 빌더 주소 이력·inventory 운영 교체
- 사용자 주소표: CC1 .2, CC2 .3, SRV1 .31, SRV2 .32, WAN1 .11, WAN2 .12, ASA1 .21, ASA2 .22, access .101~.106(이름은 ASAv11·ASAv12 유지).
- 발견: 192.168.255.2에서 2026-11-27 19:47부터 NX-OS(CC1) 로그 9,584줄이 들어오는데 운영은 WAN2로 붙임 → 11-27 19:47~11-28 09:05 "WAN2" 사건 944건(링크 829·Port-channel 114·keepalive 1)이 Discord로 나감(AI 성공 352, 대기 592·하루 상한). 예전 주소 마지막 수신 2026-11-27 18:04. SNMP도 .2를 WAN2로 조회 중이라 CC1 수치가 WAN2 태그로 저장되고, 11-27 10:33Z에 WAN2·WAN1 "재부팅"(SNMP 가동시간 감소)이 잘못 잡힘.
- 설계: inventory만 바꾸면 과거 로그가 새 이름으로 바뀌므로 `config/inventory-history.csv`(source_ip, device, valid_until=2026-11-27T19:00:00+09:00, 바뀐 6개 주소 .1·.2·.11·.12·.21·.22) 추가. 빌더 `INVENTORY_HISTORY`·`load_inventory_history()`·`devices_at()`(받은 시각이 valid_until 전이면 예전 이름), `historic_source_ip()`(SNMP 파생 이벤트의 source_ip), `--inventory-history`(기본은 운영 inventory.csv일 때만), 분류 캐시 fingerprint에 포함.
- 변경 파일: scripts/incident_builder.py, inventory.csv(주소·notes), config/inventory-history.csv(새), scripts/syslog_configs.py(문구) → SYSLOG_CONFIGS.md, SNMP_CONFIGS.md·telegraf.conf.candidate(agents 6개), config/alloy/config.alloy.candidate, Grafana nms-overview·nms-device(재생성), tests/test_eem_correlation.py(+이력 테스트), tests/test_alloy_device_labels.py.
- 검증(합성 시험 + 운영 재생): 스테이징 353개 OK. 운영 SQLite 복사본 재생(빈 입력, SNMP 없음) 옛/새 비교 — 컷오버 전 사건 38건 중 35건 동일, 다른 3건은 컷오버 뒤 데이터 때문(11-27 10:33Z 잘못된 SNMP 재부팅 2건의 source_ip 표시, CC2 keepalive 사건에 CC1 근거 추가). 컷오버 뒤 WAN2 944건 → CC1 555건(링크 441·Po 113·이중화 저하 1).
- 운영 교체 09:21:01(백업 backups/pre-readdress-2026-11-28/: 파일 tar + SQLite). 첫 실행 분류 캐시 재구성 14.4초(slow_run 1회), 이후 정상. incidents=593, notify_due 944 → 기존 메시지 수정 중(실행당 5건). 전체 테스트 353개 OK, 타이머 active, verify_dashboards network·synthetic 오류 0.
- 운영 미반영(승인 필요): telegraf.conf(재시작), config.alloy(재시작, 가상화 파트 조율). 그 전까지 SNMP는 옛 주소로 조회(.2 = CC1 수치가 WAN2 태그), Loki 라벨도 옛 표. INTEGRATION_CHECKLIST R-11 해소, R-13 추가, CHECKLIST 재생성.

## 2026-11-28 WAN 수집 경로 — ASA 경유 설계(장비·서버 미적용)
- 사용자: WAN 트래픽은 ASA에서 방화벽을 열어 준다.
- scripts/syslog_configs.py: WAN 블록을 `Loopback255` /32(.11·.12) + `ip route 192.168.255.254/32 <ASA-WAN-IP>`(사용자가 채움) + source Loopback255로. 새 절 "WAN 경로 — ASA 경유": CC1·CC2 `ip route 192.168.255.11·12/32 192.168.210.1`(ASA INSIDE Active, 11-28 ASA 로그 출발지), 서버 `ip route replace …/32 via 192.168.255.1 dev ens35` + nmcli 영구 등록(승인 후), ASA 허용 흐름 표(UDP 514·123 WAN→서버, 161 서버→WAN)·NAT 제외·ASA 경로. 이유: WAN 주소가 서버와 같은 /24라 돌아오는 길에 /32가 필요(Syslog는 단방향이라 없어도 도착).
- tests/test_syslog_configs.py: WAN 루프백·경로·허용 표 검사, 허용 줄 목록 확장. 전체 353개 OK(합성 시험).
- INTEGRATION_CHECKLIST R-12 갱신, CHECKLIST 재생성. 백업 backups/*.pre-wan-asa-2026-11-28.

## 2026-11-28 WAN·ASA show run 반영 — 명령 확정(장비 미적용)
- 사용자 show run(ASA11 act/pri, WAN1, WAN2) 확인: ASA outside_a = Port-channel2 172.31.201.4/29(standby .5, VLAN 201), INSIDE Po1.210 192.168.210.1(standby .2), outside_a에 access-group 없음, PAT는 NAT-DEFAULT 192.168.96.0/19만(서버·WAN 루프백 변환 없음), `route INSIDE 192.168.255.0/24 192.168.210.5` 있음, ASA logging host INSIDE(그래서 ASA 로그 출발지가 210.1/.2), ASA SNMP community 없음(traps만). WAN1 Vlan201 .2, WAN2 .3(HSRP .1), WAN에 192.168.0.0/16 경로·logging·SNMP community 없음, WAN2 e2/3은 아직 access vlan 255(SVI 없음, 영향 없음).
- scripts/syslog_configs.py: WAN 다음 홉 172.31.201.4, ASA 블록(object NMS-SERVER, object-group NMS-WAN-MGMT, OUTSIDE_A_IN syslog·ntp, access-group outside_a, route outside_a .11→.2 / .12→.3) + 되돌리기. NAT 제외 불필요로 문구 수정. 테스트 갱신, 전체 353개 OK(합성 시험).
- 서버 ARP: 192.168.255.1이 11-28 09:4x에 FAILED(아침엔 HSRP MAC) → 서버 /32 경로 다음 홉은 CC Vlan255 HSRP VIP .1이 있어야 함(없으면 CC1 .2).

## 2026-11-28 10:05~10:08 서버 반영 — 경로·Telegraf·Alloy (사용자 승인: "너가 할꺼 해")
- 수신 확인(10:05, syslog_sources): CC1 .2·CC2 .3·SRV1·SRV2·access 5대 수신(2F2 없음), WAN1·WAN2·ASA .21/.22 없음. ping: .1(HSRP MAC 0000.0c9f.f0ff)·.2·.31·.32·.101~.106 응답, .3·.11·.12 무응답. CC1은 1시간에 56,178줄(STP DISPUTE 반복).
- 서버 경로: `ip route replace 192.168.255.11/32 via 192.168.255.1 dev ens35`(.12 동일) + `nmcli connection modify 1b8cd7eb-… +ipv4.routes`(영구). ping .11/.12 무응답, TTL 1~3 시간 초과 응답도 없음 → 장비 쪽 확인 필요(CC 경로·ASA packet-tracer·WAN 경로).
- Telegraf: telegraf.conf 백업(backups/pre-readdress-restart-2026-11-28/) → candidate를 cat으로 덮어씀(agents 6개) → 10:07 재시작.
- Alloy: config.alloy 백업 → candidate(device 라벨 새 주소) → 10:07 재시작. 가상화 6514 수신 계속 여부 확인(아래).
- 주의: 진단 tcpdump가 SNMP community 값을 도구 출력에 찍음(외부 전송 없음). 이후 SNMP 캡처는 -q로.
- 확인(10:08): SNMP 새 표본 CC1·CC2·SRV1·SRV2·access 6대(10대) 정상, WAN1 .11·WAN2 .12·ASA .21/.22 timeout. Loki: source_ip .2 → device=CC1, .3 → CC2(새 라벨), 가상화(esxi01·esxi02·vcsa) 수신 계속. 서비스 5개 running.
- 남은 문제: WAN 경로(서버→.11/.12 무응답, WAN Syslog 없음) — 장비 쪽 확인 명령 전달. 2F2 Syslog 1시간 0줄(SNMP는 정상). ASA는 보류(로그는 210.1/.2로 오고 있음, SNMP community 없음).

## 2026-11-28 WAN 경로 진단 — 원인: ASA outside_a(Port-channel2) Down
- 사용자 출력: ASA12가 Active(Secondary). packet-tracer INSIDE→.11은 경로가 192.168.255.0/24 INSIDE로 나가 같은 인터페이스 되돌림으로 drop(= outside_a /32 경로가 설치 안 됨), packet-tracer input outside_a는 "Interface is down". WAN1 → 172.31.201.4 ping 실패. CC1 경로 .11/32 via 192.168.210.1 정상, CC1이 Vlan255 HSRP .1 Active.
- 원인 판단: ASA 새 설정은 outside_a = Port-channel2(Ethernet0+Ethernet3, `channel-group 2 mode active` LACP)인데 WAN1·WAN2 쪽 e0/0은 단일 access vlan 201, e0/3은 설정 없음 → LACP 상대 없음 → Po2 Down → outside_a 경로 제거. Influx SNMP로는 11-27 12:00Z까지 ASA outside_a·outside_b(별도 인터페이스) 모두 up이었다(그 뒤 ASA 재구성 + SNMP 끊김으로 서버는 Down을 못 봄). 내부 사용자 인터넷도 같은 이유로 끊겼을 가능성.
- 제안(장비 미적용): WAN1·WAN2에 Port-channel2(e0/0+e0/3, LACP active, access vlan 201). 선택: ASA `monitor-interface outside_a`.

## 2026-11-28 10:16~10:22 WAN 경로 복구 확인·서버 경로 다음 홉 변경
- 사용자가 WAN1·WAN2에 Port-channel2(e0/0+e0/3 LACP, VLAN 201) 적용(ASA에 잘못 붙여 넣어 Po2 description만 바뀜 → 원복 명령 안내).
- WAN1·WAN2 Syslog 수신 시작(10:16, .11·.12, `syslog_sources`).
- 서버→WAN: 다음 홉 .1(Vlan255 HSRP VIP)은 ARP FAILED·ping 무응답, CC2 .3 경유 80% 손실, CC1 .2 경유 0~10% 손실 → 서버 경로를 CC1 .2로 변경(`ip route replace`, nmcli ipv4.routes 교체). WAN2 ping 10/10. scripts/syslog_configs.py `CC_VLAN255_GATEWAY` = .2(이유 주석), SYSLOG_CONFIGS.md 재생성, 테스트 353개 OK.
- 2F2: 장비 `Logging to 192.168.255.254`·10:16 SNMP 정상인데 Syslog는 11-26 이후 0줄. 40초 캡처에도 514 패킷 없음(보낼 로그가 없거나 trap 수준). unexpected-514.log에도 없음.
- 남은 문제: CC Vlan255 HSRP(.1)·CC2 경유 손실 원인(장비 확인), ASA Po2 description 원복.
- 확인: WAN1·WAN2 SNMP 표본 수집 재개(10:21).

## 2026-11-28 10:25 2F2·HSRP·NTP 확인
- 2F2 `send log 5 "NMS-2F2-TEST"` → network-events.jsonl 수신(10:22:25 KST). Trap informational. 그동안 보낼 로그가 없었던 것. 장비 시각 01:24:11 UTC vs 수신 01:22:25 UTC → 2F2 시계가 약 1분 46초 빠름(R-4).
- HSRP Vlan255: CC1 Active(110), CC2 Standby, CC2 상태 변화 37회(마지막 33분 전 = 재구성 중). 현재 안정. 서버에서 .1 ping은 계속 실패(ARP는 STALE로 해석됨).
- CC1·CC2에서 `ping 192.168.255.11` 실패는 정상 동작: CC가 보내는 ping의 출발지는 Vlan210(192.168.210.x)인데 WAN에는 서버 /32 경로만 있어 응답이 돌아갈 길이 없음. 경로 확인은 서버에서 해야 함.
- chrony clients: WAN .11/.12·access 6대는 최근 1~2분 안에 NTP 요청. CC1 .2 마지막 80분 전, SRV .31/.32 16시간 전(OOB 시절), CC2 .3 기록 없음 → NX-OS 인밴드 NTP 미동작 의심(`show ntp peer-status` 확인 필요).

## 2026-11-28 ASA 로그 — VLAN 255 MGMT 설계(장비 미적용)
- 결정 근거: ASA는 `logging host INSIDE`라 출발지가 192.168.210.1/.2(서버 514 필터 밖 → unexpected-514.log). 팀 주소표 ASA .21/.22는 inventory·Telegraf·Alloy에 이미 반영돼 있으므로, 서버 필터·rsyslog 재시작 없이 ASA에 VLAN 255 서브인터페이스를 두는 쪽을 택함.
- scripts/syslog_configs.py: ASA 블록 = Port-channel1.255(vlan 255, nameif MGMT, security-level 100, .21 standby .22) → `no route INSIDE 192.168.255.0/24 192.168.210.5`(직결로 대체) → `no logging host INSIDE` → `logging host MGMT` → NTP source MGMT, 되돌리기. 선행 조건: CC1·CC2의 ASA 쪽 Port-channel에 `switchport trunk allowed vlan add 255`. WAN 경로 절: ASA MGMT가 올라오면 서버 WAN /32 다음 홉을 ASA .21로, CC /32 경로는 삭제(응답 경로 대칭).
- scripts/snmp_configs.py: ASA `snmp-server host MGMT … poll`. SNMP_CONFIGS.md·telegraf candidate 재생성(agents 변화 없음).
- tests/test_syslog_configs.py ASA 기대값·허용 줄 갱신. 전체 353개 OK(합성 시험).
- 후속: config/interface-aliases.csv의 ASA nameif → 포트(Gi0/x, mgmt=Management0/0)가 재구성 전 값. 새 구성(outside_a=Port-channel2, INSIDE·DEV·GUEST·MGMT=Port-channel1.x, FO=Ethernet4, STATE=Ethernet5)으로 바꾸고 topology-links의 ASA 행도 맞춰야 함(빌더 입력이라 스테이징·재생 필요).

## 2026-11-28 10:37~10:41 ASA MGMT 반영 확인·서버 WAN 경로 → ASA
- 사용자가 CC trunk VLAN 255 + ASA Port-channel1.255(MGMT .21/.22)·logging host MGMT·SNMP 적용.
- ASA Syslog 수신 시작 10:37(ASAv11 .21 12줄, ASAv12 .22 10줄, network-events.jsonl).
- 서버 WAN /32 다음 홉을 ASA MGMT .21로 변경. 처음 1~2분은 손실(100%→70%), 이후 20회×6번 중 1번(75%)을 빼고 0% → ASA 연결·ARP가 자리 잡는 시간으로 판단. nmcli ipv4.routes를 .21로 교체(영구).
- SNMP 10:40 표본: ASAv11·ASAv12·WAN1·WAN2 포함 12대. 그 표본에 CC2·2F1 없음(2F1 Telegraf timeout 8회/2분, CC2 ping 10% 손실) — 간헐 손실, 관찰 필요.
- .22(Standby) ping 100% 손실(SNMP는 응답).
- scripts/syslog_configs.py 서버 경로 줄을 ASA_MGMT[0]로, 테스트 갱신. 전체 353개 OK.
- 다음: CC1·CC2의 WAN /32 경로(→192.168.210.1) 삭제는 사용자, interface-aliases.csv ASA 값 갱신(스테이징·재생).

## 2026-11-28 10:45~11:06 토폴로지 갱신(그라파나 포함) — 운영 교체
- 요청: "그라파나의 토폴로지 바꾸자 그리고 바꿔야 하는거 싹다 바꿔".
- config/topology-links.csv 53행(PNET 그림 2026-11-28 + ASA·WAN show run): WAN e0/0·e0/3 ↔ ASA Ethernet0·3(Po2, wan_fw ×4), ASA Ethernet4·5 Failover/STATE, ASA Ethernet1·2 ↔ CC E1/18·19(fw_core ×4, bundle 비움 — CC Po1 peer-link와 이름 겹침), SRV1 E1/7 ↔ NMS(nms_server). 옛 Gi0/x·cross·e1/2 행 삭제. scripts/topology_check.py EXTERNAL_DEVICES에 NMS. topology_check errors=0 warnings=0.
- config/interface-aliases.csv: ASA outside_a=Port-channel2, INSIDE·DEV·GUEST·MGMT=Port-channel1, FO=Ethernet4, STATE=Ethernet5(outside_b·mgmt·AWS 삭제). config/eem-extra-ports.csv: SRV1 E1/7 삭제(이제 토폴로지 행).
- scripts/incident_builder.py `ASA_ETHERNET`(Ethernet0~7 정규화). scripts/grafana_dashboards.py: NMS 노드(role nms, 위치 SRV 아래, "수집 서버", 역할별 장비 수 제외), ASA 한 자리 포트 별칭(FO·STATE)도 선 상태에 연결.
- 재생성: Grafana nms-overview·nms-traffic, EEM_CONFIGS.md(CC 애플릿 32→33, E1/19 추가). SYSLOG/SNMP 문서는 변화 없음.
- 테스트: topology·aliases·vrf·simulate·grafana 기대값 갱신, 시나리오 3개(asa_failover 6링크, cc1_total_down(_noisy) 19링크). test_processing_structure 기준본 비교는 tests/reference/topology-links-2026-11-26.csv 고정본(ASA 포트 규칙 변경은 처리 구조 변경이 아님), CLI 비교는 현재 토폴로지. 스테이징·운영 353개 OK(합성 시험).
- 운영 재생(빈 입력): 사건 778 → 315. CC1 E1/19 416건·CC2 E1/19 47건(ASA 링크 깜빡임)이 같은 링크 사건으로 합쳐짐, 102건 내용 변경(CC 링크·ASA 주소 충돌). 사라진 사건 0건이 새로 생긴 것 없이 병합만.
- 운영 교체 10:58:27(백업 backups/pre-topology-2026-11-28/: 파일 tar + SQLite). 빌더 incidents=315 topology=53_links state=ok, notify_due 577(병합 알림 수정 중). verify_dashboards network·synthetic 오류 0. 화면 캡처로 NMS 노드·ASA Failover 선(초록) 확인 후 위치·장비 수 수정 1회 재반영(11:04).
- 남은 문제: CC 쪽 ASA Port-channel 번호(T-8), vrf-zones의 outside_b·AWS(문서 기준, ASA에 없음), CC1 Po13 STP DISPUTE 반복, 2F1 SNMP 불안정.

## 2026-11-28 11:18 CC Po30 반영 — 운영 교체
- 사용자: CC 쪽 ASA Port-channel = 30, WAN e0/0-Eth0·e0/3-Eth3 짝 맞음, vrf-zones outside_b·AWS는 그대로 둠.
- topology-links.csv fw_core 4행 bundle=Po30(CC 쪽; ASA 쪽은 Po1, 노트에 기록), wan_fw 노트에 짝 확인. verified=false 유지(장비 출력 증빙 없음).
- scripts/syslog_configs.py TRUNK_ROLES에 fw_core → CC 블록에 port-channel30 VLAN 255 추가, ASA 블록 안내 문구 정리. EEM_CONFIGS.md CC 애플릿 33→34(NMS-PO-PO30). Grafana nms-overview·nms-traffic 재생성(선 라벨 Po30).
- 운영 재생: 사건 321 → 78(Po30 Down·E1/18·19 장애 243건이 Po30 사건으로 병합, 새 사건 0). 스테이징·운영 테스트 353개 OK, 빌더 incidents=78 topology=53_links state=ok, notify_due 668(병합 알림 수정), verify_dashboards 두 환경 오류 0. 백업 backups/pre-po30-2026-11-28/.
- INTEGRATION_CHECKLIST T-8 확인(사용자 진술), CHECKLIST·CLAUDE.md·technical-details 갱신.

## 2026-11-28 노션 정리
- 새 페이지(허브 아래): "인밴드 관리망 전환·주소 변경·토폴로지 갱신 (2026-11-28)" — 결정, 새 주소표, 수집 경로, 서버 변경, 발견한 문제 9개와 해결, 토폴로지 갱신(캡처 첨부), 남은 일, 부록 장비 명령(community는 `<SNMP_COMMUNITY>`).
- 관리망(OOB) 페이지 맨 위에 "옛 구성" 안내, 허브 현재 상태(11-28)·관련 문서 링크, 구현 기록 표 3행(11-27 문서 정리, 11-28 인밴드 전환, 11-28 토폴로지), 장비 명령 모음 맨 위 안내.

## 2026-11-28 12:15~12:25 전 장비 show run 검토 — CC2·2F1 SNMP 무응답 원인 분석(변경 없음)
- 서버 측정(12:18): ping 20회 손실 CC2 .3 35%, 1F1 100%, 1F2 100%, 2F1 90%, 3F2 40%, WAN1 5%, 나머지 0%. Telegraf 40분 오류도 같은 장비들(단순 get sysUpTime까지 timeout → 응답 지연이 아니라 패킷 손실).
- 원인 후보(증거): ① 2F1 e0/2·e0/3에 `channel-group 13` 없음(CC2 E1/8·9는 Po13 멤버) → CC1 Po13 STP DISPUTE 최근 3,812/1,479회 → 2F1 단절. ② CC Po30(ASA 링크) 흔들림: CC2 `IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN port-channel30` 최근 6만 줄 중 2,660회(멤버 IF_DOWN 없이 Po만 → LACP 협상 반복), CC1도 692회 → NX-OSv CPU 최고 83%, CC2 경유 손실. ③ 서버 세그먼트에 외부 물리 스위치(0022.0d4e.5400, VLAN 255 IEEE BPDU, 포트 4·5)가 보이고 SRV1 E1/7은 bpdufilter 없음 → PNET STP와 외부 STP가 섞일 수 있음(11-21 management-sw e0/0 bpdufilter로 막았던 문제와 같음). ④ vPC keepalive RECV_FAIL이 CC1·CC2·SRV1·SRV2 모두 반복(E1/3 배선·짝 확인 필요, 그림상 SRV 링크 교차).
- 설정 점검: WAN2 Loopback255 마스크 /24(→/32), 3F1·WAN2 e2/3 access vlan 255 잔존(옛 OOB 포트), 2F1 e1/0 access+trunk 혼재, SRV1 logging server 수준 미지정, 장비들의 `ntp server 192.168.100.5`(access·SRV는 게이트웨이 없어 도달 불가), CC1 STP priority에 150·160·210·213·216 없음, Po30 allowed에 없는 VLAN 220.
- NTP: chrony clients에서 CC·SRV·WAN·ASA 모두 최근 요청 확인(12:25) → Nexus NTP 문제는 해결됨.
- 서버 조작: 진단 중 ens35 ARP 캐시 항목 몇 개를 지우고 다시 학습시킴(설정 변경 아님). tcpdump는 -q/-e로 내용 미출력.

## 2026-11-28 12:35 장비 출력 분석 2차 (변경 없음)
- CC1 VLAN 255 STP: Po13 "Desg BLK Dispute"(확정). CC2 Po13 SD, 멤버 E1/8·9 suspended. 2F1 Et0/2·Et0/3이 Po13 밖에서 Desg FWD. 최근 15분 CC1 DISPUTE_CLEARED 25,013 + DETECTED 501.
- CC2 Po30(→ASA12): 최근 15분 E1/18 IF_DOWN_INITIALIZING 2,244, E1/19 PORT_SUSPENDED 1,539, Po30 BANDWIDTH_CHANGE 2,382 → 멤버가 초 단위로 들락거림. LACP 상대 System ID는 맞음(CC1↔ASA11 503c.bb00.7301, CC2↔ASA12 5028.b4..), 카운터 보낸 6.6천/받은 1.5천. CC1 Po30은 15분 36회.
- ping 손실(12:33): CC2 35%, 1F1 100%, 1F2 100%, 2F1 95%, 3F2 0%. 장비별로 0% 또는 100%로 갈림 → vPC 해시로 CC2를 지나는 흐름만 죽는 패턴. CC2가 Po30 흔들림으로 처리 못 하는 것이 유력.
- 기타: CC1 Po11 E1/5 suspended(1F1 Et0/1 D), CC2 Po14 E1/10 D. SRV1 E1/7 CDP 이웃 Pod6-SW(WS-C3750G) Gi1/0/11·Gi1/0/12 → 외부 물리 스위치 VLAN 255와 같은 L2, STP 결합. WAN1 e1/0·WAN2 e1/1 CDP duplex mismatch 15분 1,284줄(소음). vPC keepalive는 지금 4대 모두 alive.
- ASA는 지금 ASA11이 Active.

## 2026-11-28 12:36~12:45 2F1 Po13 수정 후 재측정 (서버 변경 없음)
- CC2 로그 03:36:34 UTC: Po13 E1/8·9 up → 사용자가 2F1 channel-group 13 적용. 이후 5분 CC1 DISPUTE 로그 0(15분 전 2.5만).
- Po30(CC2↔ASA12): 멤버가 번갈아 약 20초마다 `IF_DOWN_INITIALIZING` → 6초 뒤 up 반복(1개씩). LACP 상태 IN_SYNC·Long Timeout, 보낸 6,668/받은 1,507(CC2 E1/18). ASA11이 Active라 CC2 쪽은 Standby 연결.
- 12:39 순간적으로 SRV1 너머 전부 100% 손실(재수렴 중으로 보임, 장비 쪽 작업 시점), 12:41 broadcast 폭주 없음(4초 64패킷).
- 12:43 재측정: 1F1·1F2·2F2·3F1·3F2·CC1·SRV·WAN·ASA 0%, **CC2 .3 100%, 2F1 100%**. ASA12(.22) 733100 Scanning drop 5분 약 2,800줄.

## 2026-11-28 12:44~12:49 CC2 Po30 shutdown 시험 (사용자 실행) — 원인 아님, 코어 전체 불안정
- 12:44~12:46 CC2 .3 60→100%, 2F1 80→100→0→50→90% 손실. Po30을 내렸는데도 나아지지 않음.
- 12:46~12:47 CC2 로그: Po11·Po12·Po13·Po14 멤버(E1/5·7·9·11)와 **peer-link E1/1까지 PORT_SUSPENDED** 반복. 12:47~ CC1도 peer-link E1/1·Po11 E1/4 suspended, CC1 Po30 멤버 흔들림.
- 12:48 손실: CC1·CC2·access 6대 100%, ASA .21 50%, SRV·WAN 0%. → 특정 링크가 아니라 Nexus 두 대가 LACP 신호를 제때 못 주고받는 상태(보낸 수 ≫ 받은 수). PNET 호스트 자원 부족 또는 Nexus VM CPU 포화 의심.

## 2026-11-28 12:50~12:53 Nexus 자원 확인 결과(사용자 출력)
- CC1: CPU idle 15%, CPU0 96%·CPU3 93% **kernel**, load 3.7(4코어), 메모리 6.4/8.1GB. 프로세스 목록 상위는 낮음(커널 시간 = 패킷 처리·인터럽트 또는 호스트 경합).
- CC2: kernel 52%, CPU3 87% kernel, load 2.8~3.1. 03:50:23 UTC `%VPC-2-VPC_SUSP_ALL_VPC: Peer-link going down, suspending all vPCs on secondary`.
- 12:50~12:51 CC1·CC2 `IF_ERROR_VLANS_SUSPENDED`(peer-link VLAN 전체, CC2 Po20 VLAN 101-105). CC1 NTP 서버 unreachable(12:47).
- 12:52 손실: CC1·CC2·1F2·3F1·3F2 100%, 1F1·2F1·2F2·ASA 0% — 계속 흔들림.
- 12:55 CC1 STP: VLAN별 topology change 약 500회(VLAN 255 151회), 최근 변화가 몇 초 전 port-channel11에서(Po20도 512회). MAC 이동 2,165회. 오류 카운터(IntMacTx/Rx)는 NX-OSv 쓰레기 값. → 멤버 이탈로 Po가 내려갔다 올라올 때마다 STP 토폴로지 변경 → MAC 테이블 비움 → 플러딩 → CPU(kernel) 부담 → LACP 시간 초과 → 다시 멤버 이탈, 이런 악순환으로 판단.
- 13:00 사용자 출력: CC1 Po11 E1/4·E1/5 모두 P(복구), Po13 E1/8 s / CC2 Po16 E1/15 s — 순간마다 다른 멤버가 빠짐. 최근 3분 CC1 로그: Po30 MEMBERS_DOWN 2,327·Po30 E1/19 PORT_DOWN 1,098(초당 10회 이상), DISPUTE 21. 손실: CC1 0%, CC2·1F1·1F2·2F1·3F2·ASA 100%, 2F2 0%, 3F1 60%.
- 13:05 Po30 고정 묶음 전환 시도: CC1·CC2 `channel-group 30 force mode on` 거부(비어 있지 않은 Po는 모드 변경 불가), ASA `channel-group 1 mode on` 거부(다른 멤버와 불일치) → **변경 없음**(저장만 됨). 최근 3분 Po30 흔들림은 CC2 2회로 잠잠. 대신 CC1 STP DISPUTE 241회가 Po13(VLAN 110·120·130·140)과 Po11·12·14(VLAN 130·255)로 퍼짐(access 쪽이 CC1 BPDU를 못 받아 스스로 designated로 주장). 손실: CC2·1F1·2F1·3F2 100%, CC1·ASA 0%.
- 13:10 고정 묶음 전환 2차(사용자): CC1·CC2 Po30 Protocol NONE, E1/18·19 (P). ASA11: Et1 `no channel-group 1` 성공, Et2는 마지막 멤버라 제거 거부 → Et2만 `mode on`으로 바뀜, Et1 재추가는 그 전에 거부 → **ASA Po1 = Et2 하나(mode on), Et1은 묶음 밖**. CC 쪽은 E1/18(→ASA Et1)로도 트래픽을 나눠 보내므로 그 절반이 ASA Et1에서 버려질 위험. 조치: ASA `interface Ethernet1` → `channel-group 1 mode on`(이제 호환).
- 13:15~13:16 ASA Et1 mode on 적용 뒤 재측정: CC1·CC2·access 6대 100%, ASA .21 20~60%, .22 100%, WAN1 50~100%, WAN2 0~30%. 최근 2분 Po30 흔들림은 없음(고정 묶음 효과), 대신 CC1·CC2의 Po12·14·15·16 멤버 PORT_DOWN·SUSPENDED가 계속. → 링크 설정이 아니라 Nexus 두 대의 처리 지연(LACP 시간 초과)이 남은 원인.

## 2026-11-28 13:25 Nexus SNMP 조회 간격 30초 → 60초 (사용자 승인 "SNMP 간격을 늘려보자, 끄는 건 싫어")
- 이유: NX-OSv CPU(kernel) 포화로 모든 Po에서 LACP 시간 초과·멤버 이탈 → 우리 수집 부담이라도 줄이기.
- scripts/snmp_configs.py `POLL_INTERVAL = {"nxos": "60s"}`(device_block에서 agents 다음 줄에 interval, 템플릿의 기존 interval 줄은 제거해 멱등). 60초 선택 근거: resource_alerts 5분 창 표본 3개 이상, Grafana "응답 없음" 120초 기준, 빌더 gap 판정(poll×2.5=75초) 유지.
- tests/test_snmp_configs.py: Nexus 블록만 interval 60s. 전체 353개 OK. telegraf.conf.candidate 재생성 → 컨테이너 --test로 문법 확인 → telegraf.conf에 cat 덮어쓰기 → 13:25 재시작. 백업 backups/*.pre-nxos-interval-2026-11-28.
- 효과 측정 중(1분 간격 5회).
- 13:26~13:31 측정(60초 적용 후): CC1·CC2·ASA .21·access 6대 모두 100%, 흔들림 로그 12~50/분. SRV1·SRV2만 0%. 서버 ARP: .2·.3 FAILED(서버→CC 방향 불통), 반대로 CC1·CC2 Syslog는 계속 도착(CC→서버 방향은 됨). → SNMP 간격 변경 효과 없음, 한 방향만 막힌 상태.
- 시간 대조: SRV1 설정 변경(bpdufilter) 12:36:47 → 12:39 SRV1 너머 전체 100% 첫 발생 → 12:46부터 CC peer-link·전 Po 멤버 이탈로 악화. 그 전(12:33)에는 CC2 경유 흐름만 손실. bpdufilter로 외부 물리망과의 STP가 끊기면서 숨은 고리(외부 경유 루프)가 생겼을 가능성 → 되돌림 시험 제안.

## 2026-11-28 13:51~13:54 SRV1 bpdufilter 되돌림 후 — VLAN 255 루프 증거
- SRV1 E1/7 `no spanning-tree bpdufilter enable` 13:51:43(사용자).
- **L2FM_MAC_FLAP_DISABLE_LEARN(VLAN 255, MAC 이동 과다로 120초 학습 중지)**: 오늘 첫 발생 12:40:21(CC1) = bpdufilter 적용 12:36:47 3.5분 뒤. 이후 SRV1 8회·CC1 4회·CC2 2회, 마지막 13:39:02. 그 전(11-28 오전·이전 날)은 0건 → VLAN 255에 루프가 생겼던 것으로 판단.
- 13:41 이후 MAC 학습 중지 없음. 13:52~13:54 손실은 아직 들쭉날쭉(CC1 0%, CC2·access 일부·ASA·WAN1 100%) — LACP 멤버 이탈 잔여.
- 루프 후보 경로: 3F1 e2/3·WAN2 e2/3이 아직 access VLAN 255(옛 OOB 포트). 옛 management-sw가 PNET에 남아 있으면 3F1 → management-sw(e0/0 bpdufilter) → 외부 물리망 → SRV1 E1/7 → PNET VLAN 255로 도는 고리(BPDU가 막혀 STP가 못 봄). 서버에서 오늘 08:58·12:17에 management-sw SVI(.150) MAC이 ARP 표에 있었음.
- 13:56 옛 OOB 포트 shutdown(사용자: 3F1·WAN2·WAN1 e2/3). 13:57~13:59: 최근 4분 Po 흔들림·MAC 학습 중지·STP 충돌 로그 0건(안정), CC1 로그 폭주도 13:44 이후 멈춤. 그러나 손실 남음: CC2 100%(CC2 Syslog는 13:59까지 도착, 서버 ARP .3 FAILED → 한 방향), access 1F2·2F2·3F2 100%, 나머지 0%. → 루프 동안 잘못 배운 MAC 표(NX-OS 기본 1800초 유지)가 남은 것으로 판단 → MAC 표 비우기 제안.

## 2026-11-28 14:05 Grafana 관리자 계정 변경 (사용자 요청)
- Grafana API로 관리자(id 1) 로그인 이름 admin → cisco, 비밀번호 변경(값은 .env에만, 기록 안 함). 새 계정으로 /api/user 200·isGrafanaAdmin=true 확인.
- .env: GRAFANA_ADMIN_USER 추가, GRAFANA_ADMIN_PASSWORD 변경(0600 유지, 백업 backups/env.pre-grafana-pw-2026-11-28 0600).
- 사용자 이름을 .env에서 읽게: scripts/verify_dashboards.py(--user 기본 = GRAFANA_ADMIN_USER), scripts/verify_grafana.py, compose.yaml `GF_SECURITY_ADMIN_USER: ${GRAFANA_ADMIN_USER:-admin}`(초기화 때만 쓰임, 재시작 안 함), .env.example, 스크래치패드 shot.py. verify_dashboards network 오류 0, 전체 테스트 OK.

## 2026-11-29 개발 종료·문서 정리
- 사용자 결정: 개발을 여기서 끝낸다. EEM은 장비에 넣었다고 가정한다(실기 확인은 하지 않았으므로 체크리스트 상태는 바꾸지 않음). 수집이 잘 안 되는 문제도 더 고치지 않는다.
- 이동: EEM_CONFIGS·SNMP_CONFIGS·SYSLOG_CONFIGS → docs/device-configs/, WORKLOG·TROUBLESHOOTING → docs/records/. 체크리스트 3개와 README·CLAUDE.md는 루트에 유지(2026-11-20 요청).
- 변경: 생성기 3개의 OUTPUT 경로, eem_configs.py·checklist_summary.py의 문서 링크, 테스트 6개의 경로, 문서 링크, README 상태, .gitignore. 운영 코드(incident_builder 등)·config·data는 변경 없음.
- 검증(합성 시험): 사본에서 353개 OK, 깨진 문서 링크 0. 백업 backups/pre-docs-tidy-2026-11-29/.

## 2026-11-30 Nexus SNMP 조회 60초 → 30초 (사용자 요청), CC2·알림 정지 진단
- scripts/snmp_configs.py `POLL_INTERVAL = {}`, tests/test_snmp_configs.py(모든 장비 interval 줄 없음), telegraf.conf(60초 4줄 삭제) 적용·Telegraf 재시작. 테스트 353개 OK, 컨테이너 --test rc 0. 백업 backups/pre-nxos-30s-2026-11-30/. 사건은 Syslog로 생기므로 이 변경이 사건 수를 줄이지는 않는다.
- 사용자: Nexus 램 추가·재시작(10:24경). 서버 측정: CC CPU 약 40→32%, 여유 메모리 1.9→25GB. CC2 .3 손실 80~100%(CC1→CC2 ping은 0%), .1(HSRP VIP) 93~100%, 나머지 0%. CC2·CC1의 HSRP 신호(224.0.0.102)가 서버에 전부 두 벌 도착(간격 0~3ms). 닿지 않는 두 주소는 그 신호의 출발 MAC(5000.0b00.1b08, 0000.0c9f.f0ff)과 일치. 가설(미확인): 바깥 망에서 되돌아온 사본 때문에 SRV1이 두 MAC을 E1/7에 배움. 서버 자기 브로드캐스트는 되돌아오지 않음(0건).
- CC2 Po30은 LACP(고정 묶음이 저장되지 않음). 멤버가 번갈아 이탈.
- 발견: Discord·AI 작업기가 2026-11-28 11:30 이후 실행되지 않음. 두 유닛이 `After=network-nms-incident.service`인데 빌더가 실행당 20~30초(records 80만, events 18.8만, slow_run 연속 1.1만)라 5초 타이머가 바로 다시 시작해 start job이 계속 waiting. 11-28~30 보고 중 "Discord 메시지 수정 중"은 11:30 이후 사실이 아니었음. 변경하지 않음(밀린 알림·AI 호출이 나가므로 사용자 결정 필요).

## 2026-11-30 11:28 Discord·AI 재가동 — 새 사건부터 (사용자 요청, WAN은 건드리지 않음)
- config/notify.yaml·ai.yaml `start_after: 2026-11-30T11:30:00+09:00`: 그 전에 감지된 사건은 Discord·AI 대상에서 제외(SQLite 변경 없음, 값을 비우면 예전처럼 전부). incident_state `parse_start_after`·`started`, notify_discord·ai_analyze 적용. 잘못된 값이면 실행 거부(전부 보내지 않음).
- network-nms-incident.timer: OnCalendar 5초 격자 → OnBootSec=10s + OnUnitInactiveSec=5s(빌드가 끝나고 5초). /etc 설치, daemon-reload, 타이머 재시작.
- 시험: tests/test_start_after.py 6개(먼저 실패 확인), 359개 OK. 운영 DB 사본: 기준 없음 알림 1,032·AI 174 → 기준 적용 0·0. 운영 확인: 11:35~11:37 두 작업기 반복 실행, 오늘 전송 0·AI 0. 새 사건이 아직 없어 실제 전송은 미확인. 백업 backups/pre-start-after-2026-11-30/.
- 남은 문제: 빌더 실행당 25~37초(records 83만, events 19.7만. 특정 병목 없이 전체 재계산) → 알림이 30초~1분 늦음. 디스크 90%.
- SRV1 `show mac address-table`: 5000.0b00.1b08(CC2)이 VLAN 255에서 Eth1/7(VLAN 100은 Po20) → 오학습 확정. 11:30:06~31에 같은 Syslog 24종이 32,760줄로 복제 수신(한 줄이 최대 11,661번) → VLAN 255 패킷 루프.

## 2026-11-30 11:49 사건 수동 완료 기능, 확인된 사건 29건 완료 처리 (사용자 요청)
- scripts/incident_close.py(새), incident_builder.py(이벤트 주입·mark), notify_discord.py(수동 완료 문구), tests/test_incident_close.py 9개. 368개 OK. 운영 DB 사본 재생: 29건만 변경, 나머지 440건·ID 동일. 백업 backups/pre-manual-close-2026-11-30/.
- 완료 15건(SNMP 11:04~11:43 계속 up + CC2 묶음 P; Up 로그가 안 온 것은 유실로 추정), 14건(1F2 미사용 포트, 11-28 12:10:40 동시 Down). 열린 사건 39(+CC2 Po30 1건 재발) → 11.
- 남긴 것: vPC keepalive 2(오늘 11:29~11:42에도 실패 로그), 1F1 e1/0(설정 있는 포트가 down), CC2 Po30, WAN 관련 7(사용자: WAN 제외).
- 기록 삭제 없음. 되돌리기 `incident_close.py undo <ID>`.

## 2026-11-30 13:00 Grafana 완료 버튼 (사용자 요청)
- 새 파일: scripts/close_web.py, config/systemd/network-nms-close-web.service(/etc 설치·enable), tests/test_close_web.py 10개. 변경: scripts/grafana_dashboards.py(`close_button()`, NMS 1·5 "처리" 열)와 대시보드 JSON 2개. 새 LAN 포트 192.168.0.8:3001(사용자 승인). 백업 backups/pre-close-web-2026-11-30/.
- 검증(합성 시험 + 운영 화면): 378개 OK, verify_dashboards network·synthetic 오류 0, Firefox로 NMS 5 버튼 표시·링크 확인, 운영 사건 복사본(3902)에서 완료 → 대기 표시 → 취소 클릭 확인, 운영 3001은 로그인 없음 401·가짜 쿠키 401·로그인 200(11건). 운영 사건을 실제로 완료 클릭하지는 않음.
- 처음 유닛은 `ProtectSystem=strict`만 있어 /root 아래 파일을 쓸 수 있었다(.env는 막혀 있었음). `ProtectHome=read-only` 추가, 같은 설정의 임시 유닛으로 쓰기 거부 확인 후 재시작. 기존 ai·notify·incident 유닛도 strict만 쓰므로 같은 한계가 있다(변경하지 않음).
- 발견(변경하지 않음): ① 1fd1b42a는 11:58 복구인데 Grafana(Loki)에는 감지로 남음 — 복구 뒤 새 state 줄이 올라가지 않음(원인 추정: 사건 상태와 스냅샷을 읽는 시점 차이). ② 11:52 새 CC2 사건(7ccf1938)부터 Discord 전송 확인(failed=0). ③ 13:05 VLAN 255 로그 폭주 46,349줄(원문 29종 정도), 오늘 06:20·09:09·09:59·10:15·11:30·11:49에도 1만 줄 이상 → 루프 계속.

## 2026-11-30 Ansible 적용 결정 — 설계 문서 작성 (사용자 요청: 문서부터)
- docs/ansible-design.md(새). 설치·계정·장비 접속·코드 변경 없음. 근거: 11-28 show run 재점검, SNMP·로그, ping. apt는 시뮬레이션만.
- 17:35~17:37 ping: SRV1·SRV2 0%, ASAv11 10→0%, 나머지 100%(access·CC1은 SNMP가 17:16~17:34까지 간헐 응답). WAN은 사용자 요청으로 제외.
- 남은 문제: 결정 D-1~D-7, 관리망 안정, 디스크 92%. CLAUDE.md 규칙은 승인 뒤 수정.

## 2026-11-30 18:30 디스크 정리 1차 (사용자 요청, .git은 지우지 말라는 지시)
- 지움: 이 세션 스크래치패드의 재생·스테이징 사본(replay-*·stage*·simrun*, 패킷 캡처), apt 캐시(`apt-get clean`). 로그·DB·백업·`/root/.git`은 변경 없음.
- 확인(읽기만): `/root/.git` 34GB = Codex turn-diff 사본(커밋·인덱스 없음, refs 3개, 대부분 연결 안 된 개체). 11-30에도 약 7GB 증가. 트리에 .ssh 개인 키·.claude 인증 파일이 들어 있음.
- 후보(승인 대기): network-nms-loki-1 컨테이너 로그 3.4GB(회전 설정 없음), 안 쓰는 VS Code 서버 69047191(675MB, 실행 프로세스 0), 11-28 백업의 SQLite 사본 2개(약 340MB).

## 2026-11-30 18:40 3일이 지난 로그 삭제 (사용자 지시 "3일 전 로그까지만 다 지우기", 기준 11-27 18:30 KST)
- 삭제: network-nms-loki-1 컨테이너 로그 앞부분 2,015,014,912바이트, /var/log/remote/network.log 앞부분 9,248,768바이트. 쓰는 중인 파일이라 `fallocate --collapse-range`로 같은 inode에서 앞만 잘라냄(사본에서 먼저 시험). 되돌릴 수 없음.
- 남김: network-events.jsonl(앞 17.5 MB가 해당. 빌더가 파일 위치로 읽으므로 자르면 다시 읽어 중복됨), SQLite records(사건 재계산 원본), Loki 데이터(가상화 로그와 같이 저장, 14일 보존), 가상화 rsyslog 묶음(virtualization.log.4~11.gz 약 765 MB, 가상화 파트 소유라 확인 필요), systemd·auth 로그, `/root/.git`.
- 남은 문제: Loki 컨테이너 로그는 회전 설정이 없어 다시 커진다(3일에 약 1.4 GB). compose `logging` 설정과 Loki 재생성 승인 필요.
- 부작용(18:34 확인): `docker logs network-nms-loki-1`이 응답 없이 멈춘다(다른 컨테이너는 정상). Loki 동작·로그 쓰기·Grafana 조회는 정상이고 잘린 파일은 1,192,387줄 모두 올바른 JSON. 추정: dockerd가 자르기 전 파일 크기를 기억. Loki 컨테이너 재시작 때 풀릴 것으로 보이나 미확인(재시작은 승인 필요).
- records 13:05 867,931 → 18:34 1,166,335(+약 30만). VLAN 255 로그 폭주가 SQLite를 키우는 주원인.

## 2026-11-30 18:41~18:50 VLAN 255 로그 폭주 원인 조사 (읽기만: 로그·SNMP·서버 ens35 수동 캡처, 장비 접속 없음)
- 18:49:26경 폭주 순간을 캡처(12,000패킷). 서버로 온 복제 패킷의 출발 MAC이 원래 장비가 아니라 access 스위치 6대의 Vlan255 MAC(aabb.cc80.xx00)이고 TTL이 여러 값으로 줄어 있음(예: SRV2 NTP 한 개가 수백 개로, TTL 247~249). L2 루프면 TTL·출발 MAC이 바뀌지 않음 → access(IOL)가 자기 MAC이 아닌 패킷을 라우팅해 다시 내보내는 것으로 판단. 11-28 show run의 access 6대에 `no ip routing` 없음.
- 앞선 판단(11-28~11-30 "ESXi 반사가 루프 원인")은 폭주의 주원인으로 보기 어려움으로 정정. 반사는 SRV1 E1/7 MAC 오학습의 원인 후보로 남음.
- 물리: 서버 쪽 CDP/LLDP는 Pod5-SW Gi1/0/4·5(두 포트에서 BPDU 따로), 11-28의 SRV1 E1/7 이웃은 Pod6-SW Gi1/0/11·12.
- 수치: 서버로 온 장비 IP 패킷 7,583개 중 6,631개(87%)가 access 6대가 다시 보낸 것(3F1 2,328, 3F2 1,499, 1F2 803, 1F1 751, 2F1 640, 2F2 610), 원본 4종. SRV2 NTP 1개 → 2,811개(7초). 조용할 때 캡처(89개)는 0개. NTP 응답도 증폭.
- 폭주 45회 중 34회는 시작 전 58초 안에 vPC keepalive 실패 로그(평소 70초 구간의 9%). 원인·결과 순서는 확정 못 함. 폭주가 없을 때도 CC2 Po30 E1/18·19가 수십 초마다 흔들림 → 별도 문제.
- 제안(미적용, 사용자 콘솔): access 6대 `no ip routing`, `ip default-gateway 192.168.255.1`.
- 발견: SRV1·SRV2 17:54부터 python3 crash·core 저장 실패(로그 약 2,600건), core 저장소 100%. 원인 미확인. 17:31~17:45 1F1·1F2·3F1·3F2·CC1 콘솔 설정 변경 로그(내용 모름).

## 2026-11-30 18:56~19:26 access `no ip routing` 뒤 30분 측정 (운영망 시험, 서버 수동 캡처)
- 사용자: `no ip routing`만 적용(어느 장비인지 미확인. 설정 로그: 1F1 18:56:12, 1F2·2F1 19:09, 2F1·2F2·3F1·3F2 19:22~19:24).
- 서버로 온 장비 IP 패킷 31,118개 중 access가 다시 보낸 것 0개(폭주 때 87%), 같은 패킷 복제 없음. 로그는 분당 최대 313줄, 폭주 0회(직전 18:54~18:55 22,654줄).
- 한계: 오후 폭주 간격이 길게는 40분대, 오전엔 1시간 넘은 적도 있어 30분 무폭주만으로는 확정 못 함. 측정 중 설정이 더 바뀜.
- 남은 문제: CC2 Po30 흔들림(30분 33회), CC1 DISPUTE 63건, SRV1·SRV2 python3 crash 계속, ping 손실(아래 보고).

## 2026-12-01 09:33 SNMP 요청 묶기·시작 시각 흩기 (사용자 승인 11-30 밤, 적용은 12-01 아침)
- scripts/snmp_configs.py `MAX_REPETITIONS = 40`(장비 14개 블록), telegraf.conf agent `collection_jitter = "10s"`, tests/test_snmp_configs.py. 값·주기 30초는 그대로. 스테이징 → 백업 backups/pre-snmp-bulk-2026-12-01 → 적용 → Telegraf 재시작. 378개 OK(합성 시험), `telegraf --test` 설정 오류 없음.
- 미확인: 장비 응답·요청 수. 사용자가 NMS 서버를 토폴로지에서 잠깐 뺀 상태(마지막 로그 11-30 20:47)라 장비가 모두 무응답. 다시 연결되면 CC1부터 요청 수(전 115/30초)와 값이 빠지지 않는지 확인하고, 문제가 있으면 백업으로 되돌린다.
- 정정: 11-30 18:56~18:57에 access 6대의 미사용 포트가 한꺼번에 up→down 로그를 냈다(사건 90건 열림, 연결표에 있는 포트 0, Discord 메시지 90건). 6대가 같은 1분에 같은 변경을 받은 것으로 보여 `no ip routing`은 그때 6대 모두 들어간 것으로 추정. 18:56 이후 19:26·20:47까지 1분 최대 990줄로 폭주 0회(약 1시간 51분).

## 2026-12-01 10:05~ Grafana 상태 수정, 사건 90건 완료, Ansible 수집 + AI 연결 (사용자 "추천대로")
- incident_summary.py `behind`: 상태 표가 스냅샷보다 앞서면 상태 줄을 미룸. 시험 1개(수정 전 코드로 실패 확인). 남아 있던 5건은 현재 상태 줄을 한 번 보냄(loki_sync 변경 없음). 백업 backups/pre-loki-state-fix-2026-12-01. 사용자에게 말한 방법(모든 상태 줄 다시 올리기) 대신 이 방법을 씀.
- 11-30 18:56 미사용 포트 사건 90건 수동 완료(`--by claude`). 열린 사건 105 → 15. 되돌리기 undo.
- Ansible: ansible/(이미지 network-nms-ansible:1), config/collect.yaml(enabled·ai_feed false), scripts/evidence_collect.py, scripts/ansible_selftest.py, tests/ansible_fake/server.py, tests/test_evidence_collect.py 21개, config/systemd/network-nms-collect.service(미설치), ai_analyze.py `collected`. CLAUDE.md 규칙 8 예외 추가, .env.example 항목 추가(값 없음). 백업 backups/pre-ansible-collect-2026-12-01.
- 검증(합성 시험): 400개 OK. ansible_selftest 12개 OK(가짜 NX-OS·IOS·ASA, 바뀐 호스트 키·틀린 비밀번호·꺼진 장비 포함). 운영 사건 597건의 GPT 입력이 바꾸기 전과 같음. 실제 장비 접속 0회, 실제 GPT 호출 0회(시험용).
- 남은 문제: 실장비 문법·ASA 9.1·IOL SSH 지원 미확인, GPT 실호출 시험(유료, 허락 필요), Grafana·Discord 수집 표시 없음, B·C 단계 미착수.

## 2026-12-01 11:20~ 서버 재연결 — SRV1·SRV2 설정이 예전 구성 (사용자 출력 기준, 장비 접속 없음)
- 11:23 서버 쪽 정상·장비 프레임 0. 사용자 출력: SRV1 VLAN 255 없음 → E1/7 inactive. 11:25:26 SRV1 응답(사용자가 VLAN 255·SVI 추가).
- SRV1·SRV2 show run: logging·ntp·snmp 없음, Po200 255 없음, SRV2 VLAN 255·SVI 없음, mgmt0 10.255.0.21/22 새로 있음. CC1·CC2 show run은 255·logging·snmp 유지, Po16에 VLAN 100 있음(양쪽).
- CC1 Po30은 고정(`channel-group 30`), CC2 Po30은 LACP(`mode active`) → 서로 다름. ASA 쪽 모드 확인 필요(ASA는 이중화 복제로 11·12호기 설정이 같을 것으로 추정).
- 붙여 준 출력에 SNMP community·비밀번호 해시가 들어 있었음. 문서·기록에 옮기지 않음.

## 2026-12-01 11:33~11:41 재연결 뒤 측정 (운영망 시험, 서버에서 읽기만)
- SNMP 묶기·흩기 효과(2분): 요청/30초 CC1 115→33, SRV1 91→31, access 31~41→13~18, ASA 35→25. 전체 43→14 pps, 68→49 kbps, 순간 최대 약 195→25개/초. 값 종류(인터페이스×필드)는 SRV2(SNMP 무응답)와 CC1(포트 1개분 11개 적음, 원인 미확인)을 빼고 전과 같음.
- access 재전송 0, 로그 1분 최대 36줄.
- CC2 손실 원인(1분 타임라인): CC2의 멀티캐스트 21쌍 모두 두 벌로 도착, HSRP VMAC도 20쌍. ping 응답은 CC2가 서버로 유니캐스트를 보낸 직후에만 오고 다음 멀티캐스트 뒤 끊김 → 되돌아온 사본 때문에 SRV1이 CC2 MAC을 E1/7로 다시 배우는 것과 맞음. SRV1 MAC 표로는 아직 확인 안 함.
- SRV1·SRV2 MAC이 5000.1200/1300 → 5000.7b00/7c00로 바뀜(노드를 새로 만든 것으로 추정 → 설정이 예전 것인 이유). SRV2는 11:37~11:38 ping 무응답, 11:39 0%.
- 11:43 SRV1 MAC 고정(사용자: CC2 5000.0b00.1b08·VMAC → Po20). 고정 전후 출력에서 1F2 MAC이 Po20 → Eth1/7로 바뀐 것 확인(되돌아온 사본으로 인한 오학습 실제 발생). 60초 캡처에서 CC2·VMAC·1F1·1F2·2F1·3F1의 멀티캐스트/브로드캐스트가 약 2배로 도착.
- 그러나 **고정 뒤에도 CC2 ping 손실 87%, .1 100%** → CC2 손실의 원인은 SRV1 오학습만으로 설명되지 않음(앞선 설명 정정). 멀티캐스트 3초 간격이라 "직후 끊김" 대조도 약한 근거였음. 다음 확인: CC2에서 echo request 수신 여부(ethanalyzer), 경로 해시, 커널 drop.
- SRV2 SNMP 응답 시작(11:46경 값 수집 확인).

## 2026-12-01 11:51~12:01 CC2 손실 10분 기록 (운영망 시험, 서버에서 ping·헤더 캡처만)
- ping 1,200번 중 258번 응답. 되는 구간 49개. 되는 구간의 시작 47/48이 CC2가 보낸 유니캐스트(ICMP 제외) 직후 1.2초 안(무작위 기준 22%), 끝 48/49가 CC2의 HSRP hello 0.7초 안(기준 27%). Po30 흔들림과는 무관(시작 6/48, 끝 1/49). hello 205개가 거의 모두 두 벌(211쌍).
- 판단: 되돌아온 사본 때문에 **CC2 위치를 잘못 배우는 것은 맞고, 그 자리가 SRV1 표만이 아님**. SRV1에 고정했는데도 같으므로 SRV1 앞의 다른 학습 표, 유력한 것은 PNET 클라우드의 Linux 브리지(추정, PNET에서 `brctl showmacs`로 확인 필요). VMAC(.1)은 hello만 보내고 유니캐스트를 보내지 않아 항상 실패하는 것과도 맞음.
- 같은 날 11:46경의 "SRV1 오학습만으로 설명되지 않음" 정정은 위치에 대한 것이고, 오학습 자체는 통계로 확인.
- 12:35:06~12:35:20경 12대 모두 ping 100% 손실(같은 대역의 .250~.252는 0%). 12:35:24부터 장비 프레임 다시 들어옴. 직전 12:35:03에 SRV1·SRV2 vPC keepalive 수신 실패(직결선, VLAN 255와 무관한 선). PNET 전체가 잠깐 멈춘 것으로 추정(미확인).

## 2026-12-01 13:07 PNET `bridge fdb` (사용자 화면)
- NMS 서버 00:50:56:b7:83:ff = eth4 / pnet4. SRV1 E1/7 = vunl123_7 / pnet4(1F2 MAC이 여기 있음). **CC2 MAC은 pnet4에서 eth4(바깥)** → 서버→CC2 패킷이 eth4로 들어와도 같은 포트라 버려짐. CC2 위치 오학습이 pnet4 브리지에서 일어난다는 추정과 맞음(포트가 오가는 것은 아직 화면으로 못 봄).
- CC2 MAC이 다른 브리지에도 있음: vunl123_6/pnet1(SRV1 E1/6), eth3/pnet3, vunl31_1/pnet2, vunl35_18/pnet5(pnet5 = eth5 + vunl35_18). CC2는 모든 SVI에 같은 MAC을 쓰므로 VLAN 100 쪽일 수 있으나, 바깥(eth3)에서 보이는 것은 확인 필요.
- 제안(사용자 실행): pnet4 포트가 두 개인지 확인 뒤 `brctl setageing pnet4 0`(임시), 되돌리기 300. 근본은 ESXi.

## 2026-12-01 13:11~13:16 pnet4 ageing 0(사용자 적용) 뒤 측정, PNET 화면, 정지 1건 포착
- 1분 측정(13:12): CC2 68%, SRV2·.1 100% → 개선 안 보임(적용 여부 화면은 아직 없음).
- PNET tcpdump(사용자): 서버→CC2 요청이 eth4로 들어와 30µs 만에 SRV1 쪽(Out)으로 나갔는데 SRV1에서 VLAN 255 태그로 나온 것은 약 6초 뒤. 서버 기록: 13:14:37부터 약 8초 동안 CC1·SRV1·ASA·access 등이 1초 넘게 늦은 응답(최대 8.2초), 13:14:45~46에 CC1·CC2·SRV1·SRV2 keepalive 동시 실패, 이어서 약 30초 전 장비 무응답(13:14:47~13:15:17경).
- 판단: PNET 호스트 커널은 제때 움직였고 Nexus VM들이 약 8초 멈춘 모습(추정: 호스트 자원 부족). 뒤의 30초는 STP 재수렴(일반 포트·상대가 구형 STP라 2×forward-delay)과 맞음(추정). 12:35 전체 끊김도 같은 종류로 추정.
- CC2·SRV2·.1의 상시 손실 원인은 이 정지와 별개이며 아직 미확정.

## 2026-12-01 13:17 망 손실 조사 중단 (사용자 결정 "자원 문제면 그만하자")
- 상태: Nexus가 동시에 수 초 멈춘 것은 관찰, 호스트 자원 부족은 추정(PNET vmstat·CPU Ready 출력 없음). CC2·SRV2·.1 상시 손실 원인 미확정. 폭주는 access `no ip routing` 뒤 0회.
- 남겨 둔 변경(사용자 적용): SRV1 MAC 고정 2줄, SRV1 E1/7 normal, pnet4 ageing 0(적용 확인 화면 없음). 10분 ping 기록은 중간에 끝냄.

## 2026-12-01 13:25 Ansible 준비 — Nexus SSH·호스트 키 확인, nms-ro 값 생성 (장비 로그인 없음)
- TCP 22: CC1·CC2·SRV1 열림, SRV2·ASAv11·access 6대 닫힘/무응답. 호스트 키(RSA 1024, 로그인 전 단계) CC1 SHA256:7G7VNajlu+RYDgTt0qSZjdA6CfTs3NVGQomI9AsRwFs, SRV1 SHA256:OC+tvEs+0Uh/DeWh2jMzXnXRLtMoyWRorkvMEqiRNY4 → data/ansible/candidate_*(콘솔과 비교 전이라 known_hosts 아님). 컨테이너 paramiko 3.5.1로 두 장비 SSH 협상 성공.
- .env에 NMS_RO_USER·NMS_RO_PASSWORD 추가(값 기록 안 함, 백업 backups/env.pre-ansible-2026-12-01). scripts/ansible_accounts.py(값은 사용자의 터미널에만 출력), 시험 1개. 전체 401개.
- 발견(변경 안 함): 프로젝트 폴더에 root2 계정 rwx ACL, .env에 root2 읽기 ACL(root 셸에서 setfacl한 이력). root2는 sudo 그룹.

## 2026-12-01 13:28 계정 값 되돌림 (사용자: 로그인 비밀번호 만들지 마)
- .env의 NMS_RO_* 2줄·주석, scripts/ansible_accounts.py, 그 시험을 삭제(제가 추가한 것). .env는 추가 전과 같음. 장비 계정은 만든 적 없음(사용자가 붙였는지는 미확인). 접속 방법은 미정.

## 2026-12-01 Ansible 접속 방법 ① 이미 있는 계정 (사용자 결정)
- config/collect.yaml 변수 이름 NMS_SSH_*, `only_os: [nxos]`(로그인이 있는 종류만), evidence_collect.choose_devices, .env.example. 시험 1개. .env는 건드리지 않음(사용자가 값 입력). 여전히 enabled·ai_feed false. 백업 backups/pre-collect-login-2026-12-01.

## 2026-12-01 13:36 Ansible 첫 실장비 수집 (PNET 장비 시험, 사용자 승인: 지문 비교 생략)
- 계정은 사용자가 .env에 직접 입력. 호스트 키는 ssh-keyscan 값을 콘솔 비교 없이 등록(사용자 결정, CC1·SRV1). CC1 `show clock`·`show port-channel summary`·`show vpc brief` 11초, 오류 0. 이어서 CC1·SRV1에 목록의 NX-OS show 전부(결과는 대화 보고). enabled·ai_feed는 계속 false.

## 2026-12-01 13:40~13:55 Ansible 자동 수집 켬(A), GPT 시험 2회(B) (사용자 승인)
- CC2·SRV2 키도 비교 없이 등록. CC2 1차 timeout 1개·2차 ok, SRV2 ok(두 번). 4대 모두 같은 계정으로 로그인됨.
- 켬: collect.yaml enabled true, start_after 13:43:53, 유닛 설치, 빌더 ExecStartPost 추가(/etc). 서비스 안에서 컨테이너가 쓰는 폴더를 data/evidence/.work로(PrivateTmp 문제), 새 사건이 없으면 100MB 스냅샷을 읽지 않음(anything_new). 403개 OK. 13:49:14 빌드 뒤 실행 확인. 새 사건에서의 자동 수집은 아직 없음(수동 2건 성공). 백업 backups/pre-collect-on-2026-12-01(되돌리기: enabled false).
- GPT 시험 2회(운영 DB·Discord·Loki에 쓰지 않음, data/validation/2026-12-01/ai-collected-trial): 6da8ffe8 입력 7,659·출력 1,246 토큰, 9b625c89 4,895·1,266. 스키마 ok, 규칙 위반 0, 비밀값 포함 0, 비용 약 $0.14(단가 $5/$30 기준). 수집 시각과 로그 시각을 구분해 적음. 아쉬운 점: show interface status·port-channel summary가 고르게 잘려 해당 포트 줄이 빠짐, 재사용(cooldown) 때 포트별 명령이 빠짐.

## 2026-12-01 14:49 수집 출력 다듬기·부족한 명령만 추가 수집
- evidence_collect `trim`·`focus_ports`·`sessions_per_cooldown`, ai_analyze 프롬프트 22(뺀 줄은 장애 아님). 시험 2개 추가(405개 OK), ansible_selftest 12 OK. 저장된 출력으로 확인: 6da8ffe8 수집 부분 5,657 → 2,695자, show port-channel summary에 Po30 멤버 줄이 온전히 남음. 백업 backups/pre-collect-trim-2026-12-01.
- 새 사건 자동 수집 확인(운영망 시험): ae43a112 CC2 ok, eb17b85c CC2 partial, d71169b5·a93d5ea4는 로그인할 장비가 없어 수집 안 됨 → 전에는 failed로 적혀 `no_target`으로 구분(시험 1개, 406개 OK).

## 2026-12-01 Po30 흔들림 시간 분석 (읽기만, 저장된 로그)
- CC2 Po30 E1/18·E1/19 각각 **up 뒤 정확히 약 90초**(118·120회 중 109·111회가 90초±2.5초) 만에 down, 6초 뒤 다시 up. LACP long timeout(30초×3)과 일치 → CC2가 처음 한 번 협상한 뒤 상대의 LACPDU를 90초 동안 못 받아 만료되는 것으로 판단. ASA가 주기 LACPDU를 안 보내는지, 중간에서 유실되는지는 미확인(ASA 출력 없음). CC1 Po30은 고정(on)이라 흔들림 로그 없음.
- keepalive 정지와 겹치는 것은 238회 중 8회뿐. access·peer-link 등 다른 Po의 PORT_DOWN은 12-01 11:33 이후 0건.

## 2026-12-01 PNET ebtables (사용자 적용, 화면으로 확인)
- 원래 있던 nat PREROUTING 규칙: eth1 VLAN 100의 VMAC(f0:64)·CC1·CC2, eth2 VLAN 140의 VMAC(f0:8c) DROP(중복 포함 7개). pcnt: VLAN 100 VMAC 176,040, CC2 134,168, CC1 605, VLAN 140 VMAC 31,089 → **되돌아옴이 다른 VLAN에서 대량으로 실제 발생**하고 누군가 이미 막고 있었음.
- eth4에 5개 추가(Nexus 50:00, IOL aa:bb:cc, HSRPv2 VMAC 0000.0c9f.f0xx, ASA 2대), 총 12개, pnet4 ageing 300 원복. 추가 직후 pcnt 0(서버가 분리된 상태). 효과는 재연결 뒤 측정.

## 2026-12-01 15:14~15:24 ebtables eth4 규칙 뒤 10분 재측정 (운영망 시험)
- CC1·CC2·SRV1·SRV2·ASAv11·access 6대 손실 0.0%(1,200번씩), ASAv12 6.8%(최장 6초), VIP .1 100%. CC2 이전 65~87%. eth4 규칙 pcnt 50:00 113, aa:bb:cc 51, VMAC 108(재연결 뒤). → 되돌아온 사본이 CC2·access 끊김의 원인으로 판단. 모든 장비 rtt 최대 약 4.7초(한 번의 정지, 손실 없음), 15:18:39 SRV keepalive 실패 1회. CC2 Po30은 약 95초 주기로 계속 흔들림.
- ASA-2-106006은 11:33 이후 3,278건 전부 NMS(.254) → WAN .11/.12 UDP(사용자가 보여 준 예는 161/SNMP), MGMT에서 거부. WAN이 토폴로지에서 빠져 outside_a 경로가 없어진 것으로 추정(ASA 출력 없음).
- Alloy 재시작(가상화 파트, 15:12경) 뒤 유실 없음: 15:10~15:14 JSONL 99줄 = Loki 99줄, rsyslog 대기 폴더 비어 있음.

## 2026-12-01 WAN SNMP 조회 끔 (사용자 승인)
- snmp_configs.py `NO_POLL_ROLES = {"wan"}`, Telegraf 재시작. 나머지 12대 블록은 전과 같음, 406개 OK. 백업 backups/pre-wan-poll-off-2026-12-01. WAN을 다시 붙이면 집합을 비우고 다시 생성.

## 2026-12-01 15:34 AI에 수집 출력 넣기(B) 켬, 자동 복구 설계 문서(Notion)
- collect.yaml `ai_feed: true`(사용자 승인, 시험 2회 뒤). AI 작업기 15:34 실행 확인, 경고 0. 새 사건에서의 실제 사용은 아직 확인 전. 끄기: ai_feed false(백업 backups/pre-collect-trim-2026-12-01/collect.yaml.pre-ai-feed).
- Notion "네트워크 모니터링 시스템" 아래 "Ansible 자동 복구 설계 — 사용자 포트 차단(err-disabled)" 생성(설계만). 코드·장비 변경 없음. CLAUDE.md의 자동 복구 금지는 그대로.
- 확인한 사실: PM-4-ERR_DISABLE은 링크 장애로 분류됨(실장비 원문 pagp-flap만), BLOCK_BPDUGUARD·ERR_RECOVER는 미분류. 사건 감지 15~53초(9건). access 로그 시각이 `*`(NTP 미동기)이고 약 1분 45초 빠름, ASA는 약 41초 느림.

## 2026-12-02 08:52~09:30 L2 3단 방어 — 초안(nms-ansible) 합치기, 감지기 운영 시작(자동 복구 꺼짐)
- 초안 검토: 시연 포트 1F1 Et0/2·1F2 Et0/3·Et0/4가 업링크(Po11·Po12 멤버)·없는 포트 → 1F1 Et2/1, 1F2 Et2/1·Et2/2로 변경(사용자 결정). 필드 fromhost_ip/msg → source_ip/raw, /opt/nms → data/, .env 이름 기존 유지. 운영 로그 재생: 초안 그대로면 진단 4,781회(11-28~12-02) → 30분 장비 제한 뒤 약 500회(하루 약 120).
- 1F1: SSH 불가 이미지(`ip ssh` 없음) → 사용자가 telnet(login local, 기존 계정) 설정. Ansible `ansible.netcommon.telnet`로 show 확인(9초).
- 변경: scripts/detector.py(초안 기반: 실제 경로·필드, inventory.csv, 기존 컨테이너·계정·하루 상한, 일반 장애는 장비당 30분, err-disable·루프는 상한 예외, remediation.yaml 매번 다시 읽기, 복구 횟수 파일 보관, 반쪽 줄 대기, 루프는 bpduguard 차단만 셈, 비밀값 가림, Loki source_kind=automation 직접 전송), scripts/evidence_collect.py(run_ansible playbook·extra, telnet 분리 `split_telnet`·`run_split`, `telnet_devices`), ansible/playbooks/collect_telnet.yml·port_recover_telnet.yml(dry_run, 저장 안 함), config/remediation.yaml(enabled false, user_ports), config/collect.yaml(telnet_devices 1F1·1F2, port_err_disabled·l2_loop 명령), NMS 5 "자동화 이력" 표, network-nms-detector.service, CLAUDE.md 자동 복구 예외(BPDU Guard 사용자 포트만). 이미지 network-nms-ansible:1 재빌드(이전은 :pre-detector-2026-12-02 태그).
- 시험: 437개 OK(test_detector 29 = 초안 22 + 서버 맞춤 7, 기존 테스트 2개는 12-01 ai_feed 켠 뒤 운영 설정에 기대 깨져 있던 것 고침), ansible_selftest 12 OK, verify_dashboards 두 환경 오류 0. 1F1 실기(PNET 장비 시험, 설정 변경 없음): 복구 dry_run 13.4초(Et2/1 notconnect VLAN 1), l2_loop 진단 17.6초 명령 8/8.
- 운영(09:23): 감지기 시작, 자동 복구 꺼짐. 09:24 CC2 Po30 실제 이벤트 → 진단 14.7초, automation 기록·Loki 확인. 백업 backups/pre-detector-2026-12-02. 초안은 /root/nms-ansible-draft로 옮김(저장소 밖).
- 남은 문제: 시연 포트 장비 설정·노드 추가, 1F2 telnet, 자동 복구 켜기(사용자 승인), S2·S1 실측, Incident Builder·Discord 문구 연결, 온보딩 미리 보기.
- 09:4x 사용자: 1F2에 무선이 있어 피함 → S1·S2 모두 1F1(S2 Et2/1, S1 Et2/2·Et2/3, 오늘 받은 show interfaces status 기준 빈 포트). remediation.yaml 1F2 [], collect.yaml telnet_devices [1F1], 시험 1개 추가(438개 OK), 감지기 재시작.

## 2026-12-02 09:42 첫 실기 차단 (PNET 장비 시험, 자동 복구 꺼짐)
- ROGUE-SW e0/0 no shutdown → 1F1: 09:42:01 SPANTREE-2-BLOCK_BPDUGUARD, 09:42:02 PM-4-ERR_DISABLE bpduguard Et2/1, 09:42:02 LINEPROTO down, 09:42:04 LINK-3-UPDOWN down(서버 수신 시각). bpduguard 실기 원문 처음 확보.
- 감지기: 09:42:04 링크 다운 일반 진단 먼저(12.6초) → 09:42:17 판정 "자동 복구 꺼짐" → err-disable 진단 12.6초, 결과 `Et2/1 USER-PORT-DEMO err-disabled bpduguard`.
- 고침: err-disable 판정 중이거나 30초 안에 막힌 포트의 링크 다운은 진단하지 않음(복구 지연 13초 방지). 시험 1개, 439개 OK, 감지기 재시작.
- 09:46 1F1 Et2/1 손 복구(사용자 승인, ROGUE-SW shutdown 뒤): recovered 59.7초(증거 → 재확인 → shutdown/no shutdown → 30초 6회 connected). 1F1 로그 "Configured from console by admin on vty0 (192.168.255.254)".
- 09:47 자동 복구 켬(remediation.yaml enabled true, 사용자 승인). 재시작 없이 다음 판정부터 적용.
- 09:57 리허설용으로 1F1 Et2/1 자동 복구 횟수 기록 비움(사용자 선택 B, 이전 기록 백업 state.json.before-reset-0957), 감지기 재시작.
- 09:57 S2 자동 복구 2회차(rem-20261202095734-539ab6): 차단 09:57:28.4 → 판정·시작 09:57:34.7(6.4초) → 변경 09:57:51~52(shutdown/no shutdown) → 즉시 재차단 09:57:51.4(ROGUE-SW가 아직 연결되어 BPDU 수신) → 결과 reblocked 09:58:34.4(총 66초). 같은 포트 30분 제한으로 재시도 안 함, 일반 진단만 실행(diag-20261202095834-fdef60). 안전 동작은 정상, 시연 타이밍 문제: 시작부터 변경까지 약 17초(증거 수집)라 장비를 빼는 시간이 모자람.
- 10:01 S1 루프 시연(DESK-HUB e0/0-1 no shutdown): 1F1 Et2/3·Et2/2 동시 차단 10:01:55.4 → 감지기 "L2 루프 의심 [Et2/3, Et2/2] — 자동 복구 안 함" 10:02:00(4.6초) → 루프 추적 진단 diag-20261202100200-0b9895 ok 17.7초(Et2/1·2/2·2/3 err-disabled bpduguard 확인). 장비 시계가 수집 시각보다 약 1분 46초 빠름.
- 10:02~10:05 관리자 승인 복구(사용자 "껐어 승인", approved_by User, cause l2_loop): Et2/2 dry_run 14초 → Et2/2 recovered 10:03:19~10:04:19(60초) → Et2/3 recovered 10:04:25~10:05:25(60초). 그러나 Et2/3이 올라온 10:04:41.9에 Et2/2가 BPDU로 다시 차단됨. CDP 로그상 Et2/3 상대는 DESK-HUB Ethernet0/1(살아 있음) → 허브 쪽 루프 경로가 아직 끊기지 않은 것으로 보임. 감지기는 Et2/2를 사용자 포트 아님으로 자동 복구하지 않고 진단만(diag-20261202100448-0b94ea). BPDU Guard 덕분에 실제 루프는 생기지 않음.
- 10:07 사용자가 DESK-HUB 두 포트를 껐다가 하나(e0/0)만 다시 켬 → Et2/2 승인 재복구 rem-manual-20261202100756 recovered 10:07:56~10:08:56(60초), 이후 재차단 없음. CDP: Et2/2↔DESK-HUB e0/0 수신(10:08:50), Et2/3↔e0/1 CDP는 10:06:47 이후 끊김(e0/1 꺼짐과 일치). S1 완료: 차단 → 루프 판정 4.6초 → 진단 17.7초 → 원인 제거 → 승인 복구 포트당 60초.
- 10:1x S2 재시도 준비(사용자 "B, 30초"): remediation.yaml loop.hold_sec 5→30(백업 remediation.yaml.pre-hold30) — 차단 후 30초 동안 장비를 뺄 시간을 준 뒤 판정. 시험이 운영값을 읽어 18개 실패 → 시험에서만 hold_sec 5로 고정, 운영값은 hold_sec ≥ window_sec 확인 추가(백업 test_detector.py.pre-hold30). 전체 시험 OK. state.json 비움(백업 state.json.before-reset-*), 감지기 재시작.
- 13:44 사용자가 1F1 콘솔에서 시계 맞춤(SYS-6-CLOCKUPDATE, CONFIG_I by console 13:44:21).
- 13:51 S2 3회차(hold 30초): 차단 13:51:54.4 / ERR_DISABLE 13:51:55.3 → 판정 13:52:26(31초) "자동 복구 안 함: 최근 10분 안에 설정 변경" — 13:44 콘솔 설정 변경 때문(안전장치 정상). 진단만 실행(diag-20261202135226-d593cc). 복구 횟수 기록은 그대로 비어 있음.
- 13:55 Et2/1 준비 손 복구(ROGUE-SW 꺼진 상태).
- 13:58 **S2 자동 복구 성공**(rem-20261202135910-e8ccd3, hold 30초): 차단 13:58:38.5 → ERR_DISABLE 13:58:39.5 → 판정·자동 복구 시작 13:59:10.8(차단 후 32.3초) → 포트 다시 켜짐 13:59:27.7(49.2초) → 30초 6회 connected 확인 후 recovered 14:00:09.8(차단 후 91.3초). 사용자가 차단 뒤 30초 안에 ROGUE-SW를 끔. 3단계 방어(차단 → 판정 → 단일 포트 자동 복구 / 루프 승인 복구) 시연 완료.
- 14:0x 승인 복구도 자동화 이력에: detector.py `run_job()`(감지기 `_run`과 공용, 승인 시 mode manual·approved_by 기록), `approved_recover()`, CLI `--approve DEVICE INTF --cause bpduguard|l2_loop --by 이름 [--dry-run]`. 감지기 횟수 기록(state.json)은 건드리지 않음. Grafana NMS 5 "자동화 작업" 표에 방식(자동/관리자 승인)·승인자 열, 결과 "자동 복구 완료"→"복구 완료"(승인 복구에도 쓰이므로), dry_run·not_errdisabled 표시 추가. 백업 *.pre-approve, *.pre-approver. 시험 1개 추가 → 440 OK, verify_dashboards network·synthetic 오류 0. 실기: `--approve 1F1 Et2/2 --cause l2_loop --by User --dry-run` dry_run 13.8초, 파일·Loki(start/end, manual) 확인. 감지기 재시작 14:09:52.
- 14:1x~14:4x 포트 차단 표시·자동화 결과 사건 연결(사용자 "추천대로", 사건 종류는 interface_link_failure 유지) — 스테이징(scratchpad/stage-rem)에서만 작업, 운영 미교체:
  - 새 scripts/remediation_view.py: 사건 err-disable 근거 → `port_block`{cause, loop, loop_ports}(같은 장비 bpduguard 10초 안 2개 이상 = loop), data/automation 기록 → `remediation`{event_id, job, mode, approved_by, status, started_at, ended_at, duration_sec}. 같은 포트의 다음 차단 전까지만 연결(재처리에서 앞 사건이 뒤 사건 작업을 가져가던 문제 발견 후 고침).
  - incident_builder.py run(): closes.mark 뒤 호출(운영 state 경로일 때만 자동화 파일 읽음, 실패해도 사건 처리 계속). incident_state.notify_hash: remediation·loop가 있을 때만 해시에 포함(다른 사건 해시 불변 시험).
  - notify_discord.py: 제목 "포트 차단(BPDU Guard)" / "L2 루프 의심 — BPDU Guard 포트 N개", 상태 라벨 자동 복구 중·자동 복구 완료·승인 복구 완료·현장 확인 필요·관리자 확인 필요, "자동 복구" 필드, 바닥글 "자동 복구: BPDU Guard 사용자 포트만"(다른 사건은 그대로), 현장 확인 필요는 작업당 새 메시지 1번(onsite_sent 기록, 끝난 지 30분 넘은 작업은 수정만).
  - 시험: test_remediation_view 9 + test_notify_port_block 7 → 스테이징 456 OK. 재처리(운영 SQLite 복사본 2개, 기존/새 코드 동시): 사건 630건 ID 동일, 새 키 외 차이 0(processed_at 시각만), port_block 11건, remediation 6건 모두 올바른 작업에 연결, state_changes 7(오늘 시연 사건만 Discord 수정 대상).
- 14:31 운영 교체(사용자 "교체!"): 백업 backups/pre-remediation-view-2026-12-02/(incident_builder.py, incident_state.py, notify_discord.py) → remediation_view.py·시험 2개 먼저, 이어 incident_state·notify_discord·incident_builder 원자 교체. 전체 456 OK. 새 코드 첫 사건 처리 14:34:45: port_block 11·remediation 6, 오류 0, state_changes 6 → Discord 수정 6건(14:34:58 5건, 14:35:54 1건), 새 "현장 확인 필요" 메시지 0건(끝난 지 30분 넘음, 의도대로).
- 14:3x 고침: 이미 복구된 루프 사건이 "관리자 확인 필요"로 보이던 것 → 복구된 사건은 기본 "복구"(초록). 스테이징 시험 → 교체(백업 notify_discord.py.swap1) → 전체 456 OK. 오늘 S1 루프 메시지 2건은 해시가 그대로라 다음 수정(AI 갱신 등) 때 새 문구로 바뀜.
- 참고: 재처리·운영 로그에서 사건 처리 1회 약 56~66초(slow_run 연속) — Discord "감지"가 차단 후 약 53초 걸리는 원인. 별도 과제.
- 14:40 1F1 온보딩 미리 보기(장비 변경·NMS 등록 없음): 초안 onboarding.yml은 SSH --check 전제라 IOL telnet에서 못 씀 → 저장소 표준(SYSLOG_CONFIGS·SNMP_CONFIGS 1F1 절)과 show 결과 비교로 대신(running-config·show snmp community 미사용). 이미 있음: Vlan255, Po11 trunk 255, Syslog, 로그 시각, NTP 서버. 추가 예정: NMS-SNMP ACL(없음), VLAN 255 이름, ifindex persist(확인 불가). 발견: NTP unsynchronized offset 약 24초(13:44 수동 시계 변경 뒤 SPIK), 옛 ntp server 192.168.100.5 잔재(reach 0). 결과 data/onboarding/1F1-preview-2026-12-02.md.
- 14:5x 사용자 결정: 1F1 온보딩은 미리 보기만 — NMS-SNMP ACL 적용 안 함, VLAN 255 이름 그대로, 옛 ntp server 192.168.100.5 그대로.
- 15:xx Notion 실행 가이드에 '추가 계획'(A·B·C·D, 날짜 없이)과 '추가 계획 갱신'(온보딩 안 1: 1F3 .107 1F1 Et3/0 업링크 제안, 작업 순서·시간, 발표 구성 반영) 기록. 사용자 결정: 11번 장표 삭제, 온보딩은 새 장비(안 1).
- 15:0x 루프 즉시 판정(사용자 요청) + 안전 결함 수정: hold 30초 > window 10초가 된 뒤 판정 시각 기준으로 루프 포트를 세서, 30초 뒤 판정 때 두 포트가 창 밖 → 루프가 단일 포트로 처리될 수 있었음(사용자 포트 Et2/1이 끼면 자동 복구 위험, 실제 피해 없음: 오늘 S1 포트는 사용자 포트 아님). 고침: 보류에 마지막 차단 시각 기록, 루프 포트는 그 시각 기준으로 세고, 루프면 hold를 기다리지 않고 바로 판정. 루프 아닌 나머지 포트는 다시 보류. 시험 5개(버그 재현 포함) → test_detector 37, 전체 461 OK. 백업 backups/pre-loop-immediate-2026-12-02/. 감지기 재시작 15:11:58.
  - 오늘 1F1 실제 로그 재생(가짜 실행기, 장비 접속 없음): S1 루프 판정 10:01:57(차단 10:01:55.4 → 약 2초, 이전 4.6초), S2 13:58 차단 → 13:59:10 자동 복구 시작(실제와 같음). 실측은 S1 리허설 때.
- 15:1x~15:3x A. 웹 승인 복구 버튼(합성 시험 + 운영 서비스 반영, 장비 변경 없음):
  - 새 scripts/recover_requests.py: 요청 형식·검증(장비·포트 Et숫자/숫자·원인 bpduguard|l2_loop·승인자 login@IP·요청 ID·2분 안), 대상 목록(사건 스냅샷의 열린 port_block), 결과 조회(자동화 이력의 request_id).
  - close_web.py `/recover`: Grafana Admin·Editor 로그인·CSRF 토큰·Origin·Host 확인은 기존과 같음. 폼은 사건 ID만 받고 장비·포트·원인은 스냅샷에서 계산. "점검(변경 없음)" → 결과 "아직 차단됨"이 10분 안에 있을 때만 "승인 복구 실행" 버튼. 처리 중이면 중복 요청 거부. 요청 파일 data/remediation/approval-requests.jsonl(0600)에 한 줄만 씀 — 자격증명·docker 접근 없음.
  - detector.py `WebApprovals`: 요청 파일을 따라 읽고(시작 시 과거 요청은 안 읽음) 다시 검증 + 정지 스위치 + 점검 통과 10분 안 + 점검 1번당 복구 1번 + 장비 작업 중이면 60초 기다렸다가 거절. 실행은 run_job(자동화 이력에 request_id·mode manual·approved_by). 거절도 이력에 status rejected·reason. `dry_status()`: dry_run인데 이미 정상이면 not_errdisabled.
  - Grafana 사건 표 "처리" 칸 링크에 "포트 승인 복구 (차단·루프)" 추가(nms-incidents·nms-overview 재생성, verify_dashboards 두 환경 오류 0). close-web 유닛 ReadWritePaths에 요청 파일 추가(백업 *.etc·*.repo), daemon-reload, close-web·detector 재시작.
  - 실기 확인(PNET 장비 시험, 읽기 전용): 요청 파일에 1F1 Et2/1 점검 요청 직접 기록(by claude-test) → 감지기 처리 → not_errdisabled 19.1초. /recover 비로그인 401. 브라우저 로그인 화면 확인은 사용자.
- 15:27 발견·수정: 동시 진단 3개가 usage.json 임시 파일(usage.tmp)을 같이 써서 하나가 FileNotFoundError로 실패 — 오늘 12:04·13:42·14:24·15:26 4건(진단 실패 5건 중 3건 + 방금 1건의 원인). evidence_collect.write_json 임시 이름을 작성자별로, 감지기 사용량 갱신에 잠금. 동시 쓰기 시험 추가. 감지기 재시작.
  - 시험: test_recover_requests 10 + test_close_web_recover 4 + grafana 1 + evidence 1, test_close_web 유닛 기대값 갱신 → 전체 477 OK. 백업 backups/pre-loop-immediate-2026-12-02/(*.pre-approve-web, *.pre-recover, *.pre-recover-link, *.pre-tmpname).
- 15:4x C. MAC flapping(합성 시험 + 운영 로그 재생, 장비 변경 없음): detector.py `mac_flap_info()`(VLAN·포트: IOS SW_MATM-4-MACFLAP_NOTIF "between port A and port B", NX-OS L2FM_MAC_MOVE "moved from A to B" — 둘 다 원문 미확인, NX-OS L2FM_MAC_FLAP_DISABLE_LEARN 실제 원문은 포트 없음 → related_ports [] + related_ports_note, 포트를 지어내지 않음). KIND_OF mac_flap → l2_loop 명령(읽기 전용, 자동 조치 없음). 쿨다운 장비+VLAN 10분(MAC_FLAP_COOLDOWN_SEC), 장비별 30분 제한과 별개, PRIORITY 아님(하루 상한 적용). 진단 결과·자동화 이력에 vlan·related_ports. `diag_status()`: 출력 0 + 오류가 timeout·unreachable·refused뿐이면 status unreachable(모든 진단). 재생(11-28 이후 실제 로그 3,880줄, 가짜 실행기): 진단 24회(CC2 12·CC1 7·SRV1 5, 모두 VLAN 255), 하루 최대 12 — 사전 계산과 같음. 시험 5개 → 482 OK. INTEGRATION_CHECKLIST N-13 추가, CHECKLIST.md 재생성. 백업 backups/pre-macflap-2026-12-02/. 감지기 재시작.
- 16:0x B. AI 조치 제안 — 스테이징만(scratchpad/stage-ai), 운영 미교체, AI 실호출 없음: ai_analyze.py `automation_part()`(사건 port_block·remediation 중 cause·loop·loop_ports·job·mode·status·duration_sec만, 승인자 이름·IP는 외부 API로 안 보냄), `AUTOMATION_PROMPT` 규칙 24~29(포트 차단·루프 원인 해석, BPDU Guard로 확산 없음, 결과 뜻, first_actions "현장에서 원인 제거" → "Grafana '포트 승인 복구'에서 점검 후 승인", shutdown/no shutdown 명령 제안 금지)는 automation이 있을 때만 붙음(다른 사건 프롬프트 그대로, 수집 출력 규칙처럼). 시험 test_ai_automation 4 → 스테이징 486 OK. 운영 S1 루프 사건(5c598d4c) 입력 미리 보기: automation {loop, Et2/2·Et2/3, loop 진단 ok 17.7초}, 프롬프트 3,747 → 4,743자(+996, 포트 차단 사건만). analysis_core에 새 필드가 없어 기존 사건 재분석 없음. 교체는 사용자 승인 대기.
- 15:45 B 운영 교체(사용자 "교체!!!"): 백업 backups/pre-ai-automation-2026-12-02/ai_analyze.py → test_ai_automation.py·ai_analyze.py 원자 교체. 전체 486 OK. AI 작업기 다음 실행 Result=success, 운영 스냅샷에서 automation 입력이 붙는 사건 11건 = port_block 사건 11건. 기존 사건 재분석 없음. 실제 AI 답은 S1 리허설의 새 루프 사건으로 확인 예정.
- 16:1x D 수치 재집계 → docs/records/metrics-2026-12-02.md (자동 진단 54회·6대·평균 17.6초·명령 210개, 실패·일부 수집 원인, 복구·루프·MAC flap 재생 수치, 측정/재생/가정 구분).
- 16:1x Notion 실행 가이드에 '추가 계획 진행 결과'(A·B·C 완료, 발견·수정 2건, D 수치표, 남은 것) 회색 박스 추가.
- 16:17 S1 리허설(현재 코드, PNET 장비 시험): DESK-HUB e0/0-1 no shutdown → 1F1 Et2/3·Et2/2 차단 16:17:39.64 → 감지기 "L2 루프 의심" 16:17:41.16(**1.5초**, 루프 즉시 판정) → 루프 추적 진단. 사건 생성 16:18:43(64초, 사건 처리기 1회 약 60초), Discord 감지 16:19:25(106초).
  - AI: 90초 묶음 규칙으로 루프 사건 2건이 같은 시각의 CC2 Po30(E1/18, ASA 쪽 LACP 반복 플랩) 사건 묶음에 들어가 CC2가 대표 → AI 결과 16:25(약 7분)가 CC2 중심(원인 1 CC2 Po30, 원인 2 1F1 BPDU Guard 별도 사건), 포트 차단 규칙 미적용. → 포트 차단 사건 AI 묶음 분리·대기 단축을 스테이징에서 작업(사용자 승인).
  - 웹 승인 버튼(사용자 Grafana 로그인 cisco): Et2/2 점검 16:26:30 요청 → dry_run 13.2초 → 승인 복구 16:26:59 → 포트 up 16:27:16 → recovered 16:27:59(59.5초). Et2/3 점검 16:27:01 요청(1F1 작업 중이라 대기) → dry_run → 승인 복구 16:28:18 → recovered 16:29:18(59.5초). 이력에 mode manual·approved_by 기록.
- 16:3x 포트 차단 AI 묶음 분리·대기 단축 — 스테이징만(scratchpad/stage-grp): incident_state.py burst_key()(port_block이면 (port_block, 장비), 나머지 general), assign_groups()가 키가 다른 대표에 붙이지 않음, 포트 차단 사건은 SNMP 대기 없이 gate 열림, 묶음 조용함 기준 PORT_BLOCK_GAP_SEC 15초(일반 90초 그대로). 시험 test_ai_burst 4개 추가 → 스테이징 490 OK. 재생(운영 SQLite 복사본 2개, 기존/새 reconcile): changes·ai_due·notify_due 같음, 상태 행 차이 0(새 규칙은 새 사건에만). 교체는 사용자 승인 대기.
- 16:30 포트 차단 AI 묶음 분리 운영 교체(사용자 "추천대로 ㄱㄱ"): 백업 backups/pre-ai-burst-split-2026-12-02/ → incident_state.py·test_ai_burst.py 원자 교체, 전체 490 OK, 다음 빌더 실행 확인.
- 16:34 S1 2차 리허설(AI 묶음 분리 교체 후, PNET 장비 시험): 차단 16:34:55.9 → 루프 판정 16:34:57.5(1.6초) → 사건 생성 16:35:53(57초) → Discord 감지 16:36:36(100초) → ai_ready 16:36:49(루프 두 포트만 한 묶음, CC2 사건과 분리) → AI 호출 16:37:31 → AI 완료 16:38:39(약 2분 45초, 1차 약 7분). AI 답: 원인 "1F1 Et2/2·Et2/3 사이 L2 루프"(높음), 조치 "현장에서 원인 제거 → Grafana 포트 승인 복구에서 점검 후 승인 → 연결 장비 확인", 복구 제안 "허브·케이블 고리 제거 후 승인 복구(원인 제거 전 재가동하면 다시 차단됨)", shutdown 명령 제안 없음.
- 16:5x 발표용 Grafana 스크린샷 9장(Firefox headless, Grafana 로그인은 .env 값 사용·출력 없음): 전체 현황, 자동화 작업 표, 사건 목록, S1 AI·타임라인, S2 타임라인·AI, 1F1 로그, 승인 복구 화면 → Notion '발표용 Grafana 스크린샷 (장표별)' 페이지(실행 가이드 하위). 발견: Grafana 사건 목록 '종류'는 포트 차단도 '링크 장애'로 표시(incident_summary 라벨, Discord만 바뀜). 16:45 2차 승인 복구 때 Et2/2를 켜자 Et2/3 다시 차단 — DESK-HUB 두 포트가 켜져 있던 것으로 보임(안전장치 정상).
- 17:0x 발표 결정(사용자가 위임): 수동 처리 시간 비교는 빼고 R3 측정 칸 '무인 복구 91.3초 · 사람 개입 0번'. Grafana 사건 목록 '종류' 칸(포트 차단도 '링크 장애')은 지금 안 고침 — incident_summary가 상태 변화 때 Loki에 한 번 쓰는 값이라 지난 사건 사진은 안 바뀌고 AI 단계 교체 절차 필요. 발표 뒤 과제.

## 2026-12-03 CC2 Po30 반복 플랩 원인 확인 (읽기 전용, 장비 변경 없음)
- 로그(11-28~12-03): CC2 Po30 "No operational members" 1,339줄(12-01 이후 플랩 약 660회), 간격 중앙값 96초(대부분 약 90초), 물리 링크 down 로그 0, CC1 Po30은 0.
- CC2 show lacp(읽기 전용): E1/18 보냄 20,494 / 받음 4,504(22%), E1/19 20,495 / 4,518, 양쪽 active·Long Timeout(30초), 상대 ASAv12(50-28-b4-0-75-0) Age 79·81초 → 90초 상대 정보 시간 초과마다 멤버 이탈, 다음 PDU에 약 5초 뒤 재합류.
- CC1 show port-channel summary: Po30 Protocol NONE(고정 묶음) — 11-30 13:10 전환이 CC1엔 남고 CC2는 저장되지 않아 Nexus 재시작(11-30 10:24 이후) 뒤 LACP로 돌아감(WORKLOG 11-30 "CC2 Po30은 LACP(고정 묶음이 저장되지 않음)").
- ebtables(12-01) 이전부터 있어 ebtables 원인 아님. ASAv12 PDU 유실 원인(ASA·PNET 쪽)은 미확인(ASA 접속 방법 미정).
- 제안(사용자 실행, PNET 실기 확인 필요): CC2 `interface ethernet 1/18-19` → `no channel-group 30` → `channel-group 30 mode on` → `copy running-config startup-config`, CC1도 `copy running-config startup-config`. 변경 중 CC2↔ASAv12 Po30 몇 초 끊김(Active ASAv11은 CC1 쪽).
- 09:1x Grafana '종류' 칸 — 스테이징(scratchpad/stage-ks)만: incident_summary.kind_label()(port_block이면 '포트 차단(BPDU Guard)'·'L2 루프 의심(BPDU Guard)', 나머지 KIND_LABEL 그대로), 시험 2개 → 스테이징 492 OK. 새 상태 기록부터 적용(지난 사건 Loki 기록은 그대로). 교체 승인 대기.
- 09:25 사건 처리기 속도 1단계(사전 승인 범위: 스테이징 → 재생 비교 → 백업 → 교체 → 시험): 프로파일(운영 복사본) 110초 중 integrate() 74초, 그중 in_dict_order 36초(present() 2천만 번) — by_root_entity/by_root_port 목록이 플랩마다 사건을 쌓아(CC2 Po30) 이벤트마다 약 600개를 거름. 고침: `live()`가 조회 때 목록을 '있고 아직 대상을 소유한 사건'만 남기도록 정리(소유를 잃은 사건은 다시 소유자가 될 경로가 없고, 지운 사건은 돌아오지 않으므로 결과 불변). 재생(같은 복사본·같은 입력, 기록 251만 줄로 중복된 조건): 기존 114.6/117.0초 → 새 89.8/92.4초(약 22% 단축), 사건 693·미분류 164·진단 6·events 전체 동일(processed_at 제외). 백업 backups/pre-builder-index-prune-2026-12-03/, 교체 09:25:02, 전체 490 OK. 남은 시간 대부분: 기록 JSON 읽기(약 13초)·스냅샷 쓰기(약 10초)·토폴로지 묶기 등.
- 09:30 Grafana '종류' 칸 운영 교체(사용자 "교체!"): 백업 backups/pre-kind-label-2026-12-03/ → incident_summary.py·test_incident_summary.py 원자 교체, 전체 492 OK, AI 작업기 Result=success. 새 상태 기록부터 '포트 차단(BPDU Guard)'·'L2 루프 의심(BPDU Guard)'.
- 사건 처리기 교체 뒤 운영 실행 시간: 145초(09:28, 같은 시각 전체 시험·재생 실행과 겹침) → 52·60(시험 실행 중)·49초. 교체 전 하루 평균 54~61초. 시험이 겹치지 않은 시간대 평균은 다시 측정 필요.
- 09:4x 사건 처리기 교체 뒤 운영 5회(다른 작업 없음): 49.5·53.2·44.2·44.4·65.8초, 평균 51.4초·중앙값 49.5초 (교체 전 최근 시간대 평균 58~61초) → 약 15~20% 단축.
- 10:0x CC2 Po30 확인(읽기 전용): 사용자 변경 뒤 Po30(SD) Protocol NONE·멤버 없음(noOperMem), E1/18·19는 Po30 밖 개별 trunk connected — 'no channel-group 30'만 적용, 'channel-group 30 mode on' 거부 추정. 09:29:39 이후 Po30 로그 없음(플랩은 멈췄으나 묶음이 깨진 상태). 사용자에게 'channel-group 30 force mode on' 재적용·확인 요청.

## 2026-12-03 일시 접속 끊김 원인 (읽기 전용 분석)
- InfluxDB snmp_system sysUpTime 26시간: 모든 장비가 하루 8~21번 약 90초(조회 2번) 끊김, 여러 장비가 같은 순간에 함께(05:42 9대, 09:00 7대, 08:11 5대). Telegraf 로그: 그 순간 장비 대부분 request timeout.
- 같은 분에 Nexus 4대(vPC domain 10·20 양쪽) `VPC-2-PEER_KEEP_ALIVE_RECV_FAIL` 동시 발생(26시간 148분): SNMP 끊김 시각 05:02·05:42·06:37·07:17·08:06·08:11·08:13·08:36·08:53·08:57·09:00·09:27이 거의 모두 일치. 09:00 창에서 CC2 Syslog는 계속 도착(장비→서버 일부 정상), ASA scanning drop 폭주·NTP 시계 재설정 동반.
- 판단: 서버·수집기 문제가 아니라 PNET 안 가상 장비(특히 Nexus)가 수십 초씩 멈추는 현상(자원 부족 추정, 11월 PNET 멈춤과 같은 계열). 15:42·15:44 unreachable, 16:15 ping 끊김도 같은 종류로 봄. 확인 방법: 끊김 시각에 PNET 호스트 top(CPU steal·메모리·스왑), 안 쓰는 노드 종료.
- 부수 발견: 서버 ARP에서 ASAv12(.22) FAILED — CC2 Po30 묶음이 깨진(멤버 없음) 상태라 ASAv12 관리 경로가 끊긴 것으로 보임.
- 10:4x Ansible 진단 가시화 — 스테이징만(scratchpad/stage-ans): collect.yaml 장애별 명령 보강(12개 새 명령 CC2·1F1 실기 확인, 읽기 전용), evidence_collect <po>(Port-channel만, 멤버 포트엔 LACP 명령 출력 없음 확인), incident_summary record=collected(사건별 Ansible 명령·출력, 파일 버전당 1번, 첫 전송 약 0.8MB), ai_analyze가 evidence_dir 전달, Grafana NMS 5 'Ansible 진단 — 실행한 명령과 출력'(선택 사건) + 'Ansible 장애별 대응표'(collect.yaml에서 생성). 시험 test_ansible_visibility 5 → 스테이징 497 OK. 교체 승인 대기.
- 10:41 Ansible 가시화 운영 교체(사용자 "교체 ㄱㄱ"): 백업 backups/pre-ansible-visibility-2026-12-03/ → evidence_collect·collect.yaml·incident_summary·ai_analyze·grafana_dashboards·nms-incidents.json·시험 교체, 감지기 재시작(새 명령 목록), 전체 497 OK.
  - 실수·수정: verify_dashboards가 새 패널 LogQL 오류(line_format 안 줄바꿈) 1건 → AI 패널처럼 백틱 문자열로 고치다 생성기에 실제 줄바꿈을 넣어 문법 오류(생성 실패, 배포된 JSON은 그대로) → 즉시 `\n`으로 수정, 재생성, verify 두 환경 오류 0, 전체 497 OK. 백업 grafana_dashboards.py.swap1.
  - Loki: 지난 사건 84건의 명령 출력이 전송 완료로 기록됐지만 조회는 최근 사건 3건만 — 과거 시각(수집 시각)으로 보낸 줄은 저장 청크로 내려간 뒤에야 3시간보다 오래된 구간 조회에 보이는 것으로 판단(수동 재전송 204, 조회는 아직 없음). 새 사건은 수집 직후 보내므로 바로 보임. 1~2시간 뒤 재확인 필요. (시험용 probe 줄 1건 source_kind=probe 기록됨)

## 2026-12-03 Loki 지난 사건 Ansible 출력 미표시 원인 확인 (읽기 전용 + probe)
- 증상: 10:44:49 한 번에 보낸 사건 84건 collected 줄 중 조회되는 건 3건(48b4a4b7·a3bb554b·f7261c0c). 경계: 수집 시각이 전송 약 2시간 16분 전 이내인 사건만 보임.
- Loki 지표: discarded too_far_behind 29건(이전 probe 수준), rate_limited 6,646건(429는 push 실패 → loki_sync 미기록이라 이번 누락과 무관). 84건 약 350줄은 거부되지 않음.
- probe(새 스트림, source_kind=probe probe_run=04fd24): 30분~1일 전 타임스탬프 모두 204, 폐기 증가 0. 조회는 2.5시간 전까지만 보이고 3시간·12시간·1일 전은 안 보임 → `query_ingesters_within: 3h` 때문에 쿼리어가 인제스터에는 최근 3시간만 묻고, 그보다 오래된 시각은 청크가 저장소로 내려간(chunk_idle_period 30m) 뒤에야 보임. 이전 "entry too far behind" 400은 기존 스트림에 옛 시각을 넣은 경우(collected는 사건·장비별 새 스트림이라 해당 없음).
- 확인: 11:16 collected가 보이는 사건 2 → 64건(청크 flush 뒤). 11:3x 사건별 직접 조회: 출력이 있는 65건 중 64건 보임(Series API 집계는 50건으로 적게 나옴 — 조회 방식 차이). 1건 66546e31(1F1, 수집 12-02 07:36 UTC, 4줄)만 그때 조회 0줄 → 아래 '66546e31' 항목에서 원인 확인. 코드 수정 불필요(사건별 새 스트림이 유지되는 한). 운영 영향: 앞으로도 과거 시각으로 처음 보내는 줄은 최대 약 30분+ 늦게 보일 수 있음.

## 2026-12-03 Ansible 패널 ERROR 표시 수정 + 장표 5 캡처
- 원인: Loki가 저장 때 출력 본문의 "input error"·"output error"를 보고 detected_level=error를 붙임 → Grafana가 show interface 명령을 ERROR로 표시.
- 변경: scripts/grafana_dashboards.py Ansible 패널 LogQL에 `| label_format detected_level="unknown"`, tests/test_ansible_visibility.py 기대값 1줄(먼저 실패 확인). nms-incidents.json 재생성. 백업 backups/pre-collected-level-2026-12-03/.
- 시험: 전체 497 OK, verify_dashboards network·synthetic 오류 0, Grafana API로 새 쿼리 반영 확인, 화면에서 ERROR → UNK 확인(합성 시험 + 운영망 화면 확인).
- 장표 5 캡처(사건 f7261c0c CC2 Po30, 시간 범위 08:54~09:05): data/presentation/slide5-1-incident-log-ai.png(사건 요약·타임라인·AI), slide5-2-ansible-output.png(show port-channel summary + show interface Ethernet1/19 좌우 합성). Notion '발표용 Grafana 스크린샷 (장표별)' ⑪ 절 추가.
- 발견(미수정): 사건 목록 11/28 일부 행 '최근 시각' Invalid date.

## 2026-12-03 사건 목록 Invalid date 수정 (병합 사건)
- 원인: 병합(merged)된 사건의 마지막 state 기록은 스냅샷이 없어 last_event_at·root_device가 null → 표가 groupBy `last`로 그 null을 가져와 formatTime이 "Invalid date". "진행 여부: 병합·재분류 포함"에서만 보이고(NMS 5), NMS 1 '최근 사건' 표의 '시각' 칸도 같은 구조(lifecycle 필터 없음). null 정렬 때문에 내림차순 맨 위에 올라와 있었음.
- 변경(scripts/grafana_dashboards.py): 두 표 모두 groupBy 전에 last_event_at을 time으로 변환, last_event_at·root_device는 `lastNotNull`(NMS 1 시각 칸은 `max`), 범위 안에 null만 있는 사건은 값 매핑 "Invalid date" → "-"(NO_DATE). tests/test_grafana_dashboards.py 시험 1개 추가(먼저 실패 확인). nms-incidents.json·nms-overview.json 재생성. 백업 backups/pre-merged-invalid-date-2026-12-03/.
- 시험: 전체 498 OK, verify_dashboards network·synthetic 오류 0(No data 7 = 선택 사건 기본값이 출력 없는 사건이라 AI·Ansible 패널 비어 있음, 이번 변경과 무관). 화면(운영망 화면 확인): NMS 5 병합 포함 목록 최근 시각 순 정렬, 맨 아래 11/28 병합 행 '-' 표시, NMS 1 최근 사건 정상.
- 참고(미수정): 병합 사건 중 마지막 상태가 '감지'인 행에 '완료하기' 버튼이 보임(기존 동작).

## 2026-12-03 66546e31 Ansible 출력 미표시·중복 원인 (읽기 전용 + 패널 1줄)
- Loki 로그: 01:40~03:00 UTC 'flushing stream'에 collected 스트림 65개 사건 모두 있음(66546e31 포함, 9.7kB = 같은 1F1 사건 4.9kB의 2배). 이전 세션이 01:51 UTC 이 사건으로 시험 조회·수동 재전송(204)한 흔적.
- 결과: 같은 시각·같은 내용 줄이 두 번 들어가 이 스트림만 늦게 flush → 11:3x 조회 때 인덱스가 아직 없어 0줄, 지금은 보임(명령마다 2줄). Loki는 다른 청크의 같은 줄을 합치지 않음.
- 조치: Loki 데이터는 지우지 않음. Ansible 패널 dedupStrategy none → exact(완전히 같은 줄 한 번만, 줄에 명령·수집 시각 포함이라 다른 출력은 안 합쳐짐). tests/test_ansible_visibility.py 기대값 1줄(먼저 실패 확인). 백업 backups/pre-merged-invalid-date-2026-12-03/*.pre-dedup.
- 시험: 전체 498 OK, verify_dashboards 두 환경 오류 0. 화면: 66546e31 명령 4개가 한 번씩 표시(운영망 화면 확인). 결론: 지난 사건 65건 모두 조회됨.

## 2026-12-03 사건 처리기 속도 2단계 (스테이징 → 재생 비교 → 백업 → 교체, 사전 승인 범위)
- 프로파일(운영 복사본, 입력 복사본을 운영 입력과 같은 식별자로 읽는 재생 래퍼 scratchpad/tools/runb.py — 그냥 복사하면 125만 줄을 새로 넣어 251만 줄 중복 조건이 됨): 43초 중 assemble 16.2·스냅샷 쓰기 14.2(이벤트 직렬화 5.5, 문자열 비교 1.6)·분류 결과 읽기 8.9초, GC가 약 10초.
- 변경 scripts/incident_builder.py: (1) `CachedEvent` — 분류 캐시(record_events, ensure_ascii=False)에서 읽은 이벤트는 저장 JSON에서 "_datetime"만 뺀 문자열을 스냅샷 줄로 재사용(바뀐 이벤트는 dict(e, ...) 복사본이라 다시 직렬화, 중첩 "_datetime"이면 재사용 안 함), (2) write_snapshot 크기 먼저·바이트 비교, (3) main()에서 gc.disable()(1회 실행 프로세스, RSS 3.5→3.0GB로 늘지 않음). tests/test_builder_stage2.py 7개.
- 재생(같은 복사본·같은 입력): 스냅샷 4개 파일 바이트 동일, record_events·unclassified_groups 동일(새 코드는 지문 변경으로 캐시 재구성 — 재구성 결과도 동일), incident_state 1,948행 동일(시각 칸 제외). 시간 기존 45초 → 새 코드 29.5~36초.
- 13:00:23 운영 교체(백업 backups/pre-builder-stage2-2026-12-03/), 전체 505 OK. 첫 실행 캐시 재구성 99초, 이후 8회 26.2~29.7초(평균 27.8초, 교체 전 41~45초, 약 35% 단축). 이전 세션 재생 복사본(scratchpad replay-perf·replay-rem 약 3.8GB) 삭제해 디스크 확보.

## 2026-12-03 NMS 6 "Ansible 작업" 대시보드 (사용자 요청: 사건 번호에 Ansible 작업을 딱 맞춰서)
- 연결 방식: 감지기(detector.py) `LineReader`가 입력 파일을 바이트로 따라 읽으며 줄마다 빌더 event_id(sha256(경로:dev:ino:오프셋:+줄)[:20])를 계산 → 작업 extra·자동화 기록에 `trigger_event_ids`(진단 1개, 단일 차단 복구 1개, 루프는 루프 포트들). incident_summary `load_jobs()`·`job_lines()`: 원인 로그 ID가 사건 근거에 있을 때(link trigger) 또는 remediation_view가 연결한 복구(link remediation)만 `record=ansible_job`(작업당 1번, 끝난 뒤) + 결과 파일의 명령·출력 `record=ansible_output`. 시간만으로 묶지 않음. 승인자는 로그인 이름만(주소 제외). ai_analyze `detector_jobs()`는 운영 evidence 폴더일 때만 켬.
- Grafana nms-ansible(NMS 6): 사건별 감지기 작업 표, 사건별 증거 수집 표(사건 ID 누르면 선택), 사건 정보, 흐름(① 처음 장애 로그 5줄 direction forward → ② 감지기 작업 → ③ 증거 수집 명령 → ④ AI, 최신이 위), 감지기 명령·출력, 증거 수집 명령·출력, 대응표(접힘). 표는 merge 변환(여러 프레임), 흐름 줄은 job 라벨이 JSON job을 가려 job_extracted 사용.
- 시험: tests/test_ansible_by_incident.py 9개(줄 ID = 빌더 record_id, 회전, 트리거 전달, 연결 규칙, 대시보드), test_detector follow 기대값을 (줄, ID)로, test_grafana 화면 6개 → 전체 514 OK, verify_dashboards 두 환경 오류 0. 백업 backups/pre-ansible-dashboard-2026-12-03/(*.swap1 포함).
- 운영(13:12 감지기 재시작): 13:17~13:18 실제 작업 6건(vPC keep-alive 진단 4, ASA failover 2)의 원인 로그 ID 6개가 모두 빌더 이벤트와 일치, 사건 4건에 연결·Loki 전송, NMS 6 화면에서 확인(운영망 화면 확인). 포트 차단 사건의 지난 복구 11건(출력 16줄)도 remediation 연결로 전송(지난 시각이라 약 30분 뒤 보임).
- 한계: 12-03 13:12 이전 감지기 작업은 원인 로그 ID가 없어 사건에 연결하지 않음(포트 복구 제외). ASAv11/12 진단은 '로그인 정보 없음'(ASA 접속 방법 미정, 기존 상태).

## 2026-12-03 Notion·Git
- Notion '발표용 Grafana 스크린샷 (장표별)'에 ⑫ NMS 6 절 추가(사건별 작업 표·흐름, 감지기 명령 출력, f7261c0c 흐름 3장). 파일 data/presentation/nms6-*.png.
- Git(사용자 요청: Network_NMS만): 작성자 sungjve / GitHub noreply 주소로 기존 커밋 작성자 교체 + 12-02~03 작업 커밋, origin https://github.com/sungjve/Network-NMS.git(비어 있는 공개 저장소) 연결. 올라가는 파일 165개(data/·backups/·.env·면접 문서 제외), .env 값·키 모양 문자열 검사 통과(GRAFANA_BIND_IP 사설 주소만 일치, 시험용 가짜 키). push는 사용자가 VSCode 터미널에서 직접(서버에 사용자 GitHub 인증 없음).

## 2026-12-03 문서 정리 (사용자 요청: README 다시 정리)
- push 확인: GitHub sungjve/Network-NMS main = 로컬 1ac0847.
- README.md 전면 재작성(11-29 개발 종료 기준 → 12-03 현재): 한눈에 보기(수집→묶기→진단→분석→알림→대응, 실측 수치), 구성도에 감지기·증거 수집·승인 페이지 추가, L2 장애 3단 방어, 대시보드 6개(NMS 6), 시험 514개, 디렉터리에 ansible/, 문서 표를 "지금 기준 / 지난 시점 기록"으로 나눔, 남은 일 갱신. 옛 설계 문서는 코드·생성기가 경로를 참조해 옮기지 않음.
- docs/technical-details.md: 머리말 갱신 + "L2 장애 자동 대응과 Ansible (2026-12-02~03)" 절(감지기, 승인 복구, 사건 연결, NMS 5·6, 사건 처리기 속도). docs/ansible-design.md: 제목의 '(초안)' 제거, 실제 운영 내용은 technical-details를 보라는 안내.
- 확인: 세 문서의 상대 링크 모두 존재, 전체 514 OK. 백업 backups/pre-docs-2026-12-03/.

## 2026-12-06 (A) 정기 설정 백업 — 구현·합성 시험까지 (PNET 실행은 사용자 승인 대기)
- 사용자 승인(2026-12-06): CC1·CC2·SRV1·SRV2(SSH)·1F1(telnet)에서 `show running-config`·`show startup-config`·`show version`만 하루 1번.
- 새 파일: config/backup.yaml, scripts/config_backup.py(plan / run [--dry-run] / show <장비> [--cat]), ansible/playbooks/backup.yml·backup_telnet.yml(assert로 세 명령만), config/systemd/network-nms-backup.{service,timer}(매일 04:00 KST, 설치 안 함), tests/test_config_backup.py(23개).
- 바꾼 파일: scripts/evidence_collect.py `ansible_inventory()`·`run_ansible()`에 선택 인자 `checker`(기본값 check_command 그대로 — 증거 수집의 running-config 금지 불변), tests/test_evidence_collect.py 플레이북 목록 기대값에 backup 2개 추가(금지 검사는 그대로), tests/test_checklist_summary.py·scripts/checklist_summary.py 체크리스트 ID 접두어에 B(Ansible 정기 작업) 허용, tests/ansible_fake/server.py(가짜 NX-OS·IOS의 세 명령 응답, 비밀값·매번 바뀌는 시각 줄 포함), scripts/ansible_selftest.py(백업 7항목). 문서: docs/technical-details.md "Ansible 정기 작업", README 한 줄, CLAUDE.md 작업 규칙 8 예외 한 줄·테스트 수, INTEGRATION_CHECKLIST B-1~B-3 + CHECKLIST.md 재생성. 백업 backups/pre-config-backup-2026-12-06/.
- 가리기: evidence_collect.mask()·secret_values() 재사용 + 설정 줄 규칙(첫 비밀 키워드 뒤 줄 끝까지 ***, `$n$` 해시·긴 0x 값, `snmp-server host … version 2c <community>`, IOS `standby N authentication <키>`). mask()만 쓰면 `password 5 $5$…`의 해시가 남는 것을 시험으로 확인하고 막음.
- 이미지: 플레이북이 이미지에 복사되므로 `docker build -t network-nms-ansible:1 ansible` 재빌드(pip 층 캐시 그대로, 새 패키지 없음, 플레이북 층만 새로). 이전 이미지 태그 network-nms-ansible:1-pre-backup-2026-12-06(되돌리기: `docker tag network-nms-ansible:1-pre-backup-2026-12-06 network-nms-ansible:1`).
- 검증(합성 시험): `python3 -m unittest discover -s tests` 537 OK. `python3 scripts/ansible_selftest.py` 전 항목 OK(가짜 장비 SSH 백업 13초: FNX·FIOS ok, 죽은 장비 unreachable, 저장 파일에 LEAKED·$5$·$9$·비밀번호 없음, 0600, 두 번째 실행은 시각 줄만 달라 새 파일 없음, 세 명령만 도착). `config_backup.py plan`·`run --dry-run`(장비 접속 없음): 5대·플레이북 배정 정상, 정지 스위치 꺼짐, 디스크 81%.
- 실기 미확인: 1F1 telnet 경로(가짜 telnet 장비 없음), 실제 장비의 매번 바뀌는 줄 목록(INTEGRATION_CHECKLIST B-1~B-3).
- 타이머 설치 명령(아직 실행 안 함):
  `sudo cp config/systemd/network-nms-backup.service config/systemd/network-nms-backup.timer /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now network-nms-backup.timer`
- PNET 실행(사용자 승인, 2026-12-06 16:42 KST): 5대 모두 ok, 49.9초, 파일 0600·폴더 0700, `$n$`·0x 해시와 .env 비밀값 0건, 1F1 telnet running이 `end`로 끝남(B-2). NX-OS `!No configuration change since last restart` 줄 때문에 running과 startup이 1줄 달라 ignore 패턴을 `^!\s?No configuration change…`로 고침 → running/startup 차이 0. 두 번째 실행은 5대 모두 same(B-3). 실기에서 NX-OS 기본 `rmon event … trap public` 줄이 가려지지 않은 것을 발견해 위치 규칙에 추가(시험 포함, test_config_backup 25개). **첫 실행 파일 data/configs/*/20261206-164234-*에는 이 줄이 가려지지 않은 채 남아 있음**(서버 안 0600 파일, 밖으로 나간 것 없음), PNET 복구 뒤 다시 백업하면 새 파일로 대체.
- 16:44 KST부터 PNET 전체 응답 없음(SNMP 12대가 35초 안에 모두 끊김, 서버 ens35는 up인데 .251 말고 ARP 실패, 게이트웨이 .1 DELAY). 백업은 show만 읽으므로 원인 아님. 그 사이 백업 2회는 unreachable/failed로 기록(정상으로 쓰지 않음).

## 2026-12-06 (C) 변경 작업 전후 자동 비교 — 구현·합성 시험·배포 (PNET 시험은 복구·사용자 작업 대기)
- 사용자 요청: B는 미루고 C 먼저. 장비 명령은 모두 show(읽기 전용), 되돌리기 없음.
- 새 파일: config/verify.yaml(대상 5대, NX-OS 5개·IOS 3개 show 명령, MAC 수 변화 기준 min 10·ratio 0.5, 스냅샷 60개 보관), scripts/change_verify.py(파서·비교·기준점·ChangeWatcher·run_check·daily_baselines·빌더 이벤트, `show <장비>`), tests/test_change_verify.py(23개).
- 바꾼 파일: scripts/detector.py(설정 변경 로그 → ChangeWatcher, flush마다 `_verify_tick`, 가상 플레이북 verify.yml → change_verify.run_check, 결과 data/verify/jobs), scripts/config_backup.py(`backup()`에 state/on_state/summary_name, `run`이 매일 기준점 저장), backup.yml·backup_telnet.yml assert(세 명령 + 일반 show만, 그 밖의 running/startup/tech-support 거부), scripts/incident_builder.py(`--change-results`, POINT_KINDS), scripts/incident_state.py(AI_SKIP_KINDS), scripts/notify_discord.py("작업 전후 차이" 칸), scripts/incident_summary.py(이름표), tests/ansible_fake/server.py·scripts/ansible_selftest.py(변경 5항목), config/systemd/network-nms-detector.service(ReadWritePaths에 data/verify·data/configs).
- 검증: 전체 562 OK. ansible_selftest 전 항목 OK(백업 13초, 변경 점검 75초: FNX·FIOS 참고 스냅샷 → 첫 사후 점검 no_baseline → 두 번째 no_change, 죽은 장비 missing).
- 배포: 이미지 network-nms-ansible:1 재빌드(새 패키지 없음, 이전 태그 1-pre-backup-2026-12-06), 감지기 유닛 /etc 복사·daemon-reload·재시작 16:59:48(active, "감지기 시작 — 장비 14대"), 빌더 타이머는 저장소 스크립트를 바로 실행하므로 다음 주기부터 반영(약 28초, 실패 0 확인).
- 실기 미확인: INTEGRATION_CHECKLIST B-4(CC1 VLAN description 변경 → 차이 없음, 시험용 Po 멤버 shutdown → 10분 뒤 Discord, 원복은 사용자), B-5(mac address-table count·cdp 출력 형식). PNET이 16:44부터 응답 없어 미실행.
- 가짜 장비 화면(사용자 요청 "가짜 테스트라도 스샷", 17:08~17:10 KST): 가짜 NX-OS FNX(127.0.0.1, 기존 ansible_fake/server.py 변형 2개: Po11 멤버 둘 다 P / Eth1/5 D + 설정 3줄 추가)로 기준점 → 참고 스냅샷 → 사후 점검을 실제 run_check로 돌려 `changed: Po11 멤버 Eth1/5 P→D`, 설정 diff 3줄. Discord는 실제로 보내지 않고 build_payload() 결과를 Discord 모양으로 그림, Loki·운영 data/verify에는 쓰지 않음. 화면 /root/nms-change-verify-shots-2026-12-06/1_discord_fake.png·2_compare_fake.png·3_backup_fake.png.
- 화면에서 찾아 고친 것: 제목이 "FNX config_verify", 영향 대상이 "FNX config_verify — down"으로 나옴(포트가 없는 사건인데 down처럼 읽힘) → notify_discord에서 change_verification은 제목에 범위를 빼고 영향 대상 칸을 생략, AI 제외 문구에 "변경 작업 확인" 추가. 시험 test_discord_message_reads_as_a_change_check 추가(전체 563 OK). 백업 backups/pre-change-notify-2026-12-06/.
- 17:17 사용자 결정 "C끄자": config/verify.yaml `enabled: false`(백업 backups/pre-change-notify-2026-12-06/verify.yaml), 감지기 재시작(active, 변경 감시 없음). 매일 백업도 상태 명령을 싣지 않음(설정 백업 세 명령만). 코드·시험은 그대로 둠. 다시 켜기: `enabled: true` + `sudo systemctl restart network-nms-detector`, 그다음 INTEGRATION_CHECKLIST B-4·B-5.
- 사고: 임시 웹서버(127.0.0.1:8765)를 끄려다 `fuser -k 8765/tcp`가 같은 포트(172.18.0.1:8765)의 Virtualization_NMS incident-api 컨테이너 프로세스도 종료 → Docker unless-stopped로 17:12:47 자동 재시작, 실행·대기 확인. 이후 포트 기준 kill 금지, PID로만.

## 2026-12-07 Zabbix 7.0 LTS 실습 스택 추가 (사용자 요청 "자빅스 기본 기능 다 넣어서")
- 변경 파일: zabbix/compose.yaml, zabbix/provision.py, zabbix/README.md, zabbix/.env(0600, Git 제외, Zabbix DB 암호만 — 장비 계정 아님). 기존 compose·스크립트·타이머는 건드리지 않음.
- 별도 프로젝트 network-nms-zabbix(postgres 16, server/web/agent2 7.0.32). 웹 192.168.0.8:8080, server 10051은 127.0.0.1만, agent2는 172.30.50.1:10050(zbx 브리지)만 수신.
- provision.py: 장비 14대(SNMPv2 {$SNMP_COMMUNITY} 비밀 매크로 + Cisco IOS/Nexus 9000/ASAv 템플릿 + ICMP Ping), Network-NMS-Server(Linux active + Docker agent2), 그룹 6개, 맵(노드 15·링크 25, topology-links.csv), 대시보드 "Network NMS", Discord 액션(꺼짐, Webhook 미설정). 2회 실행 → 15 updated(멱등) 확인.
- 검증(운영망 시험): 서버 agent 가용·항목 931개 수집 확인. 장비 14대는 ping·SNMP 모두 실패 — 같은 시각 호스트 ping 실패·ARP FAILED·Telegraf SNMP timeout으로 PNET 장비망 미도달 상태(Zabbix 원인 아님). PNET 복구 후 재확인 필요.
- 남은 문제: Zabbix Admin 기본 암호(zabbix) 변경 필요, 장비 데이터 수집 실확인, 템플릿 트리거와 기존 사건 알림 중복 여부 판단.

## 2026-12-07 공개 데모 스냅샷 (Docker, GHCR)
- 사용자 결정: GHCR 이미지 배포, 최근 7일, 가상화 파트 로그 제외, Grafana 대시보드 6개만(Zabbix·승인 웹 제외).
- 변경 파일: demo/export_snapshot.py · import_loki.py · build_images.sh · push_images.sh · compose.yaml · README.md · loki/ · influxdb/ · grafana/, README.md("데모로 바로 보기" 절), .gitignore(demo/build/). 운영 compose·생성기·대시보드 원본·타이머는 그대로.
- 추출(운영 데이터 읽기만): 기간 2026-11-30T01:18:30Z ~ 2026-12-07T01:18:30Z. Loki network 477,773 / incident_summary 58,328 / automation 1,279줄(virtualization·probe·environment=test 제외), InfluxDB network-snmp 75,570,111점(export-lp). .env 비밀값 7종·Webhook·API 키 패턴 검사 0건. Grafana DB는 복사하지 않고 provisioning에서 다시 만듦(데모 계정 admin/nms-demo, 익명 Viewer, Influx 토큰은 데모 공개값).
- 데모 대시보드 변환: 시간 범위를 스냅샷 기간으로 고정, 자동 새로고침 끔, timeFrom/timeShift 제거, `range(start: -Nm)` → 대시보드 범위, 승인 웹(3001) 링크 제거.
- 이미지: ghcr.io/sungjve/network-nms-demo-{loki,influxdb,grafana}:2026-12-07(+latest), 고유 레이어 70/173/474MB. 아직 push 안 함(사용자가 실행).
- 검증(합성 아닌 운영 데이터 복사본, 로컬 127.0.0.1:3300): 데이터소스 2개 OK, 익명 대시보드 6개, verify_dashboards 정상 40 · No data 12 · 오류 0(첫 실행 오류 1건은 Loki 30초 제한 → 데모 Loki/Grafana timeout 300s로 해결). No data는 선택 사건 패널·NMSDIAG(원래 0건)이며, 검증기가 변수 값을 시간 범위 없이 조회하는 한계 — 브라우저 화면에서는 사건 선택·요약·타임라인 표시 확인. 트래픽 화면은 같은 기간 운영 화면과 동일함을 캡처로 비교.
- 남은 문제: GHCR push·패키지 Public 전환, 다른 PC에서 pull 후 실행 확인, "마지막 수신 후 경과" 값은 시간이 지날수록 커짐.
