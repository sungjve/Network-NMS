# 장비별 Syslog·NTP 설정

> **초안 — 장비에 적용하지 않았다.** 이 파일은 `scripts/syslog_configs.py`가 `inventory.csv`(관리 IP·OS·역할)와 `config/topology-links.csv`(VLAN 255를 실어야 할 trunk)로 만든다. 손으로 고치지 말고 inventory나 생성기를 고친 뒤 다시 실행한다.

**2026-11-28 인밴드 전환(사용자 결정):** OOB 관리망을 없앴다. 서버 `192.168.255.254`는 그대로이고 **SRV1 Ethernet1/7**에 붙는다. 장비마다 `interface Vlan255`에 주소를 주고, 관리 VRF 없이 default VRF만 쓴다. 같은 날 주소표가 바뀌었다(CC1 .2, CC2 .3, WAN1 .11, WAN2 .12, ASA .21·.22, SRV·access는 그대로 — 아래 제목의 주소). 예전 주소의 과거 로그는 `config/inventory-history.csv`로 예전 장비 이름을 유지한다. 서버와 장비가 같은 VLAN 255 대역이라 기본 게이트웨이·서버 경로는 필요 없다.

서버 `192.168.255.254`가 UDP 514로 Syslog를 받고(rsyslog) NTP를 제공한다(chrony, `allow 192.168.255.0/24`). 서버는 **출발지 IP로 장비를 구분**하므로 source 인터페이스를 Vlan255로 고정한다.

## 적용 순서

0. 기존 OOB 설정(mgmt0 주소·`use-vrf management`·access e2/3·VRF)을 먼저 지운다(사용자 노션 되돌리기 명령). **mgmt0에 같은 주소가 남아 있으면 Vlan255와 주소가 겹친다.**
1. **SRV1부터** 넣는다(서버 포트 E1/7과 Po200·Po20이 여기 있다). 서버에서 `ping 192.168.255.31`이 되면 다음으로 간다.
2. SRV2 → CC1 → CC2(peer-link Po1·access Po11~16·서버 쪽 Po20에 VLAN 255) → access 6대 순서로 넣고, 장비마다 서버에서 ping과 `python3 scripts/syslog_sources.py`로 `수신`을 본다(설정 모드를 들어갔다 나오면 변경 로그 1줄이 생긴다).
3. 마지막에 장비마다 설정 저장(블록 마지막 줄)을 한다. `show clock`이 서버 시각과 1초 안쪽인지 본다(R-4).

## 실기 확인 필요

| 대상 | 줄 | 확인할 것 |
|---|---|---|
| 전체 | `switchport trunk allowed vlan add 255` | trunk가 이미 all이면 바뀌는 것 없음. 허용 목록이 있으면 255만 더한다(`add` 없이 쓰면 목록이 덮어써진다) |
| access | `interface Port-channel1x` | access 쪽 Port-channel 번호를 CC 쪽(Po11~16)과 같다고 가정했다. `show etherchannel summary`로 확인하고 다르면 번호만 바꾼다. 업링크가 LACP로 안 묶여 있으면 물리 포트(e0/0~3)에도 같은 줄이 필요하다 |
| CC | Vlan255 HSRP | 2026-11-28 서버에서 192.168.255.1이 HSRP 가상 MAC(0000.0c9f.f0ff)으로 보였다(CC 게이트웨이로 보임). 새 주소표에서 .1은 장비 주소가 아니라 겹치지 않는다. 장비·서버가 같은 대역이라 로그·SNMP에는 게이트웨이가 필요 없다 |
| NX-OS | `use-vrf default` | 이미지가 `use-vrf default`를 받는지. 안 받으면 `use-vrf`를 빼고 넣는다(기본이 default VRF) |
| NX-OS | 시각 형식 | `logging timestamp`를 milliseconds로 바꾸지 않는다. 서버(rsyslog `re_extract`)는 `2026 Nov 21 05:40:00 UTC` 형식만 읽는다 |
| IOS | `service timestamps log datetime year show-timezone` | 원문 시각 형식(R-5). 서버가 못 읽으면 수신 시각을 쓴다(사건 판단은 동작) |
| IOS WAN | `ip route 192.168.255.254 255.255.255.255 172.31.201.4` | ASA outside_a Active 주소(Failover 뒤에도 Active가 이 주소를 가짐). 아래 "WAN 경로 — ASA 경유"의 CC·서버 /32 경로와 ASA 허용이 함께 있어야 SNMP·NTP가 된다 |
| ASA | 전체 | 보류(사용자, 2026-11-28). 지금 ASA는 192.168.210.1·.2에서 보내고 있어 서버 필터에 걸린다(unexpected-514.log에만 남음) |

## 요약

| 장비 | 관리 IP | OS | 관리 경로 | 보내는 수준 |
|---|---|---|---|---|
| WAN1 | 192.168.255.11 | IOS | Loopback255 /32 (ASA 경유 라우팅) | informational |
| WAN2 | 192.168.255.12 | IOS | Loopback255 /32 (ASA 경유 라우팅) | informational |
| ASAv11 | 192.168.255.21 | ASA | Port-channel1.255 nameif MGMT (VLAN 255, Active .21 / Standby .22) | notifications (5) |
| ASAv12 | 192.168.255.22 | ASA | Port-channel1.255 nameif MGMT (VLAN 255, Active .21 / Standby .22) | notifications (5) |
| CC1 | 192.168.255.2 | NX-OS | Vlan255 SVI (default VRF, 인밴드) | 6 (informational) |
| CC2 | 192.168.255.3 | NX-OS | Vlan255 SVI (default VRF, 인밴드) | 6 (informational) |
| SRV1 | 192.168.255.31 | NX-OS | Vlan255 SVI (default VRF, 인밴드) | 6 (informational) |
| SRV2 | 192.168.255.32 | NX-OS | Vlan255 SVI (default VRF, 인밴드) | 6 (informational) |
| 1F1 | 192.168.255.101 | IOS | Vlan255 SVI (업링크 trunk로 인밴드) | informational |
| 1F2 | 192.168.255.102 | IOS | Vlan255 SVI (업링크 trunk로 인밴드) | informational |
| 2F1 | 192.168.255.103 | IOS | Vlan255 SVI (업링크 trunk로 인밴드) | informational |
| 2F2 | 192.168.255.104 | IOS | Vlan255 SVI (업링크 trunk로 인밴드) | informational |
| 3F1 | 192.168.255.105 | IOS | Vlan255 SVI (업링크 trunk로 인밴드) | informational |
| 3F2 | 192.168.255.106 | IOS | Vlan255 SVI (업링크 trunk로 인밴드) | informational |

## WAN 경로 — ASA 경유 (2026-11-28)

WAN은 ASA·ISP와만 연결돼 VLAN 255(코어 L2)에 닿을 길이 없다. 그래서 주소(WAN1 192.168.255.11, WAN2 192.168.255.12)를 `Loopback255` /32에 두고 ASA를 거쳐 보낸다. 서버와 같은 192.168.255.0/24라서, **돌아오는 길에 /32 경로**가 있어야 SNMP 응답·NTP가 된다(Syslog는 한 방향이라 없어도 도착한다).

1. WAN 블록의 다음 홉 `172.31.201.4`는 ASA `outside_a`(Port-channel2, VLAN 201) Active 주소다(2026-11-28 show run). WAN에는 지금 192.168.0.0/16 경로가 없다(내부 사용자는 ASA에서 PAT). 그래서 서버 /32 경로가 꼭 있어야 한다.
2. CC1·CC2: ASA에 VLAN 255 MGMT(.21)가 생기기 **전까지만** 필요한 /32 경로(다음 홉 = ASA INSIDE Active `192.168.210.1`). ASA MGMT가 올라오고 서버 경로를 ASA로 바꾼 뒤에는 `no`로 지운다(서버 ↔ WAN이 ASA MGMT 한 곳으로만 지나가야 응답이 같은 길로 돌아온다).

```
configure terminal
ip route 192.168.255.11/32 192.168.210.1
ip route 192.168.255.12/32 192.168.210.1
end
copy running-config startup-config
```

되돌리기: 같은 줄 앞에 `no`.

(대상: CC1, CC2)

3. 서버(2026-11-28 10:40 적용): WAN 루프백 /32의 다음 홉 = **ASA MGMT Active `192.168.255.21`**(그 전 10:20~10:40은 CC1 `192.168.255.2`). NetworkManager 연결에 넣어 재부팅 뒤에도 남긴다.

```
ip route replace 192.168.255.11/32 via 192.168.255.21 dev ens35
ip route replace 192.168.255.12/32 via 192.168.255.21 dev ens35
nmcli connection modify <ens35 연결 UUID> +ipv4.routes "192.168.255.11/32 192.168.255.21, 192.168.255.12/32 192.168.255.21"
```

4. ASA(Active 유닛에서, Standby로 복제, 2026-11-28 적용됨): `outside_a`에는 원래 access-group이 없어 보안 수준 0 → 100(INSIDE)이 막혀 있다. WAN → 서버 Syslog·NTP만 허용하고, WAN 루프백 /32 경로를 넣는다. 서버 → WAN SNMP는 `INSIDE_IN`(permit ip any any)이 이미 허용하고, 응답은 상태 추적으로 돌아온다. 서버 192.168.255.254는 PAT 대상(`NAT-DEFAULT` 192.168.96.0/19)이 아니고 WAN 루프백에도 NAT 규칙이 없어 **주소 변환 없이** 지나간다(따로 NAT 제외를 넣을 필요 없음). 서버 쪽 경로 `route INSIDE 192.168.255.0 255.255.255.0 192.168.210.5`는 이미 있다.

```
configure terminal
object network NMS-SERVER
 host 192.168.255.254
object-group network NMS-WAN-MGMT
 network-object host 192.168.255.11
 network-object host 192.168.255.12
access-list OUTSIDE_A_IN extended permit udp object-group NMS-WAN-MGMT object NMS-SERVER eq syslog
access-list OUTSIDE_A_IN extended permit udp object-group NMS-WAN-MGMT object NMS-SERVER eq ntp
access-group OUTSIDE_A_IN in interface outside_a
route outside_a 192.168.255.11 255.255.255.255 172.31.201.2 1
route outside_a 192.168.255.12 255.255.255.255 172.31.201.3 1
end
write memory
```

되돌리기: `no access-group OUTSIDE_A_IN in interface outside_a` → `clear configure access-list OUTSIDE_A_IN` → route 줄 앞에 `no` → `no object-group network NMS-WAN-MGMT` → `no object network NMS-SERVER`.

흐름 정리(주소 변환 없음):

| 출발 | 목적 | 프로토콜 | 용도 |
|---|---|---|---|
| WAN1 192.168.255.11 | 서버 192.168.255.254 | UDP 514 | Syslog |
| WAN2 192.168.255.12 | 서버 192.168.255.254 | UDP 514 | Syslog |
| WAN1 192.168.255.11 | 서버 192.168.255.254 | UDP 123 | NTP |
| WAN2 192.168.255.12 | 서버 192.168.255.254 | UDP 123 | NTP |
| 서버 192.168.255.254 | WAN1 192.168.255.11 | UDP 161 | SNMP 조회 |
| 서버 192.168.255.254 | WAN2 192.168.255.12 | UDP 161 | SNMP 조회 |

서버는 출발지 IP로 장비 이름을 붙이므로 WAN 로그는 .11·.12 그대로 도착해야 한다.

## 장비별 설정

### WAN1 — 192.168.255.11 (IOS, wan)

관리 경로: Loopback255 /32 (ASA 경유 라우팅). 보내는 수준: informational.

```
configure terminal
interface Loopback255
 description NMS-MGMT (ASA 경유)
 ip address 192.168.255.11 255.255.255.255
exit
ip route 192.168.255.254 255.255.255.255 172.31.201.4
service timestamps log datetime year show-timezone
logging trap informational
logging source-interface Loopback255
logging host 192.168.255.254
ntp server 192.168.255.254
ntp source Loopback255
end
write memory
```

확인: `show logging | include Trap|Logging to|source ; show ntp associations ; show clock`

되돌리기:

```
configure terminal
no logging host 192.168.255.254
no logging source-interface Loopback255
no ntp server 192.168.255.254
no ntp source
no ip route 192.168.255.254 255.255.255.255 172.31.201.4
no interface Loopback255
end
```

### WAN2 — 192.168.255.12 (IOS, wan)

관리 경로: Loopback255 /32 (ASA 경유 라우팅). 보내는 수준: informational.

```
configure terminal
interface Loopback255
 description NMS-MGMT (ASA 경유)
 ip address 192.168.255.12 255.255.255.255
exit
ip route 192.168.255.254 255.255.255.255 172.31.201.4
service timestamps log datetime year show-timezone
logging trap informational
logging source-interface Loopback255
logging host 192.168.255.254
ntp server 192.168.255.254
ntp source Loopback255
end
write memory
```

확인: `show logging | include Trap|Logging to|source ; show ntp associations ; show clock`

되돌리기:

```
configure terminal
no logging host 192.168.255.254
no logging source-interface Loopback255
no ntp server 192.168.255.254
no ntp source
no ip route 192.168.255.254 255.255.255.255 172.31.201.4
no interface Loopback255
end
```

### ASAv11 — 192.168.255.21 (ASA, firewall)

관리 경로: Port-channel1.255 nameif MGMT (VLAN 255, Active .21 / Standby .22). 보내는 수준: notifications (5).

**Active 유닛에서만** 넣는다(Standby로 복제됨, 프롬프트에 `act`). 먼저 **CC1·CC2의 ASA 쪽 trunk(port-channel30)에 VLAN 255**를 더한다(CC 블록에 포함). 주소는 역할을 따라간다: Active 유닛이 .21, Standby가 .22에서 보낸다(서버의 ASAv11/ASAv12 이름 = 그 시점 Active/Standby). `logging trap notifications`(5)는 연결 생성·해제(302013 등, 수준 6)를 빼고 인터페이스(411001~4, 수준 4)·Failover(104001/104002 수준 2, 105005 수준 1)는 보낸다.

```
configure terminal
interface Port-channel1.255
 description NMS-MGMT
 vlan 255
 nameif MGMT
 security-level 100
 ip address 192.168.255.21 255.255.255.0 standby 192.168.255.22
exit
no route INSIDE 192.168.255.0 255.255.255.0 192.168.210.5 1
no logging host INSIDE 192.168.255.254
logging enable
logging timestamp
logging standby
logging trap notifications
logging host MGMT 192.168.255.254
no ntp server 192.168.255.254
ntp server 192.168.255.254 source MGMT
end
write memory
```

확인: `show logging setting ; show ntp associations ; show clock`

되돌리기:

```
configure terminal
no logging host MGMT 192.168.255.254
logging host INSIDE 192.168.255.254
no ntp server 192.168.255.254
ntp server 192.168.255.254 source INSIDE
route INSIDE 192.168.255.0 255.255.255.0 192.168.210.5 1
no interface Port-channel1.255
end
```

### ASAv12 — 192.168.255.22 (ASA, firewall)

관리 경로: Port-channel1.255 nameif MGMT (VLAN 255, Active .21 / Standby .22). 보내는 수준: notifications (5).

**따로 넣지 않는다.** Failover로 Active 유닛의 설정이 복제된다. `logging standby`로 Standby도 자기 standby IP(192.168.255.22)에서 로그를 보낸다.

확인: `show logging setting ; show ntp associations ; show clock`

### CC1 — 192.168.255.2 (NX-OS, core)

관리 경로: Vlan255 SVI (default VRF, 인밴드). 보내는 수준: 6 (informational).

```
configure terminal
feature interface-vlan
vlan 255
  name NMS-MGMT
interface port-channel1
  switchport trunk allowed vlan add 255
interface port-channel11
  switchport trunk allowed vlan add 255
interface port-channel12
  switchport trunk allowed vlan add 255
interface port-channel13
  switchport trunk allowed vlan add 255
interface port-channel14
  switchport trunk allowed vlan add 255
interface port-channel15
  switchport trunk allowed vlan add 255
interface port-channel16
  switchport trunk allowed vlan add 255
interface port-channel20
  switchport trunk allowed vlan add 255
interface port-channel30
  switchport trunk allowed vlan add 255
interface Vlan255
  description NMS-MGMT
  ip address 192.168.255.2/24
  no shutdown
logging server 192.168.255.254 6 use-vrf default
logging source-interface Vlan255
ntp server 192.168.255.254 use-vrf default
ntp source-interface Vlan255
end
copy running-config startup-config
```

확인: `show logging server ; show ntp peer-status ; show clock`

되돌리기:

```
configure terminal
no logging server 192.168.255.254 6 use-vrf default
no logging source-interface
no ntp server 192.168.255.254
no ntp source-interface
end
```

### CC2 — 192.168.255.3 (NX-OS, core)

관리 경로: Vlan255 SVI (default VRF, 인밴드). 보내는 수준: 6 (informational).

```
configure terminal
feature interface-vlan
vlan 255
  name NMS-MGMT
interface port-channel1
  switchport trunk allowed vlan add 255
interface port-channel11
  switchport trunk allowed vlan add 255
interface port-channel12
  switchport trunk allowed vlan add 255
interface port-channel13
  switchport trunk allowed vlan add 255
interface port-channel14
  switchport trunk allowed vlan add 255
interface port-channel15
  switchport trunk allowed vlan add 255
interface port-channel16
  switchport trunk allowed vlan add 255
interface port-channel20
  switchport trunk allowed vlan add 255
interface port-channel30
  switchport trunk allowed vlan add 255
interface Vlan255
  description NMS-MGMT
  ip address 192.168.255.3/24
  no shutdown
logging server 192.168.255.254 6 use-vrf default
logging source-interface Vlan255
ntp server 192.168.255.254 use-vrf default
ntp source-interface Vlan255
end
copy running-config startup-config
```

확인: `show logging server ; show ntp peer-status ; show clock`

되돌리기:

```
configure terminal
no logging server 192.168.255.254 6 use-vrf default
no logging source-interface
no ntp server 192.168.255.254
no ntp source-interface
end
```

### SRV1 — 192.168.255.31 (NX-OS, server-sw)

관리 경로: Vlan255 SVI (default VRF, 인밴드). 보내는 수준: 6 (informational).

```
configure terminal
feature interface-vlan
vlan 255
  name NMS-MGMT
interface port-channel20
  switchport trunk allowed vlan add 255
interface port-channel200
  switchport trunk allowed vlan add 255
interface Ethernet1/7
  description NMS-SERVER
  switchport
  switchport mode access
  switchport access vlan 255
  spanning-tree port type edge
  no shutdown
interface Vlan255
  description NMS-MGMT
  ip address 192.168.255.31/24
  no shutdown
logging server 192.168.255.254 6 use-vrf default
logging source-interface Vlan255
ntp server 192.168.255.254 use-vrf default
ntp source-interface Vlan255
end
copy running-config startup-config
```

확인: `show logging server ; show ntp peer-status ; show clock`

되돌리기:

```
configure terminal
no logging server 192.168.255.254 6 use-vrf default
no logging source-interface
no ntp server 192.168.255.254
no ntp source-interface
end
```

### SRV2 — 192.168.255.32 (NX-OS, server-sw)

관리 경로: Vlan255 SVI (default VRF, 인밴드). 보내는 수준: 6 (informational).

```
configure terminal
feature interface-vlan
vlan 255
  name NMS-MGMT
interface port-channel20
  switchport trunk allowed vlan add 255
interface port-channel200
  switchport trunk allowed vlan add 255
interface Vlan255
  description NMS-MGMT
  ip address 192.168.255.32/24
  no shutdown
logging server 192.168.255.254 6 use-vrf default
logging source-interface Vlan255
ntp server 192.168.255.254 use-vrf default
ntp source-interface Vlan255
end
copy running-config startup-config
```

확인: `show logging server ; show ntp peer-status ; show clock`

되돌리기:

```
configure terminal
no logging server 192.168.255.254 6 use-vrf default
no logging source-interface
no ntp server 192.168.255.254
no ntp source-interface
end
```

### 1F1 — 192.168.255.101 (IOS, access)

관리 경로: Vlan255 SVI (업링크 trunk로 인밴드). 보내는 수준: informational.

```
configure terminal
vlan 255
 name NMS-MGMT
interface Port-channel11
 switchport trunk allowed vlan add 255
interface Vlan255
 description NMS-MGMT
 ip address 192.168.255.101 255.255.255.0
 no shutdown
exit
service timestamps log datetime year show-timezone
logging trap informational
logging source-interface Vlan255
logging host 192.168.255.254
ntp server 192.168.255.254
ntp source Vlan255
end
write memory
```

확인: `show logging | include Trap|Logging to|source ; show ntp associations ; show clock`

되돌리기:

```
configure terminal
no logging host 192.168.255.254
no logging source-interface Vlan255
no ntp server 192.168.255.254
no ntp source
end
```

### 1F2 — 192.168.255.102 (IOS, access)

관리 경로: Vlan255 SVI (업링크 trunk로 인밴드). 보내는 수준: informational.

```
configure terminal
vlan 255
 name NMS-MGMT
interface Port-channel12
 switchport trunk allowed vlan add 255
interface Vlan255
 description NMS-MGMT
 ip address 192.168.255.102 255.255.255.0
 no shutdown
exit
service timestamps log datetime year show-timezone
logging trap informational
logging source-interface Vlan255
logging host 192.168.255.254
ntp server 192.168.255.254
ntp source Vlan255
end
write memory
```

확인: `show logging | include Trap|Logging to|source ; show ntp associations ; show clock`

되돌리기:

```
configure terminal
no logging host 192.168.255.254
no logging source-interface Vlan255
no ntp server 192.168.255.254
no ntp source
end
```

### 2F1 — 192.168.255.103 (IOS, access)

관리 경로: Vlan255 SVI (업링크 trunk로 인밴드). 보내는 수준: informational.

```
configure terminal
vlan 255
 name NMS-MGMT
interface Port-channel13
 switchport trunk allowed vlan add 255
interface Vlan255
 description NMS-MGMT
 ip address 192.168.255.103 255.255.255.0
 no shutdown
exit
service timestamps log datetime year show-timezone
logging trap informational
logging source-interface Vlan255
logging host 192.168.255.254
ntp server 192.168.255.254
ntp source Vlan255
end
write memory
```

확인: `show logging | include Trap|Logging to|source ; show ntp associations ; show clock`

되돌리기:

```
configure terminal
no logging host 192.168.255.254
no logging source-interface Vlan255
no ntp server 192.168.255.254
no ntp source
end
```

### 2F2 — 192.168.255.104 (IOS, access)

관리 경로: Vlan255 SVI (업링크 trunk로 인밴드). 보내는 수준: informational.

```
configure terminal
vlan 255
 name NMS-MGMT
interface Port-channel14
 switchport trunk allowed vlan add 255
interface Vlan255
 description NMS-MGMT
 ip address 192.168.255.104 255.255.255.0
 no shutdown
exit
service timestamps log datetime year show-timezone
logging trap informational
logging source-interface Vlan255
logging host 192.168.255.254
ntp server 192.168.255.254
ntp source Vlan255
end
write memory
```

확인: `show logging | include Trap|Logging to|source ; show ntp associations ; show clock`

되돌리기:

```
configure terminal
no logging host 192.168.255.254
no logging source-interface Vlan255
no ntp server 192.168.255.254
no ntp source
end
```

### 3F1 — 192.168.255.105 (IOS, access)

관리 경로: Vlan255 SVI (업링크 trunk로 인밴드). 보내는 수준: informational.

```
configure terminal
vlan 255
 name NMS-MGMT
interface Port-channel15
 switchport trunk allowed vlan add 255
interface Vlan255
 description NMS-MGMT
 ip address 192.168.255.105 255.255.255.0
 no shutdown
exit
service timestamps log datetime year show-timezone
logging trap informational
logging source-interface Vlan255
logging host 192.168.255.254
ntp server 192.168.255.254
ntp source Vlan255
end
write memory
```

확인: `show logging | include Trap|Logging to|source ; show ntp associations ; show clock`

되돌리기:

```
configure terminal
no logging host 192.168.255.254
no logging source-interface Vlan255
no ntp server 192.168.255.254
no ntp source
end
```

### 3F2 — 192.168.255.106 (IOS, access)

관리 경로: Vlan255 SVI (업링크 trunk로 인밴드). 보내는 수준: informational.

```
configure terminal
vlan 255
 name NMS-MGMT
interface Port-channel16
 switchport trunk allowed vlan add 255
interface Vlan255
 description NMS-MGMT
 ip address 192.168.255.106 255.255.255.0
 no shutdown
exit
service timestamps log datetime year show-timezone
logging trap informational
logging source-interface Vlan255
logging host 192.168.255.254
ntp server 192.168.255.254
ntp source Vlan255
end
write memory
```

확인: `show logging | include Trap|Logging to|source ; show ntp associations ; show clock`

되돌리기:

```
configure terminal
no logging host 192.168.255.254
no logging source-interface Vlan255
no ntp server 192.168.255.254
no ntp source
end
```
