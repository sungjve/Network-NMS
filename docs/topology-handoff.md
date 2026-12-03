# 토폴로지 연결 정보 — 팀원 완성본 반영 절차

현재 `config/topology-links.csv`는 **임시본**이다(2026-11-19). 출처는 토폴로지 그림과 사용자 대조 확인이고, 52행 모두 `verified=false`다.
토폴로지 담당 팀원이 완성본을 넘겨주면 아래 순서로 교체한다.

## 1. 받을 때 확인할 것

- 컬럼은 이 순서 그대로여야 한다: `a_device,a_if,b_device,b_if,bundle,vpc_id,link_role,source,verified,note`. 다르면 변환한 뒤 넣는다. 검사 스크립트는 컬럼 순서가 다르면 거부한다.
- 물리 링크 1개 = 1행. `E1/4-5` 같은 범위 표기는 풀어서 쓴다.
- 인터페이스 이름은 장비 원문 그대로 적는다. 비교는 서버가 정규화해서 한다.
- 장비명은 inventory와 같아야 한다(WAN1, WAN2, ASAv11, ASAv12, CC1, CC2, 1F1~3F2, SRV1, SRV2). ISP1·ISP2는 링크 상대편으로만 적는다. 서버·ESXi·STORAGE·PC·AP는 넣지 않는다.
- `link_role` 값: `access_uplink`, `vpc_peer_link`, `vpc_peer_keepalive`, `dc_vpc`, `wan_interlink`, `isp_uplink`, `wan_fw`, `fw_failover`, `fw_state_sync`, `fw_core`. 새 값이 필요하면 먼저 협의한다.
  - 연쇄 장애 묶기는 이 중 `vpc_peer_link`만 의미를 가진다(Peer-link 판정). 나머지 값은 출력에만 쓰인다. `bundle`과 `vpc_id`는 묶는 데 직접 쓰이므로 정확해야 한다. 번호를 모르면 `unknown`으로 둔다(그러면 bundle로 묶지 않는다).
- `verified=true`는 show 명령 증빙(`show cdp neighbors`, `show port-channel summary`, `show vpc` 등)이 있는 행에만 쓴다. 증빙 위치는 `note`에 적는다.

## 2. 임시본에서 팀원이 채워 줘야 하는 값

| 항목 | 현재 값 |
|---|---|
| Access 업링크 포트 짝 (e0/0↔E1/4, e0/1↔E1/5 …) | 순서대로라고 가정함 (note에 표시) |
| CC1–CC2, SRV1–SRV2 Peer-keepalive 포트 | `unknown` |
| WAN1–WAN2 Port-channel 번호 | `unknown` |
| 각 장비 관리 IP (Syslog 송신 IP) | 운영 `inventory.csv`에 비어 있음 |

## 3. 교체 명령

```bash
cd /root/Network_NMS
cp config/topology-links.csv backups/topology-links.csv.pre-handoff-$(date +%F)
cp <받은 파일> config/topology-links.csv
python3 scripts/topology_check.py                  # errors=0 이어야 함. 링크 수 요약표를 그림과 대조
python3 -m unittest discover -s tests -v
```

`tests/test_topology_links.py`의 기대값(52행, 장비별 링크 수, WAN bundle 경고 2건)은 임시본 기준이다. 완성본에서 값이 바뀌면 바뀐 이유를 확인한 뒤 기대값을 고친다. 그 다음 WORKLOG에 출처와 검증 수준을 적는다.
