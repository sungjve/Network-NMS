# Ansible 적용 설계

> 2026-11-30에 쓴 설계 문서다. 실제로 만든 것과 운영 상태(감지기 진단, BPDU Guard 자동 복구, 승인 복구, NMS 6)는 [technical-details.md](technical-details.md) "L2 장애 자동 대응과 Ansible" 절을 본다. 아래 B(정기 show run)·C(설정 고치기)는 설계만 있다.

- 작성: 2026-11-30. 상태(2026-12-01): **사건 수집(A)은 Nexus 4대에서 켜져 있고(13:47), AI 연결은 만들었지만 꺼져 있다**(11장). B(정기 show run)·C(고치기)는 설계만 있음.
- 결정(2026-12-01): D-1 승인할 때만 변경, D-2 Docker, D-3 계정 2개(**2026-12-01 보류, 새 비밀번호 만들지 않음**), D-4 IOS 원격 접속은 서버만 → 모두 추천대로. D-5~D-7은 미정.
- 목표: ① 장애가 나면 관련 장비의 로그와 show 출력을 자동으로 모은다. ② 전 장비 show run을 주기적으로 저장하고 어긋난 설정을 찾는다. ③ 기초 설정 오류와 반복 오류를 사람이 승인하면 고친다.
- 근거 자료: 2026-11-28 12:16에 받은 전 장비 show run(ASA는 11호기만), 2026-11-30 17:37까지의 로그·SNMP·ping. **11-28 이후 바뀐 설정은 모른다**(Nexus는 11-30에 재시작함). 아래 "확인 필요"는 첫 수집에서 확정한다.
- 장비 명령은 모두 제안이고, 문법은 PNET 실기 확인 필요다. 비밀번호는 `<...>`로만 적는다.

## 1. 지금 되는 것과 안 되는 것

### 1-1. 서버에서 장비까지의 연결 (2026-11-30 17:35~17:37)

| 장비 | ping 손실 | 원격 접속 상태 | Ansible로 바로 가능? |
|---|---|---|---|
| SRV1, SRV2 | 0% | NX-OS SSH 열려 있음(11-29 확인) | 계정만 있으면 가능 |
| ASAv11 | 10% → 0% | SSH 허용 설정 없음 | 불가(준비 설정 필요) |
| ASAv12 | 100%(SNMP는 17:34 응답) | 11호기와 같은 설정으로 추정 | 불가 |
| CC1 | 100%(SNMP 마지막 17:16) | NX-OS SSH 사용 가능 추정 | 연결이 먼저 |
| CC2 | 100%(최근 30분 SNMP 없음) | 위와 같음 | 연결이 먼저 |
| 2F1 | 100%(최근 30분 SNMP 없음) | SSH 설정 없음 | 불가(연결 + 준비) |
| 1F1·1F2·2F2·3F1·3F2 | 100%(SNMP는 17:31~17:34 응답) | SSH 설정 없음. vty에 `login`만 있고 비밀번호가 없어 원격 로그인이 거부된다 | 불가(연결 + 준비) |
| WAN1, WAN2 | 100% | 사용자 요청으로 제외 | 대상 아님 |

ping은 100%인데 SNMP는 간헐적으로 응답한 장비가 있다. 즉 완전히 끊긴 것이 아니라 VLAN 255가 심하게 흔들리는 상태다.

**결론: 지금은 14대 중 SRV1·SRV2만 안정적으로 다룰 수 있다.** Ansible은 관리망(VLAN 255)을 지나므로, 관리망이 끊긴 장비의 문제를 Ansible로 고칠 수는 없다. VLAN 255 루프(4장 F-1)가 1순위다.

### 1-2. 서버

| 항목 | 상태 |
|---|---|
| Ansible | 설치 안 됨. 호스트에 pip도 없음 |
| 디스크 `/` | 92% 사용, 6.2 GB 남음 |
| 설치 방법 | Docker 이미지 권장. `python:3.12-slim`이 이미 있다. apt의 `ansible`은 패키지 22개 추가, 설치 크기 약 290 MB, libselinux1 업그레이드가 따라와 가상화 파트와 같이 쓰는 호스트에 영향이 있다 |

## 2. 전체 구조

```
장비 로그 ─ rsyslog ─ 사건 처리기 ─┬─ Discord / AI / Grafana   (지금 그대로)
                                   │
                                   └─ 수집 작업기(새) ── Ansible(읽기 전용) ── 장비 show
                                              │
                                              └─ data/evidence/<사건 ID>/<장비>/

정기 수집(하루 1회) ── Ansible(읽기 전용) ── data/configs/<장비>/  →  기준 비교 → 어긋남 목록

사람이 승인 ── remediate ── Ansible(변경용 계정) ── 장비     (사전 확인 → 변경 → 사후 확인 → 실패 시 되돌림)
```

| 구분 | 실행 방식 | 장비 설정 변경 |
|---|---|---|
| A. 사건 수집 | 자동 | 없음 |
| B. 정기 show run·점검 | 자동(하루 1회) + 수동 | 없음 |
| C. 고치기 | **사람이 승인할 때만** | 있음 |

변경을 자동으로 하지 않는 이유: 관리자가 일부러 내린 포트를 되살릴 수 있고, 관리망이 인밴드라 잘못된 변경 하나로 서버 접속이 끊긴다.

지킬 것:
- Ansible이 실패하거나 멈춰도 로그 수집·사건 생성·Discord·AI는 그대로 돌아야 한다. 수집 작업기는 빌더가 `--no-block`으로 시작하는 별도 서비스로 둔다.
- 수집 실패는 "실패"로 남기고, 정상이나 장비 고장으로 바꿔 적지 않는다.

## 3. 장비마다 미리 넣을 설정 (사용자가 콘솔에서 한 번)

계정은 두 개로 나눈다. 비밀번호는 서버 `.env`에만 둔다.

| 계정 | 용도 | NX-OS | IOS | ASA |
|---|---|---|---|---|
| `nms-ro` | 수집 | role network-operator | privilege 15 (show run 때문에 필요) | privilege 15 |
| `nms-fix` | 승인된 변경 | role network-admin | privilege 15 | privilege 15 |

IOS·ASA의 `nms-ro`는 권한만으로는 변경을 막지 못한다. 그래서 수집 플레이북은 **허용 목록의 show 명령만** 보내고, 설정 모듈을 쓰지 않는다는 것을 테스트로 확인한다.

### 3-1. NX-OS (CC1, CC2, SRV1, SRV2)

```
configure terminal
username nms-ro password <NMS_RO_PASSWORD> role network-operator
username nms-fix password <NMS_FIX_PASSWORD> role network-admin
end
copy running-config startup-config
show users
show ssh server
```

### 3-2. IOS (access 6대)

```
configure terminal
ip domain-name nms.local
crypto key generate rsa modulus 2048
ip ssh version 2
username nms-ro privilege 15 secret <NMS_RO_PASSWORD>
username nms-fix privilege 15 secret <NMS_FIX_PASSWORD>
ip access-list standard NMS-VTY
 permit host 192.168.255.254
line vty 0 4
 login local
 transport input ssh
 access-class NMS-VTY in
end
write memory
show ip ssh
```

- 확인 필요: 이 IOL 이미지가 `crypto key generate rsa`를 지원하는지(지원하지 않으면 SSH를 쓸 수 없다), 재시작 뒤에도 키가 남는지.
- `access-class` 때문에 서버가 아닌 곳에서 하는 원격 접속은 막힌다. 콘솔은 영향이 없다. 지금도 vty는 비밀번호가 없어 로그인이 되지 않으므로 잃는 것은 없다.

### 3-3. ASA (Active에서 한 번, Standby로 복제)

```
configure terminal
username nms-ro password <NMS_RO_PASSWORD> privilege 15
username nms-fix password <NMS_FIX_PASSWORD> privilege 15
aaa authentication ssh console LOCAL
crypto key generate rsa modulus 2048
ssh version 2
ssh key-exchange group dh-group14-sha1
ssh 192.168.255.254 255.255.255.255 MGMT
end
write memory
show ssh
```

- show run에는 ASA 9.1(5)16, ASA5520으로 나온다(프로젝트 표기는 ASAv). 지금 키 교환은 `dh-group1-sha1`이라 최신 SSH 클라이언트가 거부하므로 14로 바꾼다.
- 확인 필요: 9.1에서 Ansible `cisco.asa` 모음이 정상 동작하는지. 안 되면 그 장비만 일반 명령 방식(`cli_command`)으로 처리한다.

### 3-4. 호스트 키

첫 접속 때 장비 지문을 파일로 저장하고 그 뒤에는 지문이 다르면 접속하지 않는다(`host_key_checking` 켬). VLAN 255에서 MAC 오학습이 있었으므로 확인을 끄지 않는다.

## 4. 찾은 오류와 고칠 방법

### 4-1. 망이 흔들리는 문제 (1순위)

| 번호 | 오류 | 근거 | 고치는 방법 | Ansible |
|---|---|---|---|---|
| F-1 | VLAN 255 로그 폭주(복제) | 18:49 캡처: 서버로 온 장비 IP 패킷 7,583개 중 6,631개(87%)의 출발 MAC이 다른 장비(access 6대)이고 TTL이 244~253으로 줄어 있음, 원본은 4종. 조용할 때 캡처는 0개. access가 자기 MAC이 아닌 패킷을 라우팅해 되돌린다고 판단 | access 6대 `no ip routing` + `ip default-gateway 192.168.255.1`(한 대씩, 콘솔). 시작 계기(서버 MAC을 잊어 전체로 퍼짐)와 ESXi 반사(MAC 오학습)는 추정 | 관리망 설정이라 콘솔 권장 / 11-30 적용 뒤 30분 측정: 재전송 0, 폭주 0(더 지켜봐야 확정) |
| F-2 | CC·access 링크가 계속 흔들림 | 16:11~17:35 CC2: PORT_DOWN 2,853줄(원문 159종), IF_DOWN_INITIALIZING 12,614줄(134종). CC1: STP DISPUTE 222줄(143종) | 원인 미확정. 첫 수집에서 `show port-channel summary`, `show lacp counters`, `show spanning-tree inconsistentports`, `show policy-map interface control-plane`을 같은 시각에 모아 판단 | 수집만. 원인을 알기 전에는 바꾸지 않음 |
| F-3 | Po30이 LACP로 되돌아감 | 11-30 CC2 출력에서 LACP 확인. 고정 묶음이 저장되지 않은 것으로 판단 | CC1·CC2·ASA에 고정 묶음 다시 넣고 저장. 멤버를 하나씩 바꿔야 함(한 번에 바꾸면 거부됨) | 가능하지만 ASA 경로가 끊길 수 있어 콘솔 권장 |
| F-4 | vPC keepalive 실패 (CC, SRV) | 11-30에도 RECV_FAIL 로그. 설정은 양쪽 짝이 맞음(10.255.10.1/2, 10.255.20.1/2, E1/3) | 설정 문제는 아닌 것으로 보임. `show vpc peer-keepalive`, E1/3 상태, CPU 확인 뒤 결정 | 수집 가능 |

### 4-2. 설정이 어긋난 것 (11-28 show run 기준)

| 번호 | 장비 | 오류 | 제안 | 위험 |
|---|---|---|---|---|
| C-1 | 2F1 | e0/2·e0/3이 Po13에 빠져 있음. CC2 쪽 E1/8·9는 Po13(LACP). 11-28 12:36에 고친 기록이 있으나 저장 여부는 모름 | `channel-group 13 mode active` 확인, 없으면 넣고 저장 | 중 |
| C-2 | CC1 | VLAN 101~105가 VLAN 목록에 없음(CC2에는 있음). Po1·Po20 허용 목록에는 있음 | 쓰는 VLAN이면 CC1에 추가, 아니면 양쪽에서 제거. **사용 여부 확인 필요** | 낮음 |
| C-3 | CC ↔ SRV Po20 | 허용 VLAN이 다름: CC `100-105,255`, SRV `100-105,150,255` | VLAN 150(WLC)이 서버 쪽에 필요한지 확인 뒤 맞춤 | 중 |
| C-4 | CC1 ↔ CC2 E1/20 | CC1만 9800CL trunk, CC2는 RESERVED | 의도인지 확인 | 없음(확인만) |
| C-5 | CC1·CC2 | STP 우선순위 목록에 150·160·210·213·216이 없음. VLAN 220은 trunk에 허용됐지만 만들어져 있지 않음 | 목록을 실제 VLAN에 맞춤 | 중(STP 재계산) |
| C-6 | CC1·CC2 Vlan150 | CC1은 `preempt`, CC2는 `preempt delay minimum 30` | 다른 SVI와 같게 delay 30으로 통일 | 낮음 |
| C-7 | access 6대 | VLAN 160이 업링크 허용 목록에 없음(CC 쪽에는 있음). 3F2는 `130,255`만 허용 | 필요 여부 확인 뒤 맞춤 | 중 |
| C-8 | 1F1·1F2·2F1·2F2 e1/0 | 쓰지 않는 것으로 보이는 trunk. 1F1 e1/0은 열린 사건(a903cc80). 2F1은 `access vlan 120`과 trunk가 섞여 있음 | 쓰는 포트인지 확인, 아니면 정리 | 낮음 |
| C-9 | 3F1 e2/3 | 옛 OOB 포트(access VLAN 255). 11-28에 shutdown했지만 저장 여부 모름 | shutdown과 저장 확인 | 낮음 |
| C-10 | SRV1 | `logging server`에 수준이 없음(다른 Nexus는 6) | `logging server 192.168.255.254 6`으로 맞춤 | 낮음 |
| C-11 | access·Nexus | NTP 서버에 192.168.100.5가 같이 들어 있음(2F2는 없음) | 쓰는 서버인지 확인, 아니면 제거해 통일 | 낮음 |
| C-12 | CC1 | `feature restconf`가 켜져 있음(CC2는 없음) | 쓰지 않으면 끔 | 낮음 |
| C-13 | SNMP | Nexus에 ACL `NMS-SNMP`가 있으나 community에 걸렸는지는 확인 필요. access는 서버만 허용하는 제한이 보이지 않음 | community에 서버만 허용하는 ACL | 낮음(잘못 걸면 수집이 끊김) |
| C-14 | 전 장비 | 실행 중 설정과 저장된 설정이 다를 수 있음(Po30에서 실제로 일어남) | 정기 수집에서 `show startup-config`와 비교 | 없음 |

WAN에서도 어긋난 것을 보았지만(예: WAN2 Loopback255가 /32가 아니라 /24) 사용자가 제외해 달라고 하여 고칠 목록에 넣지 않는다.

### 4-3. NMS 서버 쪽 오류 (장비와 무관, Ansible 아님)

| 번호 | 오류 | 고치는 방법 |
|---|---|---|
| S-1 | 복구된 사건이 Grafana에 "감지"로 남음(1fd1b42a) | 원인 확정 뒤 상태 줄을 다시 올리게 수정. 다른 사건도 같은지 전수 확인 |
| S-2 | 처리기가 한 번에 20~37초 | 같은 로그 복제분 정리, 끝난 사건 재계산 줄이기(설계 따로) |
| S-3 | 기존 서비스 3개가 `/root`에 쓸 수 있음 | `ProtectHome=read-only` 추가 |
| S-4 | 디스크 92% | 지울 대상을 사용자가 결정. Ansible 이미지를 만들기 전에 필요 |

## 5. 장애 때 자동 수집 (A)

1. 빌더가 끝나면 수집 작업기가 새 사건을 확인한다.
2. 대상 장비를 고른다: 사건의 장비와 토폴로지상 바로 옆 장비(최대 4대).
3. 사건 종류에 맞는 명령을 장비마다 한 번에 보낸다.
4. 결과를 `data/evidence/<사건 ID>/<장비>/<시각>.txt`에 저장하고, 성공·실패를 남긴다.
5. Grafana 사건 화면과 Discord에는 "수집됨 N대 / 실패 N대"만 적는다(원문은 서버에만).

| 사건 | NX-OS | IOS | ASA |
|---|---|---|---|
| 공통 | `show clock`, `show logging last 100`, `show interface status` | `show clock`, `show logging`, `show interfaces status` | `show clock`, `show logging`, `show interface ip brief` |
| 링크·Port-channel·이중화 | `show port-channel summary`, `show lacp neighbor`, `show interface <포트>` | `show etherchannel summary`, `show lacp neighbor`, `show interfaces <포트>` | `show port-channel summary` |
| vPC | `show vpc`, `show vpc peer-keepalive`, `show vpc consistency-parameters global` | - | - |
| HSRP | `show hsrp brief` | `show standby brief` | - |
| STP·MAC 이동 | `show spanning-tree inconsistentports`, `show mac address-table vlan <번호>` | 같은 종류 | - |
| CPU·메모리 | `show processes cpu sort`, `show system resources` | `show processes cpu sorted` | `show cpu usage`, `show memory` |
| ASA Failover | - | - | `show failover`, `show failover history` |
| 재부팅 | `show version`, `show system reset-reason` | `show version` | `show version` |

폭주 막기(오늘처럼 사건이 몰릴 때):
- 같은 장비는 10분에 1번, 동시에 2대까지, 하루 200번까지.
- 장비 한 대에 30초, 사건 하나에 2분을 넘기면 중단하고 "실패"로 남긴다.
- CPU가 높은 장비는 공통 명령만 보낸다.
- `show tech-support`, `debug`는 쓰지 않는다.

## 6. 정기 show run과 점검 (B)

- 하루 1번(새벽 04:00)과 수동 실행. 장비별 `show running-config`, `show startup-config`, `show version`을 저장한다.
- 바뀐 것이 있을 때만 새 파일을 남긴다.
- 점검: 4-2의 항목을 규칙으로 만들어 어긋난 것만 목록으로 보여 준다(짝 장비 비교, 양끝 VLAN 목록, channel-group과 토폴로지 비교, 저장 여부).
- 보관: 설정 30개 버전, 사건 수집 14일, 합계 500 MB. 넘으면 오래된 것부터 지운다. 디스크가 95%를 넘으면 수집을 멈춘다.

비밀값 처리:
- 저장 전에 password·secret·community·key·해시 줄을 `***`로 가린다. 가린 파일만 남긴다.
- 파일은 0600, Git에서 제외. AI와 Discord로 show run을 보내지 않는다.

## 7. 고치기 (C)

### 7-1. 순서

`list`(고칠 수 있는 것) → `plan <번호>`(보낼 명령과 되돌릴 명령 보기) → `apply <번호> --approve` → 사후 확인 → 기록

1. **사전 확인**: 장애가 지금도 그대로인지, ping 손실 0%인지, 수집이 성공했는지. 하나라도 아니면 중단.
2. **되돌릴 준비**: NX-OS `checkpoint`, IOS·ASA는 변경 전 설정 저장과 반대 명령.
3. **변경**: 장비 한 대, 항목 하나씩.
4. **사후 확인**: 서버 접속, 대상 포트 상태, 옆 장비 SNMP. 실패하면 되돌린다. **접속이 끊기면 자동으로 되돌릴 수 없으므로 콘솔이 필요하다.**
5. **저장은 따로**: `copy running-config startup-config`는 사후 확인 뒤 사람이 한 번 더 승인한다.

### 7-2. 허용 범위

| 허용(승인 뒤) | 금지(플레이북이 거부) |
|---|---|
| 일반 access 포트 `no shutdown`, err-disable 복구 | SRV1 E1/7(서버 포트), Vlan255, 관리 주소·경로 |
| `channel-group` 빠진 멤버 추가(C-1) | peer-link(Po1, Po200), keepalive E1/3 |
| 로그·NTP 설정 맞추기(C-10, C-11) | ASA ACL·NAT·라우팅, WAN 전체 |
| HSRP preempt 통일(C-6) | `reload`, `write erase`, VLAN 삭제, 전체 설정 교체 |
| trunk 허용 VLAN **추가**만 | trunk 허용 VLAN 삭제·덮어쓰기 |

- 같은 포트는 30분에 1번만. 관리자가 일부러 내린 포트(설정 변경 로그로 판단)는 거부한다.
- 누가·언제·무엇을 승인했는지 한 줄씩 추가 기록하고 지우지 않는다.
- Grafana 버튼으로 승인하는 것은 명령 방식이 충분히 검증된 뒤에 정한다.

## 8. 파일 구성 (만들 예정)

```
ansible/
  Dockerfile              ansible-core + cisco.nxos / cisco.ios / cisco.asa (버전 고정)
  ansible.cfg
  inventory.yml           inventory.csv로 생성(손으로 고치지 않음)
  playbooks/collect.yml   사건 수집 (읽기 전용)
  playbooks/backup.yml    show run (읽기 전용)
  playbooks/fix_*.yml     항목별 고치기
scripts/evidence_collect.py   사건 → 장비·명령 선택, 빈도 제한
scripts/config_audit.py       비밀값 가리기, 기준 비교
scripts/remediate.py          list / plan / apply
config/collect.yaml           명령 허용 목록
config/remediation.yaml       변경 허용 목록
```

`CLAUDE.md`의 "장비에 직접 접속하거나 설정하지 않는다", "자동 복구 안 함"과 부딪친다. 승인되면 이렇게 바꾼다: *수집은 허용 목록의 show 명령만 자동으로, 변경은 remediation.yaml 안에서 사람이 승인한 것만.* 자동 복구 금지는 그대로다.

## 9. 진행 순서

| 단계 | 할 일 | 누가 | 다음으로 가는 조건 |
|---|---|---|---|
| 0 | VLAN 255 안정(F-1), 디스크 확보(S-4) | 장비·사용자(가상화는 확인) | 서버→장비 ping 손실 0%가 10분 유지 |
| 1 | Docker 이미지, 가짜 장비로 시험 | 서버 | 합성 시험 통과, 비밀값 노출 0 |
| 2 | SRV1·SRV2에 `nms-ro` 만들고 첫 show run | 사용자 + 서버 | 2대 수집 성공 |
| 3 | 나머지 장비 준비 설정(3장), 전 장비 show run·점검 목록 | 사용자 + 서버 | WAN을 뺀 12대 수집 성공, 4-2 목록 확정 |
| 4 | 장애 자동 수집(5장) 켜기 | 서버 | 시험 장애 1건에서 근거가 사건에 붙음 |
| 5 | 고치기: SRV2 시험 포트 1개 → 낮은 위험(C-10 등) → C-1 | 사용자 승인 + 서버 | 항목마다 되돌리기까지 확인 |

단계 1·2는 0이 끝나기 전에도 할 수 있다(SRV1·SRV2는 연결이 안정적이다). 단계 1은 디스크를 먼저 확인한다.

## 10. 결정할 것

| 번호 | 질문 | 추천 |
|---|---|---|
| D-1 | 변경은 사람이 승인할 때만? | 예 |
| D-2 | Ansible을 Docker로 설치? | 예(호스트 패키지를 바꾸지 않음) |
| D-3 | `nms-ro`·`nms-fix` 계정 두 개를 장비에 만들 것인가? | 예 |
| D-4 | IOS 원격 접속을 서버에서만 허용? | 예 |
| D-5 | SRV2에서 시험할 포트는? | 쓰지 않는 포트 하나를 지정 |
| D-6 | 4-2의 C-2·C-3·C-4·C-7·C-8·C-11은 의도한 설정인가? | 하나씩 답해 주면 목록 확정 |
| D-7 | PNET 콘솔 포트에 서버가 접속할 수 있나? | 가능하면 관리망이 끊겨도 수집할 수 있다(확인 필요) |

## 11. 만든 것과 켜는 순서 (2026-12-01)

| 파일 | 역할 |
|---|---|
| `ansible/` | Docker 이미지 `network-nms-ansible:1`(296 MB), 읽기 전용 플레이북 `collect.yml` 하나 |
| `config/collect.yaml` | 켜기(`enabled`), AI에 넣기(`ai_feed`), 사건별 명령, 상한 |
| `scripts/evidence_collect.py` | `plan`(접속 안 함) / `run` / `show`. 명령 검사, 비밀값 가림, 재사용·하루 상한 |
| `scripts/ai_analyze.py` | `ai_feed`일 때 `collected`를 GPT 입력에 넣고 첫 분석을 최대 150초 기다림 |
| `scripts/ansible_selftest.py` | 가짜 NX-OS·IOS·ASA로 실제 Ansible 시험(장비 접속 없음) |
| `config/systemd/network-nms-collect.service` | 설치함(2026-12-01), 빌더 ExecStartPost |

안전장치: show만 통과(파이프·running-config·tech-support 거부, 파이썬과 플레이북에서 두 번 검사), 호스트 키가 다르면 접속 안 함, WAN 제외, 장비당 10분에 1번·하루 200회, 실패는 "수집 실패"로만 기록, 파일 0600, 비밀번호는 컨테이너 환경변수로만 전달. AI에는 show 출력만(최대 6,000자) 가고, 수집 출력만으로는 "확정"을 쓰지 못한다.

설계와 달라진 점: 공통 명령에서 `show logging`을 뺐다(로그는 이미 Syslog로 받고, 장비 로그에 계정 정보가 섞일 수 있다). Grafana·Discord에 "수집됨 N대" 표시는 아직 없다.

켜는 순서:
1. 접속 방법(2026-12-01 사용자 결정 ①): **이미 있는 계정**을 사용자가 `.env`의 `NMS_SSH_USER`·`NMS_SSH_PASSWORD`에 직접 넣는다. 새 계정·비밀번호는 만들지 않는다. 지금은 Nexus만(`only_os: [nxos]`). 권한이 큰 계정이라 show만 보내는 것은 프로그램(파이썬 + 플레이북 두 번 검사)이 막는다.
2. 호스트 키: 서버에서 `ssh-keyscan 192.168.255.31`로 받은 것을 장비 콘솔의 `show ssh key`와 비교한 뒤 `data/ansible/known_hosts`에 넣는다(사람이 비교).
3. `python3 scripts/evidence_collect.py plan --incident <ID>` → `run --incident <ID>` → `show <ID>` 로 한 건씩 확인.
4. `enabled: true`, 유닛 설치, 빌더 유닛에 ExecStartPost 추가.
5. `ai_feed: true`. 그 전에 실제 GPT 시험 호출이 필요하다(유료, 사용자 허락). tests/ai_expectations.json 기준으로 본다.
