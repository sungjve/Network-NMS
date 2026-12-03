# EEM 진단 초안 — OS별

> **기록용 (2026-11-27):** 이 문서는 EEM v1 단계의 초안·설계다. 장비에 붙일 최신 설정과 장애 유형 분류는 [EEM_CONFIGS.md](../device-configs/EEM_CONFIGS.md)(v2)에 있다.

상태: **초안 (2026-11-19)**. 어느 장비에도 적용하지 않았고 PNET 실기에서 확인하지도 않았다.
설계 근거: [1단계 설계](../stage1-eem-correlation.md) 2장·4장.

**장비별로 붙여 넣을 설정은 저장소 최상단 [EEM_CONFIGS.md](../device-configs/EEM_CONFIGS.md)에 있다**(2026-11-21, `scripts/eem_configs.py`가 inventory·토폴로지로 생성). 이 폴더의 OS별 문서는 근거·대안·실기 확인 메모다.

| 파일 | 대상 장비 | eem_mode 초기값 | 상태 |
|---|---|---|---|
| [nxos.md](nxos.md) | CC1, CC2, SRV1, SRV2, (시험) n9k-1 | marker | 초안, PNET 실기 확인 필요 |
| [ios.md](ios.md) | WAN1, WAN2, 1F1~3F2 | full | 초안, PNET 실기 확인 필요 |
| [asa.md](asa.md) | ASAv11, ASAv12 | none | 1단계 제외 |
| [pnet-checklist.md](pnet-checklist.md) | 공통 | – | 사용자가 PNET에서 확인할 항목 |

## 서버가 받아들이는 메시지 형식 (scripts/incident_builder.py 기준)

```
NMSDIAG v1 trig=<TRIG> [if=<인터페이스>] [part=<k>/<n>] [out=<명령 출력 일부>]   # diag_format=v1
NMSDIAGV1 <TRIG> [<IF>]                                                          # diag_format=v1_space
NMSDIAGV1<TRIG>[<IF>]                                                            # diag_format=v1_compact
NMSDIAG <16진수 20자리>        # 기존 형식 (하위 호환)
```

- 대체 형식 두 가지(`v1_space`, `v1_compact`)는 NX-OS가 영숫자 메시지만 받는 경우를 위한 것이다. 마커 전용이라 `part`와 `out`이 없다.
  - `<IF>`는 `/`를 `x`(또는 `X`)로 바꿔 쓴다. 예: `ETH1x4` → Ethernet1/4, `PO11` → port-channel11, `E0x0` → Ethernet0/0.
  - `v1_compact`에서는 TRIG가 `LINK PO OSPF BGP STP VPC HSRP TEST` 중 하나여야 하고, `<IF>` 접두어는 대문자로 쓴다.
- 장비별로 어떤 형식을 보낼지는 `inventory.csv`의 `diag_format`이 정한다. 서버는 세 형식을 모두 받는다. inventory 값과 다른 형식이 오면 `.diagnostics.jsonl`에 `format_mismatch: true`로 표시한다.
- 상태: 합성 시험만 통과했고 2026-11-19 저장소에 반영했다. 실기 확인 전이므로 `unverified_format`으로 관리한다([README](../../README.md) "실기 확인 전 규칙").

- `trig`, `if`, `part` 순서는 상관없다. `out=`는 마지막에 오고 줄 끝까지 전부 값으로 읽는다(공백 포함).
- TRIG는 영문 대문자와 숫자로 쓴다. 서버 연결 규칙은 LINK, PO, OSPF, BGP, STP에만 있다. VPC, HSRP, TEST와 그 밖의 값은 `unsupported_trig` orphan으로 남는다.
- `if=` 표기는 서버가 정규화한다. `Eth1/1`, `Ethernet1/1`, `e0/0`, `Et0/0`, `Po11`, `Port-channel11`을 모두 받는다.
- 메시지 끝에 붙는 NX-OS의 `(message repeated N time)`은 무시한다.
- 서버가 받는 syslog 코드는 다음 두 가지다.
  - NX-OS `%EEM_ACTION-<sev>-NOTIF:`
  - IOS `%HA_EM-<sev>-LOG: <애플릿명>: <msg>`. 이 형식은 추정이라 `unverified_format`이다. 애플릿명 접두어가 없으면 받지 않는다([pnet-checklist.md](pnet-checklist.md) I-1).
- 형식이 어긋난 `NMSDIAG`(trig 없음, part k>n 등)는 미분류(`.unclassified.jsonl`)로 남는다.

## 공통 원칙

- 진단만 한다. `shutdown`, 설정 변경, 자동 복구 액션은 넣지 않는다.
- 트리거 패턴은 원래 장애 코드만 잡는다. `NMSDIAG`, `EEM_ACTION`, `HA_EM` 메시지가 다시 트리거가 되지 않게 한다.
- 장비 명령은 제안만 한다. 적용은 사용자가 PNET 장비에서 직접 한다.
