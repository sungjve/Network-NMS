# 장비별 EEM 설정

> **초안 — 어느 장비에도 적용하지 않았고, PNET 실기 확인 전이다.** 이 파일은 `scripts/eem_configs.py`가 `inventory.csv`(os·eem_mode·diag_format)와 `config/topology-links.csv`(포트·Port-channel)로 만든다. 손으로 고치지 말고 입력이나 생성기를 고친 뒤 다시 실행한다. 보내는 메시지는 모두 서버 파서(`incident_builder.parse_nmsdiag`)로 해석되는지 테스트로 확인한다.

근거와 대안: [docs/eem/README.md](../eem/README.md)(서버가 받는 형식), [docs/eem/nxos.md](../eem/nxos.md), [docs/eem/ios.md](../eem/ios.md), [docs/eem/asa.md](../eem/asa.md). 확인 순서: [docs/eem/pnet-checklist.md](../eem/pnet-checklist.md), [INTEGRATION_CHECKLIST.md](../../INTEGRATION_CHECKLIST.md) E 항목.

## 적용 순서

1. **CC1에서 먼저 시험**(아래 "수집 경로 시험"). [SYSLOG_CONFIGS.md](SYSLOG_CONFIGS.md)로 Syslog를 먼저 켠 뒤, 시험 애플릿을 실행해 서버 `.diagnostics.jsonl`에 `trig=TEST`가 남는지 본다.
2. pnet-checklist.md의 N-1~N-11(NX-OS), I-1~(IOS)을 확인한다. 특히 아래 "실기 확인 필요" 줄.
3. 결과에 따라 형식이 바뀌면(예: 소문자 `x`가 거부되면 대문자 `X`, 공백이 되면 `v1_space`) inventory `diag_format`과 이 생성기를 고치고 다시 만든다.
4. 장비마다 아래 블록을 붙여 넣는다. 설정 변경·shutdown·자동 복구 액션은 없다(진단 메시지만 보낸다).
5. 링크 하나를 shut/no shut 해서 Discord·사건 이력 대시보드에 진단이 붙는지 본다(INTEGRATION_CHECKLIST E·N 항목).

## 실기 확인 필요 (PNET)

| 대상 | 줄 | 확인할 것 | 근거 |
|---|---|---|---|
| NX-OS | `event syslog pattern "..."` | 따옴표와 공백이 든 패턴을 받는지, 패턴이 정규식인지 부분 문자열인지 | nxos.md 초안 1 |
| NX-OS | `msg NMSDIAGV1LINKETH1x4` | 따옴표 없는 영숫자 한 단어는 통과(2026-11-17 C2). 소문자 `x`는 미시험 — 거부되면 `X` | pnet-checklist N-11 |
| NX-OS | 포트별 애플릿 | 메시지에서 인터페이스를 변수로 꺼낼 수 있으면 애플릿 하나로 줄일 수 있다 | pnet-checklist N-3 |
| NX-OS | 실행 횟수 제한 | `event syslog`에 횟수·주기 옵션이 있는지(서버는 10초 중복 제거를 따로 함) | nxos.md 초안 1 |
| IOS | `ratelimit 10`, `regexp ... match ifname` | 이미지별 지원, 캡처 변수 순서 | ios.md |
| IOS | `out=$_cli_result` | 개행·프롬프트 포함, syslog 길이 제한으로 잘림, rsyslog가 `#012`로 바꿈 | ios.md "길이 제한 대응" |
| IOS | `%HA_EM-<sev>-LOG: NMS-LINK-DOWN: NMSDIAG ...` | 애플릿명 접두어가 붙는지(서버는 붙어야 받음) — 2026-11-21 WAN1 시험 애플릿으로 확인 | pnet-checklist I-1 |
| IOS | `NMS-LACP-SUSP`(2026-11-23) | LACP `L3DONTBNDL2: <if> suspended`에서 인터페이스가 추출되는지 | INTEGRATION_CHECKLIST E-6 |
| NX-OS | `NMS-HSRP-CHANGE`(`(from Active\|to Active)`), `NMS-VPC-DOWN`(`(A\|B)` 선택), `NMS-MAC-MOVE` | 정규식 선택(`|`)을 받는지, 원문 코드(HSRP_ENGINE, VPC, L2FM_MAC_MOVE)가 맞는지 | INTEGRATION_CHECKLIST E-7 |
| IOS | `NMS-BGP-DOWN`, `NMS-HSRP-CHANGE`(2026-11-25 WAN) | `show ip bgp summary`·`show standby brief` 출력이 잘리지 않고 오는지, HSRP 원문 `Vlan201 Grp 201 state Active -> Speak`에서 인터페이스가 추출되는지 | INTEGRATION_CHECKLIST E-8 |
| NX-OS | `action 2.0 cli show ... >> bootflash:nms-diag.log`(2026-11-27) | EEM `cli` 액션이 출력 재지정(`>>`)을 받는지, 파일이 쌓이는지(`show file`) | INTEGRATION_CHECKLIST E-10 |
| NX-OS | 링크 애플릿 패턴 `(IF_DOWN_(LINK_FAILURE\|INITIALIZING\|NONE\|ERROR_DISABLED): ...\|PORT_SUSPENDED: ...)` | 중첩 선택을 받는지. 안 되면 IF_DOWN용·SUSPENDED용 두 애플릿으로 나눈다 | INTEGRATION_CHECKLIST E-11 |
| IOS | `NMS-LINK-FLAP` `event syslog occurs 3 period 120` | IOL에서 occurs·period를 받는지, 세 번째 Down에 한 번만 실행되는지 | INTEGRATION_CHECKLIST E-12 |
| ASA | 선택 블록 `event syslog id`, `output file append disk0:` | ASAv 이미지가 EEM을 지원하는지, 범위(104001-104004) 문법 | INTEGRATION_CHECKLIST E-13 |
| IOS | `NMS-MAC-FLAP`(2026-11-23) | IOL L2 이미지가 `%SW_MATM-4-MACFLAP_NOTIF`를 내는지, `show mac address-table address` 출력 | INTEGRATION_CHECKLIST E-7 |

## 요약

| 장비 | OS | 역할 | eem_mode | diag_format | 애플릿 수 |
|---|---|---|---|---|---|
| WAN1 | IOS | wan | full | v2 | 8 |
| WAN2 | IOS | wan | full | v2 | 8 |
| ASAv11 | ASA | firewall | none | - | 0 |
| ASAv12 | ASA | firewall | none | - | 0 |
| CC1 | NX-OS | core | marker | v2_compact | 34 |
| CC2 | NX-OS | core | marker | v2_compact | 34 |
| SRV1 | NX-OS | server-sw | marker | v2_compact | 12 |
| SRV2 | NX-OS | server-sw | marker | v2_compact | 12 |
| 1F1 | IOS | access | full | v2 | 8 |
| 1F2 | IOS | access | full | v2 | 8 |
| 2F1 | IOS | access | full | v2 | 8 |
| 2F2 | IOS | access | full | v2 | 8 |
| 3F1 | IOS | access | full | v2 | 8 |
| 3F2 | IOS | access | full | v2 | 8 |

## 수집 경로 시험 — CC1 (NX-OS)

실행하면 바로 메시지 1줄을 보내는 시험 애플릿. 링크 애플릿은 아래 장비별 블록에 있다. 서버 예상: `trig=TEST`는 사건에 붙지 않는 orphan(`unsupported_trig`)으로 남는다.

```
configure terminal
feature evmed
event manager applet NMS-DIAG-TEST
  event none
  action 1.0 syslog priority notifications msg NMSDIAGV1TEST
end
event manager run NMS-DIAG-TEST
```

되돌리기:

```
configure terminal
no event manager applet NMS-DIAG-TEST
end
```

IOS 장비에서 먼저 경로만 볼 때:

```
configure terminal
event manager applet NMS-DIAG-TEST
 event none
 action 010 syslog priority notifications msg "NMSDIAG v1 trig=TEST"
end
event manager run NMS-DIAG-TEST
```

## EEM v2 — 생애주기 설계 (2026-11-27, 사용자 결정 반영)

v1은 Down 순간만 잡았다. v2는 장애를 ① 징후 ② 발생 ③ 영향 ④ 복구 ⑤ 증거로 나누고, 메시지를 한 줄 key=value로 바꿨다. 여러 장비·여러 시각을 봐야 하는 판정(플랩, split brain, 침묵 장비)은 서버가 하고, 장애 순간의 값은 장비가 꺼낸다. 검토 보고서: Notion "EEM 설계 v2 — 검토 보고서".

**메시지 형식**: IOS `NMSDIAG v2 trig=<유형> st=<상태> [if=<인터페이스>] [키=값 ...] test=<0|1>`, NX-OS 압축 표식 `NMSDIAGV2<유형><상태><대상>`(예 `NMSDIAGV2LINKDOWNETH1x4`, `NMSDIAGV2HSRPGAIN`, `NMSDIAGV2HB`). 못 꺼낸 값은 `NA`, 핵심 값(인터페이스·이웃)을 못 꺼내면 `st=PARSEFAIL`. 서버는 v1·v2를 모두 받는다(`incident_builder.parse_nmsdiag`).

| 결정(2026-11-27) | 내용 |
|---|---|
| 복구 판정 | 원본 로그(IOS `LINK-3-UPDOWN up`, NX-OS `IF_UP`, BGP Up)가 사건을 닫는다. EEM `st=UP`은 복구 시점 카운터·prefix 수를 붙이는 보조 근거 |
| 하트비트 | 10분마다(`NMS-HB`). 25분(두 번 빠짐 + 5분) 없으면 서버가 "수집 경로 끊김" 사건 → Discord 알림, AI 분석 안 함. 한 번이라도 하트비트를 보낸 장비만 판정 |
| 모의 시험 | `send log`로 `LAB_SIM_ONLY`가 붙은 줄 → `test=1` → "EEM 모의 시험" 사건 → Discord 알림만, AI 분석 안 함(15분 조용하면 닫힘) |
| CC 대표 HSRP | Vlan210 Grp 210(ASA 연결 Default 구역, inventory `hsrp_rep`). 나머지 그룹은 서버가 원본 로그로 본다 |
| 로그 양 | 하루 2만 줄까지 허용. 하트비트 14대 × 144번 = 하루 약 2,000줄 |

**왜 코어·서버 스위치가 Nexus이고, 그래서 NX-OS EEM은 왜 이렇게 생겼나**

- 코어(CC1·CC2)와 서버 스위치(SRV1·SRV2)는 **vPC**(Multi-Chassis Port-channel)가 필요해서 Nexus를 쓴다. access 6대의 업링크(Po11~16)와 서버 쪽 Po20이 두 장비에 걸쳐 하나의 Port-channel로 묶이고, 두 코어가 동시에 HSRP 게이트웨이(SVI)가 된다. 그래서 Nexus에만 있는 장애 — peer-link 장애로 보조 장비의 vPC 포트가 멈추는 것(`VPC_SUSP_ALL_VPC`), keep-alive 끊김, split brain(두 CC가 모두 HSRP Active) — 를 따로 잡는다(`NMS-VPC-PL`, `NMS-VPC-KA`, `NMS-HSRP-GAIN`·`LOSS`).
- NX-OS EEM은 IOS처럼 원문에서 인터페이스를 변수로 꺼내 show를 돌리고 그 값을 syslog로 보내는 것이 확인되지 않았다(`$_syslog_msg` 미확인). CC1에서 확인된 것은 정해진 문자열을 보내는 표식뿐이라, **포트마다 애플릿**을 두고 포트 이름을 표식에 넣는다. 장애 순간의 상태는 장비 bootflash에 시각 머리줄과 함께 남긴다.
- 다음 단계(선택지 B): NX-OS는 애플릿에서 **Python**을 부를 수 있다. PNET에서 ① 애플릿이 원문을 스크립트에 넘길 수 있는지 ② 스크립트가 syslog를 보낼 수 있는지 확인되면, 포트별 애플릿 32개를 6개 정도로 줄이고 NX-OS도 IOS처럼 `crc=`·`resets=` 값을 보낸다. 확인 전까지 생성기는 포트별 방식만 만든다.

| 분류 | ① 징후 | ② 발생 | ③ 영향 | ④ 복구 | ⑤ 증거 |
|---|---|---|---|---|---|
| A 물리·링크 | 서버: 같은 포트 Down 반복, SNMP 오류 | IOS LINK DOWN(crc·resets·lostcar), NX-OS 포트 표식, IOS ERRDIS | → B | 원본 Up + IOS LINK UP(카운터) | IOS unix:, NX-OS bootflash |
| B 묶음·vPC | IOS LACP SUSP(po), vPC KA(조건부) | NX-OS Po Down, VPC PL | 서버: 저하·고립·split brain 후보 | 원본 복구 로그 | show port-channel·vpc |
| C L2 제어 | STP 분쟁(조건부) | IOS STP GUARD, MAC FLAP(포트 쌍) | 루프 위치 | 원본 해제 로그 | — |
| D 게이트웨이 | — | HSRP LOSS | HSRP GAIN(양쪽이면 split brain) | 원래 역할 복귀 | show standby·hsrp |
| E 외부 | — | BGP DOWN(peer·reason·bstate) | 남은 ISP로 | BGP UP(30초 뒤 prefix 수) | show ip bgp |
| F 방화벽 | 서버: 105005 | 서버: 104001 | 서버: 622001 | 서버 | ASA 선택 블록 |
| G 장비·수집 경로 | 하트비트 끊김 | 서버: sysUpTime 감소 | — | BOOT UP(재부팅 사유), 하트비트 재개 | — |

**모의 시험(망 영향 없음, 먼저)**: IOS 장비에서

```
send log 5 "LAB_SIM_ONLY %LINK-3-UPDOWN: Interface Ethernet0/3, changed state to down"
send log 5 "LAB_SIM_ONLY %PM-4-ERR_DISABLE: bpduguard error detected on Et0/3, putting Et0/3 in err-disable state"
send log 5 "LAB_SIM_ONLY %BGP-5-ADJCHANGE: neighbor 192.0.2.1 Down Peer closed the session"
```

**실제 장애 시험은 반대편 장비에서 조작한다**: 자기 포트를 shutdown하면 관리적 Down(`%LINK-5-CHANGED ... administratively down`, NX-OS `(Administratively down)`)이라 애플릿이 돌지 않는다.

## 장애 유형 분류와 EEM (2026-11-27)

EEM은 장애 유형마다 "무엇을 잡고 무엇을 남길지"가 다르다. 아래는 이 토폴로지에서 생길 수 있는 장애를 7개 분류로 나누고, 실제 로그(2026-11-20~27 Loki, "관측")와 Cisco 문서 형식("미관측")을 구분해 EEM·서버 사건을 맞춘 표다. EEM이 하는 일은 두 가지다: ① 서버에 진단 표식을 보내 사건에 붙이기(IOS는 show 출력까지) ② 장애 순간의 장비 상태를 남기기(NX-OS는 bootflash, ASA는 disk0 파일). 설정 변경·자동 복구는 하지 않는다.

| 분류 | 유형 | 우리 토폴로지에서 | 장비 로그 | EEM | 서버 사건 |
|---|---|---|---|---|---|
| A 물리·링크 | A1 링크 Down | CC↔access·SRV·ASA, WAN↔ISP·ASA 포트 | NX-OS `IF_DOWN_INITIALIZING`·`IF_DOWN_NONE`(관측 CC1·CC2), IOS `%LINK-3-UPDOWN`(관측 1F1·WAN2) | NX-OS `NMS-LINK-<포트>`(+bootflash show interface), IOS `NMS-LINK-DOWN`(show interface 동봉) | 링크 장애 |
| A 물리·링크 | A2 링크 플랩 | 같은 포트 반복 up/down(케이블·SFP·duplex) | IOS `%LINK-3-UPDOWN` 반복 | IOS `NMS-LINK-FLAP`(2분 안에 3번, resets·carrier 카운터) | 링크 장애(같은 사건 안에서 반복) |
| A 물리·링크 | A3 err-disable | BPDU guard 등으로 포트 차단 | NX-OS `IF_DOWN_ERROR_DISABLED`, IOS `PM-4-ERR_DISABLE`(미관측) | NX-OS 링크 애플릿에 포함 | 링크 장애(err_disabled 이유) |
| A 물리·링크 | A4 오류·드롭 증가 | 로그 없이 CRC·드롭만 증가 | 없음(SNMP ifInErrors·Discards) | 없음 | 사건 아님(NMS 2·4 화면) |
| B 묶음·vPC | B1 LACP 멤버 이탈 | access Po11~16, WAN Po1 | IOS `%EC-5-L3DONTBNDL2`(관측 1F1), NX-OS `ETH_PORT_CHANNEL-5-PORT_SUSPENDED`(관측 CC1) | IOS `NMS-LACP-SUSP`, NX-OS 링크 애플릿(suspended 포함) | 링크 장애 → 이중화 저하 |
| B 묶음·vPC | B2 Port-channel 전체 Down | 한 access의 업링크 전부 | NX-OS `IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN`(관측 11-21) | NX-OS `NMS-PO-PO<n>`(+show port-channel summary) | Port-channel 장애 / 장비 장애 후보 |
| B 묶음·vPC | B3 vPC Peer-link Down | CC Po1, SRV Po200 | `VPC-2-VPC_SUSP_ALL_VPC`, Po1 멤버 Down(미관측) | `NMS-PO-PO1`·`NMS-PO-PO200`, `NMS-VPC-DOWN` | vPC Peer-link 장애 |
| B 묶음·vPC | B4 vPC Keepalive 끊김 | CC domain 10, SRV domain 20(전용 링크 없음) | `VPC-2-PEER_KEEP_ALIVE_RECV_FAIL`(관측, 지금도 하루 약 20번) | `NMS-VPC-DOWN`(+show vpc peer-keepalive). keep-alive를 고치기 전에는 계속 실행된다 | vPC Keepalive 장애 |
| C L2 제어 | C1 STP 분쟁(Dispute) | CC1 Po11~16(access 업링크가 LACP로 안 묶여 개별 포트로 동작) | `STP-2-DISPUTE_DETECTED`·`CLEARED`(관측 각 2,385번/7일) | `NMS-STP-DISPUTE` — 조건부(LACP 정상화 후) | 사건 아님(미분류, NMS 3 이벤트 추이) |
| C L2 제어 | C2 STP Guard 차단 | Root·Loop guard | `STP-2-ROOTGUARD_BLOCK`·`LOOPGUARD_BLOCK`(미관측) | 없음 | STP Root/Loop Guard |
| C L2 제어 | C3 MAC flapping(L2 루프) | access·CC·SRV | IOS `SW_MATM-4-MACFLAP_NOTIF`, NX-OS `L2FM_MAC_MOVE`(미관측) | IOS `NMS-MAC-FLAP`, NX-OS `NMS-MAC-MOVE` | MAC flapping |
| D 게이트웨이·주소 | D1 HSRP 역할 변경 | CC SVI(210·213·216·220 등), WAN Vlan201·202 | `HSRP-5-STATECHANGE`(관측 WAN2) | NX-OS `NMS-HSRP-CHANGE`(+show hsrp brief), IOS `NMS-HSRP-CHANGE` | HSRP 역할 변경 |
| D 게이트웨이·주소 | D2 주소 충돌(ARP) | Dev VLAN 213 게이트웨이 192.168.213.5 | ASA `405001`(관측) | ASA 선택 `NMS-ASA-ARP-COLL` | 주소 충돌(ARP) |
| E 외부·경로 | E1 BGP 이웃 Down | WAN ↔ ISP1·ISP2 eBGP | `BGP-5-ADJCHANGE`(관측 Up) | IOS `NMS-BGP-DOWN` | BGP 이웃 끊김 |
| E 외부·경로 | E2 ASA WAN 경로 전환 | ASA SLA가 outside_a 게이트웨이 추적 | ASA `622001`(미관측) | ASA 선택 `NMS-ASA-SLA-ROUTE` | WAN 경로 전환 |
| F 방화벽 | F1 ASA Failover | ASAv11 ↔ ASAv12 | `105005`·`105008`·`105009`(관측), `104001`(미관측) | ASA 선택 `NMS-ASA-FAILOVER`·`NMS-ASA-FO-COMM` | ASA Failover |
| F 방화벽 | F2 VRF 정책 차단 | 구역 간 ACL | `106014`(관측 1,250번/7일) | 없음 | 사건 아님(NMS 3 deny) |
| F 방화벽 | F3 단편화·스캔 탐지 | 외부 → ASA | `209005`·`209006`·`733100`(관측) | 없음 | 사건 아님(로그로만) |
| G 장비 | G1 재부팅 | 전 장비 | SNMP sysUpTime 감소(관측 WAN2), IOS `SYS-5-RESTART`(재부팅 직후 로깅 재연결 전이라 오지 않음) | 없음(부팅 직후 EEM 메시지도 유실될 수 있음) | 장비 재부팅 / 장비 장애 후보 |
| G 장비 | G2 CPU·메모리 | ASAv 메모리 86%(RAM 2GB) | ASA `321006`·`321008`(관측), SNMP | 없음(SNMP 임계값) | CPU·메모리 과다 |
| G 장비 | G3 설정 변경·인증 실패 | 전 장비 | `SYS-5-CONFIG_I`·`VSHD_SYSLOG_CONFIG_I`, `AUTHPRIV-3-SYSTEM_MSG`(관측) | 없음 | 사건에 "설정 작업과 겹침" 표시 / 관찰 |

### 적용 우선순위

1. **CC·SRV 링크·Port-channel 애플릿**(A1·B1·B2·B3): 실제로 놓치던 NX-OS 쪽 근거(`IF_DOWN_INITIALIZING`·`NONE`·`PORT_SUSPENDED`)를 잡는다. CC1 먼저.
2. **IOS 링크·LACP·플랩**(WAN·access): 인터페이스와 show 출력이 메시지에 같이 온다(WAN2에서 경로 확인됨).
3. **HSRP·BGP**: 게이트웨이·외부 연결 이중화 시험(CC1 E1/18 shutdown, ISP1 끊기) 전에.
4. **vPC**: keep-alive 전용 경로를 고친 뒤(지금 넣으면 하루 약 20번 실행).
5. **STP 분쟁(조건부)**: access 업링크 LACP가 묶인 뒤(지금 넣으면 하루 약 340번 실행).
6. **ASA(선택)**: 서버는 ASA 자체 로그로 이미 사건을 만든다. 장비에 증거 파일을 남기고 싶을 때만.

증거 확인: NX-OS `show file bootflash:nms-diag.log`(커지면 `delete bootflash:nms-diag.log`), ASA `more disk0:/nms-eem-failover.txt`.

## VRF 구성에서 예상 장애와 진단

VRF 문서(CC ↔ ASA 연결 VLAN 210·213·216·220, ASA는 Gi0/2 서브인터페이스, CC·ASA 정적 경로, ASA SLA로 outside_a 추적)와 실제 받은 로그(WAN eBGP·HSRP Vlan201/202, OSPF 없음)를 기준으로 정리했다. "서버 사건"은 incident_builder가 만드는 사건이고, 같은 시각의 사건들은 AI가 한 번에 분석한다(README "AI 묶음 분석"). ASA는 EEM 대상이 아니다(ASA 로그가 근거).

| # | 장애 | 생기는 일 | 장비 로그 | EEM 진단(이 문서) | 서버 사건 |
|---|---|---|---|---|---|
| 1 | CC1 장애 또는 CC1 E1/18 ↔ ASAv11 Gi0/2 끊김 | ASAv11 INSIDE·DEV·GUEST·AWS가 같이 끊김 → `monitor-interface`로 ASAv12 Active. CC2가 사용자·연결 VLAN HSRP Active를 넘겨받음 | CC1 E1/18 Link failure(CC1이 살아 있을 때), ASA 411002·104001, CC2 HSRP `to Active` | CC1 `NMS-LINK-ETH1x18`, CC2 `NMS-HSRP-CHANGE` | 링크 장애, ASA Failover, HSRP 역할 변경(인계) |
| 2 | vPC Peer-link(Po1) 끊김 | 연결 VLAN이 Peer-link를 지나므로 CC2 쪽 VRF 트래픽이 ASAv11(CC1 쪽)에 못 감. 보조 CC는 vPC 포트를 멈춤 | CC Po1 멤버 Down, `VPC-2-VPC_SUSP_ALL_VPC`, HSRP 변화 | `NMS-PO-PO1`, `NMS-VPC-DOWN`, `NMS-HSRP-CHANGE` | vPC Peer-link 장애 |
| 3 | Peer-link + Keep-alive 동시 끊김 | 두 CC가 모두 HSRP Active(split brain), VRF 기본 경로는 그대로라 일부 흐름만 끊김 | `VPC-2-PEER_KEEP_ALIVE_RECV_FAIL`, 양쪽 `to Active` | `NMS-VPC-DOWN`, `NMS-HSRP-CHANGE` | vPC Keepalive 장애 + Peer-link 장애 |
| 4 | ISP1 장애 | WAN1·WAN2 모두 ISP1 BGP 이웃 Down, 인터넷은 ISP2로. ASA SLA는 WAN 쪽 게이트웨이(172.31.201.1)만 보므로 이 경우 ASA 경로는 그대로(추정) | `%BGP-5-ADJCHANGE: neighbor ... Down` 2건 | WAN `NMS-BGP-DOWN` | BGP 이웃 Down |
| 5 | WAN1 장애 | WAN2가 Vlan201·202 HSRP Active를 넘겨받음. ASA SLA 대상이 HSRP 가상 주소면 ASA 경로는 그대로(추정) | WAN2 `HSRP-5-STATECHANGE ... -> Active`, WAN2 Po1 멤버 Down, ASA 411002 | WAN2 `NMS-HSRP-CHANGE`, `NMS-LINK-DOWN`, `NMS-LACP-SUSP` | 링크 장애(HSRP 인계는 관찰. IOS 원문에 preempt 이유가 없어 사건으로 만들지 않음) |
| 6 | ASAv11 outside_a 경로 끊김(WAN1 e0/0 등) | SLA 실패 → outside_a 기본 경로 제거, outside_b(WAN2)로 전환 | ASA `622001 Removing tracked route`, 411002 | WAN1 `NMS-LINK-DOWN`(e0/0) | WAN 경로 전환(F-28) |
| 7 | Access 업링크 LACP suspended | 층 스위치 업링크 Po11~16이 묶이지 않음(현재 상태: CC 쪽 Po12~16 미구성) | `EC-5-L3DONTBNDL2` | Access `NMS-LACP-SUSP` | 링크 장애 |
| 8 | VRF 정책 차단 | 정책이 정상 동작한 것 | ASA 106023·106100 | 없음 | 사건 아님. Grafana 3 "VRF 구간별 ASA 차단" |
| 9 | 게이트웨이 주소 충돌(VRF 기록 문제 #6·#7: 같은 vDS의 다른 팀 장비가 HSRP 게이트웨이 MAC 사용 → Dev DHCP 실패) | ASA·CC가 같은 IP에 MAC 두 개를 봄 | ASA `405001 ARP response/request collision`(2026-11-26 실제 수신), IOS `%IP-4-DUPADDR` | 없음(ASA 로그가 근거) | 주소 충돌(ARP) |
| 10 | WLC·vDS 쪽 링크(VRF 기록 문제 #6·#9: L2 우회·HSRP MAC이 SRV1 E1/6에서 학습) | CC E1/20(9800CL), SRV1 E1/6(vDS) Down·재연결 | NX-OS Link failure | CC `NMS-LINK-ETH1x20`, SRV1 `NMS-LINK-ETH1x6`(config/eem-extra-ports.csv) | 링크 장애 |

빠진 것(장비 로그로 안 보임): DHCP 릴레이 실패(Dev·Guest는 ASA를 지남), VRF 정적 경로 오류(설정 실수), vPC VLAN 불일치(type-2, VLAN 160을 한쪽 CC에만 추가). 이것들은 SNMP·시연 점검으로 확인한다.

## 장비별 설정

### WAN1 (IOS, wan) — diag_format `v2`

애플릿 8개: NMS-LINK-DOWN, NMS-LINK-UP, NMS-LACP-SUSP, NMS-BOOT, NMS-HB, NMS-BGP-DOWN, NMS-BGP-UP, NMS-HSRP-CHANGE. 메시지는 한 줄 key=value, 원본 show는 `unix:nms-diag.txt`.

```
configure terminal
no event manager applet NMS-LINK-FLAP
no event manager applet NMS-BGP-DOWN
no event manager applet NMS-HSRP-CHANGE
event manager applet NMS-LINK-DOWN
 event syslog pattern "%LINK-3-UPDOWN: Interface [A-Za-z0-9/.-]+, changed state to down" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Interface ([A-Za-z0-9/.-]+)," "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LINK st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show interfaces $ifname"
 action 040 set proto NA
 action 041 regexp "line protocol is ([a-z]+)" "$_cli_result" match proto
 action 042 set inerr NA
 action 043 regexp "([0-9]+) input errors" "$_cli_result" match inerr
 action 044 set crc NA
 action 045 regexp "([0-9]+) CRC" "$_cli_result" match crc
 action 046 set resets NA
 action 047 regexp "([0-9]+) interface resets" "$_cli_result" match resets
 action 048 set lostcar NA
 action 049 regexp "([0-9]+) lost carrier" "$_cli_result" match lostcar
 action 050 syslog priority notifications msg "NMSDIAG v2 trig=LINK st=DOWN if=$ifname proto=$proto inerr=$inerr crc=$crc resets=$resets lostcar=$lostcar test=$tf"
 action 060 cli command "show clock | append unix:nms-diag.txt"
 action 061 cli command "show interfaces $ifname | append unix:nms-diag.txt"
event manager applet NMS-LINK-UP
 event syslog pattern "%LINK-3-UPDOWN: Interface [A-Za-z0-9/.-]+, changed state to up" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Interface ([A-Za-z0-9/.-]+)," "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LINK st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show interfaces $ifname"
 action 042 set inerr NA
 action 043 regexp "([0-9]+) input errors" "$_cli_result" match inerr
 action 044 set crc NA
 action 045 regexp "([0-9]+) CRC" "$_cli_result" match crc
 action 046 set resets NA
 action 047 regexp "([0-9]+) interface resets" "$_cli_result" match resets
 action 050 syslog priority notifications msg "NMSDIAG v2 trig=LINK st=UP if=$ifname inerr=$inerr crc=$crc resets=$resets test=$tf"
event manager applet NMS-LACP-SUSP
 event syslog pattern "%EC-5-L3DONTBNDL2: [A-Za-z0-9/.-]+ suspended" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "L3DONTBNDL2: ([A-Za-z0-9/.-]+) suspended" "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LACP st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show running-config interface $ifname"
 action 032 set po NA
 action 033 regexp "channel-group ([0-9]+)" "$_cli_result" match po
 action 040 syslog priority notifications msg "NMSDIAG v2 trig=LACP st=SUSP if=$ifname po=$po reason=PARTNER_NO_LACP test=$tf"
event manager applet NMS-BOOT
 event timer cron cron-entry "@reboot" maxrun 180
 action 010 wait 90
 action 020 cli command "enable"
 action 021 cli command "show version"
 action 030 set reason NA
 action 031 regexp "reload reason: ([A-Za-z-]+)" "$_cli_result" match reason
 action 040 syslog priority notifications msg "NMSDIAG v2 trig=BOOT st=UP reason=$reason test=0"
event manager applet NMS-HB
 event timer watchdog time 600 maxrun 10
 action 010 syslog priority notifications msg "NMSDIAG v2 trig=HB st=OK test=0"
event manager applet NMS-BGP-DOWN
 event syslog pattern "%BGP-5-ADJCHANGE: neighbor [0-9.]+ Down" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "neighbor ([0-9.]+) Down" "$_syslog_msg" match peer
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=BGP st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 set reason OTHER
 action 031 regexp "Notification sent" "$_syslog_msg"
 action 032 if $_regexp_result eq 1
 action 033  set reason NOTIFY_SENT
 action 034 end
 action 035 regexp "Notification received" "$_syslog_msg"
 action 036 if $_regexp_result eq 1
 action 037  set reason NOTIFY_RCVD
 action 038 end
 action 039 regexp "Peer closed" "$_syslog_msg"
 action 040 if $_regexp_result eq 1
 action 041  set reason PEER_CLOSED
 action 042 end
 action 043 regexp "Interface flap" "$_syslog_msg"
 action 044 if $_regexp_result eq 1
 action 045  set reason IF_FLAP
 action 046 end
 action 047 regexp "Admin" "$_syslog_msg"
 action 048 if $_regexp_result eq 1
 action 049  set reason ADMIN
 action 050 end
 action 060 cli command "enable"
 action 061 cli command "show ip bgp neighbors $peer"
 action 062 set bstate NA
 action 063 regexp "BGP state = ([A-Za-z]+)" "$_cli_result" match bstate
 action 064 regexp "hold time expired" "$_cli_result"
 action 065 if $_regexp_result eq 1
 action 066  set reason HOLD
 action 067 end
 action 070 syslog priority notifications msg "NMSDIAG v2 trig=BGP st=DOWN peer=$peer reason=$reason bstate=$bstate test=$tf"
 action 080 cli command "show clock | append unix:nms-diag.txt"
 action 081 cli command "show ip bgp summary | append unix:nms-diag.txt"
event manager applet NMS-BGP-UP
 event syslog pattern "%BGP-5-ADJCHANGE: neighbor [0-9.]+ Up" maxrun 60
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "neighbor ([0-9.]+) Up" "$_syslog_msg" match peer
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=BGP st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 wait 30
 action 031 cli command "enable"
 action 032 cli command "show ip bgp neighbors $peer"
 action 033 set pfx NA
 action 034 regexp "([0-9]+) accepted prefixes" "$_cli_result" match pfx
 action 040 syslog priority notifications msg "NMSDIAG v2 trig=BGP st=UP peer=$peer pfx=$pfx test=$tf"
event manager applet NMS-HSRP-CHANGE
 event syslog pattern "%HSRP-5-STATECHANGE: .*Active" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "STATECHANGE: ([A-Za-z0-9/.-]+) Grp ([0-9]+) state ([A-Za-z]+) -> ([A-Za-z]+)" "$_syslog_msg" match ifname grp from to
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=HSRP st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 set st LOSS
 action 031 if $to eq Active
 action 032  set st GAIN
 action 033 end
 action 040 cli command "enable"
 action 041 cli command "show standby $ifname $grp"
 action 042 set prio NA
 action 043 regexp "Priority ([0-9]+)" "$_cli_result" match prio
 action 044 set act NA
 action 045 regexp "Active router is ([a-z0-9.]+)" "$_cli_result" match act
 action 050 syslog priority notifications msg "NMSDIAG v2 trig=HSRP st=$st if=$ifname grp=$grp from=$from to=$to prio=$prio act=$act test=$tf"
end
```

되돌리기:

```
configure terminal
no event manager applet NMS-LINK-DOWN
no event manager applet NMS-LINK-UP
no event manager applet NMS-LACP-SUSP
no event manager applet NMS-BOOT
no event manager applet NMS-HB
no event manager applet NMS-BGP-DOWN
no event manager applet NMS-BGP-UP
no event manager applet NMS-HSRP-CHANGE
end
```

### WAN2 (IOS, wan) — diag_format `v2`

애플릿 8개: NMS-LINK-DOWN, NMS-LINK-UP, NMS-LACP-SUSP, NMS-BOOT, NMS-HB, NMS-BGP-DOWN, NMS-BGP-UP, NMS-HSRP-CHANGE. 메시지는 한 줄 key=value, 원본 show는 `unix:nms-diag.txt`.

```
configure terminal
no event manager applet NMS-LINK-FLAP
no event manager applet NMS-BGP-DOWN
no event manager applet NMS-HSRP-CHANGE
event manager applet NMS-LINK-DOWN
 event syslog pattern "%LINK-3-UPDOWN: Interface [A-Za-z0-9/.-]+, changed state to down" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Interface ([A-Za-z0-9/.-]+)," "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LINK st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show interfaces $ifname"
 action 040 set proto NA
 action 041 regexp "line protocol is ([a-z]+)" "$_cli_result" match proto
 action 042 set inerr NA
 action 043 regexp "([0-9]+) input errors" "$_cli_result" match inerr
 action 044 set crc NA
 action 045 regexp "([0-9]+) CRC" "$_cli_result" match crc
 action 046 set resets NA
 action 047 regexp "([0-9]+) interface resets" "$_cli_result" match resets
 action 048 set lostcar NA
 action 049 regexp "([0-9]+) lost carrier" "$_cli_result" match lostcar
 action 050 syslog priority notifications msg "NMSDIAG v2 trig=LINK st=DOWN if=$ifname proto=$proto inerr=$inerr crc=$crc resets=$resets lostcar=$lostcar test=$tf"
 action 060 cli command "show clock | append unix:nms-diag.txt"
 action 061 cli command "show interfaces $ifname | append unix:nms-diag.txt"
event manager applet NMS-LINK-UP
 event syslog pattern "%LINK-3-UPDOWN: Interface [A-Za-z0-9/.-]+, changed state to up" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Interface ([A-Za-z0-9/.-]+)," "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LINK st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show interfaces $ifname"
 action 042 set inerr NA
 action 043 regexp "([0-9]+) input errors" "$_cli_result" match inerr
 action 044 set crc NA
 action 045 regexp "([0-9]+) CRC" "$_cli_result" match crc
 action 046 set resets NA
 action 047 regexp "([0-9]+) interface resets" "$_cli_result" match resets
 action 050 syslog priority notifications msg "NMSDIAG v2 trig=LINK st=UP if=$ifname inerr=$inerr crc=$crc resets=$resets test=$tf"
event manager applet NMS-LACP-SUSP
 event syslog pattern "%EC-5-L3DONTBNDL2: [A-Za-z0-9/.-]+ suspended" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "L3DONTBNDL2: ([A-Za-z0-9/.-]+) suspended" "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LACP st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show running-config interface $ifname"
 action 032 set po NA
 action 033 regexp "channel-group ([0-9]+)" "$_cli_result" match po
 action 040 syslog priority notifications msg "NMSDIAG v2 trig=LACP st=SUSP if=$ifname po=$po reason=PARTNER_NO_LACP test=$tf"
event manager applet NMS-BOOT
 event timer cron cron-entry "@reboot" maxrun 180
 action 010 wait 90
 action 020 cli command "enable"
 action 021 cli command "show version"
 action 030 set reason NA
 action 031 regexp "reload reason: ([A-Za-z-]+)" "$_cli_result" match reason
 action 040 syslog priority notifications msg "NMSDIAG v2 trig=BOOT st=UP reason=$reason test=0"
event manager applet NMS-HB
 event timer watchdog time 600 maxrun 10
 action 010 syslog priority notifications msg "NMSDIAG v2 trig=HB st=OK test=0"
event manager applet NMS-BGP-DOWN
 event syslog pattern "%BGP-5-ADJCHANGE: neighbor [0-9.]+ Down" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "neighbor ([0-9.]+) Down" "$_syslog_msg" match peer
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=BGP st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 set reason OTHER
 action 031 regexp "Notification sent" "$_syslog_msg"
 action 032 if $_regexp_result eq 1
 action 033  set reason NOTIFY_SENT
 action 034 end
 action 035 regexp "Notification received" "$_syslog_msg"
 action 036 if $_regexp_result eq 1
 action 037  set reason NOTIFY_RCVD
 action 038 end
 action 039 regexp "Peer closed" "$_syslog_msg"
 action 040 if $_regexp_result eq 1
 action 041  set reason PEER_CLOSED
 action 042 end
 action 043 regexp "Interface flap" "$_syslog_msg"
 action 044 if $_regexp_result eq 1
 action 045  set reason IF_FLAP
 action 046 end
 action 047 regexp "Admin" "$_syslog_msg"
 action 048 if $_regexp_result eq 1
 action 049  set reason ADMIN
 action 050 end
 action 060 cli command "enable"
 action 061 cli command "show ip bgp neighbors $peer"
 action 062 set bstate NA
 action 063 regexp "BGP state = ([A-Za-z]+)" "$_cli_result" match bstate
 action 064 regexp "hold time expired" "$_cli_result"
 action 065 if $_regexp_result eq 1
 action 066  set reason HOLD
 action 067 end
 action 070 syslog priority notifications msg "NMSDIAG v2 trig=BGP st=DOWN peer=$peer reason=$reason bstate=$bstate test=$tf"
 action 080 cli command "show clock | append unix:nms-diag.txt"
 action 081 cli command "show ip bgp summary | append unix:nms-diag.txt"
event manager applet NMS-BGP-UP
 event syslog pattern "%BGP-5-ADJCHANGE: neighbor [0-9.]+ Up" maxrun 60
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "neighbor ([0-9.]+) Up" "$_syslog_msg" match peer
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=BGP st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 wait 30
 action 031 cli command "enable"
 action 032 cli command "show ip bgp neighbors $peer"
 action 033 set pfx NA
 action 034 regexp "([0-9]+) accepted prefixes" "$_cli_result" match pfx
 action 040 syslog priority notifications msg "NMSDIAG v2 trig=BGP st=UP peer=$peer pfx=$pfx test=$tf"
event manager applet NMS-HSRP-CHANGE
 event syslog pattern "%HSRP-5-STATECHANGE: .*Active" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "STATECHANGE: ([A-Za-z0-9/.-]+) Grp ([0-9]+) state ([A-Za-z]+) -> ([A-Za-z]+)" "$_syslog_msg" match ifname grp from to
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=HSRP st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 set st LOSS
 action 031 if $to eq Active
 action 032  set st GAIN
 action 033 end
 action 040 cli command "enable"
 action 041 cli command "show standby $ifname $grp"
 action 042 set prio NA
 action 043 regexp "Priority ([0-9]+)" "$_cli_result" match prio
 action 044 set act NA
 action 045 regexp "Active router is ([a-z0-9.]+)" "$_cli_result" match act
 action 050 syslog priority notifications msg "NMSDIAG v2 trig=HSRP st=$st if=$ifname grp=$grp from=$from to=$to prio=$prio act=$act test=$tf"
end
```

되돌리기:

```
configure terminal
no event manager applet NMS-LINK-DOWN
no event manager applet NMS-LINK-UP
no event manager applet NMS-LACP-SUSP
no event manager applet NMS-BOOT
no event manager applet NMS-HB
no event manager applet NMS-BGP-DOWN
no event manager applet NMS-BGP-UP
no event manager applet NMS-HSRP-CHANGE
end
```

### ASAv11 (ASA, firewall) — eem_mode `none`, diag_format `-`

**적용할 EEM 없음.** 1단계에서 ASA는 제외했다(inventory `eem_mode=none`, 사건의 진단 상태는 `not_supported`). IOS·NX-OS 문법을 ASA에 그대로 쓰지 않는다([docs/eem/asa.md](../eem/asa.md)).

### ASAv12 (ASA, firewall) — eem_mode `none`, diag_format `-`

**적용할 EEM 없음.** 1단계에서 ASA는 제외했다(inventory `eem_mode=none`, 사건의 진단 상태는 `not_supported`). IOS·NX-OS 문법을 ASA에 그대로 쓰지 않는다([docs/eem/asa.md](../eem/asa.md)).

### CC1 (NX-OS, core) — diag_format `v2_compact`

애플릿 34개: 포트 20 + Port-channel 9 + HSRP GAIN·LOSS(대표 Vlan210 Grp 210) + vPC peer-link + MAC 이동 + 하트비트(10분 scheduler). 증거는 `bootflash:nms-diag.log`(시각 머리줄 포함).

```
configure terminal
feature evmed
no event manager applet NMS-HSRP-CHANGE
no event manager applet NMS-VPC-DOWN
event manager applet NMS-LINK-ETH1x1
  event syslog pattern "Ethernet1/1 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x1
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/1 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x2
  event syslog pattern "Ethernet1/2 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x2
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/2 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x3
  event syslog pattern "Ethernet1/3 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x3
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/3 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x4
  event syslog pattern "Ethernet1/4 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x4
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/4 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x5
  event syslog pattern "Ethernet1/5 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x5
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/5 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x6
  event syslog pattern "Ethernet1/6 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x6
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/6 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x7
  event syslog pattern "Ethernet1/7 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x7
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/7 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x8
  event syslog pattern "Ethernet1/8 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x8
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/8 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x9
  event syslog pattern "Ethernet1/9 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x9
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/9 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x10
  event syslog pattern "Ethernet1/10 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x10
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/10 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x11
  event syslog pattern "Ethernet1/11 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x11
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/11 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x12
  event syslog pattern "Ethernet1/12 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x12
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/12 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x13
  event syslog pattern "Ethernet1/13 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x13
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/13 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x14
  event syslog pattern "Ethernet1/14 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x14
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/14 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x15
  event syslog pattern "Ethernet1/15 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x15
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/15 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x16
  event syslog pattern "Ethernet1/16 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x16
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/16 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x17
  event syslog pattern "Ethernet1/17 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x17
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/17 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x18
  event syslog pattern "Ethernet1/18 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x18
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/18 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x19
  event syslog pattern "Ethernet1/19 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x19
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/19 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x20
  event syslog pattern "Ethernet1/20 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x20
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/20 >> bootflash:nms-diag.log
event manager applet NMS-PO-PO1
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel1 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO1
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-PO-PO11
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel11 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO11
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-PO-PO12
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel12 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO12
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-PO-PO13
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel13 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO13
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-PO-PO14
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel14 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO14
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-PO-PO15
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel15 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO15
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-PO-PO16
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel16 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO16
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-PO-PO20
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel20 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO20
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-PO-PO30
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel30 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO30
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-HSRP-GAIN
  event syslog pattern "Vlan210 IPv4 Grp 210 state changed from .* to Active"
  action 1.0 syslog priority notifications msg NMSDIAGV2HSRPGAIN
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show hsrp brief >> bootflash:nms-diag.log
event manager applet NMS-HSRP-LOSS
  event syslog pattern "Vlan210 IPv4 Grp 210 state changed from Active"
  action 1.0 syslog priority notifications msg NMSDIAGV2HSRPLOSS
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show hsrp brief >> bootflash:nms-diag.log
event manager applet NMS-VPC-PL
  event syslog pattern "VPC_SUSP_ALL_VPC"
  action 1.0 syslog priority notifications msg NMSDIAGV2VPCPL
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show vpc brief >> bootflash:nms-diag.log
event manager applet NMS-MAC-MOVE
  event syslog pattern "L2FM_MAC_MOVE"
  action 1.0 syslog priority notifications msg NMSDIAGV2MACFLAP
event manager applet NMS-HB
  event none
  action 1.0 syslog priority notifications msg NMSDIAGV2HB
feature scheduler
scheduler job name NMS-HB
event manager run NMS-HB
end-job
scheduler schedule name NMS-HB-10M
  job name NMS-HB
  time start now repeat 10
end
```

되돌리기:

```
configure terminal
no event manager applet NMS-LINK-ETH1x1
no event manager applet NMS-LINK-ETH1x2
no event manager applet NMS-LINK-ETH1x3
no event manager applet NMS-LINK-ETH1x4
no event manager applet NMS-LINK-ETH1x5
no event manager applet NMS-LINK-ETH1x6
no event manager applet NMS-LINK-ETH1x7
no event manager applet NMS-LINK-ETH1x8
no event manager applet NMS-LINK-ETH1x9
no event manager applet NMS-LINK-ETH1x10
no event manager applet NMS-LINK-ETH1x11
no event manager applet NMS-LINK-ETH1x12
no event manager applet NMS-LINK-ETH1x13
no event manager applet NMS-LINK-ETH1x14
no event manager applet NMS-LINK-ETH1x15
no event manager applet NMS-LINK-ETH1x16
no event manager applet NMS-LINK-ETH1x17
no event manager applet NMS-LINK-ETH1x18
no event manager applet NMS-LINK-ETH1x19
no event manager applet NMS-LINK-ETH1x20
no event manager applet NMS-PO-PO1
no event manager applet NMS-PO-PO11
no event manager applet NMS-PO-PO12
no event manager applet NMS-PO-PO13
no event manager applet NMS-PO-PO14
no event manager applet NMS-PO-PO15
no event manager applet NMS-PO-PO16
no event manager applet NMS-PO-PO20
no event manager applet NMS-PO-PO30
no event manager applet NMS-HSRP-GAIN
no event manager applet NMS-HSRP-LOSS
no event manager applet NMS-VPC-PL
no event manager applet NMS-MAC-MOVE
no event manager applet NMS-HB
no scheduler schedule name NMS-HB-10M
no scheduler job name NMS-HB
end
```

### CC2 (NX-OS, core) — diag_format `v2_compact`

애플릿 34개: 포트 20 + Port-channel 9 + HSRP GAIN·LOSS(대표 Vlan210 Grp 210) + vPC peer-link + MAC 이동 + 하트비트(10분 scheduler). 증거는 `bootflash:nms-diag.log`(시각 머리줄 포함).

```
configure terminal
feature evmed
no event manager applet NMS-HSRP-CHANGE
no event manager applet NMS-VPC-DOWN
event manager applet NMS-LINK-ETH1x1
  event syslog pattern "Ethernet1/1 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x1
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/1 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x2
  event syslog pattern "Ethernet1/2 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x2
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/2 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x3
  event syslog pattern "Ethernet1/3 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x3
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/3 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x4
  event syslog pattern "Ethernet1/4 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x4
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/4 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x5
  event syslog pattern "Ethernet1/5 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x5
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/5 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x6
  event syslog pattern "Ethernet1/6 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x6
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/6 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x7
  event syslog pattern "Ethernet1/7 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x7
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/7 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x8
  event syslog pattern "Ethernet1/8 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x8
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/8 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x9
  event syslog pattern "Ethernet1/9 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x9
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/9 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x10
  event syslog pattern "Ethernet1/10 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x10
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/10 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x11
  event syslog pattern "Ethernet1/11 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x11
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/11 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x12
  event syslog pattern "Ethernet1/12 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x12
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/12 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x13
  event syslog pattern "Ethernet1/13 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x13
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/13 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x14
  event syslog pattern "Ethernet1/14 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x14
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/14 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x15
  event syslog pattern "Ethernet1/15 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x15
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/15 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x16
  event syslog pattern "Ethernet1/16 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x16
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/16 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x17
  event syslog pattern "Ethernet1/17 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x17
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/17 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x18
  event syslog pattern "Ethernet1/18 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x18
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/18 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x19
  event syslog pattern "Ethernet1/19 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x19
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/19 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x20
  event syslog pattern "Ethernet1/20 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x20
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/20 >> bootflash:nms-diag.log
event manager applet NMS-PO-PO1
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel1 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO1
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-PO-PO11
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel11 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO11
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-PO-PO12
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel12 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO12
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-PO-PO13
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel13 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO13
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-PO-PO14
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel14 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO14
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-PO-PO15
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel15 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO15
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-PO-PO16
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel16 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO16
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-PO-PO20
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel20 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO20
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-PO-PO30
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel30 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO30
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-HSRP-GAIN
  event syslog pattern "Vlan210 IPv4 Grp 210 state changed from .* to Active"
  action 1.0 syslog priority notifications msg NMSDIAGV2HSRPGAIN
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show hsrp brief >> bootflash:nms-diag.log
event manager applet NMS-HSRP-LOSS
  event syslog pattern "Vlan210 IPv4 Grp 210 state changed from Active"
  action 1.0 syslog priority notifications msg NMSDIAGV2HSRPLOSS
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show hsrp brief >> bootflash:nms-diag.log
event manager applet NMS-VPC-PL
  event syslog pattern "VPC_SUSP_ALL_VPC"
  action 1.0 syslog priority notifications msg NMSDIAGV2VPCPL
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show vpc brief >> bootflash:nms-diag.log
event manager applet NMS-MAC-MOVE
  event syslog pattern "L2FM_MAC_MOVE"
  action 1.0 syslog priority notifications msg NMSDIAGV2MACFLAP
event manager applet NMS-HB
  event none
  action 1.0 syslog priority notifications msg NMSDIAGV2HB
feature scheduler
scheduler job name NMS-HB
event manager run NMS-HB
end-job
scheduler schedule name NMS-HB-10M
  job name NMS-HB
  time start now repeat 10
end
```

되돌리기:

```
configure terminal
no event manager applet NMS-LINK-ETH1x1
no event manager applet NMS-LINK-ETH1x2
no event manager applet NMS-LINK-ETH1x3
no event manager applet NMS-LINK-ETH1x4
no event manager applet NMS-LINK-ETH1x5
no event manager applet NMS-LINK-ETH1x6
no event manager applet NMS-LINK-ETH1x7
no event manager applet NMS-LINK-ETH1x8
no event manager applet NMS-LINK-ETH1x9
no event manager applet NMS-LINK-ETH1x10
no event manager applet NMS-LINK-ETH1x11
no event manager applet NMS-LINK-ETH1x12
no event manager applet NMS-LINK-ETH1x13
no event manager applet NMS-LINK-ETH1x14
no event manager applet NMS-LINK-ETH1x15
no event manager applet NMS-LINK-ETH1x16
no event manager applet NMS-LINK-ETH1x17
no event manager applet NMS-LINK-ETH1x18
no event manager applet NMS-LINK-ETH1x19
no event manager applet NMS-LINK-ETH1x20
no event manager applet NMS-PO-PO1
no event manager applet NMS-PO-PO11
no event manager applet NMS-PO-PO12
no event manager applet NMS-PO-PO13
no event manager applet NMS-PO-PO14
no event manager applet NMS-PO-PO15
no event manager applet NMS-PO-PO16
no event manager applet NMS-PO-PO20
no event manager applet NMS-PO-PO30
no event manager applet NMS-HSRP-GAIN
no event manager applet NMS-HSRP-LOSS
no event manager applet NMS-VPC-PL
no event manager applet NMS-MAC-MOVE
no event manager applet NMS-HB
no scheduler schedule name NMS-HB-10M
no scheduler job name NMS-HB
end
```

### SRV1 (NX-OS, server-sw) — diag_format `v2_compact`

애플릿 12개: 포트 7 + Port-channel 2 + vPC peer-link + MAC 이동 + 하트비트(10분 scheduler). 증거는 `bootflash:nms-diag.log`(시각 머리줄 포함).

```
configure terminal
feature evmed
no event manager applet NMS-HSRP-CHANGE
no event manager applet NMS-VPC-DOWN
event manager applet NMS-LINK-ETH1x1
  event syslog pattern "Ethernet1/1 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x1
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/1 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x2
  event syslog pattern "Ethernet1/2 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x2
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/2 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x3
  event syslog pattern "Ethernet1/3 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x3
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/3 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x4
  event syslog pattern "Ethernet1/4 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x4
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/4 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x5
  event syslog pattern "Ethernet1/5 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x5
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/5 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x6
  event syslog pattern "Ethernet1/6 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x6
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/6 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x7
  event syslog pattern "Ethernet1/7 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x7
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/7 >> bootflash:nms-diag.log
event manager applet NMS-PO-PO20
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel20 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO20
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-PO-PO200
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel200 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO200
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-VPC-PL
  event syslog pattern "VPC_SUSP_ALL_VPC"
  action 1.0 syslog priority notifications msg NMSDIAGV2VPCPL
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show vpc brief >> bootflash:nms-diag.log
event manager applet NMS-MAC-MOVE
  event syslog pattern "L2FM_MAC_MOVE"
  action 1.0 syslog priority notifications msg NMSDIAGV2MACFLAP
event manager applet NMS-HB
  event none
  action 1.0 syslog priority notifications msg NMSDIAGV2HB
feature scheduler
scheduler job name NMS-HB
event manager run NMS-HB
end-job
scheduler schedule name NMS-HB-10M
  job name NMS-HB
  time start now repeat 10
end
```

되돌리기:

```
configure terminal
no event manager applet NMS-LINK-ETH1x1
no event manager applet NMS-LINK-ETH1x2
no event manager applet NMS-LINK-ETH1x3
no event manager applet NMS-LINK-ETH1x4
no event manager applet NMS-LINK-ETH1x5
no event manager applet NMS-LINK-ETH1x6
no event manager applet NMS-LINK-ETH1x7
no event manager applet NMS-PO-PO20
no event manager applet NMS-PO-PO200
no event manager applet NMS-VPC-PL
no event manager applet NMS-MAC-MOVE
no event manager applet NMS-HB
no scheduler schedule name NMS-HB-10M
no scheduler job name NMS-HB
end
```

### SRV2 (NX-OS, server-sw) — diag_format `v2_compact`

애플릿 12개: 포트 7 + Port-channel 2 + vPC peer-link + MAC 이동 + 하트비트(10분 scheduler). 증거는 `bootflash:nms-diag.log`(시각 머리줄 포함).

```
configure terminal
feature evmed
no event manager applet NMS-HSRP-CHANGE
no event manager applet NMS-VPC-DOWN
event manager applet NMS-LINK-ETH1x1
  event syslog pattern "Ethernet1/1 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x1
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/1 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x2
  event syslog pattern "Ethernet1/2 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x2
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/2 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x3
  event syslog pattern "Ethernet1/3 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x3
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/3 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x4
  event syslog pattern "Ethernet1/4 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x4
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/4 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x5
  event syslog pattern "Ethernet1/5 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x5
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/5 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x6
  event syslog pattern "Ethernet1/6 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x6
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/6 >> bootflash:nms-diag.log
event manager applet NMS-LINK-ETH1x7
  event syslog pattern "Ethernet1/7 is (down .[BD-Z]|suspended)"
  action 1.0 syslog priority notifications msg NMSDIAGV2LINKDOWNETH1x7
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 2.1 cli show logging last 5 >> bootflash:nms-diag.log
  action 3.0 cli show interface ethernet1/7 >> bootflash:nms-diag.log
event manager applet NMS-PO-PO20
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel20 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO20
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-PO-PO200
  event syslog pattern "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN: Interface port-channel200 is down"
  action 1.0 syslog priority notifications msg NMSDIAGV2PODOWNPO200
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show port-channel summary >> bootflash:nms-diag.log
event manager applet NMS-VPC-PL
  event syslog pattern "VPC_SUSP_ALL_VPC"
  action 1.0 syslog priority notifications msg NMSDIAGV2VPCPL
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show vpc brief >> bootflash:nms-diag.log
event manager applet NMS-MAC-MOVE
  event syslog pattern "L2FM_MAC_MOVE"
  action 1.0 syslog priority notifications msg NMSDIAGV2MACFLAP
event manager applet NMS-HB
  event none
  action 1.0 syslog priority notifications msg NMSDIAGV2HB
feature scheduler
scheduler job name NMS-HB
event manager run NMS-HB
end-job
scheduler schedule name NMS-HB-10M
  job name NMS-HB
  time start now repeat 10
end
```

되돌리기:

```
configure terminal
no event manager applet NMS-LINK-ETH1x1
no event manager applet NMS-LINK-ETH1x2
no event manager applet NMS-LINK-ETH1x3
no event manager applet NMS-LINK-ETH1x4
no event manager applet NMS-LINK-ETH1x5
no event manager applet NMS-LINK-ETH1x6
no event manager applet NMS-LINK-ETH1x7
no event manager applet NMS-PO-PO20
no event manager applet NMS-PO-PO200
no event manager applet NMS-VPC-PL
no event manager applet NMS-MAC-MOVE
no event manager applet NMS-HB
no scheduler schedule name NMS-HB-10M
no scheduler job name NMS-HB
end
```

### 1F1 (IOS, access) — diag_format `v2`

애플릿 8개: NMS-LINK-DOWN, NMS-LINK-UP, NMS-LACP-SUSP, NMS-BOOT, NMS-HB, NMS-ERRDIS, NMS-STP-GUARD, NMS-MAC-FLAP. 메시지는 한 줄 key=value, 원본 show는 `unix:nms-diag.txt`.

```
configure terminal
no event manager applet NMS-LINK-FLAP
event manager applet NMS-LINK-DOWN
 event syslog pattern "%LINK-3-UPDOWN: Interface [A-Za-z0-9/.-]+, changed state to down" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Interface ([A-Za-z0-9/.-]+)," "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LINK st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show interfaces $ifname"
 action 040 set proto NA
 action 041 regexp "line protocol is ([a-z]+)" "$_cli_result" match proto
 action 042 set inerr NA
 action 043 regexp "([0-9]+) input errors" "$_cli_result" match inerr
 action 044 set crc NA
 action 045 regexp "([0-9]+) CRC" "$_cli_result" match crc
 action 046 set resets NA
 action 047 regexp "([0-9]+) interface resets" "$_cli_result" match resets
 action 048 set lostcar NA
 action 049 regexp "([0-9]+) lost carrier" "$_cli_result" match lostcar
 action 050 syslog priority notifications msg "NMSDIAG v2 trig=LINK st=DOWN if=$ifname proto=$proto inerr=$inerr crc=$crc resets=$resets lostcar=$lostcar test=$tf"
 action 060 cli command "show clock | append unix:nms-diag.txt"
 action 061 cli command "show interfaces $ifname | append unix:nms-diag.txt"
event manager applet NMS-LINK-UP
 event syslog pattern "%LINK-3-UPDOWN: Interface [A-Za-z0-9/.-]+, changed state to up" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Interface ([A-Za-z0-9/.-]+)," "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LINK st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show interfaces $ifname"
 action 042 set inerr NA
 action 043 regexp "([0-9]+) input errors" "$_cli_result" match inerr
 action 044 set crc NA
 action 045 regexp "([0-9]+) CRC" "$_cli_result" match crc
 action 046 set resets NA
 action 047 regexp "([0-9]+) interface resets" "$_cli_result" match resets
 action 050 syslog priority notifications msg "NMSDIAG v2 trig=LINK st=UP if=$ifname inerr=$inerr crc=$crc resets=$resets test=$tf"
event manager applet NMS-LACP-SUSP
 event syslog pattern "%EC-5-L3DONTBNDL2: [A-Za-z0-9/.-]+ suspended" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "L3DONTBNDL2: ([A-Za-z0-9/.-]+) suspended" "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LACP st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show running-config interface $ifname"
 action 032 set po NA
 action 033 regexp "channel-group ([0-9]+)" "$_cli_result" match po
 action 040 syslog priority notifications msg "NMSDIAG v2 trig=LACP st=SUSP if=$ifname po=$po reason=PARTNER_NO_LACP test=$tf"
event manager applet NMS-BOOT
 event timer cron cron-entry "@reboot" maxrun 180
 action 010 wait 90
 action 020 cli command "enable"
 action 021 cli command "show version"
 action 030 set reason NA
 action 031 regexp "reload reason: ([A-Za-z-]+)" "$_cli_result" match reason
 action 040 syslog priority notifications msg "NMSDIAG v2 trig=BOOT st=UP reason=$reason test=0"
event manager applet NMS-HB
 event timer watchdog time 600 maxrun 10
 action 010 syslog priority notifications msg "NMSDIAG v2 trig=HB st=OK test=0"
event manager applet NMS-ERRDIS
 event syslog pattern "%PM-4-ERR_DISABLE: " maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "ERR_DISABLE: ([A-Za-z0-9_-]+) error detected on ([A-Za-z0-9/.-]+)," "$_syslog_msg" match cause ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=ERRDIS st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 syslog priority notifications msg "NMSDIAG v2 trig=ERRDIS st=DOWN if=$ifname cause=$cause test=$tf"
event manager applet NMS-STP-GUARD
 event syslog pattern "%SPANTREE-2-(ROOTGUARD|LOOPGUARD)_BLOCK" ratelimit 30 maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "(ROOT|LOOP)GUARD_BLOCK: .* port ([A-Za-z0-9/.-]+) on (VLAN[0-9]+)" "$_syslog_msg" match kind ifname vlan
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=STP st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 syslog priority notifications msg "NMSDIAG v2 trig=STP st=GUARD kind=$kind if=$ifname vlan=$vlan test=$tf"
event manager applet NMS-MAC-FLAP
 event syslog pattern "%SW_MATM-4-MACFLAP_NOTIF" ratelimit 60 maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Host ([0-9a-fA-F.]+) in vlan ([0-9]+) is flapping between port ([A-Za-z0-9/.-]+) and port ([A-Za-z0-9/.-]+)" "$_syslog_msg" match mac vlan p1 p2
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=MAC st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 syslog priority notifications msg "NMSDIAG v2 trig=MAC st=FLAP mac=$mac vlan=$vlan p1=$p1 p2=$p2 test=$tf"
end
```

되돌리기:

```
configure terminal
no event manager applet NMS-LINK-DOWN
no event manager applet NMS-LINK-UP
no event manager applet NMS-LACP-SUSP
no event manager applet NMS-BOOT
no event manager applet NMS-HB
no event manager applet NMS-ERRDIS
no event manager applet NMS-STP-GUARD
no event manager applet NMS-MAC-FLAP
end
```

### 1F2 (IOS, access) — diag_format `v2`

애플릿 8개: NMS-LINK-DOWN, NMS-LINK-UP, NMS-LACP-SUSP, NMS-BOOT, NMS-HB, NMS-ERRDIS, NMS-STP-GUARD, NMS-MAC-FLAP. 메시지는 한 줄 key=value, 원본 show는 `unix:nms-diag.txt`.

```
configure terminal
no event manager applet NMS-LINK-FLAP
event manager applet NMS-LINK-DOWN
 event syslog pattern "%LINK-3-UPDOWN: Interface [A-Za-z0-9/.-]+, changed state to down" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Interface ([A-Za-z0-9/.-]+)," "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LINK st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show interfaces $ifname"
 action 040 set proto NA
 action 041 regexp "line protocol is ([a-z]+)" "$_cli_result" match proto
 action 042 set inerr NA
 action 043 regexp "([0-9]+) input errors" "$_cli_result" match inerr
 action 044 set crc NA
 action 045 regexp "([0-9]+) CRC" "$_cli_result" match crc
 action 046 set resets NA
 action 047 regexp "([0-9]+) interface resets" "$_cli_result" match resets
 action 048 set lostcar NA
 action 049 regexp "([0-9]+) lost carrier" "$_cli_result" match lostcar
 action 050 syslog priority notifications msg "NMSDIAG v2 trig=LINK st=DOWN if=$ifname proto=$proto inerr=$inerr crc=$crc resets=$resets lostcar=$lostcar test=$tf"
 action 060 cli command "show clock | append unix:nms-diag.txt"
 action 061 cli command "show interfaces $ifname | append unix:nms-diag.txt"
event manager applet NMS-LINK-UP
 event syslog pattern "%LINK-3-UPDOWN: Interface [A-Za-z0-9/.-]+, changed state to up" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Interface ([A-Za-z0-9/.-]+)," "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LINK st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show interfaces $ifname"
 action 042 set inerr NA
 action 043 regexp "([0-9]+) input errors" "$_cli_result" match inerr
 action 044 set crc NA
 action 045 regexp "([0-9]+) CRC" "$_cli_result" match crc
 action 046 set resets NA
 action 047 regexp "([0-9]+) interface resets" "$_cli_result" match resets
 action 050 syslog priority notifications msg "NMSDIAG v2 trig=LINK st=UP if=$ifname inerr=$inerr crc=$crc resets=$resets test=$tf"
event manager applet NMS-LACP-SUSP
 event syslog pattern "%EC-5-L3DONTBNDL2: [A-Za-z0-9/.-]+ suspended" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "L3DONTBNDL2: ([A-Za-z0-9/.-]+) suspended" "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LACP st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show running-config interface $ifname"
 action 032 set po NA
 action 033 regexp "channel-group ([0-9]+)" "$_cli_result" match po
 action 040 syslog priority notifications msg "NMSDIAG v2 trig=LACP st=SUSP if=$ifname po=$po reason=PARTNER_NO_LACP test=$tf"
event manager applet NMS-BOOT
 event timer cron cron-entry "@reboot" maxrun 180
 action 010 wait 90
 action 020 cli command "enable"
 action 021 cli command "show version"
 action 030 set reason NA
 action 031 regexp "reload reason: ([A-Za-z-]+)" "$_cli_result" match reason
 action 040 syslog priority notifications msg "NMSDIAG v2 trig=BOOT st=UP reason=$reason test=0"
event manager applet NMS-HB
 event timer watchdog time 600 maxrun 10
 action 010 syslog priority notifications msg "NMSDIAG v2 trig=HB st=OK test=0"
event manager applet NMS-ERRDIS
 event syslog pattern "%PM-4-ERR_DISABLE: " maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "ERR_DISABLE: ([A-Za-z0-9_-]+) error detected on ([A-Za-z0-9/.-]+)," "$_syslog_msg" match cause ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=ERRDIS st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 syslog priority notifications msg "NMSDIAG v2 trig=ERRDIS st=DOWN if=$ifname cause=$cause test=$tf"
event manager applet NMS-STP-GUARD
 event syslog pattern "%SPANTREE-2-(ROOTGUARD|LOOPGUARD)_BLOCK" ratelimit 30 maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "(ROOT|LOOP)GUARD_BLOCK: .* port ([A-Za-z0-9/.-]+) on (VLAN[0-9]+)" "$_syslog_msg" match kind ifname vlan
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=STP st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 syslog priority notifications msg "NMSDIAG v2 trig=STP st=GUARD kind=$kind if=$ifname vlan=$vlan test=$tf"
event manager applet NMS-MAC-FLAP
 event syslog pattern "%SW_MATM-4-MACFLAP_NOTIF" ratelimit 60 maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Host ([0-9a-fA-F.]+) in vlan ([0-9]+) is flapping between port ([A-Za-z0-9/.-]+) and port ([A-Za-z0-9/.-]+)" "$_syslog_msg" match mac vlan p1 p2
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=MAC st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 syslog priority notifications msg "NMSDIAG v2 trig=MAC st=FLAP mac=$mac vlan=$vlan p1=$p1 p2=$p2 test=$tf"
end
```

되돌리기:

```
configure terminal
no event manager applet NMS-LINK-DOWN
no event manager applet NMS-LINK-UP
no event manager applet NMS-LACP-SUSP
no event manager applet NMS-BOOT
no event manager applet NMS-HB
no event manager applet NMS-ERRDIS
no event manager applet NMS-STP-GUARD
no event manager applet NMS-MAC-FLAP
end
```

### 2F1 (IOS, access) — diag_format `v2`

애플릿 8개: NMS-LINK-DOWN, NMS-LINK-UP, NMS-LACP-SUSP, NMS-BOOT, NMS-HB, NMS-ERRDIS, NMS-STP-GUARD, NMS-MAC-FLAP. 메시지는 한 줄 key=value, 원본 show는 `unix:nms-diag.txt`.

```
configure terminal
no event manager applet NMS-LINK-FLAP
event manager applet NMS-LINK-DOWN
 event syslog pattern "%LINK-3-UPDOWN: Interface [A-Za-z0-9/.-]+, changed state to down" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Interface ([A-Za-z0-9/.-]+)," "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LINK st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show interfaces $ifname"
 action 040 set proto NA
 action 041 regexp "line protocol is ([a-z]+)" "$_cli_result" match proto
 action 042 set inerr NA
 action 043 regexp "([0-9]+) input errors" "$_cli_result" match inerr
 action 044 set crc NA
 action 045 regexp "([0-9]+) CRC" "$_cli_result" match crc
 action 046 set resets NA
 action 047 regexp "([0-9]+) interface resets" "$_cli_result" match resets
 action 048 set lostcar NA
 action 049 regexp "([0-9]+) lost carrier" "$_cli_result" match lostcar
 action 050 syslog priority notifications msg "NMSDIAG v2 trig=LINK st=DOWN if=$ifname proto=$proto inerr=$inerr crc=$crc resets=$resets lostcar=$lostcar test=$tf"
 action 060 cli command "show clock | append unix:nms-diag.txt"
 action 061 cli command "show interfaces $ifname | append unix:nms-diag.txt"
event manager applet NMS-LINK-UP
 event syslog pattern "%LINK-3-UPDOWN: Interface [A-Za-z0-9/.-]+, changed state to up" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Interface ([A-Za-z0-9/.-]+)," "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LINK st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show interfaces $ifname"
 action 042 set inerr NA
 action 043 regexp "([0-9]+) input errors" "$_cli_result" match inerr
 action 044 set crc NA
 action 045 regexp "([0-9]+) CRC" "$_cli_result" match crc
 action 046 set resets NA
 action 047 regexp "([0-9]+) interface resets" "$_cli_result" match resets
 action 050 syslog priority notifications msg "NMSDIAG v2 trig=LINK st=UP if=$ifname inerr=$inerr crc=$crc resets=$resets test=$tf"
event manager applet NMS-LACP-SUSP
 event syslog pattern "%EC-5-L3DONTBNDL2: [A-Za-z0-9/.-]+ suspended" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "L3DONTBNDL2: ([A-Za-z0-9/.-]+) suspended" "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LACP st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show running-config interface $ifname"
 action 032 set po NA
 action 033 regexp "channel-group ([0-9]+)" "$_cli_result" match po
 action 040 syslog priority notifications msg "NMSDIAG v2 trig=LACP st=SUSP if=$ifname po=$po reason=PARTNER_NO_LACP test=$tf"
event manager applet NMS-BOOT
 event timer cron cron-entry "@reboot" maxrun 180
 action 010 wait 90
 action 020 cli command "enable"
 action 021 cli command "show version"
 action 030 set reason NA
 action 031 regexp "reload reason: ([A-Za-z-]+)" "$_cli_result" match reason
 action 040 syslog priority notifications msg "NMSDIAG v2 trig=BOOT st=UP reason=$reason test=0"
event manager applet NMS-HB
 event timer watchdog time 600 maxrun 10
 action 010 syslog priority notifications msg "NMSDIAG v2 trig=HB st=OK test=0"
event manager applet NMS-ERRDIS
 event syslog pattern "%PM-4-ERR_DISABLE: " maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "ERR_DISABLE: ([A-Za-z0-9_-]+) error detected on ([A-Za-z0-9/.-]+)," "$_syslog_msg" match cause ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=ERRDIS st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 syslog priority notifications msg "NMSDIAG v2 trig=ERRDIS st=DOWN if=$ifname cause=$cause test=$tf"
event manager applet NMS-STP-GUARD
 event syslog pattern "%SPANTREE-2-(ROOTGUARD|LOOPGUARD)_BLOCK" ratelimit 30 maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "(ROOT|LOOP)GUARD_BLOCK: .* port ([A-Za-z0-9/.-]+) on (VLAN[0-9]+)" "$_syslog_msg" match kind ifname vlan
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=STP st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 syslog priority notifications msg "NMSDIAG v2 trig=STP st=GUARD kind=$kind if=$ifname vlan=$vlan test=$tf"
event manager applet NMS-MAC-FLAP
 event syslog pattern "%SW_MATM-4-MACFLAP_NOTIF" ratelimit 60 maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Host ([0-9a-fA-F.]+) in vlan ([0-9]+) is flapping between port ([A-Za-z0-9/.-]+) and port ([A-Za-z0-9/.-]+)" "$_syslog_msg" match mac vlan p1 p2
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=MAC st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 syslog priority notifications msg "NMSDIAG v2 trig=MAC st=FLAP mac=$mac vlan=$vlan p1=$p1 p2=$p2 test=$tf"
end
```

되돌리기:

```
configure terminal
no event manager applet NMS-LINK-DOWN
no event manager applet NMS-LINK-UP
no event manager applet NMS-LACP-SUSP
no event manager applet NMS-BOOT
no event manager applet NMS-HB
no event manager applet NMS-ERRDIS
no event manager applet NMS-STP-GUARD
no event manager applet NMS-MAC-FLAP
end
```

### 2F2 (IOS, access) — diag_format `v2`

애플릿 8개: NMS-LINK-DOWN, NMS-LINK-UP, NMS-LACP-SUSP, NMS-BOOT, NMS-HB, NMS-ERRDIS, NMS-STP-GUARD, NMS-MAC-FLAP. 메시지는 한 줄 key=value, 원본 show는 `unix:nms-diag.txt`.

```
configure terminal
no event manager applet NMS-LINK-FLAP
event manager applet NMS-LINK-DOWN
 event syslog pattern "%LINK-3-UPDOWN: Interface [A-Za-z0-9/.-]+, changed state to down" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Interface ([A-Za-z0-9/.-]+)," "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LINK st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show interfaces $ifname"
 action 040 set proto NA
 action 041 regexp "line protocol is ([a-z]+)" "$_cli_result" match proto
 action 042 set inerr NA
 action 043 regexp "([0-9]+) input errors" "$_cli_result" match inerr
 action 044 set crc NA
 action 045 regexp "([0-9]+) CRC" "$_cli_result" match crc
 action 046 set resets NA
 action 047 regexp "([0-9]+) interface resets" "$_cli_result" match resets
 action 048 set lostcar NA
 action 049 regexp "([0-9]+) lost carrier" "$_cli_result" match lostcar
 action 050 syslog priority notifications msg "NMSDIAG v2 trig=LINK st=DOWN if=$ifname proto=$proto inerr=$inerr crc=$crc resets=$resets lostcar=$lostcar test=$tf"
 action 060 cli command "show clock | append unix:nms-diag.txt"
 action 061 cli command "show interfaces $ifname | append unix:nms-diag.txt"
event manager applet NMS-LINK-UP
 event syslog pattern "%LINK-3-UPDOWN: Interface [A-Za-z0-9/.-]+, changed state to up" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Interface ([A-Za-z0-9/.-]+)," "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LINK st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show interfaces $ifname"
 action 042 set inerr NA
 action 043 regexp "([0-9]+) input errors" "$_cli_result" match inerr
 action 044 set crc NA
 action 045 regexp "([0-9]+) CRC" "$_cli_result" match crc
 action 046 set resets NA
 action 047 regexp "([0-9]+) interface resets" "$_cli_result" match resets
 action 050 syslog priority notifications msg "NMSDIAG v2 trig=LINK st=UP if=$ifname inerr=$inerr crc=$crc resets=$resets test=$tf"
event manager applet NMS-LACP-SUSP
 event syslog pattern "%EC-5-L3DONTBNDL2: [A-Za-z0-9/.-]+ suspended" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "L3DONTBNDL2: ([A-Za-z0-9/.-]+) suspended" "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LACP st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show running-config interface $ifname"
 action 032 set po NA
 action 033 regexp "channel-group ([0-9]+)" "$_cli_result" match po
 action 040 syslog priority notifications msg "NMSDIAG v2 trig=LACP st=SUSP if=$ifname po=$po reason=PARTNER_NO_LACP test=$tf"
event manager applet NMS-BOOT
 event timer cron cron-entry "@reboot" maxrun 180
 action 010 wait 90
 action 020 cli command "enable"
 action 021 cli command "show version"
 action 030 set reason NA
 action 031 regexp "reload reason: ([A-Za-z-]+)" "$_cli_result" match reason
 action 040 syslog priority notifications msg "NMSDIAG v2 trig=BOOT st=UP reason=$reason test=0"
event manager applet NMS-HB
 event timer watchdog time 600 maxrun 10
 action 010 syslog priority notifications msg "NMSDIAG v2 trig=HB st=OK test=0"
event manager applet NMS-ERRDIS
 event syslog pattern "%PM-4-ERR_DISABLE: " maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "ERR_DISABLE: ([A-Za-z0-9_-]+) error detected on ([A-Za-z0-9/.-]+)," "$_syslog_msg" match cause ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=ERRDIS st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 syslog priority notifications msg "NMSDIAG v2 trig=ERRDIS st=DOWN if=$ifname cause=$cause test=$tf"
event manager applet NMS-STP-GUARD
 event syslog pattern "%SPANTREE-2-(ROOTGUARD|LOOPGUARD)_BLOCK" ratelimit 30 maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "(ROOT|LOOP)GUARD_BLOCK: .* port ([A-Za-z0-9/.-]+) on (VLAN[0-9]+)" "$_syslog_msg" match kind ifname vlan
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=STP st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 syslog priority notifications msg "NMSDIAG v2 trig=STP st=GUARD kind=$kind if=$ifname vlan=$vlan test=$tf"
event manager applet NMS-MAC-FLAP
 event syslog pattern "%SW_MATM-4-MACFLAP_NOTIF" ratelimit 60 maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Host ([0-9a-fA-F.]+) in vlan ([0-9]+) is flapping between port ([A-Za-z0-9/.-]+) and port ([A-Za-z0-9/.-]+)" "$_syslog_msg" match mac vlan p1 p2
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=MAC st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 syslog priority notifications msg "NMSDIAG v2 trig=MAC st=FLAP mac=$mac vlan=$vlan p1=$p1 p2=$p2 test=$tf"
end
```

되돌리기:

```
configure terminal
no event manager applet NMS-LINK-DOWN
no event manager applet NMS-LINK-UP
no event manager applet NMS-LACP-SUSP
no event manager applet NMS-BOOT
no event manager applet NMS-HB
no event manager applet NMS-ERRDIS
no event manager applet NMS-STP-GUARD
no event manager applet NMS-MAC-FLAP
end
```

### 3F1 (IOS, access) — diag_format `v2`

애플릿 8개: NMS-LINK-DOWN, NMS-LINK-UP, NMS-LACP-SUSP, NMS-BOOT, NMS-HB, NMS-ERRDIS, NMS-STP-GUARD, NMS-MAC-FLAP. 메시지는 한 줄 key=value, 원본 show는 `unix:nms-diag.txt`.

```
configure terminal
no event manager applet NMS-LINK-FLAP
event manager applet NMS-LINK-DOWN
 event syslog pattern "%LINK-3-UPDOWN: Interface [A-Za-z0-9/.-]+, changed state to down" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Interface ([A-Za-z0-9/.-]+)," "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LINK st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show interfaces $ifname"
 action 040 set proto NA
 action 041 regexp "line protocol is ([a-z]+)" "$_cli_result" match proto
 action 042 set inerr NA
 action 043 regexp "([0-9]+) input errors" "$_cli_result" match inerr
 action 044 set crc NA
 action 045 regexp "([0-9]+) CRC" "$_cli_result" match crc
 action 046 set resets NA
 action 047 regexp "([0-9]+) interface resets" "$_cli_result" match resets
 action 048 set lostcar NA
 action 049 regexp "([0-9]+) lost carrier" "$_cli_result" match lostcar
 action 050 syslog priority notifications msg "NMSDIAG v2 trig=LINK st=DOWN if=$ifname proto=$proto inerr=$inerr crc=$crc resets=$resets lostcar=$lostcar test=$tf"
 action 060 cli command "show clock | append unix:nms-diag.txt"
 action 061 cli command "show interfaces $ifname | append unix:nms-diag.txt"
event manager applet NMS-LINK-UP
 event syslog pattern "%LINK-3-UPDOWN: Interface [A-Za-z0-9/.-]+, changed state to up" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Interface ([A-Za-z0-9/.-]+)," "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LINK st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show interfaces $ifname"
 action 042 set inerr NA
 action 043 regexp "([0-9]+) input errors" "$_cli_result" match inerr
 action 044 set crc NA
 action 045 regexp "([0-9]+) CRC" "$_cli_result" match crc
 action 046 set resets NA
 action 047 regexp "([0-9]+) interface resets" "$_cli_result" match resets
 action 050 syslog priority notifications msg "NMSDIAG v2 trig=LINK st=UP if=$ifname inerr=$inerr crc=$crc resets=$resets test=$tf"
event manager applet NMS-LACP-SUSP
 event syslog pattern "%EC-5-L3DONTBNDL2: [A-Za-z0-9/.-]+ suspended" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "L3DONTBNDL2: ([A-Za-z0-9/.-]+) suspended" "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LACP st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show running-config interface $ifname"
 action 032 set po NA
 action 033 regexp "channel-group ([0-9]+)" "$_cli_result" match po
 action 040 syslog priority notifications msg "NMSDIAG v2 trig=LACP st=SUSP if=$ifname po=$po reason=PARTNER_NO_LACP test=$tf"
event manager applet NMS-BOOT
 event timer cron cron-entry "@reboot" maxrun 180
 action 010 wait 90
 action 020 cli command "enable"
 action 021 cli command "show version"
 action 030 set reason NA
 action 031 regexp "reload reason: ([A-Za-z-]+)" "$_cli_result" match reason
 action 040 syslog priority notifications msg "NMSDIAG v2 trig=BOOT st=UP reason=$reason test=0"
event manager applet NMS-HB
 event timer watchdog time 600 maxrun 10
 action 010 syslog priority notifications msg "NMSDIAG v2 trig=HB st=OK test=0"
event manager applet NMS-ERRDIS
 event syslog pattern "%PM-4-ERR_DISABLE: " maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "ERR_DISABLE: ([A-Za-z0-9_-]+) error detected on ([A-Za-z0-9/.-]+)," "$_syslog_msg" match cause ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=ERRDIS st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 syslog priority notifications msg "NMSDIAG v2 trig=ERRDIS st=DOWN if=$ifname cause=$cause test=$tf"
event manager applet NMS-STP-GUARD
 event syslog pattern "%SPANTREE-2-(ROOTGUARD|LOOPGUARD)_BLOCK" ratelimit 30 maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "(ROOT|LOOP)GUARD_BLOCK: .* port ([A-Za-z0-9/.-]+) on (VLAN[0-9]+)" "$_syslog_msg" match kind ifname vlan
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=STP st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 syslog priority notifications msg "NMSDIAG v2 trig=STP st=GUARD kind=$kind if=$ifname vlan=$vlan test=$tf"
event manager applet NMS-MAC-FLAP
 event syslog pattern "%SW_MATM-4-MACFLAP_NOTIF" ratelimit 60 maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Host ([0-9a-fA-F.]+) in vlan ([0-9]+) is flapping between port ([A-Za-z0-9/.-]+) and port ([A-Za-z0-9/.-]+)" "$_syslog_msg" match mac vlan p1 p2
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=MAC st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 syslog priority notifications msg "NMSDIAG v2 trig=MAC st=FLAP mac=$mac vlan=$vlan p1=$p1 p2=$p2 test=$tf"
end
```

되돌리기:

```
configure terminal
no event manager applet NMS-LINK-DOWN
no event manager applet NMS-LINK-UP
no event manager applet NMS-LACP-SUSP
no event manager applet NMS-BOOT
no event manager applet NMS-HB
no event manager applet NMS-ERRDIS
no event manager applet NMS-STP-GUARD
no event manager applet NMS-MAC-FLAP
end
```

### 3F2 (IOS, access) — diag_format `v2`

애플릿 8개: NMS-LINK-DOWN, NMS-LINK-UP, NMS-LACP-SUSP, NMS-BOOT, NMS-HB, NMS-ERRDIS, NMS-STP-GUARD, NMS-MAC-FLAP. 메시지는 한 줄 key=value, 원본 show는 `unix:nms-diag.txt`.

```
configure terminal
no event manager applet NMS-LINK-FLAP
event manager applet NMS-LINK-DOWN
 event syslog pattern "%LINK-3-UPDOWN: Interface [A-Za-z0-9/.-]+, changed state to down" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Interface ([A-Za-z0-9/.-]+)," "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LINK st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show interfaces $ifname"
 action 040 set proto NA
 action 041 regexp "line protocol is ([a-z]+)" "$_cli_result" match proto
 action 042 set inerr NA
 action 043 regexp "([0-9]+) input errors" "$_cli_result" match inerr
 action 044 set crc NA
 action 045 regexp "([0-9]+) CRC" "$_cli_result" match crc
 action 046 set resets NA
 action 047 regexp "([0-9]+) interface resets" "$_cli_result" match resets
 action 048 set lostcar NA
 action 049 regexp "([0-9]+) lost carrier" "$_cli_result" match lostcar
 action 050 syslog priority notifications msg "NMSDIAG v2 trig=LINK st=DOWN if=$ifname proto=$proto inerr=$inerr crc=$crc resets=$resets lostcar=$lostcar test=$tf"
 action 060 cli command "show clock | append unix:nms-diag.txt"
 action 061 cli command "show interfaces $ifname | append unix:nms-diag.txt"
event manager applet NMS-LINK-UP
 event syslog pattern "%LINK-3-UPDOWN: Interface [A-Za-z0-9/.-]+, changed state to up" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Interface ([A-Za-z0-9/.-]+)," "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LINK st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show interfaces $ifname"
 action 042 set inerr NA
 action 043 regexp "([0-9]+) input errors" "$_cli_result" match inerr
 action 044 set crc NA
 action 045 regexp "([0-9]+) CRC" "$_cli_result" match crc
 action 046 set resets NA
 action 047 regexp "([0-9]+) interface resets" "$_cli_result" match resets
 action 050 syslog priority notifications msg "NMSDIAG v2 trig=LINK st=UP if=$ifname inerr=$inerr crc=$crc resets=$resets test=$tf"
event manager applet NMS-LACP-SUSP
 event syslog pattern "%EC-5-L3DONTBNDL2: [A-Za-z0-9/.-]+ suspended" maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "L3DONTBNDL2: ([A-Za-z0-9/.-]+) suspended" "$_syslog_msg" match ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=LACP st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 cli command "enable"
 action 031 cli command "show running-config interface $ifname"
 action 032 set po NA
 action 033 regexp "channel-group ([0-9]+)" "$_cli_result" match po
 action 040 syslog priority notifications msg "NMSDIAG v2 trig=LACP st=SUSP if=$ifname po=$po reason=PARTNER_NO_LACP test=$tf"
event manager applet NMS-BOOT
 event timer cron cron-entry "@reboot" maxrun 180
 action 010 wait 90
 action 020 cli command "enable"
 action 021 cli command "show version"
 action 030 set reason NA
 action 031 regexp "reload reason: ([A-Za-z-]+)" "$_cli_result" match reason
 action 040 syslog priority notifications msg "NMSDIAG v2 trig=BOOT st=UP reason=$reason test=0"
event manager applet NMS-HB
 event timer watchdog time 600 maxrun 10
 action 010 syslog priority notifications msg "NMSDIAG v2 trig=HB st=OK test=0"
event manager applet NMS-ERRDIS
 event syslog pattern "%PM-4-ERR_DISABLE: " maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "ERR_DISABLE: ([A-Za-z0-9_-]+) error detected on ([A-Za-z0-9/.-]+)," "$_syslog_msg" match cause ifname
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=ERRDIS st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 syslog priority notifications msg "NMSDIAG v2 trig=ERRDIS st=DOWN if=$ifname cause=$cause test=$tf"
event manager applet NMS-STP-GUARD
 event syslog pattern "%SPANTREE-2-(ROOTGUARD|LOOPGUARD)_BLOCK" ratelimit 30 maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "(ROOT|LOOP)GUARD_BLOCK: .* port ([A-Za-z0-9/.-]+) on (VLAN[0-9]+)" "$_syslog_msg" match kind ifname vlan
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=STP st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 syslog priority notifications msg "NMSDIAG v2 trig=STP st=GUARD kind=$kind if=$ifname vlan=$vlan test=$tf"
event manager applet NMS-MAC-FLAP
 event syslog pattern "%SW_MATM-4-MACFLAP_NOTIF" ratelimit 60 maxrun 30
 action 010 set tf 0
 action 011 regexp "LAB_SIM_ONLY" "$_syslog_msg"
 action 012 if $_regexp_result eq 1
 action 013  set tf 1
 action 014 end
 action 020 regexp "Host ([0-9a-fA-F.]+) in vlan ([0-9]+) is flapping between port ([A-Za-z0-9/.-]+) and port ([A-Za-z0-9/.-]+)" "$_syslog_msg" match mac vlan p1 p2
 action 021 if $_regexp_result ne 1
 action 022  syslog priority notifications msg "NMSDIAG v2 trig=MAC st=PARSEFAIL test=$tf"
 action 023  exit
 action 024 end
 action 030 syslog priority notifications msg "NMSDIAG v2 trig=MAC st=FLAP mac=$mac vlan=$vlan p1=$p1 p2=$p2 test=$tf"
end
```

되돌리기:

```
configure terminal
no event manager applet NMS-LINK-DOWN
no event manager applet NMS-LINK-UP
no event manager applet NMS-LACP-SUSP
no event manager applet NMS-BOOT
no event manager applet NMS-HB
no event manager applet NMS-ERRDIS
no event manager applet NMS-STP-GUARD
no event manager applet NMS-MAC-FLAP
end
```

## 조건부 — vPC keep-alive 애플릿 (keep-alive 경로를 고친 뒤)

대상: CC1, CC2, SRV1, SRV2. 지금 `PEER_KEEP_ALIVE_RECV_FAIL`이 하루 약 20번 나와 넣으면 매번 실행된다. peer-link 장애(`NMS-VPC-PL`)는 장비별 블록에 이미 들어 있어 이것과 분리했다.

```
configure terminal
event manager applet NMS-VPC-KA
  event syslog pattern "PEER_KEEP_ALIVE_RECV_FAIL"
  action 1.0 syslog priority notifications msg NMSDIAGV2VPCKA
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show vpc peer-keepalive >> bootflash:nms-diag.log
end
```

되돌리기:

```
configure terminal
no event manager applet NMS-VPC-KA
end
```

## 조건부 — STP 분쟁 애플릿 (access 업링크 LACP 정상화 후)

대상: CC1, CC2, SRV1, SRV2. CC1은 지금 Po11~16에서 `STP-2-DISPUTE_DETECTED`를 하루 약 340번 낸다(업링크가 LACP로 묶이지 않아 개별 포트로 BPDU를 주고받음). 이 상태에서 넣으면 매번 실행되므로 LACP를 고친 뒤 붙인다. 서버는 아직 분쟁을 사건으로 만들지 않는다(EEM 표식은 붙을 사건이 없어 orphan으로 남는다).

```
configure terminal
event manager applet NMS-STP-DISPUTE
  event syslog pattern "STP-2-DISPUTE_DETECTED"
  action 1.0 syslog priority notifications msg NMSDIAGV2STP
  action 2.0 cli show clock >> bootflash:nms-diag.log
  action 3.0 cli show spanning-tree blockedports >> bootflash:nms-diag.log
end
```

되돌리기:

```
configure terminal
no event manager applet NMS-STP-DISPUTE
end
```

## 선택 — ASA EEM (장비에 증거 파일 남기기)

ASA EEM(9.2+)은 결과를 syslog로 보내지 못하고 파일에 남긴다. 서버 사건은 ASA 자체 로그(Failover·622001·405001)로 이미 만들어지므로 적용은 선택이다. ASAv11·ASAv12 둘 다(Failover는 양쪽 기록이 있어야 비교 가능). PNET 실기 확인 필요(E-13).

| 애플릿 | 잡는 로그 | 남기는 것 | 파일 |
|---|---|---|---|
| `NMS-ASA-FAILOVER` | Failover 전환(104001~104004) | `show failover state`, `show failover interface` | `disk0:/nms-eem-failover.txt` |
| `NMS-ASA-FO-COMM` | Failover 통신 상실(105005, 11-26 실제 수신) | `show failover state`, `show interface ip brief` | `disk0:/nms-eem-failover.txt` |
| `NMS-ASA-SLA-ROUTE` | SLA 추적 경로 제거·추가(622001) | `show route 0.0.0.0`, `show sla monitor operational-state` | `disk0:/nms-eem-sla.txt` |
| `NMS-ASA-ARP-COLL` | ARP 충돌(405001, 11-26 실제 수신) | `show arp` | `disk0:/nms-eem-arp.txt` |

```
configure terminal
event manager applet NMS-ASA-FAILOVER
 event syslog id 104001-104004
 action 0 cli command "show failover state"
 action 1 cli command "show failover interface"
 output file append disk0:/nms-eem-failover.txt
event manager applet NMS-ASA-FO-COMM
 event syslog id 105005
 action 0 cli command "show failover state"
 action 1 cli command "show interface ip brief"
 output file append disk0:/nms-eem-failover.txt
event manager applet NMS-ASA-SLA-ROUTE
 event syslog id 622001
 action 0 cli command "show route 0.0.0.0"
 action 1 cli command "show sla monitor operational-state"
 output file append disk0:/nms-eem-sla.txt
event manager applet NMS-ASA-ARP-COLL
 event syslog id 405001
 action 0 cli command "show arp"
 output file append disk0:/nms-eem-arp.txt
end
```

되돌리기:

```
configure terminal
no event manager applet NMS-ASA-FAILOVER
no event manager applet NMS-ASA-FO-COMM
no event manager applet NMS-ASA-SLA-ROUTE
no event manager applet NMS-ASA-ARP-COLL
end
```
