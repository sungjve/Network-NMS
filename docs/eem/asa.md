# ASA — ASAv11, ASAv12

> **기록용 (2026-11-27):** 이 문서는 EEM v1 단계의 초안·설계다. 장비에 붙일 최신 설정과 장애 유형 분류는 [EEM_CONFIGS.md](../device-configs/EEM_CONFIGS.md)(v2)에 있다.

상태: **1단계 제외.** inventory에서 `eem_mode=none`이다. 이 장비 사건의 `diagnostics.status`는 `not_supported`로 나온다.

- ASA EEM은 IOS·NX-OS와 문법과 기능이 다르다. 임의의 syslog 메시지를 내보내는 액션이 있는지, 출력을 어디로 보낼 수 있는지 아직 확인하지 않았다(PNET 실기 확인 필요).
- 그래서 1단계에서는 장비 명령을 제안하지 않는다. IOS나 NX-OS 문법을 ASA에 그대로 쓰지 않는다.
- 후속 단계 후보: Failover 상태 변화(Active/Standby 전환) 로그에 맞춘 진단. 진단 방식을 정하기 전에 ASAv의 실제 syslog 메시지 ID부터 확보한다.
