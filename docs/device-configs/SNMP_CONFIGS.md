# 장비별 SNMP 설정

> **초안 — 장비와 Telegraf에 적용하지 않았다.** `scripts/snmp_configs.py`가 `inventory.csv`로 이 파일과 `config/telegraf/telegraf.conf.candidate`를 만든다. 손으로 고치지 말고 inventory나 생성기를 고친 뒤 다시 실행한다.

SNMPv2c 읽기 전용, 서버 `192.168.255.254`에서만 조회를 허용한다(ACL `NMS-SNMP`). **`<SNMP_COMMUNITY>`는 서버 `.env`의 `SNMP_COMMUNITY` 값으로 바꿔 넣는다**(이 문서와 로그에는 값을 적지 않는다). Telegraf는 30초마다 sysUpTime·sysName과 인터페이스 표(ifName·상태·64/32비트 바이트·오류·폐기)를 읽고 `device` 태그를 inventory 이름으로 붙인다.

## 적용 순서

1. **CC1부터** 아래 블록을 넣는다(`<SNMP_COMMUNITY>` 바꿔서).
2. 서버에서 Telegraf를 재시작하지 않고 후보만 시험한다(InfluxDB에 쓰지 않음):

```bash
cd /root/Network_NMS && set -a && . ./.env && set +a
docker run --rm --network host -e SNMP_COMMUNITY -e INFLUX_TOKEN \
  -v $PWD/config/telegraf/telegraf.conf.candidate:/etc/telegraf/telegraf.conf:ro \
  telegraf:1.40.3 telegraf --test --config /etc/telegraf/telegraf.conf 2>&1 | grep -E 'device=|E!' | cut -c1-160 | head
```

3. 나머지 장비를 넣고 2를 다시 본다. 장비마다 `snmp_system,device=<이름>` 줄이 나오면 수집 가능.
4. **서버 적용**(Telegraf 재시작, 사용자 승인 후): 백업 → `cat config/telegraf/telegraf.conf.candidate > config/telegraf/telegraf.conf` → `docker compose restart telegraf` → `docker logs --since 2m network-nms-telegraf-1` 오류 확인. 되돌리기는 백업을 `cat`으로 덮고 다시 재시작.

## 실기 확인 필요

| 대상 | 줄 | 확인할 것 |
|---|---|---|
| NX-OS·access | 인밴드 Vlan255(default VRF, 2026-11-28)로 SNMP 응답 | 주소는 그대로라 Telegraf 설정은 바꾸지 않는다. Vlan255 SVI와 trunk(SYSLOG_CONFIGS.md 블록)가 먼저 들어가야 한다. 응답이 없으면 `show snmp | include packets`로 요청 수신 여부부터 본다 |
| NX-OS | `use-ipv4acl` ACL 문법 | 거부되면 ACL 두 줄과 `use-ipv4acl` 줄을 빼고 community만 둔다 |
| IOS WAN | 관리 포트 e2/3(글로벌, 2026-11-26)로 SNMP 응답 | 확인(2026-11-26 WAN1·WAN2 SNMP 수집) |
| IOS | `ifName` 줄임 이름(Et0/0, Po11) | 토폴로지 이름과 같게 정규화되는지(INTEGRATION_CHECKLIST S-2) |
| ASA | standby(.12) 조회 | Standby도 SNMP에 응답하는지 |

## 요약

| 장비 | 관리 IP | OS | Telegraf device 태그 |
|---|---|---|---|
| WAN1 | 192.168.255.11 | IOS | `WAN1` |
| WAN2 | 192.168.255.12 | IOS | `WAN2` |
| ASAv11 | 192.168.255.21 | ASA | `ASAv11` |
| ASAv12 | 192.168.255.22 | ASA | `ASAv12` |
| CC1 | 192.168.255.2 | NX-OS | `CC1` |
| CC2 | 192.168.255.3 | NX-OS | `CC2` |
| SRV1 | 192.168.255.31 | NX-OS | `SRV1` |
| SRV2 | 192.168.255.32 | NX-OS | `SRV2` |
| 1F1 | 192.168.255.101 | IOS | `1F1` |
| 1F2 | 192.168.255.102 | IOS | `1F2` |
| 2F1 | 192.168.255.103 | IOS | `2F1` |
| 2F2 | 192.168.255.104 | IOS | `2F2` |
| 3F1 | 192.168.255.105 | IOS | `3F1` |
| 3F2 | 192.168.255.106 | IOS | `3F2` |

## 장비별 설정

### WAN1 — 192.168.255.11 (IOS, wan)

```
configure terminal
ip access-list standard NMS-SNMP
 permit host 192.168.255.254
exit
snmp-server community <SNMP_COMMUNITY> RO NMS-SNMP
snmp-server ifindex persist
end
write memory
```

확인: `show snmp community ; show snmp | include packets`

되돌리기:

```
configure terminal
no snmp-server community <SNMP_COMMUNITY>
no ip access-list standard NMS-SNMP
end
```

### WAN2 — 192.168.255.12 (IOS, wan)

```
configure terminal
ip access-list standard NMS-SNMP
 permit host 192.168.255.254
exit
snmp-server community <SNMP_COMMUNITY> RO NMS-SNMP
snmp-server ifindex persist
end
write memory
```

확인: `show snmp community ; show snmp | include packets`

되돌리기:

```
configure terminal
no snmp-server community <SNMP_COMMUNITY>
no ip access-list standard NMS-SNMP
end
```

### ASAv11 — 192.168.255.21 (ASA, firewall)

**Active 유닛에서만** 넣는다.

```
configure terminal
snmp-server host MGMT 192.168.255.254 poll community <SNMP_COMMUNITY> version 2c
snmp-server enable
end
write memory
```

확인: `show snmp-server host ; show snmp-server statistics`

되돌리기:

```
configure terminal
no snmp-server host MGMT 192.168.255.254
end
```

### ASAv12 — 192.168.255.22 (ASA, firewall)

**따로 넣지 않는다.** Active(ASAv11)의 설정이 Failover로 복제된다. Telegraf는 standby IP도 조회한다.

확인: `show snmp-server host ; show snmp-server statistics`

### CC1 — 192.168.255.2 (NX-OS, core)

```
configure terminal
ip access-list NMS-SNMP
  10 permit udp 192.168.255.254/32 any eq snmp
exit
snmp-server community <SNMP_COMMUNITY> group network-operator
snmp-server community <SNMP_COMMUNITY> use-ipv4acl NMS-SNMP
end
copy running-config startup-config
```

확인: `show snmp community ; show snmp | include packets`

되돌리기:

```
configure terminal
no snmp-server community <SNMP_COMMUNITY>
no ip access-list NMS-SNMP
end
```

### CC2 — 192.168.255.3 (NX-OS, core)

```
configure terminal
ip access-list NMS-SNMP
  10 permit udp 192.168.255.254/32 any eq snmp
exit
snmp-server community <SNMP_COMMUNITY> group network-operator
snmp-server community <SNMP_COMMUNITY> use-ipv4acl NMS-SNMP
end
copy running-config startup-config
```

확인: `show snmp community ; show snmp | include packets`

되돌리기:

```
configure terminal
no snmp-server community <SNMP_COMMUNITY>
no ip access-list NMS-SNMP
end
```

### SRV1 — 192.168.255.31 (NX-OS, server-sw)

```
configure terminal
ip access-list NMS-SNMP
  10 permit udp 192.168.255.254/32 any eq snmp
exit
snmp-server community <SNMP_COMMUNITY> group network-operator
snmp-server community <SNMP_COMMUNITY> use-ipv4acl NMS-SNMP
end
copy running-config startup-config
```

확인: `show snmp community ; show snmp | include packets`

되돌리기:

```
configure terminal
no snmp-server community <SNMP_COMMUNITY>
no ip access-list NMS-SNMP
end
```

### SRV2 — 192.168.255.32 (NX-OS, server-sw)

```
configure terminal
ip access-list NMS-SNMP
  10 permit udp 192.168.255.254/32 any eq snmp
exit
snmp-server community <SNMP_COMMUNITY> group network-operator
snmp-server community <SNMP_COMMUNITY> use-ipv4acl NMS-SNMP
end
copy running-config startup-config
```

확인: `show snmp community ; show snmp | include packets`

되돌리기:

```
configure terminal
no snmp-server community <SNMP_COMMUNITY>
no ip access-list NMS-SNMP
end
```

### 1F1 — 192.168.255.101 (IOS, access)

```
configure terminal
ip access-list standard NMS-SNMP
 permit host 192.168.255.254
exit
snmp-server community <SNMP_COMMUNITY> RO NMS-SNMP
snmp-server ifindex persist
end
write memory
```

확인: `show snmp community ; show snmp | include packets`

되돌리기:

```
configure terminal
no snmp-server community <SNMP_COMMUNITY>
no ip access-list standard NMS-SNMP
end
```

### 1F2 — 192.168.255.102 (IOS, access)

```
configure terminal
ip access-list standard NMS-SNMP
 permit host 192.168.255.254
exit
snmp-server community <SNMP_COMMUNITY> RO NMS-SNMP
snmp-server ifindex persist
end
write memory
```

확인: `show snmp community ; show snmp | include packets`

되돌리기:

```
configure terminal
no snmp-server community <SNMP_COMMUNITY>
no ip access-list standard NMS-SNMP
end
```

### 2F1 — 192.168.255.103 (IOS, access)

```
configure terminal
ip access-list standard NMS-SNMP
 permit host 192.168.255.254
exit
snmp-server community <SNMP_COMMUNITY> RO NMS-SNMP
snmp-server ifindex persist
end
write memory
```

확인: `show snmp community ; show snmp | include packets`

되돌리기:

```
configure terminal
no snmp-server community <SNMP_COMMUNITY>
no ip access-list standard NMS-SNMP
end
```

### 2F2 — 192.168.255.104 (IOS, access)

```
configure terminal
ip access-list standard NMS-SNMP
 permit host 192.168.255.254
exit
snmp-server community <SNMP_COMMUNITY> RO NMS-SNMP
snmp-server ifindex persist
end
write memory
```

확인: `show snmp community ; show snmp | include packets`

되돌리기:

```
configure terminal
no snmp-server community <SNMP_COMMUNITY>
no ip access-list standard NMS-SNMP
end
```

### 3F1 — 192.168.255.105 (IOS, access)

```
configure terminal
ip access-list standard NMS-SNMP
 permit host 192.168.255.254
exit
snmp-server community <SNMP_COMMUNITY> RO NMS-SNMP
snmp-server ifindex persist
end
write memory
```

확인: `show snmp community ; show snmp | include packets`

되돌리기:

```
configure terminal
no snmp-server community <SNMP_COMMUNITY>
no ip access-list standard NMS-SNMP
end
```

### 3F2 — 192.168.255.106 (IOS, access)

```
configure terminal
ip access-list standard NMS-SNMP
 permit host 192.168.255.254
exit
snmp-server community <SNMP_COMMUNITY> RO NMS-SNMP
snmp-server ifindex persist
end
write memory
```

확인: `show snmp community ; show snmp | include packets`

되돌리기:

```
configure terminal
no snmp-server community <SNMP_COMMUNITY>
no ip access-list standard NMS-SNMP
end
```
