# PNET 실기 확인 체크리스트 — EEM 1단계

> **기록용 (2026-11-27):** 이 문서는 EEM v1 단계의 초안·설계다. 장비에 붙일 최신 설정과 장애 유형 분류는 [EEM_CONFIGS.md](../device-configs/EEM_CONFIGS.md)(v2)에 있다.

장비 설정은 사용자가 직접 넣는다. 결과(장비 출력 원문, 시각)를 그대로 남겨 주면 서버 쪽 대조와 문서 확정은 이쪽에서 한다.
진단 애플릿에는 설정 변경 액션을 넣지 않는다. 시험이 끝나면 `no event manager applet <이름>`으로 지울 수 있다.

## NX-OS (n9k-1에서 먼저, 이후 CC/SRV)

| # | 확인 항목 | 방법 | 기록할 것 | 결과 |
|---|---|---|---|---|
| N-1 | **syslog msg에 공백·`=`를 넣을 수 있는가** | `action 1.0 syslog priority notifications msg NMSDIAG v1 trig=TEST`(따옴표 없음)와 `msg "NMSDIAG v1 trig=TEST"`(따옴표 있음)를 각각 시도 | 수락/거부 메시지, `show running-config eem`, `show logging last 20` | ☐ |
| N-2 | 밑줄이 거부 원인인가 | `msg NMSDIAG_TEST`(따옴표 없음) | 수락/거부 | ☐ |
| N-3 | **트리거 인터페이스를 변수로 꺼낼 수 있는가** | `event syslog` 애플릿에서 쓸 수 있는 트리거 메시지 변수(예: `$_syslog_msg`)가 있는지 확인. `show event manager environment all`, `?` 도움말, 문서 확인 | 사용할 수 있는 변수 이름, 실제 치환 결과 로그 | ☐ |
| N-4 | `regexp` 같은 문자열 추출 액션이 있는가 | 애플릿 설정 모드에서 `action 1.0 ?` | 액션 목록 원문 | ☐ |
| N-5 | **cli 출력을 syslog로 보낼 수 있는가** | `action 2.0 cli command "show interface brief"` 뒤 출력을 변수로 받아 `syslog msg`에 넣을 수 있는지 확인 | 가능 여부, 출력이 남는 위치(있다면) | ☐ |
| N-6 | **syslog 메시지 길이 제한** | 길이 50/100/200/400자 영숫자 msg로 `event none` 애플릿 실행 | 장비 `show logging`과 서버 `/var/log/remote/network.log`에서 잘린 위치 | ☐ |
| N-7 | 실행 횟수 제한 옵션 | `event syslog ?` 에서 `occurs`, `period`, rate 관련 옵션 확인 | 옵션 원문 | ☐ |
| N-8 | `event syslog pattern` 동작 | 링크 시험 포트 shut/no shut(상대 장비)로 `IF_DOWN_LINK_FAILURE` 발생 | `show event manager history events`, 서버 도착 시각 | ☐ |
| N-9 | 원 장애 로그와 마커의 시간차 | N-8과 같은 시험 | 장비 로그 두 줄의 시각, 서버 `received_at` (서버 시간 창 -5~+60초 조정에 씀) | ☐ |
| N-11 | **대체 형식 통과 여부** | `msg NMSDIAGV1 TEST`(공백), `msg NMSDIAGV1LINKETH1x4`(소문자 x), `msg NMSDIAGV1LINKETH1X4`(대문자 X)를 따옴표 없이 각각 실행 | 수락/거부, 서버 원본 줄. 결과에 맞춰 inventory `diag_format` 확정 | ☐ |
| N-10 | 재귀 없음 | N-8 후 `show event manager history events`에 NMS 애플릿이 한 번만 실행됐는지 | 실행 횟수 | ☐ |

## IOS (WAN1/2, Access 중 한 대에서 먼저)

| # | 확인 항목 | 방법 | 기록할 것 | 결과 |
|---|---|---|---|---|
| I-0 | 이미지·버전, EEM 버전 | `show version`, `show event manager version` | 원문 | ☐ |
| I-1 | **EEM syslog 출력 형식** | [ios.md](ios.md) 시험 애플릿 `NMS-DIAG-TEST` 실행 | 서버 원본 줄 전체 (`%HA_EM-...` 형식인지, 애플릿명이 붙는지, severity) | ☐ |
| I-2 | `ratelimit` 지원 | `event syslog pattern ... ?` | 옵션 원문 | ☐ |
| I-3 | `regexp` + `$_syslog_msg`로 인터페이스 추출 | 링크 Down 애플릿을 넣고 시험 포트 shut | 메시지에 찍힌 `if=` 값 | ☐ |
| I-4 | `$_cli_result`의 개행·프롬프트 | I-3과 같은 시험 | 장비 로그와 서버 JSONL `raw` 비교 | ☐ |
| I-5 | syslog 길이 제한 | 긴 `show` 출력을 넣어 실행 | 잘린 위치 | ☐ |
| I-6 | 링크 장애 원 로그 | 시험 포트 shut/no shut | `%LINK-3-UPDOWN`, `%LINEPROTO-5-UPDOWN` 원문 (서버 분류 규칙 추가에 필요) | ☐ |
| I-7 | Syslog 송신 IP | `show logging`, 실제 서버 수신 IP | inventory.csv `source_ip`에 넣을 값 | ☐ |

## 공통

- 각 장비의 Syslog 송신 IP(관리 IP)를 알려 준다. 지금 inventory 14대는 IP가 비어 있다.
- 장비 시각이 NTP와 동기화돼 있는지 `show clock`으로 확인한다. 진단 시간 창 판정이 장비 시각을 쓴다.
