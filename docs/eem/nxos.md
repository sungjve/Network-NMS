# NX-OS EEM 초안 — CC1, CC2, SRV1, SRV2 (시험: n9k-1)

> **기록용 (2026-11-27):** 이 문서는 EEM v1 단계의 초안·설계다. 장비에 붙일 최신 설정과 장애 유형 분류는 [EEM_CONFIGS.md](../device-configs/EEM_CONFIGS.md)(v2)에 있다.

상태: **초안. 아래 명령 중 실기로 확인한 것은 2026-11-17 n9k-1 수동 시험 한 건뿐이다** (`feature evmed`, `event none`, 따옴표 없는 영숫자 msg).
eem_mode: `marker`. 출력을 syslog로 보낼 수 있는 것이 확인되면 `full`로 바꾼다.

> **주의(2026-11-21):** 아래 초안 1·2의 `msg "NMSDIAG v1 trig=..."`(따옴표·공백·`=`)는 inventory 설정과 다르다. n9k-1에서 따옴표 메시지가 거부되어 CC1·CC2·SRV1·SRV2의 `diag_format`은 `v1_compact`다. **실제로 붙여 넣을 장비별 애플릿은 [EEM_CONFIGS.md](../device-configs/EEM_CONFIGS.md)** (포트마다 `msg NMSDIAGV1LINKETH1x4` 형식)를 쓴다. 이 문서는 근거·대안 기록으로 둔다.

## 이미 PNET에서 확인한 사실 (n9k-1, NX-OS 10.5 계열)

| 항목 | 결과 |
|---|---|
| `action 1.0 syslog priority notifications msg NMSEEMTEST20261117C2` | 성공. `%EEM_ACTION-5-NOTIF: NMSEEMTEST20261117C2`로 서버까지 도착 |
| `... msg "NMS_EEM_TEST_20261117_C1"` (따옴표 + 밑줄) | `% Invalid command`로 거부. 따옴표 때문인지 밑줄 때문인지는 가리지 못함 |
| 반복 실행 | 서버 원본에 `(message repeated 1 time)` 접미사가 붙어 기록됨 |

**가장 큰 위험:** v1 형식에는 공백과 `=`가 들어간다(`NMSDIAG v1 trig=LINK`). 이것을 따옴표 없이 쓸 수 있는지, 따옴표를 붙이면 통과하는지가 확인되지 않았다. 둘 다 안 되면 v1 형식을 NX-OS에서 그대로 쓸 수 없다. 이 경우 서버 파서 설계를 바꿔야 한다(아래 "대안" 참조).

## 초안 1 — 링크 장애 마커

```
configure terminal
feature evmed
event manager applet NMS-LINK-DOWN
  description "NMS diagnostic marker - no config change"
  event syslog pattern "IF_DOWN_LINK_FAILURE"
  action 1.0 syslog priority notifications msg "NMSDIAG v1 trig=LINK"
  action 2.0 cli command "show interface brief"
end
```

| 줄 | 확신 | 메모 |
|---|---|---|
| `event syslog pattern "..."` | PNET 실기 확인 필요 | 패턴 따옴표 허용 여부, 정규식인지 부분 문자열인지 확인 |
| `description "..."` | PNET 실기 확인 필요 | 없어도 동작에는 영향 없음. 거부되면 줄을 뺀다 |
| `msg "NMSDIAG v1 trig=LINK"` | **PNET 실기 확인 필요** | 공백·`=`·따옴표 처리 (위 위험 항목) |
| `action 2.0 cli command "show interface brief"` | PNET 실기 확인 필요 | 실행은 되더라도 출력이 어디로 가는지 모름. 서버로는 오지 않는다고 가정 |
| 실행 횟수 제한 | **PNET 실기 확인 필요** | IOS의 `ratelimit`에 해당하는 옵션이 NX-OS `event syslog`에 있는지(`occurs`/`period` 등) 확인. 서버는 10초 중복 제거를 따로 한다 |

## 초안 2 — 같은 형식으로 trig만 바꾼 후보

트리거 문자열은 서버 분류기가 이미 쓰는 NX-OS 코드에서 가져왔다. 실제 장비 메시지는 아직 확보하지 않았다.

| 애플릿 | event syslog pattern | msg |
|---|---|---|
| NMS-PO-DOWN | `IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN` | `NMSDIAG v1 trig=PO` |
| NMS-OSPF-DOWN | `OSPF-5-ADJCHANGE` 중 DOWN (패턴 확인 필요) | `NMSDIAG v1 trig=OSPF` |
| NMS-BGP-DOWN | `BGP-5-ADJCHANGE` 중 Down (패턴 확인 필요) | `NMSDIAG v1 trig=BGP` |
| NMS-STP-GUARD | `ROOTGUARD_BLOCK` / `LOOPGUARD_BLOCK` | `NMSDIAG v1 trig=STP` |
| NMS-VPC | 확인 필요 (vPC peer-link/keepalive 메시지 코드 미확보) | `NMSDIAG v1 trig=VPC` → 서버에서 1단계 orphan |
| NMS-HSRP | `HSRP_ENGINE-5-GRPSTATECHANGE` | `NMSDIAG v1 trig=HSRP` → 서버에서 1단계 orphan |

## 수집 경로 시험용

```
event manager applet NMS-DIAG-TEST
  event none
  action 1.0 syslog priority notifications msg "NMSDIAG v1 trig=TEST"
end
event manager run NMS-DIAG-TEST
```

서버 예상 결과: `.diagnostics.jsonl`에 `trig=TEST`, `disposition=orphan`, `reason=unsupported_trig` 한 줄이 남는다. 사건에는 붙지 않는다.

## 대안 (실기 결과에 따라 고른다. 아직 구현하지 않음)

1. **msg에 영숫자만 되는 경우:** 서버는 대체 형식을 이미 받는다(합성 시험, 2026-11-19 반영).
   - 공백이 되면 `v1_space`: `msg NMSDIAGV1 LINK ETH1x4`
   - 공백도 안 되면 `v1_compact`: `msg NMSDIAGV1LINKETH1x4`
   - 쓰는 형식을 inventory `diag_format`에 맞춘다. 초기값은 `v1_compact`다. C2(`NMSEEMTEST20261117C2`)처럼 영숫자 한 단어는 통과가 확인됐다. 다만 소문자 `x`가 들어간 메시지는 아직 시험하지 않았다(N-11). 안 되면 대문자 `X`를 쓴다(`ETH1X4`).
   - 인터페이스를 변수로 꺼낼 수 없으면(N-3), 애플릿마다 인터페이스를 고정해서 쓰거나 `NMSDIAGV1LINK`처럼 `<IF>` 없이 보낸다.
2. **트리거 인터페이스를 변수로 꺼낼 수 없는 경우:** `if=` 없이 마커만 보낸다. 서버는 같은 장비에 후보 사건이 하나일 때만 붙이고, 둘 이상이면 `ambiguous`로 남긴다.
3. **cli 출력을 syslog로 보낼 수 없는 경우:** marker 방식을 유지한다. NX-OS Python(`python bootflash:...`)으로 출력을 syslog로 보내는 방법은 장비에 스크립트를 따로 둬야 하므로 별도 검토 대상이다.
