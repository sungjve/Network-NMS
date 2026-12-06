# Network NMS — 기술 상세

> 이 문서는 README에 다 담지 못하는 설계·구현 상세다(2026-11-27까지의 README 상세 + 이후 기능). 개요·구성·실행 방법은 [README.md](../README.md)를 본다. 최근 기능은 맨 아래 "L2 장애 자동 대응과 Ansible"(2026-12-02~03)·"Ansible 정기 작업"(2026-12-06) 절.
> 절 제목에 붙은 날짜는 그 내용을 반영한 날이다. 앞부분의 `n9k-1`(PNET NX-OS 시험 장비) 서술은 초기 검증 기록이다. 이 장비는 2026-11-21 토폴로지 14대 연동 때 빠졌고, 그 주소 `.1`/`.2`는 지금 WAN1/WAN2가 쓴다.
> 코드·문서에서 `README "절 이름"`으로 가리키는 절은 이 문서에 있다.

## 초기 검증 기록 (2026-11-17~19, PNET n9k-1)

인터페이스 트래픽 사용량은 IF-MIB의 SNMP 바이트 카운터 차이로 계산한다. 이는 인터페이스 전체 RX/TX 속도이며 개별 통신의 IP·포트·서비스를 알려주지 않는다. PNET `n9k-1` Ethernet1/1에서 관측된 카운터 보정은 이 장비·포트 전용이다.

EEM의 첫 시험은 장비에서 수동 실행하는 Syslog 전용 앱렛이다. 사용자가 `feature evmed`와 앱렛을 적용한 뒤 아래 **따옴표 없는 영숫자 메시지**로 `%EEM_ACTION-5-NOTIF` 로그를 만들었다. 원본 파일·구조화 이벤트·Loki/Grafana에서 실제 송신 IP `192.168.255.2`의 C2 로그를 확인했다. 이 앱렛은 자동 복구나 포트 설정 변경 동작이 없다. 생성한 로그의 중요도 `notifications`는 원격 Syslog 서버 설정 수준과 일치한다. [Cisco NX-OS 10.5 EEM 설정](https://www.cisco.com/c/en/us/td/docs/switches/datacenter/nexus9000/sw/105x/config-guides/sys-mgmt/cisco-nexus-9000-series-nx-os-system-management-configuration-guide-release-105x/m-configuring-eem-10x.html)

```text
configure terminal
feature evmed
event manager applet NMS-EEM-TEST
  event none
  action 1.0 syslog priority notifications msg NMSEEMTEST20261117C2
end
event manager run NMS-EEM-TEST
show logging last 20
```

서버에서 `/var/log/remote/network.log`, `/var/log/remote/network-events.jsonl`, Grafana Explore의 `{job="syslog",source_ip="192.168.255.2"} |= "NMSEEMTEST20261117C2"`를 순서대로 확인한다. 최초 C2 로그는 IP가 `device` 라벨로 표시됐다. 이후 `inventory.csv`와 Alloy를 수정해 `.1`(mgmt0)과 `.2`(Ethernet1/1)를 모두 `device="n9k-1"`, `environment="virtual"`로 매핑했다. 재실행된 실제 C2 로그는 Grafana에서 `device="n9k-1"`로 조회됐다. 기존 Loki 기록의 라벨은 소급 변경되지 않는다. 첫 C1 명령은 따옴표와 밑줄이 있는 메시지였고 구문 오류로 거부됐다. C2는 두 요소를 모두 제거해 성공했으므로 어느 요소가 단독 원인인지는 확인하지 않았다.

Loki 3100은 호스트에 게시하지 않는다. Alloy 1514와 InfluxDB 8086은 `127.0.0.1`에만 게시한다. Telegraf는 호스트 네트워크를 사용해 `ens35`의 `192.168.255.254`에서 SNMP 요청을 보낸다. Grafana 3000은 `.env`의 `GRAFANA_BIND_IP=192.168.0.8`에 게시한다. 네트워크 장비의 Syslog 목적지는 `ens35`의 `192.168.255.254/24`이다. 이 인터페이스에는 별도 게이트웨이가 없고 기본 경로는 `ens33`의 `192.168.0.8`을 사용한다. rsyslog UDP 514는 특정 IP에 묶지 않고 호스트의 모든 주소에서 수신한다. 이전 `192.168.0.12` 주소는 제거했다.

가상화 로그(가상화 파트 담당, 2026-11-19 운영 반영): 가상화 장비 → rsyslog UDP 5514(`/etc/rsyslog.d/30-virtualization.conf`의 `virtualization_logs` 규칙) → `/var/log/remote/virtualization.log` 그리고 Alloy TCP 6514(`127.0.0.1`에만 게시, RFC 5424) → Loki `source_kind="virtualization"`. 네트워크 장비 경로(UDP 514 → `network_logs` → network.log / network-events.jsonl / Alloy 1514)와 처리 규칙·파일·포트가 모두 분리되어 있다. 가상화 로그는 **Loki에 저장만** 하고 Incident Builder 입력, 사건 분석, AI, Discord 대상이 아니다. 수신 설정(`30-virtualization.conf`, config.alloy의 `loki.source.syslog "virtualization"`, compose.yaml의 6514 게시, `/etc/logrotate.d/virtualization`)은 가상화 파트가 관리한다. 이 저장소에는 `30-virtualization.conf` 사본을 두지 않는다. 이 프로젝트는 ESXi나 가상화 플랫폼을 설정하지 않는다.

UDP 514 출발지 필터(2026-11-19 14:29 KST 적용): `config/rsyslog/10-remote.conf`의 `network_logs` 맨 앞에서 거른다. `192.168.255.0/24`와 `127.0.0.1`만 기존 네트워크 경로로 보낸다. 그 밖의 출발지(IPv6 포함)는 `/var/log/remote/unexpected-514.log`에만 남긴다(버리지 않음, Incident Builder로 가지 않음). 이 파일은 `/etc/nms/logrotate-unexpected-514.conf`(저장소 `config/rsyslog/logrotate-unexpected-514.conf`, 50M 초과 시 순환, 보관 10개, 압축)와 매시간 도는 `nms-logrotate-unexpected-514.timer`(저장소 `config/systemd/`)로 용량을 제한한다.

## 파일과 데이터

| 경로 | 내용 |
| --- | --- |
| `compose.yaml` | 고정 이미지 태그, 내부 네트워크, 영구 볼륨 |
| `config/` | Alloy, Loki, Grafana, rsyslog, Telegraf 설정 원본 |
| `data/` | Loki, Grafana, Alloy, InfluxDB 영구 데이터. Git 제외 |
| `.env` | Grafana·InfluxDB 초기 암호와 토큰. Git 제외, `0600` |
| `inventory.csv` | 송신 IP와 장비명 매핑. 실제 장비 정보는 검증 후 추가 |
| `config/chrony/10-network-nms.conf` | Ubuntu 호스트 NTP 서버 설정 원본. `/etc/chrony/conf.d/10-network-nms.conf`에 적용 |
| `scripts/incident_builder.py` | 구조화 로그를 읽고 사건 스냅샷을 만드는 Python 표준 라이브러리 처리기 |
| `config/systemd/network-nms-incident.*` | 처리기 1분 주기 실행용 호스트 서비스·타이머 원본 |
| `data/incidents/incident-snapshot.jsonl` | 사건 결과. 매 실행마다 원자적으로 갱신하며 Git 제외 |
| `/etc/rsyslog.d/10-remote.conf` | 호스트 서비스에 적용한 rsyslog 파일 |
| `/var/log/remote/network.log` | 기존 네트워크 로그 파일 |
| `/var/log/remote/network-events.jsonl` | 추후 Python Incident Builder 입력용 구조화 이벤트. `raw`에 수신 원문, `received_at`에 서버 수신 시각, NX-OS 형식의 `device_time_text`에 원문 장비 시각 포함 |

`/etc` 및 `/var/log/remote`는 Ubuntu 서비스가 사용하므로 프로젝트 외부에 있다. 프로젝트의 `config/rsyslog/10-remote.conf`와 `config/systemd/`를 원본으로 관리한다. 실제 systemd 유닛은 `/etc/systemd/system/`에 설치했다.

## 실행 및 확인

```bash
cd /root/Network_NMS
docker compose config --quiet
docker compose up -d
docker compose ps
rsyslogd -N1
```

서버 자체 시험 로그는 다음처럼 보낸다. 이 검증은 장비 연동 성공으로 기록하지 않는다.

```bash
logger -n 127.0.0.1 -P 514 -d -t nms-test 'NMS_PATH_TEST_고유문자열'
tail /var/log/remote/network.log
tail /var/log/remote/network-events.jsonl
```

Grafana: `http://192.168.0.8:3000`. 관리자 암호는 로컬 `.env`에만 있으며 화면이나 작업 기록에 적지 않는다. Explore → Loki에서 `{job="syslog",source_kind="network"}`를 검색하고 고유 문자열, 원 송신 IP, 시각을 대조한다. Loki는 호스트 포트가 없어 `docker compose exec loki` 또는 Grafana 데이터 소스를 통해 확인한다.

실제 NX-OS 로그는 Explore에서 Loki 데이터 소스를 선택한 다음 다음 쿼리로 찾는다. 시간 범위에 2026-11-17 11:15 KST가 포함되어야 이번 검증 로그가 보인다.

```logql
{job="syslog",source_kind="network",device="n9k-1"} |= "VSHD_SYSLOG_CONFIG_I"
```

Grafana 데이터 소스 경유 자동 검증 예시:

```bash
python3 scripts/verify_grafana.py NMS_PATH_TEST_20261117_A8
```

Incident Builder는 구조화 JSONL의 읽기 위치와 원본 레코드를 SQLite에 저장한다. 같은 장비·인터페이스의 관련 OSPF 이벤트를 링크 사건에 연결하고, 영향 대상별 부분·전체 복구와 재발을 추적한다. 분류 이벤트 및 미분류 집계도 별도 JSONL로 조회할 수 있다. 검증 명령, 예제 사건, 지원 범위와 PNET 시험 절차는 [분류·통합·복구 검증](incident-classification-validation.md)을 참조한다.

Ubuntu 호스트는 Chrony로 외부 NTP에 동기화하고 `192.168.255.254:123/UDP`에서 관리망 `192.168.255.0/24`의 NTP 요청을 받는다. 관리용 `ens35` 주소에만 바인딩되어 있으며 `ens33`에는 NTP 서버 포트를 열지 않았다. 설정 원본은 프로젝트의 `config/chrony/10-network-nms.conf`이고 실제 서비스는 `/etc/chrony/conf.d/10-network-nms.conf`를 읽는다. Ubuntu 24.04의 기존 `systemd-timesyncd`는 Chrony 설치 과정에서 교체됐다. [Ubuntu Chrony NTP 서버 안내](https://ubuntu.com/server/docs/how-to/networking/serve-ntp-with-chrony/)

```bash
systemctl is-active chrony
chronyc tracking
chronyc sources -v
chronyc accheck 192.168.255.2
ss -lunp '( sport = :123 )'
```

서버는 NTP 응답 모드 4, 유효한 계층과 UTC 전송 시각을 반환했다. NX-OS에서 `ntp server 192.168.255.254 use-vrf default`를 적용한 뒤 Ubuntu는 장비 `192.168.255.2`의 NTP 요청과 자신의 응답을 관측했다. 장비 `show ntp peer-status`에서 `.254`에 `*`(동기화 대상으로 선택), reach `377`, stratum `2`가 표시되고 `show clock`에 `Time source is NTP`가 나타나 **실제 장비 동기화를 확인했다**. `show ntp status`의 `Distribution : Disabled / No session`은 NTP 설정의 배포 세션 상태이며 동기화 실패를 뜻하지 않는다. 현재 Syslog 서버 설정은 기본 VRF를 사용하고 Ethernet1/1의 장비 주소 `.2`는 Ubuntu에서 ping 응답한다. 기존 mgmt0 `.1`은 현재 Ubuntu에서 ping 응답이 없어 관리 VRF를 NTP 경로로 가정하지 않는다. [Cisco Nexus NTP 검증 절차](https://www.cisco.com/c/en/us/support/docs/switches/nexus-9000-series-switches/221746-configure-network-time-protocol-on-nexus.html), [Cisco NTP 배포 상태 명령 설명](https://www.cisco.com/en/US/docs/switches/datacenter/sw/5_x/nx-os/system_management/command/reference/sm_cmd_show.pdf)

SNMP는 NX-OS 일반 포트 Ethernet1/1의 `192.168.255.2:161/UDP`을 30초마다 조회한다. Syslog용 mgmt0는 `192.168.255.1`을 사용한다. 현재 설정은 사용자가 선택한 SNMPv2c이며 읽기 전용 community는 Git 제외 대상 `.env`의 `SNMP_COMMUNITY`로 Telegraf에 전달한다. NX-OS에 해당 community가 적용된 뒤 실제 `sysUpTime`과 `sysName` 수집을 확인했다. Cisco NX-OS는 SNMPv3 `noAuthNoPriv`를 지원하지 않아 초기 시험은 중단했다. community 값은 이 문서나 저장소에 적지 않는다. [Cisco SNMP 설정 문서](https://www.cisco.com/c/en/us/td/docs/switches/datacenter/nexus9000/sw/106x/config-guides/sys-mgmt/cisco-nexus-9000-series-nx-os-system-management-configuration-guide-release-106x/m-configuring-snmp.html)

SNMP 수신 검증은 `docker compose logs --tail=30 telegraf`, `tcpdump -ni ens35 'host 192.168.255.2 and udp port 161'`로 요청·응답을 확인한다. Grafana Explore에서 InfluxDB 데이터 소스와 Flux를 선택하고 아래 쿼리로 실제 장비 지표를 확인한다.

```flux
from(bucket: "network-snmp")
  |> range(start: -15m)
  |> filter(fn: (r) => r._measurement == "snmp_system" and r.device == "n9k-1")
```

Telegraf 자체 상태는 `source_kind="collector"`, `device="network-nms"`로 같은 버킷에 저장한다. 이는 서버 내부 경로 시험용이며 NX-OS SNMP 수신 성공의 증거로 사용하지 않는다. InfluxDB와 Telegraf의 정확한 이미지 태그는 `compose.yaml`에 고정했다. [InfluxDB Compose 문서](https://docs.influxdata.com/influxdb/v2/install/use-docker-compose/), [Telegraf SNMP 플러그인 문서](https://docs.influxdata.com/telegraf/v1/input-plugins/snmp/)

인터페이스 상태와 원시 카운터는 IF-MIB의 `ifName`, `ifAdminStatus`, `ifOperStatus`, `ifHCInOctets`, `ifHCOutOctets`를 `snmp_interface`로 저장한다. Grafana Explore에서 InfluxDB 데이터 소스를 선택하고 다음 Flux 쿼리로 Ethernet1/1을 확인한다.

```flux
from(bucket: "network-snmp")
  |> range(start: -15m)
  |> filter(fn: (r) => r._measurement == "snmp_interface" and r.device == "n9k-1" and r.ifName == "Ethernet1/1")
  |> last()
```

`ifAdminStatus`와 `ifOperStatus`의 `1`은 up, `2`는 down이다. PNET NX-OS Ethernet1/1의 64비트 바이트 카운터는 CLI 값의 `2^32`배로 관측됐다. CLI `OutOctets=415825`와 같은 시점 SNMP 값의 상위 32비트 `415825`가 일치했고, `InOctets=631044`는 다음 SNMP 수집 시점 `631284`로 240바이트 증가했다. 32비트 표준 카운터 시험에서는 0이 나왔다. 원시 값은 InfluxDB에 그대로 보존하고, 아래 대시보드의 **이 장비·인터페이스 전용 Flux 쿼리에서만** `2^32`로 나눠 초당 비트로 변환한다. 2026-11-23 변경: CC1·CC2·SRV1(NX-OSv)도 15분 동안 모든 Ethernet·port-channel 차분이 빠짐없이 `2^32`의 배수였고(나누면 30초에 124~9,000바이트, mgmt0만 정상 카운터), NMS 대시보드 bps 패널은 network 환경의 inventory `os=nxos` 장비에 한해 `2^32` 배수 차분을 `÷2^32`로 보정해 그린다(`grafana_dashboards.high_word_fix()`). IOS·ASA와 합성 환경에는 적용하지 않고, 사건 판정의 counter_suspect(빌더 SNMP 근거)는 그대로다. CC의 CLI 카운터와 한 번 맞춰 보는 확인은 GRAFANA_CHECKLIST G-10. [IF-MIB 정의](https://datatracker.ietf.org/doc/html/rfc2863), [InfluxDB Flux 변화율 계산](https://docs.influxdata.com/influxdb/v2/query-data/flux/rate/)

NetFlow는 초기 실행 경로에서 비활성이다. `compose.yaml`의 `telegraf-netflow`는 `future-netflow` 프로필에만 남겨 두었고 일반 `docker compose up -d`에는 포함되지 않는다. UDP 2055 수신기는 현재 중지되어 있다. `config/telegraf/netflow.conf`와 `scripts/send_netflow_v9_test.py`는 과거 서버 시험 기록용으로 보존한다. `network-flow` 버킷의 기존 시험 데이터는 삭제하지 않았고 보존 기간은 무제한으로 변경했다. 해당 버킷의 기록은 실제 장비 통신 분석 결과가 아니다. Grafana에는 NetFlow 패널이나 0을 정상값으로 표시하는 대시보드가 없다.

PNET의 C9300v 두 후보(NX-OS 10.5(2), 9.3(8))는 NetFlow 지원 목록에 없고 장비에서 기능을 확인하지 못했다. [Cisco Nexus 9000v 10.5 기능 안내](https://www.cisco.com/c/en/us/td/docs/dcn/nx-os/nexus9000/105x/configuration/n9000v-9300v-9500v/cisco-nexus-9000v-9300v-9500v-guide-release-105x/m-overview.html), [Cisco 9.3(x) 플랫폼별 NetFlow 지원 목록](https://www.cisco.com/c/en/us/td/docs/switches/datacenter/nexus9000/sw/93x/system-management/b-cisco-nexus-9000-series-nx-os-system-management-configuration-guide-93x/b-cisco-nexus-9000-series-nx-os-system-management-configuration-guide-93x_chapter_0100011.html)

Grafana의 `Network NMS` 폴더에 [PNET NX-OS n9k-1 Ethernet1/1](http://192.168.0.8:3000/d/nms-n9k1-e11/pnet-nx-os-n9k-1-ethernet1-1) 대시보드를 프로비저닝했다. 운영 상태와 보정된 RX/TX 속도를 30초마다 갱신한다. 원본 JSON은 `config/grafana/provisioning/dashboards/n9k-1-ethernet1-1.json`이며, 대시보드가 재생성돼도 같은 UID로 복원된다. [Grafana 대시보드 프로비저닝 문서](https://grafana.com/docs/grafana/latest/administration/provisioning/)

저장 시각은 UTC를 기준으로 삼고 Grafana 기본 표시 시간대는 Asia/Seoul이다. Alloy는 서버 수신 시각을 Loki 인덱스 시각으로 사용한다. NX-OS 원문에는 `2026 Nov 17 02:15:51 UTC`가 있었고 서버는 이를 `2026-11-17 11:15:57 KST`에 받았다. 원문은 Loki 본문과 파일의 `raw`에 보존한다. 새로 들어오는 NX-OS 형식 로그는 JSONL의 `device_time_text`에도 원문 장비 시각을 별도 기록한다. `event_time`은 rsyslog가 해석한 시각으로, NX-OS의 이 형식에서는 수신 시각으로 대체되므로 장비 시각으로 간주하지 않는다. 기존 로그는 이 필드가 없으며 소급 변경하지 않는다. 현재 NX-OS는 Ubuntu NTP 서버를 동기화 대상으로 선택했다.

현재 장비 측 수신은 UDP 514이다. 장비가 TCP Syslog를 안정적으로 지원하면 동일한 원본 보존 규칙을 적용한 TCP 514 입력을 추가할 수 있다. UDP는 단순하지만 전송 확인과 재전송이 없고, TCP는 연결 상태를 확인할 수 있다. UDP에서 TCP로 바꾸기 전에 장비의 형식·프레이밍·ACL과 중복 전송 가능성을 시험한다.

Loki는 2026-11-19부터 compactor retention으로 14일(336h)을 보존한다(`config/loki/loki.yaml`, 이전 설정 `backups/loki.yaml.pre-retention-2026-11-19`). 14일이 지난 Loki 로그는 되돌릴 수 없게 삭제된다. rsyslog 원본 파일(`/var/log/remote`)의 순환 정책은 아직 정하지 않았고, 자동 삭제도 없다. 최근 확인한 루트 파일시스템 여유는 약 18GiB이다. 대량 장비 로그를 투입하기 전에 보존 기간과 디스크 증설 계획을 확정한다. Grafana는 현재 `192.168.0.8:3000`에 바인딩되어 있고 UFW는 비활성이다.

## 실기 확인 전 규칙 (unverified_format)

> 상태(2026-11-19): 합성 시험만 통과했고 실기 형식은 미검증이다. 위치는 줄 번호 대신 상수 이름과 `classify()`의 분기 조건으로 적는다(`grep -n` 으로 찾는다). vPC·HSRP 규칙은 토폴로지 연쇄 기능과 함께 추가했다(2026-11-19 반영).

아래 규칙은 실제 장비 로그를 보지 않고 일반적인 IOS·NX-OS 형식을 가정해서 만들었다. 이 규칙으로 만든 이벤트에는 `unverified_format: true`가 붙는다(NX-OS 대체 형식 진단은 `.diagnostics.jsonl`의 `diag_format`으로 구분). PNET에서 실제 원문을 확보하면 아래 위치를 원문에 맞게 고치고, `tests/test_ios_and_alnum_formats.py`의 예시 문자열을 실제 원문으로 바꾼다. 그 다음 `unverified_format` 표시를 지운다.

| 규칙 | 위치 (`scripts/incident_builder.py`) | 가정한 형식 | 확인 항목 |
|---|---|---|---|
| NX-OS 공백·영숫자 진단 | `DIAG_V1_SPACE` | `NMSDIAGV1 LINK ETH1x4` — `/`는 `x`(또는 `X`) | [체크리스트](eem/pnet-checklist.md) N-1, N-2, N-11 |
| NX-OS 완전 영숫자 진단 | `DIAG_V1_COMPACT`, trig 목록 `DIAG_TRIGS` | `NMSDIAGV1LINKETH1x4`. trig는 목록에 있는 값만, 인터페이스 접두어는 대문자만 | N-1, N-11 |
| IOS 링크 Down/Up | `IOS_LINK_UPDOWN`, 분기 `facility in {"LINK", "LINEPROTO"}` | `%LINK-3-UPDOWN: Interface Ethernet0/1, changed state to down` | I-6 |
| IOS 라인 프로토콜 | `IOS_LINEPROTO_UPDOWN`, 같은 분기, 보조 근거 처리 `integrate()`의 `state == "supporting"` | `%LINEPROTO-5-UPDOWN: Line protocol on Interface Ethernet0/1, changed state to down` | I-6 |
| IOS EEM 출력 | `HA_EM_APPLET`, 분기 `facility == "HA_EM"` | `%HA_EM-6-LOG: <애플릿명>: NMSDIAG v1 ...` | I-1 |
| NX-OS vPC Peer-link | `VPC_PEER_LINK`, 분기 `facility == "VPC"` | `%VPC-2-VPC_SUSP_ALL_VPC: Peer-link going down, ...` (복구 문구는 추정: `up`/`restored`) | vPC 실기 로그 확보 필요 |
| NX-OS vPC keep-alive (2026-11-21) | `VPC_KEEPALIVE`, 분기 `facility == "VPC"`(peer-link 분기보다 먼저), 종류 `vpc_keepalive_down` | `%VPC-2-PEER_KEEP_ALIVE_RECV_FAIL: In domain 10, VPC peer keep-alive receive has failed` / 복구 `... receive is successful` | INTEGRATION_CHECKLIST F-13 |
| err-disable (2026-11-21) | IOS `IOS_ERR_DISABLE`(`PM-4-ERR_DISABLE`), NX-OS `NXOS_ERR_DISABLED`(`ETHPORT-2-IF_DOWN_ERROR_DISABLED`) → `interface_link_failure`, `err_disabled` 이유 | `bpduguard error detected on Et0/1, putting Et0/1 in err-disable state` / `Interface Ethernet1/4 is down (Error disabled. Reason:BPDUGuard)`. 복구는 기존 링크 Up | F-12 |
| IOS 번들 재가입 (2026-11-21) | `IOS_EC_BUNDLE`, 분기 `facility == "EC" and code == "BUNDLE"` → suspended 멤버 복구 | `%EC-5-BUNDLE: Interface Et0/1 joined port-channel Po11` | F-11 |
| IOS OSPF ADJCHANGE (2026-11-23) | `classify()` OSPF 분기, ADJCHANGE에 `OSPF_NBRSTATE` 모양 허용 | `%OSPF-5-ADJCHANGE: Process 10, Nbr 10.254.0.2 on Ethernet0/0 from FULL to DOWN, ...` | F-15 |
| IOS STP guard (2026-11-23) | STP 분기 facility `SPANTREE` | `%SPANTREE-2-ROOTGUARD_BLOCK: Root guard blocking port Ethernet0/1 on VLAN0010.` | F-16 |
| 장비 재부팅 (2026-11-23) | `RESTART_SIGNALS`·`RESTART_TEXT`(`restart_signal()`) → `device_restart`(관찰), `annotate()`가 장비 장애 후보에 연결. 후보가 없으면 별도 `device_restart` 사건. NX-OS `ASCII-CFG`는 facility에 하이픈이 있어 `NXOS_SYSTEM_READY`로 따로 읽음 | `%SYS-5-RESTART: System restarted --` / `%SNMP-5-COLDSTART: SNMP agent on host X is undergoing a cold start` / `%ASCII-CFG-2-CONF_CONTROL: System ready` / `%VDC_MGR-2-VDC_ONLINE: vdc 1 has come online` / `%ASA-6-199002: Startup completed. Beginning operation.` | F-14, F-23 |
| MAC flapping (2026-11-23) | `IOS_MACFLAP`(`SW_MATM-4-MACFLAP_NOTIF`), `NXOS_MACMOVE`(`L2FM_MAC_MOVE*`) → `mac_flapping`(장비·VLAN당 1건, 15분 조용하면 자동 종료) | `Host 0050.7966.6800 in vlan 10 is flapping between port Et0/1 and port Et0/2` / `Mac 0050.7966.6800 in vlan 10 has moved from Eth1/4 to Eth1/5` | F-19, F-20 |
| SNMP CPU·메모리 임계값 (2026-11-23) | `resource_alerts.py` `THRESHOLDS`, `WINDOW` 5분, `MIN_SAMPLES` 3 → `cpu_high`·`memory_high` | 로그 원문 없음(SNMP 수치). IOS CPU는 S-10 확인 전까지 `unverified_format` | F-21, F-22, S-10 |
| ASA 라인 프로토콜 | `ASA_LINE_PROTOCOL`, 분기 `facility == "ASA" and code in {"411001", "411002"}` | `%ASA-4-411002: Line protocol on Interface GigabitEthernet0/2, changed state to down` (411003/411004 관리 Up/Down은 분류하지 않음) | ASA 실기 로그 확보 필요 |
| ASA Failover | `ASA_FAILOVER_CODES`(104001, 104002, 103001, 105005), 같은 분기 | `%ASA-1-104001: (Secondary) Switching to ACTIVE - ...`. 복구 메시지가 없는 단발 사건(`asa_failover`)으로 둔다 | ASA 실기 로그 확보 필요 |
| NX-OS HSRP 역할 변경 | `HSRP`(5번째 그룹 = reason), 분기 `facility == "HSRP_ENGINE"` | `%HSRP_ENGINE-5-GRPSTATECHANGE: Interface Vlan10 ... Grp 1 state changed from Standby to Active reason ...` | HSRP 실기 로그 확보 필요 |

- 장비별로 어떤 진단 형식을 보내는지는 `inventory.csv`의 `diag_format`(`v1` / `v1_space` / `v1_compact`)에 적는다. 서버는 세 형식을 모두 파싱한다. inventory 값과 다른 형식이 오면 진단은 그대로 연결하고 `format_mismatch: true`로 표시한다. NX-OS는 PNET에서 통과가 확인된 것이 영숫자 메시지뿐이어서 초기값을 `v1_compact`로 뒀다.
- IOS `LINEPROTO`는 관리자 shutdown에서도 나온다. 그래서 이 로그만으로는 사건을 만들지 않고, 같은 장비·인터페이스 링크 사건의 보조 근거(`supporting_line_protocol`)로만 붙인다. PNET 가상 링크에서 carrier가 유지된 채 프로토콜만 내려가는 경우에는 사건이 생기지 않는다.
- 관리자 shutdown 로그 `%LINK-5-CHANGED ... administratively down`은 분류하지 않는다.
- 인터페이스 이름은 `Ethernet<n>/<m>`, `GigabitEthernet<n>/<m>`(Gi, Gig), `Port-channel<n>`을 정규화한다(GigabitEthernet은 2026-11-19 ASA 규칙과 함께 추가). 그 밖의 이름(TenGigabitEthernet, Vlan 등)은 사건 대상이 아니다.
- HSRP: Active를 잃거나 preempt 없이 Active를 가져가면(상대 장애 의심) 사건으로 만든다. preempt 등 그 밖의 변화는 관측으로 둔다. 같은 그룹이 원래 역할로 돌아오면 복구다.

## 토폴로지 연쇄 장애 묶기

`config/topology-links.csv`를 실행할 때 읽어 사건을 묶는다. 장비명·포트·bundle 번호는 코드에 없다. CSV가 없거나 깨져 있으면 이 기능만 꺼지고 사건 생성은 계속된다(`topology=invalid`).

| 규칙 | 동작 |
|---|---|
| 같은 링크의 양쪽 로그 | 120초 안이면 한 사건(`topology_same_link`) |
| 같은 bundle 멤버 | 120초 안이면 한 사건(`topology_same_bundle`). bundle 상태는 **멤버 포트**로만 판정: 전부 Down = `down`, 일부 = `redundancy_degraded`. vPC 한쪽 peer의 Port-channel Down 로그만으로는 전체 장애로 보지 않는다 |
| vPC Peer-link | `link_role=vpc_peer_link` bundle의 멤버가 전부 Down이거나, vPC 메시지(미검증)만 있으면 `vpc_peer_link_down` |
| 장비 장애 후보 | 한 장비의 링크 중 3개 이상이 120초 안에 Down되고, 그 수가 포트가 알려진 링크의 50% 이상이며, 상대 장비가 2대 이상이면 `device_failure_candidate`. 항상 `confirmed: false`. 재시작 증거는 아직 분류하지 않는다 |
| verified=false | 사건 `topology.unverified_links_used`, `relations[].verified`, 병합된 근거의 `topology_relation.link_verified`에 남긴다 |

기준값은 `DEVICE_CANDIDATE_MIN_LINKS`, `DEVICE_CANDIDATE_MIN_FRACTION`, `DEVICE_CANDIDATE_MIN_NEIGHBORS`, 시간 창은 `WINDOW`(120초)다. 사건 `kind`는 판정 결과 중 가장 강한 것이다(장비 후보 > Peer-link > Port-channel > 이중화 저하). Port-channel 인터페이스 로그와 vPC 메시지는 같은 bundle의 멤버 포트가 관측되면 근거로만 쓰고 복구 판정에는 넣지 않는다(`counts_for_status: false`).

## 장애 시뮬레이터 (scripts/simulate.py)

> 2026-11-19 반영. 합성 시험 8/8 PASS. 같은 날 11:12 KST에 운영 Loki로 한 번 push했고, Grafana Loki 데이터 소스에서 135줄 모두 조회됨을 확인했다(WORKLOG).

실제 장비 없이 토폴로지 장애를 재현한다. 다음 순서로 동작한다.

1. `scenarios/*.yaml`을 읽어 `config/topology-links.csv`를 기준으로 OS별(NX-OS, IOS, ASA) Syslog JSONL을 만든다.
2. `incident_builder.py`를 별도 경로로 실행한다.
3. 시나리오에 적힌 기대 결과(`expect`)와 실제 결과를 비교한 리포트를 출력한다.

```bash
python3 scripts/simulate.py                       # 모든 시나리오
python3 scripts/simulate.py scenarios/cc1_total_down.yaml --eem --reorder shuffle --duplicate-rate 0.3 --delay 2
```

- **입력·출력:** inventory는 `config/inventory.synthetic.csv`만 쓴다(행이 전부 `environment=synthetic`이 아니면 거부). 매 실행마다 `data/validation/<날짜>/simulate/<실행ID>/<시나리오>/`를 새로 만들어 `input.jsonl`, 결과 JSONL 4종, `result.sqlite`를 따로 둔다. 같은 실행ID가 이미 있으면 `-2`, `-3`을 붙인다. `data/incidents`, `/var/log` 아래 경로는 거부한다.
- **시나리오 이벤트:** `port_down/up`(한쪽 장비 로그), `link_down/up`(양쪽 끝), `bundle_down/up`(bundle 멤버 전체), `device_down/up`(장비는 아무것도 보내지 않고 이웃만 자기 쪽 링크 Down을 보냄), `failover`(ASA), `raw`(원문 직접 지정). Port-channel Down 로그는 그 장비 쪽 멤버가 모두 Down이 되면 자동으로 만든다.
- **옵션** (YAML `options` 또는 CLI): `clock_skew_sec`(장비별 시각 오차, NX-OS `device_time_text`에만 영향), `delay_sec`/`jitter_sec`(도착 지연), `reorder`(none/reverse/shuffle), `duplicate_rate`, `eem`(inventory `eem_mode`·`diag_format`에 맞는 NMSDIAG 진단). `--seed`로 재현할 수 있다.
- **형식 주의:** IOS·ASA·vPC 로그 형식은 추정(`unverified_format`)이다. 시뮬레이터 결과가 통과해도 실제 장비 형식으로 검증된 것은 아니다.
- **Grafana에서 보기:** `--loki --loki-url http://<loki 컨테이너 IP>:3100`을 주면 `job="synthetic"`, `source_kind="synthetic"`, `environment="synthetic"`, `scenario`, `device` 라벨로 Loki push API에 직접 보낸다. Alloy(운영 `source_kind="network"` 스트림)를 거치지 않고, 운영 JSONL에도 들어가지 않으므로 운영 사건 생성 입력에 섞이지 않는다. 컨테이너 IP 확인: `docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' network-nms-loki-1`. `--loki`를 주면 기본 시각이 `now`가 된다(Loki는 너무 오래된 시각을 거부). Grafana 조회: `{source_kind="synthetic"}`, 시나리오별 `{source_kind="synthetic", scenario="cc1_total_down"}`. 시나리오 이벤트는 기준 시각(`now`)에서 `at`초 뒤로 찍힌다. 그래서 push 직후에는 뒤쪽 이벤트(예: 30초 뒤 복구)가 아직 조회 범위 밖일 수 있다. **push는 운영 Loki에 기록되므로 실행할 때마다 확인한다.**

## 사건의 SNMP 근거

`incident_builder.py --snmp-source influx|file`을 주면 링크 계열 사건마다 `snmp_evidence`를 붙인다. 대상은 사건의 장비·인터페이스이고, 대상이 Port-channel이면 그 멤버를, 대상이 bundle 멤버이면 그 Port-channel을 함께 본다. 명령행 기본값은 `none`(끔)이다. **운영 타이머는 2026-11-19부터 `--snmp-source influx --snmp-bucket network-snmp`로 실행한다**(`config/systemd/network-nms-incident.service`). 지금은 운영 카운터 포화 때문에 bps가 `counter_invalid`로 나온다.

- 조회: Flux로 장비 1대·시간 창 1개의 원시 샘플(`snmp_interface`의 IF-MIB 필드)을 가져오고, 계산은 Python에서 한다. 창은 사건 최초 시각 기준 직전 300초와 이후 120초다(`--snmp-window`, `--snmp-after`, `--snmp-poll`). bucket은 `--snmp-bucket`(운영 `network-snmp`, 합성 `nms_synthetic`)으로 고른다. 합성 inventory로 운영 bucket을 읽으려 하면 거부한다. 토큰은 환경변수 `INFLUX_TOKEN` 또는 `.env`에서 읽고 출력하지 않는다.
- 내용: `oper_before/after`, `state_change_at`, `state_change_lag_sec`, `syslog_vs_snmp`(`consistent` / `consistent_delayed` / `snmp_not_yet_updated` / `snmp_still_up` / `snmp_down_earlier` / `missing`, 대상 인터페이스만), 평균 `bps`(in/out 직전·이후), `traffic_change`(`stopped` / `maintained` / `decreased` / `increased` / `started` / `idle`), 오류·드롭 증가량, `gaps`, `counter_reset`, `counter_invalid`, `after_window_complete`.
- `counter_suspect`(2026-11-19): 30초 증가량이 0이 아니면서 2^32의 정확한 배수인 카운터는 상위 32비트만 움직이는 비정상 카운터로 본다. PNET n9k-1(NX-OS 가상) Ethernet 포트가 이렇다. 해당 필드는 `counter_suspect_fields`에 이름을 남기고 bps·오류 증가량을 내지 않는다(오류 필드 값은 문자열 `"counter_suspect"`). 상태(oper) 근거는 그대로 쓴다. 정상 카운터가 우연히 이 조건을 만족할 확률은 폴링 1회당 약 2^-32다. int64 최댓값으로 잘린 값은 계속 `counter_invalid`로 표시한다.
- 주의: n9k-1의 ifInErrors 같은 오류 카운터는 큰 쓰레기 값에 고정돼 있어 증가량이 0으로 나온다. 이 장비에서 오류 0은 "오류 없음"의 근거가 되지 않는다(PNET 실기 확인 필요).
- 데이터가 없으면 `missing`이고 0으로 채우지 않는다. 운영 SNMP는 오류·드롭 카운터를 수집하지 않으므로 운영 bucket에서는 4개 모두 `missing`으로 나온다. int64 최댓값으로 포화된 카운터(운영 n9k-1, 2026-11-17 19:39 KST 이후)는 `counter_invalid`로 표시하고 bps를 계산하지 않는다.
- InfluxDB가 응답하지 않으면 그 실행의 나머지 사건은 `status: unavailable`로 표시하고 사건 처리는 계속한다(`snmp_unavailable=N`).
- 시뮬레이터: `simulate.py --snmp`(또는 시나리오 `options.snmp.enabled`)가 운영과 같은 태그·필드 형식의 line protocol을 실행 폴더의 `snmp.lp`로 만든다. 기본은 이 파일로 builder를 돌린다(InfluxDB 불필요). `--influx`를 주면 `nms_synthetic` bucket에 쓰고 builder도 그 bucket을 읽는다(`network-snmp`, `network-flow`는 거부). 시나리오끼리 섞이지 않도록 InfluxDB에 쓸 때만 `sim_run=<실행ID>.<시나리오>` 태그를 붙이고, builder는 `--snmp-tag sim_run=...`으로 걸러 읽는다(운영 조회에는 이 필터가 없다). 시나리오 옵션: `poll_interval`, `poll_phase_sec`, `poll_lag_sec`(조회 지연), `gaps`(수집 공백), `counter_reset`, `error_burst`, `discard_burst`, `error_counters: false`(운영처럼 오류 카운터 없음), `counter_hiword: [장비]`(n9k-1처럼 옥텟 카운터가 상위 32비트로만 증가), `pre_sec`, `post_sec`.

## SNMP CPU·메모리 임계값 사건 (scripts/resource_alerts.py, 2026-11-23 3단계)

Syslog로는 보이지 않는 CPU 과부하·메모리 과다 사용을 사건으로 만든다. `--snmp-source`를 주면 기본으로 켜지고(`--resource-alerts off`로 끔), 운영 타이머도 같다.

- 판정: 빌더가 1분에 한 번 InfluxDB에서 CPU(`cpu_1min`)·메모리(`mem_used/(mem_used+mem_free)`, ASA는 `DP System memory` 풀만, NX-OS는 행 index 22/48 평균)를 Flux 1회로 읽고, 매 분 경계마다 직전 5분 평균을 장비 종류별 기준과 비교한다. 기준(제안값, F-21): NX-OS CPU 90%↑ 발생·80%↓ 해제, ASA·IOS CPU 80%↑·70%↓, 메모리 90%↑·85%↓. 해제 기준이 낮아(이력 현상 방지) 경계값에서 사건이 열렸다 닫혔다 하지 않는다. 2026-11-23 운영 평소값은 Nexus CPU 62~64%(1분 최고 81%)·메모리 73%, ASA CPU 19%·메모리 58%.
- 기록: 발생·해제만 SQLite `resource_records`(record_id = 장비·지표·상태·분의 해시)에 남기고, 장비별 현재 상태는 `resource_state`, 마지막 판정 분은 `resource_meta`에 둔다. 사건은 매 실행 이 기록에서 Syslog 이벤트와 같은 모양의 이벤트(kind `cpu_high`·`memory_high`, scope `cpu`·`memory`, message_code `SNMP-4-CPU_HIGH`·`SNMP-5-CPU_NORMAL` 등, raw는 "SNMP CC1 CPU 5분 평균 93.4% (기준 90% 이상, …)")로 다시 만든다. 그래서 재계산에 InfluxDB가 필요 없고 결과가 같다. SNMP 소스 없이 실행해도 저장된 기록은 사건에 들어간다(`resources=off`).
- 데이터 없음: 창 안 폴링 시각이 3개(`MIN_SAMPLES`) 미만이면 그 분은 판정하지 않는다. 장비·수집기 장애로 표본이 없을 때 사건을 열거나 닫지 않는다. InfluxDB 장애 시 아무것도 저장하지 않고 판정 위치도 그대로 두며(`resources=unavailable`), 다음 실행이 최대 60분(`CATCH_UP`)을 따라잡는다. 새 분 경계가 없으면 조회하지 않는다(`resources=idle`).
- IOS(IOL) CPU는 OLD-CISCO-CPU-MIB 값이 0이라(S-10) 판정은 하지만 이벤트에 `unverified_format`을 붙인다. IOS 메모리는 수집되지 않는다.
- 재부팅(2026-11-23): 같은 조회에서 `sysUpTime`도 읽어 값이 줄면(32비트 TimeTicks 한 바퀴는 제외) `device_restart` 관찰(`SNMP-5-UPTIME_RESET`, 부팅 추정 = 표본 시각 - 가동시간)을 저장한다. 장비별 마지막 표본은 `uptime_last`에 두어 오래 꺼져 있던 장비도 잡는다. Syslog 재부팅 로그와 같이 장비 장애 후보를 "재부팅 확인(SNMP 가동시간 초기화)"으로 만든다. 장비 장애 후보가 없는 재부팅(링크가 적은 WAN·ASA, 이웃 로그가 기준에 못 미친 짧은 재부팅)은 별도 "장비 재부팅" 사건이 된다. 한 번의 재부팅에서 나온 Syslog·SNMP 신호는 한 사건으로 묶이고, 복구 로그가 없는 종류라 15분간 새 신호가 없으면 자동 종료된다. SNMP 신호만 있으면 Discord 제목에 "(SNMP 가동시간 초기화만 확인)"을 붙인다(F-25). 부팅 직후 그 장비가 스스로 보고한 링크·Port-channel Down(재부팅 신호 -60초~+5분, `BOOT_PORT_BEFORE/AFTER`)은 따로 사건을 만들지 않고 이 사건의 근거(`port_state_at_boot`)와 영향 대상(`boot_report`, 상태 계산 제외)에 붙는다. WAN2 재부팅(2026-11-23) 때 연결 안 된 포트 5개가 부팅 직후 `notconnect`로 Down 보고돼 링크 장애 사건 5건이 열린 채 남았기 때문이다. 장애 후보가 재부팅을 가져간 경우(코어·access)에는 적용하지 않는다. SNMP 신호는 부팅 1~2분 뒤에 저장되므로, 그 사이에는 링크 장애 사건이 먼저 생겼다가 재부팅 사건으로 합쳐진다(Discord "합쳐짐" 수정, F-27). SNMP 에이전트만 다시 시작돼도 같은 값이 나오므로 raw에 그 점을 적는다(F-24).
- 사건은 일반 사건과 같이 AI 분석·Discord 알림·사건 이력을 거친다. 발생·해제 때만 기록이 생기므로 높은 상태가 이어져도 알림이 반복되지 않는다.

## VRF 구성 반영 (2026-11-25, 팀 문서 "최종 프로젝트 VRF 통신 정책"·Notion "VRF용 명령어 정리")

- `config/vrf-zones.csv`: 구역(Default·Dev·Guest·AWS·NMS·Internet) ↔ VRF ↔ 사용자 VLAN ↔ 연결 VLAN(210·213·216·220) ↔ ASA nameif ↔ 대역. 문서 기준이라 `verified=false`. 빌더 `--vrf-zones`(분류 fingerprint 포함), Grafana 생성기가 읽는다.
- CC HSRP 사건 대상에 `vrf_zone`(예: Vlan213 → Dev)을 붙인다. Discord·AI가 어느 VRF 게이트웨이인지 바로 알 수 있게.
- ASA SLA 경로 추적 `%ASA-6-622001: Removing/Adding tracked route …` → `wan_path_switch` 사건(Removing=active, Adding=recovered, unverified_format). ISP1(outside_a) 경로가 빠지고 outside_b 경로로 넘어간 것이다.
- ASA ACL 차단 줄(106023, 106100 denied)은 사건을 만들지 않고 미분류 사유 `vrf_policy_log`로 묶는다(정책이 정상 동작한 것). NMS 3 "VRF 구간별 ASA 차단 (정책 로그)" 표가 nameif를 구역 이름으로 바꿔 출발 구역 → 목적 구역별로 센다. 주소·포트는 보지 않는다(CLAUDE.md 범위).
- ASA 내부는 Gi0/2 서브인터페이스(INSIDE .210, DEV .213, GUEST .216, AWS .220)라 `config/interface-aliases.csv`에서 이 nameif들을 Gi0/2(CC E1/18 물리 링크)로 맞췄다. 예전 inside_a/inside_b와 토폴로지의 ASA Gi0/3 ↔ CC E1/19(이제 shutdown) 2행은 지웠다(CC1·CC2 링크 19 → 18, ASA 6 → 5).
- EEM(2026-11-25): OSPF 애플릿을 뺐다(정적 경로, OSPF 로그 0건). WAN은 ISP BGP(`NMS-BGP-DOWN`)와 Vlan201·202 HSRP(`NMS-HSRP-CHANGE`, `show standby brief`)를 켰고, CC HSRP 표식은 Active 상실과 인계를 모두 보낸다. 예상 장애 8가지와 잡는 방법은 EEM_CONFIGS.md "VRF 구성에서 예상 장애와 진단".
- IOS HSRP `%HSRP-5-STATECHANGE: Vlan201 Grp 201 state Speak -> Standby`(WAN2 실기 원문)를 `hsrp_role_change`로 분류한다. 원문에 preempt 이유가 없어 Active 상실만 사건, Active 인계는 관찰이다.
- 주소 충돌(2026-11-26, VRF 구성 기록 문제 #6·#7): ASA `405001 ARP response/request collision`(실기 원문)과 IOS `%IP-4-DUPADDR`(unverified_format)를 `address_conflict` 사건(장비·IP당 1건, 복구 로그가 없어 15분 조용하면 종료)으로 만든다. HSRP 가상 MAC(0000.0c9f.fXXX·0000.0c07.acXX)이 끼면 `hsrp_virtual_mac=true` — 게이트웨이 주소를 다른 장비가 쓰고 있다는 뜻이다. ASA nameif로 구역(`vrf_zone`)을 붙인다.
- EEM 추가 포트(2026-11-26): 연결표에 없는 WLC(CC1·CC2 E1/20)와 vDS(SRV1 E1/6) 포트의 링크 애플릿을 `config/eem-extra-ports.csv`로 만든다(`eem_configs.read_extra_ports()`).
- 문서의 관리 IP 계획(NMS .10, CC1 .11, ASA .21 …)은 지금 inventory(NMS .254, CC1 .21, ASAv11 .11 …)와 다르다. 문서에도 "가정한 값"이라 inventory는 바꾸지 않았다.

## 사건 상태 영속화 (scripts/incident_state.py)

사건 스냅샷 JSONL 4종은 지금처럼 records만으로 매번 다시 계산한다. 실행 사이에 유지해야 하는 값만 같은 SQLite 파일의 테이블 3개에 둔다. 빌더는 스냅샷을 쓴 뒤 같은 잠금 안에서 `reconcile()`을 실행한다. 이 단계가 실패하면 `state=error`만 출력하고 롤백하며, 스냅샷 기록은 그대로 둔다. AI와 Discord는 여기서 호출하지 않는다.

- `incident_state`: 사건 ID마다 1행. `lifecycle`(active / superseded / merged / orphaned), `analysis_hash`, `analysis_version`, AI 상태(pending / running / success / failed, 시도 횟수, 재시도 시각), Discord 메시지 ID, 마지막 알림 상태(detected / updated / partial_recovery / recovered / reclassified / merged)와 그 시각.
- `incident_alias`: 예전 ID → 현재 ID. ID가 여러 번 바뀌어도 항상 최신 ID를 가리킨다(`resolve()`).
- `incident_state_log`: 변경 기록. 추가만 한다.
- 해시 두 개
  - `analysis_hash`는 AI 재분석 여부를 판단한다(2026-11-23부터는 AI 시작 전까지만. 아래 "AI 묶음 분석"). 넣는 값: 영향 대상 구성, 깜빡임(Down 3회 이상), 복구 후 재발 여부, 토폴로지 판정(최대치 기준), 진단, SNMP 판정, 연관 후보 수. 넣지 않는 값: 사건 status, 대상별 현재 상태, 시각, ID, 수신 순서, bps 숫자.
  - `notify_hash`는 `analysis_hash`에 사건 status와 대상별 현재 상태를 더한 것이다. 그래서 부분 복구나 복구는 알림만 고치고 AI를 다시 부르지 않는다. `analysis_version`은 `analysis_hash`가 바뀔 때만 오른다.
  - SNMP가 `unavailable`이면 직전 SNMP 해시 부분을 그대로 쓴다.
- ID가 바뀔 때: 예전 ID(= 루트 event_id)가 새 결과의 같은 ID에 있는지, `merged_incident_ids`에 있는지, 근거 이벤트에 있는지 차례로 찾아 상태를 옮긴다. Discord 메시지 ID도 함께 옮겨 같은 메시지를 수정한다. 여러 행이 한 사건으로 합쳐지면 새 ID와 같은 행을 대표로 삼고, 없으면 가장 이른 행을 대표로 삼는다. 나머지 행은 `merged`가 되고 메시지 ID를 유지해 "병합됨"으로 수정한다. 어디에도 없으면 `orphaned`로 남기고 지우지 않는다. 알림이 나간 사건이면 "재분류됨"으로 수정한다.
- 알림: 감지 알림은 AI 결과를 기다리지 않는다. AI가 성공하면 같은 메시지를 `updated`로 수정한다. AI는 1·5·15분 간격으로 최대 3회까지 시도하고, 10분 넘게 running이면 실패 1회로 센다. 결과가 왔을 때 버전이 이미 바뀌었으면 그 결과는 버린다(2026-11-23부터 AI 시작 뒤에는 버전이 오르지 않아 생기지 않음).
- 출력 줄: `state=ok state_changes=N ai_due=N notify_due=N`. 같은 입력으로 다시 실행하거나 커서를 되감으면 `state_changes=0`이 되고 테이블은 바이트 단위로 같다.
- 대표 사건(2026-11-19 변경): 토폴로지로 병합할 때 대표 사건은 가장 이른 이벤트의 시각이 가장 이른 사건이다. 시각이 같으면 event_id가 작은 사건이다. 도착 순서를 바꿔도 사건 ID와 루트 장비가 같다.
- 남은 도착 순서 의존: 같은 루트 이벤트가 중복 수신되어 장비 시각까지 같으면, 둘 중 먼저 처리된 것이 사건 ID가 된다. 루트·종류·상태·해시는 같고, 두 이벤트 모두 근거에 있으므로 저장된 상태는 그대로 이어진다.
- 링크+OSPF 병합(2026-11-19 변경): 사건 ID는 링크와 OSPF 이벤트 가운데 가장 이른 시각의 이벤트다. 시각이 같으면 event_id가 작은 것이다. 이전에는 먼저 도착한 이벤트였다. 그래서 OSPF가 먼저 도착한 뒤 더 이른 링크 Down이 도착하면 ID가 링크 이벤트로 바뀐다. 예전 ID는 근거 이벤트로 남고, 상태는 `incident_alias`(earlier_root)로 옮겨진다. 예전 ID를 가리키는 기존 hex `NMSDIAG <id>` 마커도 그대로 붙는다.

## 처리 구조 (2026-11-19: SNMP 캐시, 분류 캐시, 인덱스, 5초 타이머)

- **실행 주기:** `network-nms-incident.timer`가 5초마다(`OnCalendar=*-*-* *:*:0/5`, `AccuracySec=1s`) 빌더를 실행한다. 기본 알림 10초 이내 요구를 맞추기 위해서다.
- **로그:** 빌더는 `--quiet-unchanged`로 실행된다.
  - 변화 없는 실행: 아무것도 출력하지 않는다.
  - 변화 있는 실행: 결과 줄을 `<5>`(notice)로 출력한다.
  - 10분마다: `<5>summary runs= changed= avg_ms= max_ms= slow=` 요약을 출력한다.
  - 오류: `<3>`로 출력한다.
  - 서비스의 `LogLevelMax=notice`가 systemd 자체의 실행별 Starting/Finished 줄도 거른다.
- **느린 실행:** 5초 이상 걸린 실행은 `<4>slow_run duration_ms= consecutive= slow_total=`를 남긴다. 연속 구간이 끝나면 `<5>slow_streak_end consecutive=`를 남긴다. 누적·연속·최대 연속 횟수는 SQLite `builder_meta`의 `run_stats`에 남고, `python3 scripts/incident_builder.py --run-stats`로 조회한다. 실행마다 행을 쌓지 않는다. 현재 시간대 집계는 `run_stats` 안에 두고, 시간이 바뀌는 첫 실행에서 지난 시간대를 `run_hourly`(실행 수, 평균·최대 ms, 실패 수, slow_run 수) 1행으로 남긴다. 30일이 지난 행은 그때 지운다(한 시간에 한 번만 함). 실패 수는 예외로 끝난 실행(별도 연결로 최선을 다해 기록)과 `state=error` 실행을 센다. 파이썬이 시작조차 못 한 실패는 systemd 쪽(`systemctl status`)에서만 보인다.
- **분류 캐시(B1):** 새 레코드만 분류해서 `record_events`(분류된 이벤트)와 `unclassified_groups`(분류 안 된 묶음)에 저장한다. 사건은 분류된 이벤트 전체로 매번 다시 계산한다. 빌더 코드, inventory, neighbors 파일이 바뀌면 캐시를 지우고 한 번 다시 만든다(출력 `classify_cache=rebuilt`). 캐시를 다시 만든 결과는 증분 결과, 그리고 records 전체로 처음부터 계산한 결과와 바이트 단위로 같다(테스트로 보장).
- **SNMP(A):** 장비·인터페이스·필드 조건을 Flux 첫 필터 하나로 보낸다. n9k-1 기준 사건당 504ms에서 20ms로 줄었다. 인터페이스 조건은 `normalize_interface`와 같은 이름 집합에 맞는 정규식이라 IOS 줄임 이름(Et0/0, Gi0/1, Po11)도 잡는다. 장애 시각 + 2분 + 90초가 지난 근거는 `snmp_evidence_cache`에 저장하고 다시 조회하지 않는다. `unavailable`은 저장하지 않는다. 캐시된 사건은 InfluxDB 장애 중에도 저장된 근거를 그대로 쓴다.
- **인덱스(C):** 부분 복구 검색, 링크↔OSPF 검색, 진단 후보, OSPF 연관 후보, 토폴로지 사건 쌍·장비 후보를 인덱스로 찾는다. 순서는 원래 반복과 같게 맞췄다. `tests/reference/`의 고정 기준본과 무작위 입력·시나리오·순서 섞기에서 출력이 같다(테스트로 보장).
- **AI 시작 가능 표시:** 빌더는 `incident_state.ai_ready_at`만 찍고, AI 호출은 다음 단계의 작업기가 한다. 표시 시점은 다음 셋 중 먼저 오는 때다.
  - 대상 인터페이스의 SNMP 판정이 `snmp_not_yet_updated`에서 벗어나고 **EEM 진단이 `pending`이 아닌** 첫 시점(2026-11-19 보강: 진단 대기 60초가 끝나며 바로 재분석되는 것을 막음)
  - 감지 후 60초
  - SNMP 근거가 없는 사건이면 즉시

  감지 알림은 AI를 기다리지 않는다.
- **AI 묶음 분석(2026-11-23 변경):** WAN2 재부팅 한 번에 사건 8건이 생기고 AI가 11번 호출된 뒤로 다음처럼 바꿨다.
  - **묶음:** 새 사건은 마지막 사건이 `AI_GROUP_GAP_SEC`(90초) 안에 감지된 묶음에 들어간다(`incident_state.ai_group` = 대표 사건 ID). 대표 사건 감지 후 `AI_GROUP_MAX_SEC`(300초)가 지나면 새 묶음을 시작한다. 시각만 보고 묶는다(연관 판단은 AI가 한다).
  - **호출:** AI는 대표 사건만 부른다. 위 시작 조건에 더해 묶음에 90초 동안 새 사건이 없을 때(늦어도 대표 감지 후 300초) 시작하고, 나머지 사건은 `same_burst_incidents`(사건당 로그 6줄까지)로 함께 넣는다. 프롬프트 15번이 묶음 전체를 하나로 설명하게 한다.
  - **나머지 사건:** AI를 부르지 않는다. 대표 결과가 오면 같은 `analyzed_hash`·상태를 받아 Discord에 같은 분석과 "같은 시각 사건 N건을 묶어 한 번 분석(대표 사건 … 기준)"이 표시된다. 대표가 병합되거나 사라지면 후속 사건을 따르거나 스스로 대표가 된다.
  - **재분석 없음:** `ai_ready_at`이 찍힌 뒤에는 `analysis_hash`가 바뀌어도 `analysis_version`을 올리지 않는다. 사건 1건(묶음 1개)에 AI는 한 번이고, 호출 중 바뀐 결과도 버리지 않는다(stale 없음). 실패 재시도(1·5·15분, 최대 3회)와 하루 상한은 그대로다.
  - 알림은 예전처럼 사건마다 나간다. 단일 사건의 첫 분석은 최소 90초 뒤로 늦어진다.
- **한계:** 사건이 1만 건 쌓이면 매 실행 8~9초가 걸려 5초 간격을 넘긴다. 대책 후보는 B2 사건 동결과 사건 조립 단계 최적화다. 현재 실습 규모에서는 해당하지 않는다(docs/perf-2026-11-19.md).

## Discord 알림 작업기 (scripts/notify_discord.py, 2026-11-19)

- **실행:** 빌더 서비스가 실행을 마칠 때마다 `ExecStartPost=-/usr/bin/systemctl start --no-block network-nms-notify.service`로 작업기를 띄운다. 작업기가 실패해도 빌더는 실패로 표시되지 않고 늦어지지도 않는다.
- **스크립트 기본값은 dry-run이다.** 보낼 요청을 `data/notify/dry-run.jsonl`에 (사건, 알림 종류, notify_hash)마다 한 번만 남기고, `incident_state`는 바꾸지 않는다. 운영 유닛은 2026-11-19부터 `--send`로 실제 전송한다(dry-run 설치로 확인한 뒤 사용자 승인).
- **메시지:** 사건마다 메시지 1개를 만들고(`?wait=true`), 그 뒤로는 같은 메시지를 PATCH로 고친다. 메시지가 삭제돼 404가 나면 사건 ID를 적은 새 메시지를 만들고 새 ID를 저장한다.
  - 모든 요청에 `allowed_mentions: {"parse": []}`를 넣어 @everyone·@here·역할 멘션이 울리지 않게 한다.
  - 합성 사건(inventory `environment=synthetic`)은 제목 앞에 `[SYNTHETIC]`를 붙인다.
  - 색: 감지 빨강, 이중화 저하 주황, 부분 복구 노랑, 복구 초록, 병합됨·재분류됨 회색.
  - 장비 장애 후보 사건은 제목에 후보 장비를 "(미확정)"과 함께 쓴다.
  - 영향 대상은 앞의 8개와 "외 N개"로 줄인다. Discord embed 제한(필드 1024자, 전체 6000자, 필드 25개)을 넘지 않는다.
  - Grafana Explore 링크: 사건 장비(장애 후보 장비 포함)의 Loki 로그를 장애 5분 전부터 지금까지 연다. 기본 URL은 `config/notify.yaml`의 `grafana_url`에 두고, 비어 있으면 링크 칸을 뺀다.
- **재시도:** 알림 한 건을 (종류, notify_hash)로 보고 1·5·15분 간격으로 다시 시도한다. 3회 실패한 뒤 감지·복구는 15분 간격으로 계속 시도하고, 갱신·부분 복구·병합됨·재분류됨은 포기한다. 429는 `Retry-After`가 5초 이하면 기다렸다가 한 번 더 보낸다. 전송·실패·포기 횟수는 `run_hourly`(notify_sent / notify_failed / notify_gave_up)에도 남는다.
- **안전 장치:** webhook 주소는 `DISCORD_WEBHOOK`(환경변수가 있으면 그 값만, 없으면 .env)에서만 읽고 출력하지 않는다. 합성 inventory로 운영 경로를 쓰면 거부한다. 합성 inventory로 `--send`를 하려면 `--allow-synthetic-send`가 필요하다. 한 번 실행에 보내는 알림은 `max_per_run`(기본 5)개까지다.
- 샘플: docs/notify-samples-2026-11-19.json(합성 시나리오 3개, 로컬 가짜 Discord가 받은 요청).

## GPT 분석 작업기 (scripts/ai_analyze.py, 2026-11-19)

- **실행:** 빌더 서비스의 `ExecStartPost`로 `network-nms-ai.service`를 띄운다. `ai_ready_at`이 찍히고 `ai_status=pending`인 사건만 처리한다(실행당 `max_per_run` 2건, KST 하루 `daily_max_calls` 50회). AI 실패는 빌더·Discord 알림을 막지 않는다.
- **스크립트 기본값은 dry-run이다.** `--call` 없이 실행하면 system prompt, payload, 응답 스키마, 추정 입력 토큰을 `data/ai/dryrun/<사건ID>-v<버전>.json`에 한 번씩 남긴다. 운영 유닛은 2026-11-19부터 `--call`로 실제 호출한다(합성 시나리오 확인 후 사용자 승인).
- **하루 상한:** KST 하루 `daily_max_calls`(50)에 걸리면 남은 사건은 시도 횟수를 세지 않고 다음 날 0시까지 미룬다. Discord AI 칸은 "오늘 AI 분석 한도 초과 — 기본 정보로 판단"으로 한 번 고치고, 다음 날 분석이 끝나면 결과로 다시 고친다.
- **판단 기준(프롬프트):** 확신 확정(재시작·관리자 shutdown 로그, EEM 출력 같은 직접 증거일 때만, 코드로도 강제) / 높음(독립 근거 여럿) / 중간(단일 출처·일부 누락) / 낮음(시간 일치뿐). 다른 이벤트의 결과는 원인이 아니라 영향(derived_events)으로 연결한다. 영향은 운영자 언어로 쓰고, 장애 후보 장비는 콘솔/PNET 확인을 먼저, 명령은 살아 있는 이웃에서 그 장비 OS 문법으로 제안한다. 시나리오별 기대 판단: tests/ai_expectations.json.
- **설정:** `config/ai.yaml` — 모델(`gpt-5.5-2026-04-23`, 날짜 고정 스냅샷), 타임아웃 90초, 출력 토큰 상한(숨은 추론 포함 3000), `reasoning_effort`, 하루 상한, payload 상한 12000자, Loki push 주소. 예산 기준은 100회 약 10달러(호출당 최악 약 0.11달러, 가격은 공식 표로 재확인 필요).
- **키:** `OPENAI_API_KEY`(환경변수가 있으면 그 값만, 없으면 .env)에서만 읽는다. 출력·로그·payload·SQLite·Loki에 남기지 않는다.
- **payload:** 사건 요약, 영향 대상, 원본 로그 줄, EEM 진단, SNMP 판정(`counter_suspect`·`counter_invalid`는 숫자를 빼고 상태만), 토폴로지(verified 표시), 누락 목록. 상한을 넘으면 EEM 출력 → EEM 항목 → 토폴로지 세부 → 로그(최소 10줄) → 영향 대상 순으로 줄이고 `truncated`에 적는다.
- **응답:** 한국어 JSON 스키마 고정(strict) — `confirmed_facts`, `cause_candidates`(확신·한 줄 근거·미확정 부분), `derived_events`(결과 이벤트와 그 이유), `impact`, `caution`, `missing_data`, `first_actions`(실행 장비), `check_commands`(장비 OS별), `recovery_suggestions`(설정 변경 여부). 받은 뒤 스키마로 다시 검사하고, 맞지 않으면 실패 1회로 센다.
- **저장·표시:** 전체 결과는 SQLite `ai_results`(응답한 정확한 모델명·토큰 사용량 포함), 요약은 Loki `source_kind=incident_summary`(Loki 컨테이너 IP로 push, 실패해도 분석은 유지). Discord는 같은 메시지의 AI 칸을 "원인 (확신) — 근거 / 미확정 / 영향(결과 이벤트 연결) / 먼저 할 일 1)~3)(실행 장비, 읽기 전용 명령만)"으로 고치고, 꼬리말에 "AI 분석은 추정이며 확정이 아님"을 한 번 넣는다. 실패하면 "AI 분석 실패 — 기본 정보로 판단"을 적는다.
- 샘플: docs/ai-dryrun-samples-2026-11-19/(합성 시나리오 3개).

## Grafana 대시보드 (scripts/grafana_dashboards.py, 2026-11-20)

`Network NMS` 폴더의 대시보드 5개는 `scripts/grafana_dashboards.py`가 `inventory.csv`, `config/inventory.synthetic.csv`, `config/topology-links.csv`로 만든 provisioning JSON(`config/grafana/provisioning/dashboards/nms-*.json`)이다. Grafana의 파일 프로비저닝이 30초마다 다시 읽으므로 재시작이 필요 없고, 화면에서 고친 내용은 저장되지 않는다(`allowUiUpdates: false`). inventory·토폴로지가 바뀌면 `python3 scripts/grafana_dashboards.py`를 다시 실행한다(`--check`는 불일치만 확인).

| 대시보드 | 내용 |
| --- | --- |
| NMS 1. 전체 현황 (`nms-overview`) | 열린 사건 수(감지·부분 복구·합계), 최근 사건 10건(사건 ID → 사건 이력), 장비별 마지막 로그 수신·로그 수, SNMP 응답 상태(응답 중 / 응답 없음 / 데이터 없음), 역할(core/access/wan/firewall/server-sw)별 로그 수 |
| NMS 2. 장비 상세 (`nms-device`) | CPU·메모리(수집 미구성 표시), 인터페이스 관리/운영 상태표, In/Out bps, 오류·드롭, 카운터 상태(counter_suspect·counter_invalid·리셋), 이 장비의 최근 로그 |
| NMS 3. 로그·진단 (`nms-logs`) | 장비·이벤트(정규식) 조건의 Syslog, 메시지 코드별 로그 수, NMSDIAG 진단 로그와 수, 미분류 레코드·묶음 수와 사유 |
| NMS 4. 인터페이스 트래픽 (`nms-traffic`) | SNMP bps·오류·드롭, Port-channel 멤버별 bps(토폴로지 bundle 기준), Top Talker·IP/서비스별 통신은 "수집 미구성(후속 확장)" 텍스트 |
| NMS 5. 사건 이력 (`nms-incidents`) | 사건 목록(ID·종류·상태·진행·루트 장비·영향 대상 수·확신·AI 원인 요약·분석 버전·최초/최근 시각), 선택한 사건의 상태 변화·관련 원본 로그·AI 결과 전문 |

- **환경 변수:** `environment=network`이면 Loki `source_kind="network"`와 InfluxDB `network-snmp`, `synthetic`이면 `source_kind="synthetic"`과 `nms_synthetic`을 본다. 사건 이력은 `{source_kind="incident_summary", environment="$environment"}`. 가상화 로그(`source_kind=virtualization`)는 어느 쿼리에도 들어가지 않는다.
- **데이터 없음 ≠ 0:** 패널마다 noValue 문구를 둔다. bps는 counter_invalid(int64 최댓값)·counter_suspect(정확히 2^32 단위 증가)·리셋 표본을 빼고 빈칸(insertNulls)으로 그린다. SNMP 응답 상태는 표본이 없으면 "데이터 없음", 120초보다 오래되면 "응답 없음"(**제안값**).
- **사건 이력 데이터:** `scripts/incident_summary.py`가 AI 작업기 실행마다 바뀐 것만 Loki에 보낸다 — `record=state`(사건 상태가 바뀔 때마다 한 줄), `ai`(AI 결과 전문), `evidence`(사건의 원본 로그 줄, 원래 시각), `open`(열린 사건 수), `unclassified`(미분류 수). open·unclassified는 바뀌지 않아도 1시간마다 다시 보내므로 "기록 없음"은 작업기가 멈췄다는 뜻이다. 보낸 항목은 SQLite `loki_sync`에 남겨 실패한 것만 다시 보낸다. Loki 보존 기간(14일)이 사건 이력 화면의 한계다.
- **장비 장애 후보의 루트 장비:** 후보 장비(예: CC1)로 표시한다. 그 장비는 로그를 못 보내므로 첫 로그는 이웃 장비에서 온다(`first_log_device`).
- **Discord 링크:** `config/notify.yaml`의 `incident_dashboard_uid: nms-incidents`가 있으면 Discord의 Grafana 링크가 사건 이력 대시보드를 그 사건 ID·환경·장애 5분 전부터 연다(비우면 Explore).
- **검증 도구:** `python3 scripts/verify_dashboards.py network|synthetic [--device CC1] [--incident ID] [--from now-1h]`는 모든 패널·변수 쿼리를 Grafana API로 실행해 정상 / No data / 오류를 표로 낸다(읽기 전용, 오류가 있으면 종료 코드 1, 표 변환은 실행하지 않음). 합성 데이터가 필요하면 `python3 scripts/dashboard_synthetic.py --loki-url http://<Loki 컨테이너 IP>:3100`이 시나리오 3개(CC1 E1/4 Down→복구, 1F1 업링크 전체 Down, CC1 전체 Down)를 한 파이프라인으로 흘려 Loki `source_kind=synthetic`, InfluxDB `nms_synthetic`, 사건 이력을 만든다(`data/validation/` 아래만 사용, OpenAI 호출 없음, `--ai-replay 시나리오=결과파일`로 이전 결과 재사용 가능).
- **성능 메모:** Flux는 저장소 단계로 내려가는 필터만 쓴다(`contains()`와 행마다 `dict.get`은 각각 시간 초과·60초가 걸려 쓰지 않음). 실장비 연결 후 확인 항목은 [GRAFANA_CHECKLIST.md](../GRAFANA_CHECKLIST.md)(G-1~G-9).

### 왓탭식 화면 개편 (2026-11-26)

- NMS 1 전체 현황 맨 위 "네트워크 지도": 토폴로지 지도(Grafana node graph, layered). 장비 고리 = SNMP 응답(초록·빨강·회색), 선 = 양쪽 포트 ifOperStatus(전부 up 초록, 하나라도 down 빨강·굵게, 없음 회색). 노드·엣지는 `topology_map()`이 inventory·config/topology-links.csv·config/interface-aliases.csv로 만든다(keepalive 행은 제외). 왼쪽에 역할별 장비 수(응답/전체)와 최근 주요 로그(심각도 0~4, ASA 711004·CDP mismatch 제외), 아래에 장비 응답 타일(장비마다 초록/빨강, ICMP 핑은 수집하지 않음).
- NMS 2 장비 상세 맨 위: 인터페이스 요약(전체·Link Up·Link Down·Admin Down), 지금 트래픽이 큰 포트 8개, 장비 전체 처리량(물리 포트 합).
- 로그 패널: Syslog 심각도(%FAC-<0~7>-)를 Grafana level로 바꿔 왼쪽 색 막대(critical·error·warning·info), 좁은 패널은 "장비 + 메시지"만(`SHORT`). NMS 3에 수준별 로그 수 막대.
- ASA 106014(Deny inbound icmp)도 VRF 구간별 차단 표와 미분류 `vrf_policy_log`에 넣었다.
- 2026-11-26 사용자 피드백 8개 반영(NMS 1): 토폴로지를 Grafana canvas로 바꿔 PNET 그림 배치(위→아래 ISP·WAN·ASA·CC·access/서버 스위치, access 왼쪽·SRV 오른쪽)로 고정했다. 장비 사각형 색 = SNMP 응답, 선 색 = 양쪽 포트 ifOperStatus(`canvas_status_query`의 n_/e_ 값 0 없음·1 정상·2 down). 장비 응답은 작은 "온라인 상태" 타일(누르면 NMS 2), 최근 주요 로그는 전체 폭. "열린 사건 (누르면 목록)"은 0이면 초록·1 이상 주황이고, 감지·부분 복구·합계를 누르면 NMS 5가 그 상태(`status` 변수)의 진행 중 사건(`lifecycle` 변수)만 보여 준다. "최근 사건"은 날짜(YYYY/MM/DD)·시각(HH:mm) 분리, AI 원인 요약을 넓히고 확신은 좁혔다. 역할별 로그 수는 파랑(색은 위험 뜻이 아님), 오류 로그 수는 0 초록·1 이상 주황·20 이상 빨강이고, 둘 다 누르면 NMS 3이 그 역할(`role`)·수준(`level`) 로그만 보여 준다. "SNMP 응답 상태 (현재)" 표는 지도·타일과 겹쳐 뺐다.
- 2026-11-26 사용자 피드백(NMS 2~5) 반영:
  - NMS 2 장비 상세: 인터페이스 요약을 전체·사용 중(초록)·다운(회색)·shutdown(어두운 회색) 순으로. 트래픽이 큰 포트 표는 현재 처리량(bps)과 기간 누적량(바이트). 장비 전체 처리량은 포트별 평균 → 합으로 고쳐 수신·송신 두 선. CPU·메모리는 현재값 블록(배경 추이). 인터페이스 상태는 운영 상태 하나(관리자 shutdown은 "shutdown"으로 표시). 포트별 트래픽은 '인터페이스' 변수와 범례 클릭으로 포트 선택. 오류·드롭은 늘어난 포트 표(한 폴링 100만 초과는 카운터 이상으로 제외). 최근 로그는 메시지만.
  - NMS 3 로그·진단: 왼쪽 위 수준별 비율(도넛), 로그 수(전체·위험·주의·안전·ASA 차단)와 AI 분석 횟수, 이벤트 종류, 전체 폭 Syslog. ASA ACL 차단(106014·106023·106100)은 `LEVEL`에서 수준 `deny`(심각도 숫자와 무관, error 아님). VRF 차단 표는 작게, 옆에 차단 원본 로그, 표 숫자를 누르면 deny만. NMSDIAG·미분류는 맨 아래 접힌 행(관리용).
  - NMS 4 인터페이스 트래픽: NMS 2와 겹치지 않게 연결 링크별 트래픽(topology-links.csv의 상대 장비·포트, 상태, 현재·누적), Port-channel 멤버, 오류·드롭 추이, 카운터 판정.
  - NMS 5 사건 이력: 사건 목록 → 사건 요약(항목별 표) · 타임라인(원본 로그와 "▶ NMS 판단" 줄을 시간순으로, 판단 줄 직전 로그가 상태 변화의 이유) · AI 분석을 문장으로(원인 후보·영향·확인된 사실·먼저 할 일·확인 명령·복구 제안·부족한 자료). 원본 상태 표와 AI JSON은 접힌 행.
  - NMS 1: 최근 주요 로그와 역할별 오류 수에서 ASA 차단 제외. `verify_dashboards.py`는 접힌 행 안의 패널과 custom 변수 기본값도 본다.
  - 2026-11-26 16:20(사용자 승인): Telegraf에 ifHighSpeed(링크 속도, Mbps, 1.3.6.1.2.1.31.1.1.1.15) 추가·재시작, 14대 모두 수집. NMS 2 트래픽이 큰 포트·NMS 4 연결 링크 표에 사용률(수신·송신 중 큰 쪽 ÷ 링크 속도, 50% 주황·80% 빨강)과 링크 속도. IOS(IOL) 포트는 장비가 10 Mbps로 보고한다.
  - NMS 1 토폴로지(2026-11-26 16:40, 사용자 요청으로 node graph 복귀): Grafana 13.2 node graph는 노드 프레임의 `fixedx`·`fixedy` 필드(모든 행에 값)가 있으면 자동 배치 대신 그 좌표에 놓는다(13.2 번들에서 확인). `graph_positions()`가 PNET 그림처럼 위→아래(ISP·WAN·ASA·코어, 아래 왼쪽 access·오른쪽 서버 스위치) 좌표를 원점 중심으로 만든다(패널은 원점을 가운데로 열림). 선을 누르면 링크 이름(mainstat)·상태(secondarystat)·포트 짝(detail__포트)이 나오고, 장비 이름은 NMS 2 링크. 짝 링크(WAN Po1·ASA·CC Po1·SRV Po200)도 선으로 그린다. 메뉴의 항목 이름은 Grafana가 필드 원래 이름(mainstat 등)으로 보여 준다. 자동 배치(layered)는 왼쪽→오른쪽만 된다.
  - NMS 5 타임라인(2026-11-26 17:40): "▶ NMS 판단" 줄을 누르면 아래에 그 판단에 쓰인 최근 원본 로그(log_1~log_8, "MM/DD HH:MM:SS 장비 %FAC-…", KST)가 펼쳐진다. scripts/incident_summary.py가 상태 기록에 `evidence_lines`(최근 8줄)·`evidence_total`을 넣고, 대시보드는 `| json log_N="evidence_lines[N-1]" | keep … | drop log_N=""`로 상세 창에 그 줄만 남긴다. 그 전에 기록된 판단 줄에는 없다(재전송하지 않음: 같은 판단이 지금 시각으로 다시 찍히기 때문).

### EEM 고도화 — 장애 유형별 설계 (2026-11-27)

- 실제 로그(2026-11-20~27 Loki)로 장애 유형을 7개 분류·21개 유형(물리·링크, 묶음·vPC, L2 제어, 게이트웨이·주소, 외부·경로, 방화벽, 장비)으로 나누고 EEM·서버 사건을 맞췄다. 표는 EEM_CONFIGS.md "장애 유형 분류와 EEM".
- 서버 분류 보강(실기 원문): NX-OS `IF_DOWN_INITIALIZING`·`IF_DOWN_NONE`(이더넷)과 `ETH_PORT_CHANNEL-5-PORT_SUSPENDED`를 링크 장애로(`NXOS_PEER_DOWN_CODES`, `NXOS_SUSPENDED`). 전에는 `IF_DOWN_LINK_FAILURE`만 받아 CC 쪽 근거가 빠졌다. 운영 재생: 사건 29건 그대로, 1F1 e0/1 사건에 CC1 E1/5가 붙고 11-21 CC Po11 사건이 1F1 장비 장애 후보로 정리됨, AI 재분석 없음.
- EEM: NX-OS 링크 애플릿이 실제 Down 문구 4종과 LACP suspended를 잡고 `bootflash:nms-diag.log`에 show 결과를 남긴다(Port-channel·vPC·HSRP 표식도). IOS `NMS-LINK-FLAP`(2분 안에 Down 3번). STP 분쟁 애플릿은 조건부(access LACP 정상화 후, 지금은 CC1이 하루 약 340번 분쟁), ASA EEM은 선택(disk0 파일). 실기 확인 E-10~E-13.

### EEM v2 — 생애주기·key=value (2026-11-27, 사용자 설계 검토·결정 반영)

- 메시지: IOS `NMSDIAG v2 trig=<유형> st=<상태> [if=] [키=값 ...] test=0|1`(값은 장비에서 regexp로 꺼내 NA 기본값, 핵심 값을 못 꺼내면 `st=PARSEFAIL`, 원본 show는 `unix:nms-diag.txt`), NX-OS `NMSDIAGV2<유형><상태><대상>`(bootflash 증거에 `show clock`·`show logging last 5`). 파서 `parse_nmsdiag`가 v1·v2를 모두 받고 모르는 키는 `diag_values`에 보관.
- 결정: 복구는 원본 로그 기준(EEM `st=UP`은 복구 시점 값 보조, 감지 창 밖이어도 사건 마지막 이벤트+60초까지 붙음). 하트비트 10분, 25분 침묵이면 "수집 경로 끊김"(`collection_path_lost`, 하트비트를 한 번이라도 보낸 장비만) → Discord, AI 안 함. `send log` 모의 시험(`LAB_SIM_ONLY` → `test=1`)은 "EEM 모의 시험"(`eem_test`, POINT) → Discord만, AI 안 함(`incident_state.AI_SKIP_KINDS`, AI 묶음에서도 제외). CC 대표 HSRP는 Vlan210 Grp 210(inventory `hsrp_rep`). 하루 로그 2만 줄 허용(하트비트 약 2,000줄).
- 새 trig 연결: LACP·ERRDIS → 링크 장애, BOOT → 장비 재부팅. inventory `diag_format`은 IOS `v2`, NX-OS `v2_compact`(v1 생성 경로는 남아 있음). 장비 적용 전, 검증 T1~T10·체크리스트 E-14~E-20.

### 토폴로지 갱신 — ASA 재구성·인밴드 (2026-11-28)

- PNET 그림과 ASA·WAN show run 기준으로 `config/topology-links.csv`를 53행으로 바꿨다. ASA `outside_a`는 Port-channel2(Ethernet0+Ethernet3, LACP, VLAN 201)로 각 WAN의 Port-channel2(e0/0+e0/3)와 묶이고, ASA Port-channel1(Ethernet1+Ethernet2)은 CC E1/18·E1/19로 간다(서브인터페이스 INSIDE .210·DEV .213·GUEST .216·MGMT .255). Failover는 Ethernet4(FO)·Ethernet5(STATE). 예전 Gi0/x·outside_b·cross 링크(WAN1↔ASAv12)는 지웠다. CC 쪽은 Port-channel30(사용자 확인)이라 fw_core 행 bundle을 Po30으로 두었다(ASA 쪽 번호는 Po1, 한 열에 한쪽만 적을 수 있어 로그가 많은 CC 쪽을 씀). 재생 결과 Po30 Down과 멤버 E1/18·19 장애가 한 사건으로 묶여 321 → 78건.
- `config/interface-aliases.csv`: ASA SNMP ifName(nameif) → outside_a=Port-channel2, INSIDE·DEV·GUEST·MGMT=Port-channel1, FO=Ethernet4, STATE=Ethernet5. 그래서 ASA `411002 … Interface outside_a`는 이제 ASA Port-channel2 장애(`port_channel_down`)로 분류된다.
- 빌더 `ASA_ETHERNET`: ASA 한 자리 포트(Ethernet0~7)를 정규화한다(전에는 토폴로지 키가 소문자 원문이라 ASA 물리 포트 로그가 링크와 맞지 않았다).
- Grafana 토폴로지: NMS 서버 노드(SRV1 E1/7 아래, "수집 서버")를 추가했고, 역할별 장비 수에서는 뺀다. ASA Failover 선은 SNMP ifName FO·STATE로 상태를 본다.
- 운영 재생: 사건 778 → 315건. CC1·CC2 E1/19(ASA 링크)가 11-27~28에 수백 번 깜빡여 링크마다 따로 열리던 사건 463건이 같은 링크 사건으로 합쳐졌다(Discord 메시지 "병합됨" 수정).

### 사건 수동 완료와 알림 기준 시각 (2026-11-30)

- `scripts/incident_close.py` list / close / undo / history. 완료는 `data/incidents/manual-closes.jsonl`에 한 줄을 덧붙이고(삭제 없음), 빌더가 그때 열려 있던 대상에 복구 이벤트(`NMS-5-MANUAL_CLOSE`)를 넣는다. 근거는 그대로 남고, 같은 자원이 다시 장애가 나면 새 사건이 된다. 사건에 `closed_by.reason=manual`, Discord에는 "수동 완료(누구): 이유"가 붙는다. 읽지 못한 줄은 경고만 내고 건너뛴다.
- Grafana 버튼(2026-11-30): NMS 1 최근 사건·NMS 5 사건 목록의 "처리" 열 → `scripts/close_web.py`(network-nms-close-web.service, 192.168.0.8:3001). 화면에서 이유를 확인하고 "완료"를 누르면 같은 `manual-closes.jsonl`에 한 줄이 붙는다("완료 취소"는 undo). 주소가 바뀌면 유닛의 `--bind`와 생성기 `CLOSE_URL`을 함께 고친다(테스트가 불일치를 잡는다).
  - 로그인: 쿠키는 포트를 가리지 않으므로 브라우저가 `grafana_session`을 3001에도 보낸다. 요청마다 Grafana `/api/user`·`/api/user/orgs`로 확인하고 Admin·Editor만 허용한다. 비밀번호를 받거나 저장하지 않고 쿠키를 기록하지 않는다. 기록되는 사람은 `로그인@접속 IP`다. Grafana에서 확인하지 못하면 열지 않는다(503).
  - 방어: Host·Origin 확인, 로그인별 HMAC 토큰, 본문 4KB 제한, iframe 금지. 유닛은 `ProtectSystem=strict` + `ProtectHome=read-only`(strict만으로는 /root에 쓸 수 있다)로 쓰기 가능한 파일이 `manual-closes.jsonl` 하나뿐이고 `.env`는 막혀 있다. 이 파일을 새 inode로 교체(복원)하면 서비스를 다시 시작한다.
- `config/notify.yaml`·`config/ai.yaml`의 `start_after`: 그 시각 전에 감지된 사건은 Discord·AI 대상에서 뺀다(DB는 그대로). 두 파일의 값을 같게 둔다.
- 빌더 타이머는 5초 격자가 아니라 빌드가 끝난 뒤 5초다(`OnUnitInactiveSec`). 빌드가 5초를 넘으면 `After=`가 걸린 Discord·AI 유닛이 시작하지 못했기 때문이다.

### 증거 수집과 GPT 입력 연결 (2026-12-01, 수집 켜짐·GPT 입력 꺼짐)

- `scripts/evidence_collect.py`가 사건 장비와 이웃(최대 4대)에 config/collect.yaml의 show 명령을 Ansible(별도 Docker 이미지)로 보내고 `data/evidence/<사건>/evidence.json`에 남긴다. 자세한 구조와 켜는 순서는 docs/ansible-design.md 11장.
- `ai_analyze.py`: `ai_feed: true`일 때만 payload에 `collected`, 시스템 프롬프트에 `COLLECTED_PROMPT`가 더해진다. 꺼져 있으면 입력과 프롬프트가 예전과 같다(운영 사건 597건으로 비교, 차이 0). 수집을 기다리는 시간은 `ai_ready_at`부터 최대 `max_wait_sec`. 늦게 온 수집은 다시 분석하지 않는다.
- 사건 이력(Loki) 상태 줄: 상태 표가 스냅샷 파일보다 앞선 순간에는 기록하지 않고 다음 실행으로 미룬다(`behind`). 전에는 옛 상태를 올리고 완료로 표시해 복구된 사건이 Grafana에 열림으로 남을 수 있었다(597건 중 5건).
- 수집 출력 다듬기(2026-12-01): GPT에 줄 때 범례·구분선을 빼고, 표 형태 명령은 사건의 포트(대상·링크 양 끝·묶음) 줄만 남긴다(`trim`, 뺀 줄 수는 `other_ports_omitted`). 10분 재사용 중에도 **없는 명령만** 더 묻는다(`sessions_per_cooldown` 3번까지, 출력마다 받은 시각 `at`).

## L2 장애 자동 대응과 Ansible (2026-12-02~03)

### 감지기 (scripts/detector.py, network-nms-detector.service)

- 입력은 빌더와 같은 `/var/log/remote/network-events.jsonl`이다. `LineReader`가 파일을 바이트 단위로 따라 읽으며 줄마다 빌더와 같은 event_id(sha256(경로:dev:inode:바이트 위치: + 줄)[:20])를 계산한다(2026-12-03). 처음 켤 때 과거 줄은 읽지 않고, 로그 회전을 따라간다.
- 분류(`classify()`): 링크·Port-channel·vPC·err-disable(bpduguard 등)·MAC flapping·ASA failover. 장애마다 config/collect.yaml의 읽기 전용 show 명령으로 Ansible 진단(diagnose.yml)을 돌린다. 진단 결과는 `data/evidence/diag/<작업>_<장비>.json`, 작업 시작·끝은 `data/automation/automation-events.jsonl`과 Loki `source_kind=automation`.
- 폭주 방지: 같은 장비·종류·포트 쿨다운, 일반 장애는 장비당 30분에 1번, MAC flapping은 장비+VLAN 10분, 장비당 동시 작업 1개, 하루 상한(우선 종류 제외), 정지 스위치 파일(`KILL_SWITCH`).
- 자동 복구는 **한 가지 경우만**(2026-12-02 사용자 승인): access 스위치의 사용자 포트(config/remediation.yaml `user_ports`)가 BPDU Guard로 err-disabled 되고, 같은 스위치의 다른 포트가 함께 막히지 않았을 때. `loop.hold_sec`(30초) 동안 기다린 뒤 판정해 장비를 뺄 시간을 준다. 최근 10분 안에 사람이 설정을 바꿨으면 하지 않는다. 같은 포트는 30분 안에 다시 시도하지 않는다.
- 복구 플레이북(port_recover_telnet.yml): 입력 검사 → 증거 저장 → 아직 bpduguard로 막혀 있을 때만 `interface`·`shutdown`·`no shutdown`(설정 저장 안 함) → 5초 간격 6번 상태 확인 → `recovered` / `reblocked` / `not_errdisabled` / `failed` 판정.
- 루프(같은 스위치 10초 안에 bpduguard 포트 2개 이상)는 hold를 기다리지 않고 바로 판정하고, 자동 복구하지 않는다. 루프 추적 진단만 돌리고 사람이 원인을 없앤 뒤 승인 복구한다.
- 작업 기록에는 작업을 일으킨 로그 줄의 event_id를 `trigger_event_ids`로 남긴다(2026-12-03, 그 이전 작업에는 없음).

### 승인 복구

- CLI: `python3 scripts/detector.py --approve 1F1 Et2/2 --cause l2_loop --by 이름 [--dry-run]`. 이력에 `mode=manual`·`approved_by`가 남고, 감지기의 자동 복구 횟수 기록은 건드리지 않는다.
- 웹: Grafana 사건 표 "처리" → "포트 승인 복구" → `scripts/close_web.py` `/recover`. Grafana Admin·Editor 로그인, CSRF 토큰, Origin·Host 확인. 화면은 사건 ID만 받고 장비·포트·원인은 사건 스냅샷의 열린 port_block에서 계산한다. 페이지는 요청 파일 `data/remediation/approval-requests.jsonl`에 한 줄만 쓰고 자격증명은 없다. 감지기 `WebApprovals`가 다시 검증한 뒤 점검(dry_run)을 하고, 10분 안에 "아직 차단됨"일 때만 승인 복구 1번을 허용한다.

### 사건 연결

- `scripts/remediation_view.py`: 사건의 err-disable 근거로 `port_block`(원인·루프 여부·루프 포트), 자동화 기록으로 `remediation`(작업·방식·승인자·결과·걸린 시간)을 붙인다. 같은 포트의 다음 차단 전까지만 연결한다. 사건 종류는 interface_link_failure 그대로이고, Grafana·Discord 표시만 "포트 차단(BPDU Guard)"·"L2 루프 의심"으로 바꾼다.
- AI(`AUTOMATION_PROMPT`, 포트 차단 사건만): 원인 제거 → Grafana 승인 복구를 제안하고 shutdown 명령은 제안하지 않는다. 승인자 이름·주소는 보내지 않는다. 포트 차단 사건은 같은 장비 포트 차단끼리만 AI 묶음을 만들고(`burst_key()`) 15초 조용하면 분석한다.

### Ansible 작업을 사건에 붙이기 (Grafana NMS 5·6)

- 사건 증거 수집(evidence_collect.py)은 처음부터 사건 ID로 저장되어 incident_summary가 명령·출력을 `record=collected`로 보낸다(파일 버전당 1번).
- 감지기 작업은 `trigger_event_ids` 중 하나가 사건 근거에 있을 때(link `trigger`) 또는 remediation_view가 연결한 복구(link `remediation`)일 때만 `record=ansible_job`(작업당 1번, 끝난 뒤)과 결과 파일의 `record=ansible_output`으로 보낸다. 시간이 가깝다는 이유로는 붙이지 않는다. 승인자는 로그인 이름만 보낸다.
- 지난 시각으로 처음 보내는 줄은 Loki가 받아 두지만, 쿼리어가 인제스터에는 최근 3시간만 묻기 때문에(`query_ingesters_within: 3h`) 청크가 디스크로 내려간 뒤(약 30분) 보인다.
- Grafana 패널은 `label_format detected_level="unknown"`(출력의 "input error" 때문에 ERROR로 보이던 것), `dedupStrategy: exact`(같은 줄이 두 번 들어간 경우), 흐름 패널의 `job_extracted`(스트림 라벨 job="nms"가 JSON job을 가림)를 쓴다.

### 사건 처리기 속도 (2026-12-03)

- 1단계: 엔터티·포트별 사건 목록에서 소유를 잃은 사건을 조회 때 정리(결과 불변).
- 2단계: 분류 캐시에서 읽은 이벤트(`CachedEvent`)는 저장된 JSON에서 `_datetime`만 뺀 문자열을 스냅샷 줄로 재사용하고, 스냅샷은 크기 먼저·바이트로 비교한다. 한 번 돌고 끝나는 프로세스라 `main()`에서 GC를 끈다(메모리 늘지 않음 확인).
- 운영 1회 약 41~45초 → 26~30초. 운영 복사본 재생에서 스냅샷 4개 파일 바이트 동일, 사건 상태 동일. 빌더 파일을 바꾸면 분류 캐시 지문이 바뀌어 첫 실행만 캐시를 다시 만든다(약 100초).
- 재생할 때 입력 파일을 그냥 복사하면 파일 식별자가 달라 모든 줄을 새로 넣는다. 복사본을 운영 입력과 같은 식별자로 읽는 재생 래퍼를 썼다(WORKLOG 12-03).

## Ansible 정기 작업

### 정기 설정 백업 (scripts/config_backup.py, 2026-12-06)

- 사용자 승인(2026-12-06): CC1·CC2·SRV1·SRV2(SSH)·1F1(telnet)에서 `show running-config`, `show startup-config`, `show version` 세 명령만 하루 1번 읽는다. 장비 목록·명령은 config/backup.yaml, 계정 이름·이미지·telnet 장비는 config/collect.yaml을 같이 쓴다.
- 명령 검사 두 곳: 파이썬 `check_backup_command()`(세 문자열과 정확히 같아야 함, 파이프·추가 인자 거부)와 플레이북 assert(`nms_commands | reject('in', nms_backup_allowed)`). 설정 파일에 다른 명령이 하나라도 있으면 로그인 전에 멈춘다. 사건 증거 수집(evidence_collect.py `check_command()`, collect.yml)은 지금도 running-config를 거부한다. `ansible_inventory()`·`run_ansible()`에 선택 인자 `checker`만 더했고 기본값은 그대로 `check_command`다.
- 비밀값: `evidence_collect.mask()`·`secret_values()`를 그대로 쓰고, 그 앞에 설정 줄 규칙을 하나 더 둔다. 설정 줄은 `password 5 $5$…`처럼 형식 숫자 뒤에 해시가 오므로 `mask()`만 쓰면 해시가 남는다. 그래서 첫 비밀 키워드(password·secret·community·key·key-string·md5·priv 등) 뒤를 줄 끝까지 `***`로 바꾸고, 키워드가 없는 자리(`snmp-server host … version 2c <community>`, IOS `standby N authentication <키>`)와 `$n$…`·긴 `0x…` 값도 가린다. 가린 결과만 저장한다.
- 저장: `data/configs/<장비>/<KST 시각>-<running|startup|version>.txt`(0600, 폴더 0700). 직전 저장본과 비교해 다를 때만 새 파일을 만든다. 비교에서 빼는 줄(`!Time:`, `Current configuration : N bytes`, `! Last configuration change at`, uptime 등)은 config/backup.yaml `ignore_lines`다. 장비·종류별 30개를 넘으면 오래된 것부터 지운다(이 스크립트가 만든 이름 형식의 파일만). 디스크가 95% 이상이면 로그인하지 않고 멈춘다.
- 결과 요약 `data/configs/last_run.json`: 장비별 `status`(ok/partial/failed/unreachable/missing), 종류별 `changed`(true/false, 읽지 못하면 null과 `error`), 새 파일이면 `diff_lines`(직전 저장본과 달라진 줄 수), `startup_differs_lines`(저장 안 한 변경 줄 수, 참고용). 읽지 못한 것은 "변경 없음"으로 쓰지 않는다.
- 정지: 감지기 정지 스위치(data/remediation/STOP)가 있거나 remediation.yaml `enabled: false`면 로그인하지 않는다(사용자 지시). AI·Discord·Loki로는 아무것도 보내지 않는다.
- 실행: `python3 scripts/config_backup.py plan`(접속 없음), `run --dry-run`(검사만), `run`, `show CC1 [--cat running]`. 타이머 원본 config/systemd/network-nms-backup.{service,timer}(매일 04:00 KST, `Persistent=true`). 설치는 하지 않았다(WORKLOG 2026-12-06에 설치 명령).
- 이미지: 플레이북이 이미지 안에 복사되므로 `docker build -t network-nms-ansible:1 ansible`로 다시 만들었다(패키지 층은 캐시 그대로, 새 패키지 없음). 이전 이미지는 `network-nms-ansible:1-pre-backup-2026-12-06` 태그로 남겼다.
- 시험: tests/test_config_backup.py(합성), `scripts/ansible_selftest.py`(가짜 NX-OS·IOS 장비에 SSH로 두 번 백업: 가림, 0600, 두 번째는 시각 줄만 달라 새 파일 없음, 죽은 장비는 unreachable). telnet 경로(1F1)는 가짜 장비가 없어 PNET에서 처음 확인한다(INTEGRATION_CHECKLIST B-1~B-3).
- PNET 실측(2026-12-06 16:42 KST): 5대 모두 ok, 49.9초. 저장 파일에 `$n$`·0x 해시와 .env 비밀값 0건, 1F1 telnet running은 `end`로 끝남. 실기에서 두 가지를 고쳤다: NX-OS `!No configuration change since last restart` 줄(running·startup 1줄 차이 → 비교 제외), 기본 `rmon event … trap public`(community 위치 → 가림). 두 번째 실행은 5대 모두 "같음". 그 직후 16:44부터 PNET 전체가 응답하지 않아(백업은 show만 읽음) 그 사이 실행은 unreachable/failed로 남았다.

### 변경 작업 전후 비교 (scripts/change_verify.py, 감지기, 2026-12-06)

> **지금은 꺼 둠** (2026-12-06 사용자 결정, 실장비 미검증): config/verify.yaml `enabled: false`. 켤 때는 `true`로 바꾸고 감지기를 재시작한 뒤 INTEGRATION_CHECKLIST B-4·B-5를 확인한다. 꺼져 있으면 감지기는 변경을 기다리지 않고, 매일 백업도 상태 명령 없이 세 명령만 읽는다.


- 사람의 설정 변경 로그(감지기 `CONFIG_CHANGE`, Ansible 계정 자신의 변경은 제외)를 보면 감지기의 `ChangeWatcher`가 그 장비를 기다린다. 첫 로그에 바로 **참고 스냅샷**(reason start, 기준점 아님)을 남기고, 마지막 변경 뒤 `remediation.yaml limits.recent_config_change_sec`(600초) 동안 새 변경이 없으면 **사후 점검**을 1번 한다. 기다리는 중 새 변경이 오면 다시 기다린다. 같은 장비의 진단·복구 작업과는 겹치지 않고(busy), 정지 스위치(STOP)가 있으면 시작하지 않는다. 대상·명령은 config/verify.yaml(CC1·CC2·SRV1·SRV2·1F1).
- 상태 스냅샷은 show 출력에서 뽑은 **구조화 값만**: NX-OS `show vpc brief`(peer·keep-alive·peer-link·vPC별 상태), `show port-channel summary`(Po별 플래그·멤버), `show hsrp brief`(그룹별 역할), `show mac address-table count`(합계, PNET 실기 확인 필요), `show cdp neighbors`(포트별 이웃). IOS는 `show etherchannel summary`, `show standby brief`, `show cdp neighbors`. 원문은 `evidence_collect.mask()`로 가려 data/verify/<장비>/raw에 따로 둔다. 읽지 못한 절은 `error`로 남기고 비교하지 않는다("비교 못 함"으로 표시, "차이 없음"으로 쓰지 않음).
- 사후 점검은 `config_backup.backup()`을 그 장비 하나로 부르면서 상태 명령을 같은 컨테이너 실행에 싣는다(backup.yml assert: 백업 세 명령 + 일반 show만, running-config 등은 세 명령 밖에서 거부). 그래서 설정 백업도 함께 남고, 메시지에는 직전 백업과의 **가린 설정 diff 줄 수만** 붙인다(내용은 서버에만). 이 실행의 요약은 data/configs/last_verify_backup.json이라 매일 요약(last_run.json)을 덮지 않는다.
- 기준점(data/verify/<장비>/baseline.json): (1) 매일 백업(`config_backup.py run`)이 같은 실행에서 읽은 상태, (2) 사후 점검이 차이 없음·비교 못 한 절 없음으로 끝나면 그 스냅샷, (3) 기준점이 없으면 첫 사후 점검 결과(`no_baseline`). 차이가 있으면 기준점은 그대로 둔다(다음 매일 백업까지 같은 차이를 다시 알린다). 참고 스냅샷은 기준점이 되지 않는다.
- 결과는 data/verify/results.jsonl(0600)에 status `changed`/`no_change`/`no_baseline`/`missing`로 남는다. 빌더가 `changed`만 `change_verification` 이벤트로 읽어(운영 inventory일 때만, `--change-results`) 사건 1건을 만든다(POINT_KINDS: 15분 조용하면 자동 종료). AI 대상이 아니고(`AI_SKIP_KINDS`) Discord 1메시지에 "작업 전후 차이"(예: "Po13 멤버 Eth1/9 사라짐", "HSRP 110(Vlan110) Active→Standby", "vPC 13(Po13) up→down", "CDP 이웃 1F2(Eth1/6) 사라짐", 큰 MAC 수 변화), 비교 못 한 절, 설정 diff 줄 수, 기준점 시각, 가린 변경 로그 줄 마지막 3개를 붙인다. 근거: 결과 사건의 event_id를 감지기 작업이 미리 `trigger_event_ids`에 넣으므로 NMS 6이 작업을 사건에 붙이고, 사건에는 변경 로그 줄의 빌더 event_id(`config_change_event_ids`)가 들어간다(시간만으로 묶지 않음).
- 아무것도 되돌리지 않는다. 판단과 조치는 사람이 한다. 감지기 유닛 ReadWritePaths에 data/verify·data/configs를 더했다.
- 시험: tests/test_change_verify.py(실제 PNET 출력 샘플로 파서, 차이 문구, 기준점 규칙, 대기 타이머 재시작, 진단과 겹침, 정지 스위치, 변경 로그 가림, 빌더 이벤트), `scripts/ansible_selftest.py`(가짜 장비: 참고 스냅샷 → 첫 사후 점검 기준점 → 두 번째 차이 없음, 죽은 장비 missing).
