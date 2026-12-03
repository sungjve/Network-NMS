# 1단계 — EEM 자동 진단과 사건 연결 설계

> **기록용 (2026-11-27):** 이 문서는 EEM v1 단계의 초안·설계다. 장비에 붙일 최신 설정과 장애 유형 분류는 [EEM_CONFIGS.md](device-configs/EEM_CONFIGS.md)(v2)에 있다.

상태: 설계안 (2026-11-19). 구현과 PNET 검증 전이다.

## 1. 문제
- 현재 EEM 연결은 `NMSDIAG <16진수 20자리>` 메시지의 related_event_id로만 동작한다.
- event_id는 서버가 sha256(파일 identity + offset + 원문)으로 계산한다. 장비의 EEM 애플릿은 이 값을 알 수 없다.
- 그래서 EEM이 자동으로 실행되면 사건에 붙을 방법이 없다. 합성 시험이나 사람이 ID를 수동 입력할 때만 동작한다.
- 참조할 사건을 못 찾은 진단은 events.jsonl에만 남는다. 미분류 집계에도 잡히지 않아 사실상 보이지 않는다.
- PNET 수동 시험 로그 `NMSEEMTEST20261117C2`(EEM_ACTION-5-NOTIF)도 형식이 맞지 않아 미분류로 처리됐다.

## 2. 해결 방향
장비가 스스로 알 수 있는 키(장비, 트리거 종류, 인터페이스, 시각)로 서버가 사건을 찾아 연결한다.
기존 `NMSDIAG <hex20>` 형식은 하위 호환으로 유지한다.

### 2.1 장비가 보내는 진단 메시지 형식 (v1)
```
NMSDIAG v1 trig=<TRIG> [if=<인터페이스>] [part=<k>/<n>] [out=<명령 출력 일부>]
```
- TRIG: `LINK` | `PO` | `OSPF` | `BGP` | `STP` | `VPC` | `HSRP` | `TEST`
- `if=`는 장비가 알 수 있을 때만 넣는다. IOS는 `$_syslog_msg`에서 추출 가능하다. NX-OS는 PNET 실기 확인이 필요하다.
- 출력이 길면 `part=k/n`으로 나눈다. 조각을 다 받지 못하면 잘림(truncated)으로 표시한다.
- 출력을 syslog로 보낼 수 없는 OS는 마커만 보낸다. 이 경우 서버는 `marker_only`로 기록한다.
- `trig=TEST`는 수집 경로 확인용이다. 사건에 붙이지 않는다.

### 2.2 서버 연결 규칙
진단 이벤트는 항상 `eem_diagnostic` observation이다. 사건을 만들지 않고, status와 targets도 바꾸지 않는다.

연결 후보 조건(모두 만족):
1. 같은 장비 (inventory 기준으로 정규화)
2. 트리거가 사건 종류와 호환

   | trig | 사건 kind |
   |---|---|
   | LINK | interface_link_failure |
   | PO | port_channel_down |
   | OSPF | ospf_neighbor_down 또는 그것을 병합한 링크 사건 |
   | BGP | bgp_neighbor_down |
   | STP | stp_rootguard_block, stp_loopguard_block |
   | VPC, HSRP | 1단계에서는 사건 kind가 없으므로 orphan으로 남긴다 (후속 단계) |
3. `if=`가 있으면 사건 interface와 정규화 후 일치해야 한다 (Eth1/1 = Ethernet1/1, e0/0 = Ethernet0/0, Po11 = port-channel11)
4. 진단 시각이 [사건 최초 시각 - 5초, 사건 최초 시각 + 60초] 안에 있다. 제안값이며 2단계 PNET 측정 후 조정한다.

판정:
- 후보 정확히 1개: 연결한다. association=`eem_auto_match`, 근거(장비·trig·if·시간차)를 함께 기록한다.
- 후보 2개 이상: 연결하지 않는다. 각 사건의 association_candidates에 기록한다.
- 후보 0개: orphan 진단으로 남긴다. 새 출력 `.diagnostics.jsonl`에 사유(no_incident / ambiguous / out_of_window / unsupported_trig)와 함께 기록해서 보이게 한다.

### 2.3 사건에 추가할 필드
```
diagnostics: {
  expected: true|false,          # inventory의 eem_mode가 none이면 false
  status: received | marker_only | truncated | missing | not_supported,
  items: [ {event_id, trig, if, part, delay_sec, association} ]
}
```
- expected=true인데 시간 창이 끝날 때까지 진단이 없으면 `missing`으로 표시한다.
- 시간 창이 아직 열려 있으면 `pending`으로 표시한다.

### 2.4 재귀·중복 방지
- EEM 트리거 패턴은 IF_DOWN, ADJCHANGE 같은 원 장애 코드만 잡는다. `NMSDIAG`, `EEM_ACTION`은 트리거 대상에서 제외한다.
- 서버는 같은 장비·trig·if·part 조합이 10초 안에 다시 들어오면 중복으로 표시하고, 진단 항목에 한 번만 반영한다. 원본 레코드는 보존한다.
- 장비 쪽 실행 횟수 제한은 IOS의 경우 `ratelimit`을 쓴다. NX-OS는 PNET 실기 확인이 필요하다.

## 3. inventory.csv 확장
기존 컬럼은 유지하고 다음 컬럼을 추가한다.
- `os`: nxos / ios / asa
- `eem_mode`: full(출력 전송) / marker(마커만) / none
- `role`: wan / firewall / core / access / server-sw

| 장비 | os | eem_mode 초기값 | role |
|---|---|---|---|
| WAN1, WAN2 | ios | full (PNET 확인 후 확정) | wan |
| ASAv11, ASAv12 | asa | none (1단계 제외) | firewall |
| CC1, CC2 | nxos | marker (출력 전송 가능하면 full) | core |
| 1F1~3F2 | ios | full (PNET 확인 후 확정) | access |
| SRV1, SRV2 | nxos | marker | server-sw |

관리 IP는 실제 값으로 채운다. 추정해서 넣지 않는다.

## 4. 장비용 EEM 초안 — PNET 실기 확인 필요
아래는 초안이다. 이미지별로 문법·변수·syslog 길이 제한이 다르므로 실기 확인 후 docs/eem/에 확정본을 남긴다.

IOS (WAN1/2, Access):
```
event manager applet NMS-LINK-DOWN
 event syslog pattern "%LINK-3-UPDOWN: Interface .*, changed state to down" ratelimit 10
 action 010 regexp "Interface ([^,]+)," "$_syslog_msg" match ifname
 action 020 cli command "enable"
 action 030 cli command "show interface $ifname | include line protocol|errors|drops"
 action 040 syslog priority notifications msg "NMSDIAG v1 trig=LINK if=$ifname out=$_cli_result"
```

NX-OS (CC1/2, SRV1/2) — 마커 방식:
```
event manager applet NMS-LINK-DOWN
 event syslog pattern "IF_DOWN_LINK_FAILURE"
 action 1.0 syslog priority notifications msg "NMSDIAG v1 trig=LINK"
 action 2.0 cli command "show interface brief"
```
- NX-OS에서 트리거 메시지의 인터페이스 이름을 변수로 꺼낼 수 있는지 확인한다.
- `cli` 출력을 syslog로 보낼 수 있는지도 확인한다. 안 되면 marker 방식을 유지한다.
- Port-channel, vPC, HSRP 트리거는 같은 형식으로 trig만 바꿔 추가한다.

## 5. 합성 테스트 (구현 전에 먼저 작성)
1. if 포함 마커 → 같은 장비·인터페이스의 링크 사건에 연결
2. if 없는 마커, 후보 1개 → 연결
3. 같은 장비에 링크 사건 2개, if 없는 마커 → 연결하지 않고 candidates로 기록
4. 시간 창 밖 마커 → orphan(out_of_window)
5. 다른 장비 마커 → 연결하지 않음
6. 마커만 들어온 경우 → 사건 0건, orphan(no_incident)
7. 인터페이스 표기 정규화 (Eth1/1 = Ethernet1/1, e0/0 = Ethernet0/0, Po11 = port-channel11)
8. part 1/3, 3/3만 수신 → truncated
9. eem_mode=full 장비의 사건에 진단 없음 → missing. eem_mode=none → not_supported
10. 기존 `NMSDIAG <hex20>` 형식 → 기존처럼 연결 (하위 호환)
11. 같은 진단 중복 수신 → 한 번만 반영, 원본은 보존
12. 재실행·커서 되감기 → 결과가 바이트 단위로 같음
13. trig=TEST → 사건에 붙지 않고 orphan(unsupported_trig)

## 6. 완료 기준
- 1단계 완료(합성): 위 테스트와 기존 7개 테스트 통과, `.diagnostics.jsonl` 생성, 운영 복사본 재생에서 오류 0건
- 1단계 완료(PNET): 실습 링크를 shut했을 때 CLI 시각, rsyslog 원본, 진단 이벤트, 사건 diagnostics가 하나로 대조됨
- 후속 과제: 사건 상태 영속화(현재는 재계산 방식), vPC·HSRP 사건 kind 추가, ASA 진단
