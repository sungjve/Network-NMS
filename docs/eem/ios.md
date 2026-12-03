# IOS EEM 초안 — WAN1, WAN2, 1F1, 1F2, 2F1, 2F2, 3F1, 3F2

> **기록용 (2026-11-27):** 이 문서는 EEM v1 단계의 초안·설계다. 장비에 붙일 최신 설정과 장애 유형 분류는 [EEM_CONFIGS.md](../device-configs/EEM_CONFIGS.md)(v2)에 있다.

상태: **초안. PNET 실기 확인을 하나도 하지 않았다.** 대상 장비의 IOS 이미지와 버전도 아직 모른다(IOL / vIOS-L2 등).
eem_mode: `full` (PNET 확인 후 확정).

## 서버 쪽 규칙 — 추정 형식(unverified_format)

2026-11-19 아래 규칙을 추가해 저장소에 반영했다. 합성 시험만 통과했다. 실제 IOS 원문을 확인한 뒤 [README](../../README.md) "실기 확인 전 규칙"에 적힌 정규식을 고친다.

1. `%LINK-3-UPDOWN: Interface <if>, changed state to down|up` → 링크 장애/복구. Port-channel이면 `port_channel_down`이다.
2. `%LINEPROTO-5-UPDOWN: Line protocol on Interface <if>, changed state to down|up` → 보조 근거만. 관리자 shutdown에서도 나오므로 이 로그만으로는 사건을 만들지 않는다.
3. `%HA_EM-<sev>-LOG: <애플릿명>: NMSDIAG ...` → 진단으로 파싱한다. 애플릿명은 `eem_applet`에 남긴다.
4. `%LINK-5-CHANGED ... administratively down`은 분류하지 않는다(NX-OS 관리 Down 제외와 같은 원칙).

## 초안 — 링크 Down 진단 (설계서 4장)

```
configure terminal
event manager applet NMS-LINK-DOWN
 event syslog pattern "%LINK-3-UPDOWN: Interface .*, changed state to down" ratelimit 10
 action 010 regexp "Interface ([^,]+)," "$_syslog_msg" match ifname
 action 020 cli command "enable"
 action 030 cli command "show interface $ifname | include line protocol|errors|drops"
 action 040 syslog priority notifications msg "NMSDIAG v1 trig=LINK if=$ifname out=$_cli_result"
end
```

| 줄 | 확신 | 메모 |
|---|---|---|
| `event syslog pattern ... ratelimit 10` | PNET 실기 확인 필요 | 이미지별로 `ratelimit` 지원 여부 확인 |
| `regexp "..." "$_syslog_msg" match ifname` | PNET 실기 확인 필요 | 첫 변수(`match`)에는 전체 일치, 두 번째(`ifname`)에는 첫 캡처가 들어가는 것으로 알고 있음 |
| `cli command "enable"` | 일반적인 패턴 | AAA/enable 설정에 따라 다름 |
| `show interface $ifname \| include a\|b\|c` | PNET 실기 확인 필요 | 애플릿 안의 `\|` 해석 확인 |
| `msg "... out=$_cli_result"` | **PNET 실기 확인 필요** | `$_cli_result`에 개행과 프롬프트가 들어감. 서버 JSONL에는 rsyslog가 바꾼 형태(`#012` 등)로 도착할 수 있음. syslog 길이 제한으로 잘릴 수 있음 |

## 길이 제한 대응 (미정)

출력이 길면 `part=k/n`으로 나눠 보내야 한다. IOS EEM의 `string range` / `foreach` 같은 문자열 처리로 나눌 수 있는지는 아직 확인하지 않았다.
1단계 초안은 **한 줄로만** 보낸다. 잘린 경우 서버는 `part`가 없으므로 `received`로 표시한다. 즉 잘림을 감지하지 못한다. 이 한계는 [WORKLOG](../records/WORKLOG.md) 남은 문제에 기록했다.

## 재귀 방지

- 패턴 `%LINK-3-UPDOWN: ...`은 `%HA_EM-...` 줄에 걸리지 않는다. 단, `out=`에 `%LINK-3-UPDOWN:` 문자열이 그대로 들어가면 다시 걸릴 수 있다. `show interface | include` 출력에는 이 문자열이 없을 것으로 본다(PNET 확인).
- `ratelimit 10`과 서버의 10초 중복 제거를 함께 쓴다.

## 수집 경로 시험용

```
event manager applet NMS-DIAG-TEST
 event none
 action 010 syslog priority notifications msg "NMSDIAG v1 trig=TEST"
end
event manager run NMS-DIAG-TEST
```

서버가 예상하는 결과: 형식 추정이 맞으면 `.diagnostics.jsonl`에 `trig=TEST`, `reason=unsupported_trig`, `unverified_format=true`가 남는다. 미분류로 남으면 추정이 틀린 것이다. 이 시험의 목적은 실제 줄 형식을 확보하는 것이다.
