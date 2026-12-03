#!/usr/bin/env python3
"""Make SNMP_CONFIGS.md (per-device SNMP read-only settings) and config/telegraf/telegraf.conf.candidate (2026-11-21).

Input: inventory.csv (management source_ip, device, os, role) and the current config/telegraf/telegraf.conf.
  Device side: SNMPv2c read-only community limited to the NMS server 192.168.255.254. The community value is the
    .env SNMP_COMMUNITY; the document only shows the placeholder <SNMP_COMMUNITY> (never the value).
  Server side: the candidate keeps everything before the first [[inputs.snmp]] block unchanged and repeats that
    block once per device with agents = the management IP and the device tag = the inventory name (S-1).
Nothing is applied: the user pastes the device blocks; the candidate replaces telegraf.conf only after a Telegraf
restart is approved (see SNMP_CONFIGS.md "서버 적용").
  python3 scripts/snmp_configs.py          (rewrite SNMP_CONFIGS.md and the candidate)
  python3 scripts/snmp_configs.py --check  (exit 1 when either is out of date)
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from syslog_configs import OS_LABEL, SERVER, read_inventory  # noqa: E402  (same device list and order)

OUTPUT = ROOT / "docs/device-configs/SNMP_CONFIGS.md"
TELEGRAF = ROOT / "config/telegraf/telegraf.conf"
CANDIDATE = ROOT / "config/telegraf/telegraf.conf.candidate"
COMMUNITY = "<SNMP_COMMUNITY>"


def device_lines(row: dict) -> list[str]:
    os_name = row.get("os")
    if os_name == "nxos":
        return ["configure terminal",
                "ip access-list NMS-SNMP",
                f"  10 permit udp {SERVER}/32 any eq snmp",
                "exit",
                f"snmp-server community {COMMUNITY} group network-operator",
                f"snmp-server community {COMMUNITY} use-ipv4acl NMS-SNMP",
                "end"]
    if os_name == "asa":
        return ["configure terminal",
                f"snmp-server host MGMT {SERVER} poll community {COMMUNITY} version 2c",
                "snmp-server enable",
                "end"]
    return ["configure terminal",
            "ip access-list standard NMS-SNMP",
            f" permit host {SERVER}",
            "exit",
            f"snmp-server community {COMMUNITY} RO NMS-SNMP",
            "snmp-server ifindex persist",
            "end"]


def rollback_lines(row: dict) -> list[str]:
    os_name = row.get("os")
    if os_name == "nxos":
        return ["configure terminal", f"no snmp-server community {COMMUNITY}", "no ip access-list NMS-SNMP", "end"]
    if os_name == "asa":
        return ["configure terminal", f"no snmp-server host MGMT {SERVER}", "end"]
    return ["configure terminal", f"no snmp-server community {COMMUNITY}", "no ip access-list standard NMS-SNMP", "end"]


SAVE = {"nxos": "copy running-config startup-config", "ios": "write memory", "asa": "write memory"}
VERIFY = {"nxos": "show snmp community ; show snmp | include packets", "ios": "show snmp community ; show snmp | include packets",
          "asa": "show snmp-server host ; show snmp-server statistics"}


def split_template(text: str) -> tuple[str, str]:
    """(head before the first [[inputs.snmp]], that block). The block must be the last section of the file."""
    start = text.index("[[inputs.snmp]]")
    head, block = text[:start], text[start:]
    if re.search(r"^\[\[(?!inputs\.snmp(\.|\]))", block, re.M):
        raise ValueError("[[inputs.snmp]] must be the last section of telegraf.conf")
    return head, block.split("\n[[inputs.snmp]]")[0].rstrip("\n") + "\n"


# CPU / memory per OS (2026-11-23, polled on PNET with telegraf --test):
#   NX-OS: CISCO-PROCESS-MIB cpmCPUTotal 5s/1m/5m and cpmCPUMemoryUsed/Free (KB)  -> snmp_resource
#   ASA:   cpmCPUTotal (CPU only) -> snmp_resource; CISCO-ENHANCED-MEMPOOL-MIB cempMemPool -> snmp_mempool
#   IOS (IOL): only OLD-CISCO-CPU-MIB busyPer/avgBusy1/avgBusy5 answer (scalars -> snmp_system); no memory MIB answers
RESOURCE_BEGIN, RESOURCE_END = "  ## BEGIN cpu/memory (scripts/snmp_configs.py)\n", "  ## END cpu/memory\n"
RESOURCE = re.compile(r"^  ## BEGIN cpu/memory \(scripts/snmp_configs.py\)\n.*?^  ## END cpu/memory\n", re.M | re.S)
CPM = "1.3.6.1.4.1.9.9.109.1.1.1.1."
CEMP = "1.3.6.1.4.1.9.9.221.1.1.1.1."


def _fields(indent: str, kind: str, pairs) -> str:
    out = ""
    for name, oid, *tag in pairs:
        out += f"{indent}[[inputs.snmp.{kind}]]\n{indent}  name = \"{name}\"\n{indent}  oid = \"{oid}\"\n"
        if tag:
            out += f"{indent}  is_tag = true\n"
    return out


def _table(name: str, pairs) -> str:
    return (f"  [[inputs.snmp.table]]\n    name = \"{name}\"\n    index_as_tag = true\n"
            + _fields("    ", "table.field", pairs))


def resource_block(os_name: str) -> str:
    """Telegraf lines for CPU / memory of one device type (empty for unknown types)."""
    cpu = [("cpu_5sec", CPM + "6"), ("cpu_1min", CPM + "7"), ("cpu_5min", CPM + "8")]
    if os_name == "nxos":
        body = _table("snmp_resource", cpu + [("mem_used", CPM + "12"), ("mem_free", CPM + "13")])
    elif os_name == "asa":
        body = _table("snmp_resource", cpu) + _table("snmp_mempool", [("pool", CEMP + "3", True), ("mem_used", CEMP + "7"), ("mem_free", CEMP + "8")])
    elif os_name == "ios":
        body = _fields("  ", "field", [("cpu_5sec", "1.3.6.1.4.1.9.2.1.56.0"), ("cpu_1min", "1.3.6.1.4.1.9.2.1.57.0"),
                                       ("cpu_5min", "1.3.6.1.4.1.9.2.1.58.0")])
    else:
        return ""
    return RESOURCE_BEGIN + body + RESOURCE_END


# Per-OS polling interval that overrides the agent's 30 s, e.g. {"nxos": "60s"}. The Nexus ran at 60 s from 2026-11-28
# to 2026-11-30 (no effect on the packet loss was measured); the user asked for 30 s again. Keep any value <= 60 s:
# resource_alerts needs 3 samples per 5 minutes and the dashboards call 120 s without a sample "응답 없음".
POLL_INTERVAL: dict[str, str] = {}

# Rows asked for in one GETBULK (Telegraf default 10). 40 cuts the request count to about a third on the Nexus; a reply stays
# below one 1500-byte packet (user request 2026-12-01: too many SNMP packets). The agent-wide collection_jitter = "10s" in
# the head of telegraf.conf spreads the devices inside each 30 s interval.
MAX_REPETITIONS = 40

# Roles that Telegraf does not poll. 2026-12-01: WAN is out of the topology; its polls only produced ASA-2-106006 denies
# (3,278 in four hours). Empty the set and run this script again when WAN is back.
NO_POLL_ROLES = {"wan"}


def polled(rows: list[dict]) -> list[dict]:
    return [row for row in rows if row.get("role") not in NO_POLL_ROLES]


def device_block(template: str, row: dict) -> str:
    template = re.sub(r'^  interval = ".*"\n', "", template, flags=re.M)
    template = re.sub(r"^  max_repetitions = .*\n", "", template, flags=re.M)
    template = re.sub(r"^(  retries = .*\n)", rf"\1  max_repetitions = {MAX_REPETITIONS}\n", template, count=1, flags=re.M)
    if interval := POLL_INTERVAL.get(row.get("os", "")):
        template = re.sub(r'^(  agents = \[.*\]\n)', rf'\1  interval = "{interval}"\n', template, count=1, flags=re.M)
    block, agents = re.subn(r'^  agents = \[.*\]$', f'  agents = ["udp://{row["source_ip"]}:161"]', template, count=1, flags=re.M)
    block, tags = re.subn(r'^    device = ".*"$', f'    device = "{row["device"]}"', block, count=1, flags=re.M)
    if (agents, tags) != (1, 1):
        raise ValueError("template block needs one agents line and one device tag")
    return (f"## {row['device']} ({OS_LABEL.get(row.get('os'), row.get('os'))}, {row.get('role')}) — generated by scripts/snmp_configs.py\n"
            + block + resource_block(row.get("os", "")))


GENERATED = re.compile(r"^## .* — generated by scripts/snmp_configs.py\n", re.M)


def candidate(rows: list[dict], current: str) -> str:
    """Idempotent: running it on an already generated telegraf.conf gives the same text."""
    head, template = split_template(RESOURCE.sub("", GENERATED.sub("", current)))
    return head + "\n".join(device_block(template, row) for row in polled(rows))


def device_section(row: dict) -> list[str]:
    os_name = row.get("os")
    out = [f"### {row['device']} — {row['source_ip']} ({OS_LABEL.get(os_name, os_name)}, {row.get('role')})", ""]
    if os_name == "asa" and row["device"].endswith("12"):
        return out + ["**따로 넣지 않는다.** Active(ASAv11)의 설정이 Failover로 복제된다. Telegraf는 standby IP도 조회한다.", "",
                      "확인: `" + VERIFY[os_name] + "`", ""]
    if os_name == "asa":
        out += ["**Active 유닛에서만** 넣는다.", ""]
    return out + ["```", *device_lines(row), SAVE[os_name], "```", "", "확인: `" + VERIFY[os_name] + "`", "",
                  "되돌리기:", "", "```", *rollback_lines(row), "```", ""]


def render(rows: list[dict]) -> str:
    out = ["# 장비별 SNMP 설정",
           "",
           "> **초안 — 장비와 Telegraf에 적용하지 않았다.** `scripts/snmp_configs.py`가 `inventory.csv`로 이 파일과 "
           "`config/telegraf/telegraf.conf.candidate`를 만든다. 손으로 고치지 말고 inventory나 생성기를 고친 뒤 다시 실행한다.",
           "",
           f"SNMPv2c 읽기 전용, 서버 `{SERVER}`에서만 조회를 허용한다(ACL `NMS-SNMP`). **`{COMMUNITY}`는 서버 `.env`의 `SNMP_COMMUNITY` 값으로 "
           "바꿔 넣는다**(이 문서와 로그에는 값을 적지 않는다). Telegraf는 30초마다 sysUpTime·sysName과 인터페이스 표"
           "(ifName·상태·64/32비트 바이트·오류·폐기)를 읽고 `device` 태그를 inventory 이름으로 붙인다.",
           "",
           "## 적용 순서",
           "",
           "1. **CC1부터** 아래 블록을 넣는다(`<SNMP_COMMUNITY>` 바꿔서).",
           "2. 서버에서 Telegraf를 재시작하지 않고 후보만 시험한다(InfluxDB에 쓰지 않음):",
           "",
           "```bash",
           "cd /root/Network_NMS && set -a && . ./.env && set +a",
           "docker run --rm --network host -e SNMP_COMMUNITY -e INFLUX_TOKEN \\",
           "  -v $PWD/config/telegraf/telegraf.conf.candidate:/etc/telegraf/telegraf.conf:ro \\",
           "  telegraf:1.40.3 telegraf --test --config /etc/telegraf/telegraf.conf 2>&1 | grep -E 'device=|E!' | cut -c1-160 | head",
           "```",
           "",
           "3. 나머지 장비를 넣고 2를 다시 본다. 장비마다 `snmp_system,device=<이름>` 줄이 나오면 수집 가능.",
           "4. **서버 적용**(Telegraf 재시작, 사용자 승인 후): 백업 → `cat config/telegraf/telegraf.conf.candidate > config/telegraf/telegraf.conf` "
           "→ `docker compose restart telegraf` → `docker logs --since 2m network-nms-telegraf-1` 오류 확인. 되돌리기는 백업을 `cat`으로 덮고 다시 재시작.",
           "",
           "## 실기 확인 필요",
           "",
           "| 대상 | 줄 | 확인할 것 |",
           "|---|---|---|",
           "| NX-OS·access | 인밴드 Vlan255(default VRF, 2026-11-28)로 SNMP 응답 | 주소는 그대로라 Telegraf 설정은 바꾸지 않는다. Vlan255 SVI와 trunk(SYSLOG_CONFIGS.md 블록)가 먼저 들어가야 한다. 응답이 없으면 `show snmp | include packets`로 요청 수신 여부부터 본다 |",
           "| NX-OS | `use-ipv4acl` ACL 문법 | 거부되면 ACL 두 줄과 `use-ipv4acl` 줄을 빼고 community만 둔다 |",
           "| IOS WAN | 관리 포트 e2/3(글로벌, 2026-11-26)로 SNMP 응답 | 확인(2026-11-26 WAN1·WAN2 SNMP 수집) |",
           "| IOS | `ifName` 줄임 이름(Et0/0, Po11) | 토폴로지 이름과 같게 정규화되는지(INTEGRATION_CHECKLIST S-2) |",
           "| ASA | standby(.12) 조회 | Standby도 SNMP에 응답하는지 |",
           "",
           "## 요약",
           "",
           "| 장비 | 관리 IP | OS | Telegraf device 태그 |",
           "|---|---|---|---|"]
    out += [f"| {r['device']} | {r['source_ip']} | {OS_LABEL.get(r.get('os'), r.get('os'))} | `{r['device']}` |" for r in rows]
    out += ["", "## 장비별 설정", ""]
    for row in rows:
        out += device_section(row)
    return "\n".join(out).rstrip("\n") + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    rows = read_inventory(ROOT / "inventory.csv")
    outputs = {OUTPUT: render(rows), CANDIDATE: candidate(rows, TELEGRAF.read_text(encoding="utf-8"))}
    stale = [p.name for p, text in outputs.items() if not p.exists() or p.read_text(encoding="utf-8") != text]
    if args.check:
        print("up to date" if not stale else f"stale: {', '.join(stale)}: run python3 scripts/snmp_configs.py")
        return 1 if stale else 0
    for path, text in outputs.items():
        path.write_text(text, encoding="utf-8")
    print(f"wrote {OUTPUT.name}, {CANDIDATE.relative_to(ROOT)} ({len(rows)} devices)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
