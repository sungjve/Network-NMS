#!/usr/bin/env python3
"""Make CHECKLIST.md, the one-page overview of every real-device check (2026-11-20).

Reads the item tables of INTEGRATION_CHECKLIST.md (R/F/E/T/S/N, B = Ansible scheduled jobs since 2026-12-06) and GRAFANA_CHECKLIST.md (G) and writes ID, 항목 and
상태 per section with counts. The detail documents stay the source: change an item or its status there, then run
  python3 scripts/checklist_summary.py          (rewrite CHECKLIST.md)
  python3 scripts/checklist_summary.py --check  (exit 1 when CHECKLIST.md is out of date; tests run this check)
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = [("INTEGRATION_CHECKLIST.md", "실장비 연동"), ("GRAFANA_CHECKLIST.md", "Grafana 대시보드")]
OUTPUT = ROOT / "CHECKLIST.md"
ORDER = [("R", "장비 등록·수신"), ("F", "로그 형식"), ("E", "EEM"), ("T", "토폴로지·연쇄 장애"), ("S", "SNMP"),
         ("N", "알림·AI"), ("G", "Grafana 대시보드")]


def cells(line: str) -> list[str]:
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def parse(path: Path) -> list[dict]:
    """[{"section": heading, "items": [{"id", "item", "status"}]}] in document order."""
    sections, current, header = [], None, None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            current, header = {"section": line[3:].strip(), "items": []}, None
            sections.append(current)
        elif line.startswith("| ID |"):
            header = cells(line)
        elif header and current is not None and re.match(r"\| [A-Z]-\d+ \|", line):
            row = dict(zip(header, cells(line)))
            current["items"].append({"id": row["ID"], "item": row["항목"], "status": row["상태"]})
        elif not line.startswith("|"):
            header = None
    return [s for s in sections if s["items"]]


def bucket(status: str) -> str:
    if status.startswith("미확인"):
        return "미확인"
    if status.startswith("수정 완료"):
        return "수정 완료"
    if status.startswith("확인"):
        return "확인"
    return "진행 중"


def render() -> str:
    docs = [(name, title, parse(ROOT / name)) for name, title in SOURCES]
    items = [i for _, _, sections in docs for s in sections for i in s["items"]]
    kinds = ["확인", "수정 완료", "진행 중", "미확인"]
    count = lambda rows, kind: sum(1 for i in rows if bucket(i["status"]) == kind)
    out = ["# 실장비 확인 전체 체크리스트",
           "",
           "실장비를 붙일 때 확인할 항목 전체를 한 장에 모은 요약이다. **이 파일은 `scripts/checklist_summary.py`가 세부 문서의 표로 "
           "만든다. 손으로 고치지 말고** 세부 문서에서 항목·상태를 고친 뒤 다시 실행한다. 확인 방법·기대 결과·고칠 파일은 세부 문서에 있다.",
           "",
           "| 세부 문서 | 내용 |",
           "|---|---|",
           "| [INTEGRATION_CHECKLIST.md](INTEGRATION_CHECKLIST.md) | 장비 등록·수신(R), 로그 형식(F), EEM(E), 토폴로지(T), SNMP(S), 알림·AI(N) |",
           "| [GRAFANA_CHECKLIST.md](GRAFANA_CHECKLIST.md) | Grafana 대시보드(G), No data 원인 표, 합성 환경 확인 절차 |",
           "| [docs/eem/pnet-checklist.md](docs/eem/pnet-checklist.md) | PNET에서 EEM 형식을 장비별로 확인하는 세부 절차(E-1에서 사용) |",
           "| [SYSLOG_CONFIGS.md](docs/device-configs/SYSLOG_CONFIGS.md) | 장비 14대별 Syslog·NTP 설정(관리 IP·VRF 기준, 초안, `scripts/syslog_configs.py`로 생성) |",
           "| [SNMP_CONFIGS.md](docs/device-configs/SNMP_CONFIGS.md) | 장비 14대별 SNMP 읽기 설정과 Telegraf 후보(`config/telegraf/telegraf.conf.candidate`, 초안, `scripts/snmp_configs.py`로 생성) |",
           "| [EEM_CONFIGS.md](docs/device-configs/EEM_CONFIGS.md) | 장비 14대별로 붙여 넣을 EEM 애플릿과 되돌리기 명령(초안, `scripts/eem_configs.py`로 생성) |",
           "",
           "**상태 표기:** 미확인 = 아직 장비로 확인 안 함 · 확인 = 장비로 확인했고 변경 불필요 · 수정 완료 = 확인 결과에 맞춰 고침 · "
           "진행 중 = 일부만 확인(합성 시험·운영 설치 등, 세부 문서의 상태 문구 참고)",
           "",
           "## 진행 현황",
           "",
           "| 구역 | 항목 수 | " + " | ".join(kinds) + " |",
           "|---|---|" + "---|" * len(kinds)]
    for letter, title in ORDER:
        rows = [i for i in items if i["id"].startswith(letter + "-")]
        if rows:
            out.append(f"| {letter} {title} | {len(rows)} | " + " | ".join(str(count(rows, k)) for k in kinds) + " |")
    out += [f"| **합계** | **{len(items)}** | " + " | ".join(f"**{count(items, k)}**" for k in kinds) + " |",
            "",
            "## 권장 순서",
            "",
            "1. **R 장비 등록·수신**: SYSLOG_CONFIGS.md로 장비 Syslog·NTP를 켜고 `scripts/syslog_sources.py`로 수신을 본 뒤 R-6(Alloy 장비 라벨)까지 끝낸다. 이름이 맞아야 뒤의 모든 확인이 된다.",
            "2. **F 로그 형식 → E EEM**: 장비마다 실제 로그·EEM 출력 형식을 확인한다(unverified_format 해소).",
            "3. **T 토폴로지**: 팀원 완성본 연결표를 반영하고 연쇄 장애 묶기를 확인한다.",
            "4. **S SNMP**: 장비별 Telegraf 수집과 `device` 태그를 맞춘다.",
            "5. **N 알림·AI**: 실제 사건 하나로 Discord 감지 → AI → 복구 흐름과 지연을 잰다.",
            "6. **G 대시보드**: `python3 scripts/verify_dashboards.py network`로 오류 0을 확인한 뒤 G 항목을 본다.",
            "",
            "## 전체 항목"]
    for name, title, sections in docs:
        for section in sections:
            out += ["", f"### {section['section']} — [{name}]({name})", "", "| ID | 항목 | 상태 |", "|---|---|---|"]
            out += [f"| {i['id']} | {i['item']} | {i['status']} |" for i in section["items"]]
    return "\n".join(out) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    text = render()
    current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.exists() else ""
    if args.check:
        print("up to date" if text == current else "stale: run python3 scripts/checklist_summary.py")
        return 0 if text == current else 1
    OUTPUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUTPUT.name} ({text.count(chr(10))} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
