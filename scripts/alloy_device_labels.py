#!/usr/bin/env python3
"""Generate the Alloy device / environment label rules (loki.relabel "network") from inventory.csv.

Writes a candidate file only (default config/alloy/config.alloy.candidate). It never edits the live
config/alloy/config.alloy and never restarts Alloy. Everything outside the `loki.relabel "network"` block
(the virtualization receiver owned by the virtualization part, writers, sources) is copied unchanged.

Inside that block, the generic rules (source_ip -> source_ip, source_ip -> device fallback, severity) are kept
and every IP-specific device/environment rule is replaced by one rule per inventory device
(source_kind=network rows with a source_ip; several IPs of one device become one alternation).
Procedure: INTEGRATION_CHECKLIST.md R-6.
"""

import argparse
import csv
import ipaddress
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIVE = ROOT / "config/alloy/config.alloy"
DEFAULT_OUTPUT = ROOT / "config/alloy/config.alloy.candidate"
BLOCK = 'loki.relabel "network"'
SOURCE_LABEL = "__syslog_message_sd_nms_32473_source_ip"
BEGIN = "  // BEGIN generated device labels (scripts/alloy_device_labels.py from inventory.csv; do not edit by hand)"
END = "  // END generated device labels"


def load_inventory(path: Path) -> list[dict]:
    """source_kind=network rows; a non-empty source_ip must be a valid IP address."""
    with path.open(newline="", encoding="utf-8") as stream:
        rows = [r for r in csv.DictReader(stream) if r.get("source_kind") == "network"]
    for row in rows:
        ip = row.get("source_ip", "").strip()
        if ip:
            ipaddress.ip_address(ip)  # ValueError for a bad address
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", row.get("device", "")):
            raise ValueError(f"unexpected device name {row.get('device')!r}")
    return rows


def find_block(text: str, header: str) -> tuple[int, int]:
    """(start, end) of `header { ... }` including the closing brace."""
    start = text.index(header)
    depth, i = 0, text.index("{", start)
    while i < len(text):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return start, i + 1
        i += 1
    raise ValueError(f"unbalanced block {header}")


def split_rules(body: str) -> list[tuple[str, str]]:
    """Body of the relabel block -> [("rule", text) | ("text", text)] in order."""
    parts, i = [], 0
    for match in re.finditer(r"^[ \t]*rule[ \t]*\{", body, re.M):
        if match.start() < i:
            continue
        depth, j = 0, body.index("{", match.start())
        while True:
            depth += {"{": 1, "}": -1}.get(body[j], 0)
            j += 1
            if depth == 0:
                break
        end = j + 1 if j < len(body) and body[j] == "\n" else j
        parts.append(("text", body[i:match.start()]))
        parts.append(("rule", body[match.start():end]))
        i = end
    parts.append(("text", body[i:]))
    return parts


def alloy_regex(ips: list[str]) -> str:
    """Alloy string literal content for an anchored alternation of IPs (dots escaped as \\\\.)."""
    return "|".join(ip.replace(".", "\\\\.") for ip in ips)


def rule(target: str, regex: str, replacement: str) -> str:
    return (f"  rule {{\n    source_labels = [\"{SOURCE_LABEL}\"]\n    regex = \"{regex}\"\n"
            f"    replacement = \"{replacement}\"\n    target_label = \"{target}\"\n  }}\n")


def generated_rules(rows: list[dict]) -> str:
    devices = {}
    for row in rows:
        ip = row.get("source_ip", "").strip()
        if ip:
            entry = devices.setdefault(row["device"], {"ips": [], "environment": row.get("environment", "")})
            entry["ips"].append(ip)
    out = [BEGIN + "\n"]
    for device, entry in devices.items():
        regex = alloy_regex(entry["ips"])
        out.append(rule("device", regex, device))
        if entry["environment"]:
            out.append(rule("environment", regex, entry["environment"]))
    out.append(END + "\n")
    return "".join(out)


def generate(config: str, rows: list[dict]) -> tuple[str, dict]:
    start, end = find_block(config, BLOCK)
    block = config[start:end]
    open_brace, close_brace = block.index("{") + 1, block.rindex("}")
    head, body, tail = block[:open_brace], block[open_brace:close_brace], block[close_brace:]
    body = re.sub(re.escape(BEGIN) + r".*?" + re.escape(END) + r"\n?", "", body, flags=re.S)
    kept, inserted = [], False
    for kind, text in split_rules(body):
        if kind == "text":
            kept.append(text)
            continue
        specific = re.search(r"^\s*regex\s*=", text, re.M) and re.search(r'target_label\s*=\s*"(device|environment)"', text)
        if specific:
            continue  # replaced by generated rules
        kept.append(text)
        if not inserted and re.search(r'target_label\s*=\s*"device"', text):
            kept.append(generated_rules(rows))  # after the source_ip -> device fallback, so these win
            inserted = True
    if not inserted:
        kept.insert(1, generated_rules(rows))
    new_block = head + "".join(kept) + tail
    report = {"devices": sorted({r["device"] for r in rows if r.get("source_ip", "").strip()}),
              "missing_ip": sorted({r["device"] for r in rows} - {r["device"] for r in rows if r.get("source_ip", "").strip()})}
    return config[:start] + new_block + config[end:], report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path, default=ROOT / "inventory.csv")
    parser.add_argument("--config", type=Path, default=LIVE, help="config to start from (read only)")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    if args.output.resolve() == LIVE.resolve() or args.output.resolve() == args.config.resolve():
        print("refused: write the candidate elsewhere; apply it with the R-6 procedure", file=sys.stderr)
        return 2
    candidate, report = generate(args.config.read_text(encoding="utf-8"), load_inventory(args.inventory))
    args.output.write_text(candidate, encoding="utf-8")
    print(f"candidate={args.output} devices={','.join(report['devices']) or '-'} "
          f"missing_ip={','.join(report['missing_ip']) or '-'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
