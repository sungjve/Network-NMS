# Zabbix 7.0 LTS — Network_NMS 실습 스택

기존 NMS 스택(Loki·Grafana·InfluxDB·Telegraf)과 **분리된** 별도 Compose 프로젝트(`network-nms-zabbix`)다.
기존 수집·사건·AI·Discord 경로에는 영향이 없다. 장비에는 SNMP 읽기와 ICMP만 하고 접속·설정하지 않는다.

## 구성
| 서비스 | 이미지 | 역할 |
|---|---|---|
| postgres | postgres:16-alpine | Zabbix DB (`./data/postgres`) |
| zabbix-server | zabbix-server-pgsql:alpine-7.0-latest | 폴링·트리거·알림 (10051은 127.0.0.1에만) |
| zabbix-web | zabbix-web-nginx-pgsql:alpine-7.0-latest | 웹 UI `http://192.168.0.8:8080` |
| zabbix-agent | zabbix-agent2:alpine-7.0-latest | NMS 서버 자체 + Docker 컨테이너 감시 |

## 실행
```bash
cd zabbix
docker compose up -d
python3 provision.py          # 여러 번 실행해도 됨 (inventory·토폴로지 바뀌면 다시 실행)
```
`.env`(0600, Git 제외)에 DB 암호가 있다. SNMP community는 상위 `../.env`의 `SNMP_COMMUNITY`를 비밀 매크로 `{$SNMP_COMMUNITY}`로 넣는다.

## provision.py 가 만드는 것
- 호스트 14대(`../inventory.csv`): IOS → *Cisco IOS by SNMP*, NX-OS → *Cisco Nexus 9000 Series by SNMP*, ASA → *Cisco ASAv by SNMP*, 모두 + *ICMP Ping*
  - 인터페이스 자동 발견(LLD), CPU·메모리·온도·팬·전원, 링크 Down·높은 대역폭·에러 트리거, 재부팅 감지, 응답 없음
- 그룹: Network/WAN·Firewall·Core·Server-SW·Access, NMS/Server
- `Network-NMS-Server`: *Linux by Zabbix agent active* + *Docker by Zabbix agent 2*
- 네트워크 맵 **Network NMS Topology**: `../config/topology-links.csv` 기반, 장비쌍당 링크 1개(번들·개수 표시), 문제 시 노드 강조
- 대시보드 **Network NMS**: 심각도별 문제·호스트 가용성·토폴로지 맵·현재 문제·시계
- 액션 **Network NMS → Discord**: 기본 **꺼짐**. 켜려면 Users → Admin → Media 에 Discord(Webhook URL) 추가 후 액션 Enabled.
  (기존 사건 단위 Discord 알림과 중복되므로 일부러 꺼 둠. Webhook은 CLAUDE.md 규칙 7에 따라 스크립트가 넣지 않는다.)

## 처음 로그인
`Admin` / `zabbix` (Zabbix 기본값) — **첫 로그인 후 바로 변경**하고, 바꾼 뒤에는 `ZABBIX_PASSWORD=<새암호> python3 provision.py` 로 실행.

## 하지 않은 것
- SNMP Trap: 장비에 trap 설정이 필요해 제외(장비 설정 변경 금지).
- 장비 syslog 수집: 기존 rsyslog→Loki 경로 유지.
