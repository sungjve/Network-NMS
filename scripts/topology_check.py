#!/usr/bin/env python3
"""Check config/topology-links.csv for structural mistakes and print per-device link counts.

Interface names stay as written in the CSV; comparisons use incident_builder.normalize_interface.
This checks the file against itself and the inventory only. It does not prove the links exist
(rows stay verified=false until show-command evidence such as CDP neighbors is recorded).
"""

import argparse
import csv
import importlib.util
import sys
from collections import Counter, defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("incident_builder", Path(__file__).resolve().parent / "incident_builder.py")
_builder = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_builder)
normalize_interface = _builder.normalize_interface

FIELDS = ["a_device", "a_if", "b_device", "b_if", "bundle", "vpc_id", "link_role", "source", "verified", "note"]
EXTERNAL_DEVICES = {"ISP1", "ISP2", "NMS"}  # link peers only; never in inventory (NMS = this server, 2026-11-28)
UNKNOWN = "unknown"


def load_links(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != FIELDS:
            raise ValueError(f"unexpected columns: {reader.fieldnames}")
        return [dict(row, _line=line) for line, row in enumerate(reader, start=2)]


def inventory_devices(path: Path) -> set[str]:
    with path.open(newline="", encoding="utf-8") as stream:
        return {row["device"] for row in csv.DictReader(stream)
                if row["source_kind"] == "network" and row["environment"] != "test"}


port_key = _builder.topology_port_key  # same comparison key the incident builder uses


def endpoints(row: dict) -> tuple[tuple[str, str | None], tuple[str, str | None]]:
    return (row["a_device"], port_key(row["a_if"])), (row["b_device"], port_key(row["b_if"]))


def check(links: list[dict], devices: set[str], external: set[str] = EXTERNAL_DEVICES):
    errors, warnings = [], []

    def err(code, rows, detail):
        errors.append({"code": code, "lines": [r["_line"] for r in rows], "detail": detail})

    def warn(code, rows, detail):
        warnings.append({"code": code, "lines": [r["_line"] for r in rows], "detail": detail})

    # 1. Duplicate links and ports used by more than one link.
    seen_links, seen_ports = {}, {}
    for row in links:
        a, b = endpoints(row)
        if a[0] == b[0]:
            err("self_link", [row], f"{a[0]} links to itself")
        link_key = frozenset([a, b]) if a[1] and b[1] else (frozenset([a[0], b[0]]), row["link_role"])
        if link_key in seen_links:
            err("duplicate_link", [seen_links[link_key], row], f"{row['a_device']} {row['a_if']} <-> {row['b_device']} {row['b_if']}")
        seen_links.setdefault(link_key, row)
        for port in (a, b):
            if port[1] is None:
                continue
            if port in seen_ports and seen_ports[port] is not row:
                err("port_reused", [seen_ports[port], row], f"{port[0]} {port[1]} appears in two links")
            seen_ports.setdefault(port, row)
        if row["verified"] not in {"true", "false"}:
            err("bad_verified", [row], f"verified must be true/false, got {row['verified']!r}")

    # 2. Devices must be inventoried, except external link peers (ISP).
    used = set()
    for row in links:
        for device in (row["a_device"], row["b_device"]):
            used.add(device)
            if device not in devices and device not in external:
                err("device_not_in_inventory", [row], device)
    for device in sorted(devices - used):
        warnings.append({"code": "inventory_device_without_links", "lines": [], "detail": device})

    # 3. Bundles: one-sided / single-member / unknown member port.
    vpc_domains = {frozenset([r["a_device"], r["b_device"]]) for r in links if r["link_role"] == "vpc_peer_link"}
    groups = defaultdict(list)
    for row in links:
        bundle = row["bundle"].strip()
        if not bundle:
            continue
        if bundle.lower() == UNKNOWN:
            warn("bundle_number_unknown", [row], f"{row['a_device']}-{row['b_device']} bundle number not given")
        if None in (port_key(row["a_if"]), port_key(row["b_if"])):
            err("bundle_member_port_unknown", [row], f"{bundle} member has an unknown port")
        if row["vpc_id"]:
            groups[("vpc", bundle, row["vpc_id"])].append(row)
        else:
            groups[("bundle", bundle, frozenset([row["a_device"], row["b_device"]]))].append(row)
    by_name = defaultdict(set)
    for kind, bundle, scope in groups:
        if kind == "bundle":
            for device in scope:
                by_name[(device, bundle)].add(scope)
    for (device, bundle), scopes in by_name.items():
        if bundle.lower() != UNKNOWN and len(scopes) > 1:
            rows = [r for key, rs in groups.items() if key[0] == "bundle" and key[1] == bundle and key[2] in scopes for r in rs]
            err("bundle_one_sided", rows, f"{device} {bundle} members go to different peers")
    for (kind, bundle, scope), rows in groups.items():
        if bundle.lower() != UNKNOWN and len(rows) < 2:
            err("bundle_single_link", rows, f"{bundle} has only one member link")

    # 4. vPC: members must land evenly on both peers of each vPC domain they touch.
    for domain in vpc_domains:
        if not any(r["link_role"] == "vpc_peer_keepalive" and frozenset([r["a_device"], r["b_device"]]) == domain for r in links):
            err("vpc_keepalive_missing", [], f"no peer-keepalive row for {'/'.join(sorted(domain))}")
    member_of = {device: domain for domain in vpc_domains for device in domain}
    by_vpc = defaultdict(list)
    for row in links:
        if row["vpc_id"]:
            by_vpc[row["vpc_id"]].append(row)
    for vpc_id, rows in sorted(by_vpc.items()):
        if len({r["bundle"] for r in rows}) > 1:
            err("vpc_bundle_mismatch", rows, f"vPC {vpc_id} uses bundles {sorted({r['bundle'] for r in rows})}")
        counts = Counter()
        downstream = set()
        for row in rows:
            ends = [d for d in (row["a_device"], row["b_device"]) if d in member_of]
            if not ends:
                err("vpc_without_peer_domain", [row], f"vPC {vpc_id} link touches no vPC peer")
            counts.update(ends)
            downstream.update(d for d in (row["a_device"], row["b_device"]) if d not in member_of)
        if len(downstream) > 1:
            err("vpc_pair_mismatch", rows, f"vPC {vpc_id} has several downstream devices {sorted(downstream)}")
        for domain in {member_of[d] for d in counts}:
            peer_counts = {d: counts.get(d, 0) for d in domain}
            if 0 in peer_counts.values():
                err("vpc_pair_mismatch", rows, f"vPC {vpc_id} reaches only one peer: {peer_counts}")
            elif len(set(peer_counts.values())) > 1:
                err("vpc_member_count_mismatch", rows, f"vPC {vpc_id} uneven member links: {peer_counts}")
    return errors, warnings


def summary(links: list[dict]) -> dict[str, Counter]:
    table = defaultdict(Counter)
    for row in links:
        for device in (row["a_device"], row["b_device"]):
            table[device][row["link_role"]] += 1
    return table


def format_summary(table: dict[str, Counter], devices: set[str]) -> str:
    roles = sorted({role for counts in table.values() for role in counts})
    header = ["device", *roles, "physical_total"]
    lines = [" | ".join(header), " | ".join("---" for _ in header)]
    for device in sorted(table, key=lambda d: (d not in devices, d)):
        counts = table[device]
        physical = sum(n for role, n in counts.items() if role != "vpc_peer_keepalive")
        name = device if device in devices else f"{device} (external)"
        lines.append(" | ".join([name, *[str(counts.get(r, 0)) for r in roles], str(physical)]))
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--links", type=Path, default=ROOT / "config/topology-links.csv")
    parser.add_argument("--inventory", type=Path, default=ROOT / "config/inventory.synthetic.csv")
    args = parser.parse_args()
    links = load_links(args.links)
    devices = inventory_devices(args.inventory)
    errors, warnings = check(links, devices)
    print(f"links={len(links)} verified_true={sum(r['verified'] == 'true' for r in links)} "
          f"errors={len(errors)} warnings={len(warnings)}")
    for item in errors:
        print(f"ERROR {item['code']} lines={item['lines']} {item['detail']}")
    for item in warnings:
        print(f"WARN  {item['code']} lines={item['lines']} {item['detail']}")
    print()
    print(format_summary(summary(links), devices))
    print("(physical_total excludes vpc_peer_keepalive rows, whose ports are unknown)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
