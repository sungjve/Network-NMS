# 트러블슈팅

## TS-001: rsyslog 후보 설정을 프로젝트 경로에서 직접 검사할 수 없음

- **증상:** `rsyslogd -N1 -f /root/Network_NMS/config/rsyslog/10-remote.conf`가 `Permission denied`로 종료.
- **원인:** rsyslog 프로세스가 `/root` 하위 설정 파일을 열 수 없음. 후보 파일 자체는 `0644`이나 `/root`는 `0700`이다.
- **해결:** 비활성 복사본을 `/etc/rsyslog.d/nms-validation.tmp`에 놓고 동일 명령으로 검사.
- **증빙:** 2026-11-17 검사 결과 `End of config validation run. Bye.`. 이후 실제 서비스 파일에 적용하고 전체 설정 검사 및 데이터 경로를 별도로 검증했다.

## TS-002: 초기 구조화 이벤트 파일이 JSON이 아님

- **증상:** 첫 서버 시험 로그 후 `network-events.jsonl`에 중괄호 안의 값만 출력되어 JSON 파싱 실패.
- **원인:** rsyslog `option.jsonf="on"` 목록 템플릿의 각 필드에 필요한 `format="jsonf"`를 지정하지 않았다.
- **해결:** 값의 JSON 이스케이프와 줄 끝을 명시한 문자열 템플릿으로 변경. 잘못된 첫 시험 기록은 삭제하지 않고 `backups/network-events.invalid-2026-11-17.txt`에 보존.
- **증빙:** 변경 후 A7·A8을 포함한 5개 레코드가 `json.loads`로 파싱되고 각 원문·송신 IP·시각 필드 확인.

## TS-003: 지속 TCP 연결에서 두 번째 이후 로그가 Loki에 즉시 나타나지 않음

- **증상:** 첫 시험 로그 A1은 Grafana에서 조회됐으나 A2·A3은 파일에는 있고 Loki 쿼리에는 없음. Alloy에 직접 보낸 A4는 즉시 조회됨.
- **원인 판단:** rsyslog의 기본 줄바꿈 프레이밍과 Alloy TCP Syslog 수신 사이의 연속 메시지 구분 문제. TCP 패킷 캡처에서는 rsyslog가 1514로 데이터를 보내는 것이 확인됐다.
- **해결:** rsyslog `omfwd`에 `TCP_Framing="octet-counted"`를 적용하고 RFC 5424 템플릿의 끝 줄바꿈을 제거.
- **증빙:** rsyslog 전체 문법 검사 통과. 연속 전송한 A7·A8이 Grafana 데이터 소스에서 각각 1건 조회됐고 컨테이너 재생성 후에도 조회됐다.

## TS-004: PNET NX-OS 로그의 초기 미수신과 ping 실패

- **증상:** 네트워크 장비 로그가 `/var/log/remote/network.log`와 Grafana에 없음.
- **확인 결과:** Ubuntu UFW는 이미 `inactive`이며 호스트 입력 정책은 `ACCEPT`. rsyslog는 UDP 514 수신 대기 중. `ens35`에서 25초간 ICMP·목적지 UDP 514 패킷 0건. 사용자가 제공한 NX-OS `show logging server` 결과는 `Logging server: disabled`.
- **초기 원인 및 조치:** NX-OS의 원격 Syslog 서버가 disabled였음. 사용자가 `logging server 192.168.255.254 6 use-vrf management`를 적용해 enabled, UDP 514 상태를 확인했다.
- **Syslog 해결:** 사용자가 NX-OS에서 설정 이벤트를 발생시킨 뒤 `192.168.255.1` 출발 로그가 `/var/log/remote/network.log`와 JSONL에 기록됐다. Grafana Loki 데이터 소스에서 `device=n9k-1` 스트림의 `%VSHD-5-VSHD_SYSLOG_CONFIG_I`를 조회했다. 2026-11-17 11:15:57 KST 수신분의 원문에는 장비 시각 `02:15:51 UTC`가 있다.
- **남은 문제:** NX-OS의 ping 요청은 서버에 도착하고 서버의 응답도 송신되지만 NX-OS는 timeout으로 보고한다. 양쪽 ARP는 정상적으로 학습했다. 서버에서 NX-OS로 보낸 ICMP 5건은 NX-OS `mgmt0`의 Ethanalyzer에 표시되지 않았다. 서버→NX-OS 유니캐스트가 중간 가상 네트워크에서 누락될 가능성이 있으나 정확한 위치는 확인되지 않았다.
- **다음 검증:** 가상화 담당자가 PNET Cloud/브리지와 Ubuntu `ens35`의 연결 포트 그룹·VLAN을 확인하고, 중첩 NX-OS MAC으로 향하는 유니캐스트 전달 설정을 점검한다. vSS에서는 포트 그룹 Promiscuous Mode, vDS에서는 MAC Learning과 관련 보안 정책이 검토 대상이다. [Broadcom 중첩 네트워크 문서](https://knowledge.broadcom.com/external/article/440372/virtual-switch-portgroup-configuration-f.html) PNET·ESXi 설정은 네트워크 담당자가 직접 변경하지 않는다.
- **증빙 상태:** `192.168.255.1` 장비명 매핑과 실제 Syslog 수신을 검증했다. Ubuntu 방화벽과 ESXi 설정은 변경하지 않았다. ICMP 실패 원인은 미확정이다.

## TS-005: SNMPv3 조회가 timeout

- **증상:** Telegraf `inputs.snmp`가 `192.168.255.1:161/UDP`의 `sysUpTime` 조회에서 `request timeout`을 기록한다. `snmp_system` 장비 지표는 아직 확인하지 못했다.
- **원인 조사:** 사용자가 NX-OS에 `nms-monitor`를 생성했고 `show snmp user`에 `Auth no`, `Priv no`, `network-operator`가 표시됐다. `show snmp`는 프로토콜 Enabled이나 입력 패킷 0건이었다. 서버 `ens35` 캡처에서는 SNMPv3 discovery 요청 5건이 NX-OS MAC `50:15:66:02:8c:00`으로 전송됐고 응답은 0건이었다. 앞선 ICMP 조사에서도 서버→NX-OS 유니캐스트가 장비 Ethanalyzer에 표시되지 않았다. 요청의 실제 장비 도착 여부는 아직 확인되지 않아 원인은 미확정이다.
- **해결·다음 검증:** NX-OS Ethanalyzer에서 UDP 161 요청이 보이는지 확인한다. 보이지 않으면 가상화 담당자와 PNET·가상 스위치 전달 경로를 조사한다. 보이면 NX-OS의 SNMP 응답·카운터와 서버 캡처를 대조한다. 응답이 확인된 다음 Telegraf 로그, InfluxDB `snmp_system`, Grafana Flux 조회를 순서대로 검증한다.
- **증빙:** Telegraf 1.40.3 설정 로드·InfluxDB 출력 로드 성공. `tcpdump -nne -i ens35 'host 192.168.255.1 and udp port 161'`에서 요청 5건·응답 0건. Telegraf 자체 상태 지표는 InfluxDB 및 Grafana에서 조회됐으나 장비 지표는 미검증이다.
- **Ethernet1/1 추가 시험:** 사용자가 일반 포트에 `192.168.255.1/24`를 추가한 뒤 서버 ARP의 MAC이 `50:02:8c:00:1b:08`로 변경됐다. 이 MAC에서 서버로 ICMP 요청이 도착하고 서버의 ICMP 응답은 송신된다. 서버에서 새 MAC으로 보낸 ICMP·SNMPv3 discovery 요청에는 응답이 없다. 기존 mgmt0도 같은 IP를 사용하므로 포트별 별도 IP가 필요하다. Ethernet1/1 링크·PNET Cloud 연결과 장비 수신 카운터 확인을 기다리는 중이다.
- **별도 IP 재시험:** 사용자가 Ethernet1/1을 `192.168.255.2/24`로 변경했고 링크·프로토콜 up을 확인했다. 서버는 `.2`의 MAC을 `50:02:8c:00:1b:08`로 학습했으나 일반 ping 3/3 실패, SNMPv3 discovery 요청 2건 송신·응답 0건이었다. Telegraf 대상을 `.2`로 변경해 재생성했으나 시험에서 `sysUpTime` timeout. 일회성 진단에서 `.2`의 이더넷 목적지 MAC을 브로드캐스트로 지정하면 ping 2/2 성공했다. 설정은 즉시 삭제했다. 따라서 서버→중첩 장비 유니캐스트 전달 문제의 근거가 강해졌지만 SNMP가 응답하지 않는 원인은 장비 수신 카운터 확인 후 판단한다.
- **가상화 담당자에게 전달할 점검 자료:** Ubuntu `ens35` MAC `00:50:56:b7:83:ff`, NX-OS Ethernet1/1 MAC으로 관측한 `50:02:8c:00:1b:08`, 서버 목적지 `192.168.255.2`, UDP 161. PNET VM의 Cloud/브리지와 연결된 가상 스위치 포트 그룹에서 중첩 MAC을 향한 유니캐스트가 전달되는지 확인한다. ESXi vSS를 사용한다면 Promiscuous Mode, vDS라면 MAC Learning 및 관련 보안 정책이 검토 대상이다. 정확한 설정은 가상화 담당자가 실제 토폴로지에 맞춰 판단한다. [Broadcom 중첩 MAC 전달 설명](https://knowledge.broadcom.com/external/article/440372/virtual-switch-portgroup-configuration-f.html). 서버에서 ESXi 설정은 변경하지 않았다.
- **경로 해결 및 SNMPv3 원인:** 사용자의 포트그룹 변경 후 서버→Ethernet1/1 `192.168.255.2` ICMP 3/3 성공. SNMPv3 엔진 ID discovery에는 NX-OS가 Report를 보냈지만 `noAuthNoPriv` GET에는 응답이 없었다. [Cisco NX-OS 문서](https://www.cisco.com/c/en/us/td/docs/switches/datacenter/nexus9000/sw/106x/config-guides/sys-mgmt/cisco-nexus-9000-series-nx-os-system-management-configuration-guide-release-106x/m-configuring-snmp.html)는 SNMPv3 `noAuthNoPriv` 미지원을 명시한다. 초기 noAuthNoPriv 안내를 정정하고 사용자 선택에 따라 SNMPv2c 읽기 전용 community로 서버 설정을 전환했다. NX-OS community 적용과 실제 지표 조회는 검증 대기 중이다.
- **최종 해결·증빙:** 사용자가 읽기 전용 SNMPv2c community를 NX-OS에 적용한 뒤 Telegraf `--test`에서 실제 `sysName=n9k-1`, `sysUpTime=1103736` 수신. InfluxDB `network-snmp` 버킷의 `snmp_system`에 실제 지표가 기록됐고 Grafana InfluxDB 데이터 소스 쿼리에서도 1행 조회했다. 이 검증은 서버 자체 지표가 아닌 장비 `192.168.255.2`의 응답이다. 인터페이스 카운터는 다음 단계다.

## TS-006: PNET NX-OS IF-MIB 바이트 카운터가 비정상적으로 큼

- **증상:** Ethernet1/1의 `ifAdminStatus`와 `ifOperStatus`는 각각 `1(up)`으로 장비 링크 상태와 일치하지만, `ifHCInOctets`와 `ifHCOutOctets`의 원시 값이 비정상적으로 크다. 시험값의 하위 32비트는 0이었다. 임시로 조회한 `ifInOctets`, `ifOutOctets` 32비트 OID도 0이었다.
- **원인 조사:** 숫자 IF-MIB OID를 사용했고 Telegraf에서 인터페이스 이름·상태와 함께 값을 받았다. 값이 실제 트래픽 바이트인지 PNET NX-OS 시뮬레이터의 SNMP 구현 문제인지는 장비 CLI 카운터와 아직 대조하지 못했다. IF-MIB에서 `ifHCInOctets`와 `ifHCOutOctets`는 64비트 바이트 카운터다. [IF-MIB RFC 2863](https://datatracker.ietf.org/doc/html/rfc2863)
- **조치와 증빙:** 현재 `snmp_interface`에는 원시 64비트 카운터를 저장하되 속도·사용률 계산에는 사용하지 않는다. 사용자에게 `show interface ethernet1/1 counters`를 요청했다. Telegraf `--test`, InfluxDB Flux, Grafana 데이터 소스에서 원시 값과 상태 수집을 확인했다. 임시 32비트 필드는 설정에서 제거했다. CLI 값과 비교한 뒤 카운터 보정 또는 수집 항목을 결정한다.
- **추가 관측:** 연속된 두 InfluxDB 원시값의 하위 32비트는 모두 0, 상위 32비트는 `599127 → 604579`로 증가했다. 상위 32비트가 실제 바이트 수인지 추정할 수 있으나 확인된 원인은 아니다.
- **CLI 대조와 해결:** 사용자가 NX-OS CLI에서 `InOctets=631044`, `OutOctets=415825`를 확인했다. 가까운 다음 SNMP 표본의 상위 32비트는 각각 `631284`, `415825`였다. 입방향 차이 240바이트는 수집 시차 사이의 증가와 일치하는 방향이고, 출력은 정확히 같았다. InfluxDB에는 원시값을 보존하고 Grafana의 PNET `n9k-1` Ethernet1/1 패널에서만 `2^32`로 나눠 `derivative(unit: 1s)` 후 bps로 표시한다. 장비 구현에서 왜 비트가 이동해 반환되는지는 확인되지 않았다. 다른 장비의 카운터에는 적용하지 않는다.

## TS-007: 같은 시각의 NetFlow 시험 레코드가 한 건으로 저장됨

- **증상:** 서버에서 NetFlow v9 레코드 두 건을 한 데이터 세트로 보냈으나 InfluxDB에서는 두 번째 500바이트 흐름만 조회됨.
- **원인:** Telegraf가 `src`·`dst`·포트·프로토콜을 필드로 내보내면서 두 레코드가 같은 측정값·태그·시각을 공유했고, InfluxDB에서 같은 시계열의 필드가 덮였다. [Telegraf NetFlow 플러그인 문서](https://docs.influxdata.com/telegraf/v1/input-plugins/netflow/)
- **당시 시험 해결:** `config/telegraf/netflow.conf`의 converter가 `protocol`, `src`, `src_port`, `dst`, `dst_port`를 NetFlow 전용 InfluxDB 태그로 변환했다. 높은 시계열 수를 고려해 시험 당시 `network-flow` 버킷 보존 기간을 7일로 설정했다. Loki 라벨에는 이 항목을 추가하지 않았다.
- **증빙:** 수집기 재생성 후 수신 대기 상태를 확인하고 `scripts/send_netflow_v9_test.py`를 실행했다. InfluxDB `in_bytes` 조회에서 서로 다른 시험 흐름 1000바이트·500바이트 두 행, Grafana 데이터 소스 API에서도 두 값 확인. 실제 네트워크 장비 송신은 검증 전이다.
- **현재 운영 상태:** C9300v 후보들이 NetFlow를 지원하지 않아 초기 범위에서 제외했다. `telegraf-netflow`는 `future-netflow` 프로필에만 남고 기본 실행에서 제외됐으며 UDP 2055는 수신하지 않는다. 기존 `network-flow` 시험 버킷·데이터를 보존하고 자동 만료는 해제했다. 이 절의 해결 내용은 과거 서버 시험 기록이며 현재 운영 수집을 뜻하지 않는다.

## TS-008: NX-OS EEM 시험 메시지 명령 거부

- **증상:** `feature evmed`와 `event none`은 수락됐지만 `action 1.0 syslog priority notifications msg "NMS_EEM_TEST_20261117_C1"`은 `% Invalid command`로 거부됐다. 그 뒤 `event manager run`은 오류 없이 끝났으나 C1 로그는 서버에서 관측되지 않았다.
- **원인 범위:** C1 명령은 메시지에 따옴표와 밑줄을 모두 사용했다. 두 요소를 모두 제거한 C2 명령은 수락됐다. 어느 요소가 단독 원인인지는 분리 시험하지 않았다.
- **해결:** `action 1.0 syslog priority notifications msg NMSEEMTEST20261117C2`를 적용하고 `event manager run NMS-EEM-TEST`로 실행했다.
- **증빙:** 장비 `%EEM_ACTION-5-NOTIF` 출력, 서버 원본 파일·JSONL 각 1건, Grafana Loki 데이터 소스 C2 조회 1건. 자동 장애 감지 정책은 아직 만들지 않았다. [Cisco EEM 문서](https://www.cisco.com/c/en/us/td/docs/switches/datacenter/nexus9000/sw/105x/config-guides/sys-mgmt/cisco-nexus-9000-series-nx-os-system-management-configuration-guide-release-105x/m-configuring-eem-10x.html)

## TS-009: OSPF NBRSTATE 합성 이벤트의 `DOWN,` 미인식

- **증상:** Incident Builder 시험에서 같은 인터페이스의 두 번째 OSPF Neighbor Down이 링크 장애 사건에 연결되지 않았다.
- **원인:** Cisco `NBRSTATE` 메시지의 상태 뒤에 쉼표가 붙은 `DOWN,`을 `DOWN`과 정확히 비교했다.
- **해결:** 상태의 끝 문장부호를 제거한 뒤 비교하도록 수정했다.
- **증빙:** 합성 시험에서 같은 장비·인터페이스의 OSPF Neighbor 두 건이 링크 실패 한 건과 연결되고, 다른 장비·인터페이스의 두 건은 분리됐다. 실제 OSPF 로그는 아직 수신되지 않았다.
