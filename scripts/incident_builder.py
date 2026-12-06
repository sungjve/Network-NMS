#!/usr/bin/env python3
"""Build a conservative incident snapshot from known NX-OS syslog messages.

Classify records and project incident history from an append-only local ledger.
"""

import argparse
import csv
import fcntl
import gc
import hashlib
import importlib.util
import io
import json
import os
import sqlite3
import tempfile
import re
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path


STARTED = time.monotonic()  # run duration for the 5-second timer's slow-run warning
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = Path("/var/log/remote/network-events.jsonl")
DEFAULT_OUTPUT = ROOT / "data/incidents/incident-snapshot.jsonl"
SYSLOG = re.compile(r"%([A-Z0-9_]+)-([0-7])-([A-Z0-9_]+):\s*(.*)")
LINK_FAILURE = re.compile(r"Interface\s+(\S+)\s+is down\s*\(Link failure\)", re.I)
# 2026-11-27, real CC lines: a peer-side failure arrives as IF_DOWN_INITIALIZING / IF_DOWN_NONE, a member that loses LACP
# as ETH_PORT_CHANNEL-5-PORT_SUSPENDED ("Ethernet1/5: Ethernet1/5 is suspended"). Admin / config downs are not here.
NXOS_PEER_DOWN_CODES = {"IF_DOWN_INITIALIZING", "IF_DOWN_NONE"}
NXOS_DOWN_REASON = re.compile(r"Interface\s+(\S+)\s+is down\s*\(([^)]*)\)", re.I)
NXOS_SUSPENDED = re.compile(r"(?:\S+:\s+)?(\S+)\s+is suspended\b", re.I)
OSPF_ADJCHANGE = re.compile(r"Nbr\s+(\S+)\s+on\s+(\S+)\s+went\s+(\S+)", re.I)
OSPF_NBRSTATE = re.compile(r"Nbr\s+(\S+)\s+on\s+(\S+)\s+from\s+\S+\s+to\s+(\S+)", re.I)
BGP_ADJCHANGE = re.compile(r"neighbor\s+(\S+)\s+(Up|Down)\b", re.I)
STP_GUARD = re.compile(r"(?:Root|Loop) guard (?:unblocking|blocking) port\s+(\S+)\s+on\s+(\S+)", re.I)
INTERFACE_UP = re.compile(r"Interface\s+(\S+)\s+is up\b", re.I)
ETHERNET = re.compile(r"^(?:e|et|eth|ethernet)(\d+)/(\d+)$", re.I)
GIGABIT = re.compile(r"^(?:gi|gig|gigabitethernet)(\d+)/(\d+)$", re.I)
PORT_CHANNEL = re.compile(r"(?:Po|Port-channel)(\d+)$", re.I)
# ASA physical ports have one number (Ethernet0..7: ASA show run / SNMP ifName / 411001 logs, 2026-11-28 rebuild)
ASA_ETHERNET = re.compile(r"^ethernet(\d+)$", re.I)
SVI = re.compile(r"^(?:vl|vlan)(\d+)$", re.I)  # 2026-11-23: OSPF over SVI on the cores
# 2026-11-23: NX-OS "%ASCII-CFG-2-CONF_CONTROL: System ready" has a hyphen in the facility, which SYSLOG cannot read.
NXOS_SYSTEM_READY = re.compile(r"%(ASCII-CFG)-([0-7])-(CONF_CONTROL):\s*(System ready.*)", re.I)
# Device restart signals (all unverified_format until captured on PNET, INTEGRATION_CHECKLIST F-23): IOS restart and
# SNMP cold start, NX-OS config applied after boot / VDC online, ASA startup completed.
RESTART_SIGNALS = {("SYS", "RESTART"), ("SNMP", "COLDSTART"), ("ASCII-CFG", "CONF_CONTROL"), ("VDC_MGR", "VDC_ONLINE"),
                   ("ASA", "199002")}
RESTART_TEXT = {("SNMP", "COLDSTART"): re.compile(r"cold start", re.I), ("VDC_MGR", "VDC_ONLINE"): re.compile(r"come online", re.I),
                ("ASA", "199002"): re.compile(r"Startup completed", re.I)}
LEGACY_DIAG = re.compile(r"NMSDIAG ([0-9a-f]{20})")
DEVICE_REPEAT = re.compile(r"\s*\(message repeated (\d+) times?\)$")
DIAG_PART = re.compile(r"([1-9]\d*)/([1-9]\d*)")
# --- unverified_format: shapes below are NOT confirmed by PNET captures yet (see README) ---
# NX-OS alphanumeric fallbacks: "/" is sent as "x" (or "X") between digits and restored here.
DIAG_TRIGS = ("LINK", "PO", "OSPF", "BGP", "STP", "VPC", "HSRP", "MAC", "TEST")
DIAG_V1_SPACE = re.compile(r"NMSDIAGV1 ([A-Z0-9]+)(?: ([A-Za-z]+\d+(?:[xX]\d+)*))?")
DIAG_V1_COMPACT = re.compile(r"NMSDIAGV1(" + "|".join(DIAG_TRIGS) + r")([A-Z]+\d+(?:[xX]\d+)*)?")
# 2026-11-27 EEM v2 (user design, reviewed): one line "NMSDIAG v2 trig=T st=S [if=I] [key=value ...] test=0|1" from IOS,
# and NX-OS compact markers NMSDIAGV2<trig><state><target> (e.g. NMSDIAGV2LINKDOWNETH1x4, NMSDIAGV2HSRPGAIN, NMSDIAGV2HB).
DIAG_V2_TRIGS = ("LINK", "LACP", "ERRDIS", "STP", "MAC", "BGP", "HSRP", "VPC", "PO", "BOOT", "HB", "TEST")
DIAG_V2_STATES = ("DOWN", "UP", "SUSP", "GAIN", "LOSS", "FLAP", "GUARD", "OK", "PARSEFAIL", "KA", "PL")
DIAG_V2_COMPACT = re.compile(r"NMSDIAGV2(LINK|PO|HSRP|VPC|MAC|STP|HB|TEST)(DOWN|UP|GAIN|LOSS|KA|PL|FLAP)?"
                             r"([A-Z]+\d+(?:[xX]\d+)*)?")
DIAG_V2_TOKEN = re.compile(r"([a-z][a-z0-9]*)=(\S+)")
# Heartbeat (EEM v2, user decision 2026-11-27: every 10 min). Silent for HB_SILENCE after the last one = path lost.
HB_PERIOD = timedelta(minutes=10)
HB_SILENCE = timedelta(minutes=25)  # two missed beats + 5 min margin (proposal, INTEGRATION_CHECKLIST E-14)
# IOS link / line protocol and IOS EEM "action syslog" output (%HA_EM-<sev>-LOG: <applet>: <msg>).
IOS_LINK_UPDOWN = re.compile(r"Interface\s+(\S+?),\s+changed state to (down|up)", re.I)
IOS_LINEPROTO_UPDOWN = re.compile(r"Line protocol on Interface\s+(\S+?),\s+changed state to (down|up)", re.I)
HA_EM_APPLET = re.compile(r"([A-Za-z0-9_.-]+):\s+(NMSDIAG.*)")
# NX-OS vPC peer-link messages (e.g. "%VPC-2-VPC_SUSP_ALL_VPC: Peer-link going down, ...") and HSRP shapes.
# ASA interface line protocol and failover (codes from Cisco ASA syslog guide; shapes not captured from PNET).
ASA_LINE_PROTOCOL = re.compile(r"Line protocol on Interface\s+(\S+?),\s+changed state to (down|up)", re.I)
ASA_FAILOVER_CODES = {"104001": "switch_to_active", "104002": "switch_to_standby",
                      "103001": "mate_no_response", "105005": "failover_link_lost"}
VPC_PEER_LINK = re.compile(r"peer[- ]?link\b.*?\b(going down|down|up|restored)\b", re.I)
# --- end unverified_format ---
# 2026-11-21 detection gaps found on the lab (docs: INTEGRATION_CHECKLIST F-11~F-13).
# IOS LACP member suspended, real PNET line: "%EC-5-L3DONTBNDL2: Et0/2 suspended: LACP currently not enabled on the remote port."
IOS_EC_SUSPENDED = re.compile(r"(\S+)\s+suspended:\s*(.+?)\.?$", re.I)
# --- unverified_format (2026-11-21): shapes from Cisco message guides, not yet captured from PNET ---
IOS_EC_BUNDLE = re.compile(r"Interface\s+(\S+)\s+joined port-channel\s+(\S+)", re.I)
IOS_ERR_DISABLE = re.compile(r"(\S+)\s+error detected on\s+(\S+?),\s+putting\s+\S+\s+in err-disable state", re.I)
NXOS_ERR_DISABLED = re.compile(r"Interface\s+(\S+)\s+is down\s*\(Error disabled\.?\s*Reason:\s*([^)]*)\)", re.I)
VPC_KEEPALIVE = re.compile(r"domain\s+(\d+).*?keep-?alive\s+(?:receive|send)\s+(?:has\s+|is\s+)?(failed|successful|succeeded)", re.I)
# --- end unverified_format ---
# 2026-11-23 stage 1 detection: config work, duplex mismatch (real WAN1 line), device restart.
# Config warnings stay unclassified with their own reason: they repeat every minute (CDP duplex mismatch on WAN1/WAN2,
# 2026-11-21: about 3,000 lines a day) and an event each would bloat events.jsonl, while unclassified groups merge.
CONFIG_WARNING_CODES = {"CDP-4-DUPLEX_MISMATCH", "CDP-4-NATIVE_VLAN_MISMATCH"}
# 2026-11-25 VRF design: ASA ACL deny lines (access-group deny / ACE with log). Policy working as intended, not a fault:
# unclassified reason vrf_policy_log, counted per VRF zone pair in Grafana only (no incident, no IP analysis).
POLICY_LOG_CODES = {"ASA-4-106023", "ASA-6-106100", "ASA-5-106100", "ASA-4-106100", "ASA-3-106014"}  # 106014 seen 2026-11-26
# 2026-11-26 address conflicts (VRF record problems #6/#7: another team's device used the HSRP gateway MAC).
# ASA real lines: "%ASA-4-405001: Received ARP response collision from 192.168.213.5/5000.0b00.1b08 on interface DEV with
# existing ARP entry 192.168.213.5/0000.0c9f.f0d5" (also "ARP request collision"). IOS shape from the message guide
# (unverified_format): "%IP-4-DUPADDR: Duplicate address 192.168.1.1 on Vlan1, sourced by 0050.7966.6800".
ASA_ARP_COLLISION = re.compile(r"ARP (?:response|request) collision from ([\d.]+)/([0-9a-f.]+) on interface (\S+) "
                               r"with existing ARP entry [\d.]+/([0-9a-f.]+)", re.I)
IOS_DUPADDR = re.compile(r"Duplicate address ([\d.]+) on (\S+?),? sourced by ([0-9a-f.]+)", re.I)
HSRP_VMAC = re.compile(r"0000\.0c(?:07\.ac|9f\.f)", re.I)  # HSRPv1 0000.0c07.acXX, HSRPv2 0000.0c9f.fXXX
# ASA SLA route track (unverified_format): "%ASA-6-622001: Removing tracked route 0.0.0.0 0.0.0.0 172.31.201.1, distance 1,
# table default, on interface outside_a". Removing = the tracked ISP path is gone (traffic moved to the backup route).
ASA_ROUTE_TRACK = re.compile(r"(Removing|Adding) tracked route\s+(\S+\s+\S+)\s+(\S+?),.*?on interface\s+(\S+)", re.I)
INTERFACE_NAMED = re.compile(r"Interface\s+(\S+?)[,\s]", re.I)
# Config work signals seen on PNET 2026-11-17~21 (NX-OS VSHD/CREATED/CFG_CHANGE/ADMIN_DOWN, IOS CONFIG_I/admin down, ASA 111008/111010).
CONFIG_SIGNALS = {("VSHD", "VSHD_SYSLOG_CONFIG_I"), ("ETH_PORT_CHANNEL", "CREATED"), ("ETHPORT", "IF_DOWN_CFG_CHANGE"),
                  ("ETHPORT", "IF_DOWN_ADMIN_DOWN"), ("SYS", "CONFIG_I"), ("ASA", "111008"), ("ASA", "111010")}
# --- unverified_format (2026-11-23 stage 2): MAC flapping shapes from Cisco message guides ---
# IOS: "%SW_MATM-4-MACFLAP_NOTIF: Host 0050.7966.6800 in vlan 10 is flapping between port Et0/1 and port Et0/2"
IOS_MACFLAP = re.compile(r"Host\s+(\S+)\s+in vlan\s+(\d+)\s+is flapping between port\s+(\S+)\s+and port\s+(\S+)", re.I)
# NX-OS: "%L2FM-4-L2FM_MAC_MOVE: Mac 0050.7966.6800 in vlan 10 has moved from Eth1/4 to Eth1/5" (and MAC_MOVE2 variants)
NXOS_MACMOVE = re.compile(r"Mac\s+(\S+)\s+in vlan\s+(\d+)\s+has moved\s+(?:from|between)\s+(\S+)\s+(?:to|and)\s+(\S+)", re.I)
# Point events have no recovery message: they close after this long without a new event of the same incident.
# 2026-11-23: a device_restart not absorbed by a device-failure candidate becomes its own point incident.
# 2026-11-26: address_conflict (ARP collision / duplicate address) has no recovery message either.
POINT_KINDS = {"asa_failover", "mac_flapping", "device_restart", "address_conflict", "eem_test",
               "change_verification"}  # 2026-12-06: change check results (change_verify.py), closed after the quiet period
POINT_QUIET = timedelta(minutes=15)  # proposal (INTEGRATION_CHECKLIST F-20)
CONFIG_BEFORE, CONFIG_AFTER = timedelta(seconds=300), timedelta(seconds=120)  # proposal; incident time - before ~ + after
RESTART_BEFORE, RESTART_AFTER = timedelta(seconds=60), timedelta(minutes=30)   # a reload logs on the way back up
# 2026-11-23 (WAN2 reload): right after boot a device reports its unconnected ports down (IOL "notconnect"). Its own link /
# Port-channel downs from restart -60 s to +5 min join a standalone restart incident instead of making incidents. Proposal (F-27).
BOOT_PORT_BEFORE, BOOT_PORT_AFTER = timedelta(seconds=60), timedelta(minutes=5)
PORT_MEMBER = re.compile(r"(\S+):\s+(\S+)\s+is (up|down)\b", re.I)
HSRP = re.compile(r"Interface\s+(\S+).*?\bGrp\s+(\d+)\s+state changed from (\S+) to (\S+)(.*)", re.I)
# IOS HSRP, seen on WAN2 2026-11-23: "%HSRP-5-STATECHANGE: Vlan201 Grp 201 state Speak -> Standby" (no reason field)
IOS_HSRP = re.compile(r"(\S+)\s+Grp\s+(\d+)\s+state\s+(\S+)\s+->\s+(\S+)", re.I)
OSPF_PROCESS = re.compile(r"\bProcess\s+([^, ]+)", re.I)
VRF = re.compile(r"\bvrf[ :=]+[\x27\x22]?([\w.-]+)", re.I)
WINDOW = timedelta(seconds=120)
LINK_KINDS = {"interface_link_failure", "port_channel_down"}
# NMSDIAG v1 trig -> incident kinds it may attach to (docs/stage1-eem-correlation.md 2.2).
# OSPF also matches a link incident that absorbed OSPF evidence. TEST has no kind (path test only).
# 2026-11-23 stage 2: HSRP, VPC (peer-link and keep-alive) and MAC (flapping) attach to their kinds.
DIAG_TRIG_KINDS = {
    "LINK": {"interface_link_failure"},
    "PO": {"port_channel_down"},
    "OSPF": {"ospf_neighbor_down"},
    "BGP": {"bgp_neighbor_down"},
    "STP": {"stp_rootguard_block", "stp_loopguard_block"},
    "HSRP": {"hsrp_role_change"},
    "VPC": {"vpc_peer_link_down", "vpc_keepalive_down"},
    "MAC": {"mac_flapping"},
    # EEM v2 (2026-11-27)
    "LACP": {"interface_link_failure"},
    "ERRDIS": {"interface_link_failure"},
    "BOOT": {"device_restart"},
}
DIAG_WINDOW = (timedelta(seconds=-5), timedelta(seconds=60))  # proposal; tune after PNET timing
DIAG_DUPLICATE = timedelta(seconds=10)
EEM_MODES = {"full", "marker", "none"}
DIAG_FORMATS = {"v1", "v1_space", "v1_compact", "v2", "v2_compact"}
# Topology chain grouping (config/topology-links.csv). Thresholds are tunables, not topology data.
TOPOLOGY_FIELDS = ("a_device", "a_if", "b_device", "b_if", "bundle", "vpc_id", "link_role", "source", "verified", "note")
DEVICE_CANDIDATE_MIN_LINKS = 3       # at least this many of the device's links down together
DEVICE_CANDIDATE_MIN_FRACTION = 0.5  # and at least this share of its links with known ports
DEVICE_CANDIDATE_MIN_NEIGHBORS = 2   # reported toward at least this many different neighbor devices
# SNMP evidence (InfluxDB measurement snmp_interface, Telegraf IF-MIB names). Error/discard counters are
# not collected in production yet; when absent they are reported as "missing", never as 0.
SNMP_FIELDS = ("ifAdminStatus", "ifOperStatus", "ifHCInOctets", "ifHCOutOctets",
               "ifInErrors", "ifOutErrors", "ifInDiscards", "ifOutDiscards")
ERROR_FIELDS = ("ifInErrors", "ifOutErrors", "ifInDiscards", "ifOutDiscards")
INT64_MAX = 2**63 - 1  # Telegraf clamps out-of-range counters here (seen on PNET n9k-1 since 2026-11-17)
# A nonzero counter increment that is an exact multiple of 2^32 means only the high word moves (PNET n9k-1
# NX-OS virtual, 2026-11-19). Real counters do that with probability ~2^-32 per poll: the field is untrusted.
HIGH_WORD = 2**32
SNMP_WINDOW = timedelta(seconds=300)
SNMP_AFTER = timedelta(seconds=120)
SNMP_POLL = timedelta(seconds=30)
PRODUCTION_SNMP_BUCKETS = {"network-snmp", "network-flow"}
# Evidence for a window is final this long after t0 + after (2 polls + Telegraf flush, with margin); then cached.
SNMP_CACHE_GRACE = timedelta(seconds=90)


def normalize_interface(value: str) -> str | None:
    """Eth1/1 = Ethernet1/1, e0/0 = Ethernet0/0, Gi0/2 = GigabitEthernet0/2, Po11 = port-channel11; None if unknown."""
    value = value.strip().rstrip(",:;.")
    if channel := PORT_CHANNEL.fullmatch(value):
        return f"port-channel{channel[1]}"
    if match := ETHERNET.fullmatch(value):
        return f"Ethernet{match[1]}/{match[2]}"
    if match := SVI.fullmatch(value):
        return f"Vlan{match[1]}"
    if match := ASA_ETHERNET.fullmatch(value):
        return f"Ethernet{match[1]}"
    match = GIGABIT.fullmatch(value)
    return f"GigabitEthernet{match[1]}/{match[2]}" if match else None


canonical_interface = normalize_interface

# Per-device interface name aliases (config/interface-aliases.csv, 2026-11-21). ASA reports nameif ("outside_a",
# "FO") in SNMP ifName while the topology uses ports (Gi0/0). Loaded by main(); empty means no aliases.
INTERFACE_ALIASES: dict[str, dict[str, tuple[str, str]]] = {}


def load_interface_aliases(path: Path) -> dict[str, dict[str, tuple[str, str]]]:
    """device -> {alias.casefold(): (alias as written, canonical interface)}. A missing file gives no aliases."""
    out = {}
    if not path.exists():
        return out
    with path.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            device, alias, interface = (row.get(k, "").strip() for k in ("device", "alias", "interface"))
            if device and alias and interface:
                out.setdefault(device, {})[alias.casefold()] = (alias, normalize_interface(interface) or interface)
    return out


# VRF zones (config/vrf-zones.csv, 2026-11-25): VLAN -> zone, ASA nameif (casefold) -> zone. Loaded by main().
VRF_ZONES: dict = {"vlans": {}, "nameifs": {}}
# Earlier source IP -> device mappings (config/inventory-history.csv, 2026-11-28 re-addressing): source IP ->
# [(valid_until UTC, device), ...] ascending. A record received before valid_until is named by that row instead of
# the current inventory, so re-using an address for another device does not rename past logs.
INVENTORY_HISTORY: dict[str, list[tuple[datetime, str]]] = {}


def load_vrf_zones(path: Path) -> dict:
    out = {"vlans": {}, "nameifs": {}}
    if not path.exists():
        return out
    with path.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            zone = (row.get("zone") or "").strip()
            if not zone:
                continue
            for vlan in (row.get("user_vlans") or "").split(";") + [row.get("transit_vlan") or ""]:
                if vlan.strip().isdigit():
                    out["vlans"][int(vlan)] = zone
            for nameif in (row.get("asa_nameif") or "").split(";"):
                if nameif.strip():
                    out["nameifs"][nameif.strip().casefold()] = zone
    return out


def vlan_zone(interface: str | None) -> str | None:
    match = re.fullmatch(r"Vlan(\d+)", interface or "", re.I)
    return VRF_ZONES["vlans"].get(int(match[1])) if match else None


def alias_interface(device: str, value: str) -> str | None:
    found = INTERFACE_ALIASES.get(device, {}).get(value.strip().rstrip(",:;.").casefold())
    return found[1] if found else None


def snmp_ifname(device: str, value: str) -> str | None:
    """SNMP ifName -> the interface name the topology and events use (alias first, then normal forms)."""
    return alias_interface(device, value) or normalize_interface(value)


def interface_pattern(name: str) -> str:
    """Regex (RE2 and Python) for raw ifName values that normalize_interface() maps to `name`.

    Used to narrow InfluxDB queries (IOS reports short names such as Et0/0, Gi0/1, Po11); results are still
    filtered with normalize_interface(), so the pattern only has to be no narrower than the normalization.
    """
    if match := re.fullmatch(r"port-channel(\d+)", name):
        core = f"(?i:po|port-channel){match[1]}"
    elif match := re.fullmatch(r"Ethernet(\d+)/(\d+)", name):
        core = f"(?i:e|et|eth|ethernet){match[1]}/{match[2]}"
    elif match := re.fullmatch(r"GigabitEthernet(\d+)/(\d+)", name):
        core = f"(?i:gi|gig|gigabitethernet){match[1]}/{match[2]}"
    elif match := re.fullmatch(r"Vlan(\d+)", name):
        core = f"(?i:vl|vlan){match[1]}"
    else:
        core = re.escape(name)
    return rf"^\s*{core}[,:;.]*\s*$"  # normalize_interface strips spaces and trailing ",:;."


def parse_nmsdiag(message: str) -> dict | None:
    """Parse `NMSDIAG <hex20>` (legacy) or `NMSDIAG v1 trig=T [if=I] [part=k/n] [out=...]`."""
    text = message.strip()
    repeat = DEVICE_REPEAT.search(text)
    if repeat:
        text = text[:repeat.start()]
    parsed = {"diag_format": None, "related_event_id": None, "trig": None, "diag_if": None,
              "part": None, "out": None, "device_repeat_note": int(repeat[1]) if repeat else None}
    if legacy := LEGACY_DIAG.fullmatch(text):
        return {**parsed, "diag_format": "hex20", "related_event_id": legacy[1]}
    if v2 := DIAG_V2_COMPACT.fullmatch(text):
        raw_if = re.sub(r"(?<=\d)[xX](?=\d)", "/", v2[3]) if v2[3] else None
        return {**parsed, "diag_format": "v2_compact", "trig": v2[1], "st": v2[2], "test": False, "diag_values": {},
                "diag_if": (normalize_interface(raw_if) or raw_if) if raw_if else None}
    if text.startswith("NMSDIAG v2 "):
        return parse_nmsdiag_v2(text[len("NMSDIAG v2 "):], parsed)
    alnum = DIAG_V1_SPACE.fullmatch(text) or DIAG_V1_COMPACT.fullmatch(text)
    if alnum:
        raw_if = re.sub(r"(?<=\d)[xX](?=\d)", "/", alnum[2]) if alnum[2] else None
        return {**parsed, "diag_format": "v1_space" if " " in text else "v1_compact", "trig": alnum[1],
                "diag_if": (normalize_interface(raw_if) or raw_if) if raw_if else None}
    if not text.startswith("NMSDIAG v1 "):
        return None
    rest, fields = text[len("NMSDIAG v1 "):].lstrip(" "), {}
    while rest:
        if rest.startswith("out="):
            parsed["out"] = rest[len("out="):] or None
            break
        token, _, rest = rest.partition(" ")
        rest = rest.lstrip(" ")
        key, eq, value = token.partition("=")
        if key not in {"trig", "if", "part"} or not eq or not value or key in fields:
            return None
        fields[key] = value
    if not re.fullmatch(r"[A-Z0-9]+", fields.get("trig", "")):
        return None
    if "part" in fields:
        part = DIAG_PART.fullmatch(fields["part"])
        if not part or int(part[1]) > int(part[2]):
            return None
    raw_if = fields.get("if")
    return {**parsed, "diag_format": "v1", "trig": fields["trig"], "part": fields.get("part"),
            "diag_if": (normalize_interface(raw_if) or raw_if) if raw_if else None}


def parse_nmsdiag_v2(rest: str, parsed: dict) -> dict | None:
    """key=value tokens (no spaces in values). trig and st are required; unknown keys are kept in diag_values."""
    values = {}
    for token in rest.split():
        match = DIAG_V2_TOKEN.fullmatch(token)
        if not match or match[1] in values:
            return None
        values[match[1]] = match[2]
    trig, state = values.pop("trig", ""), values.pop("st", "")
    if not re.fullmatch(r"[A-Z0-9]+", trig) or not re.fullmatch(r"[A-Z]+", state):
        return None
    raw_if = values.pop("if", None)
    test = values.pop("test", "0") == "1"
    return {**parsed, "diag_format": "v2", "trig": trig, "st": state, "test": test, "diag_values": values,
            "diag_if": (normalize_interface(raw_if) or raw_if) if raw_if else None}


def event_time(item: dict) -> datetime:
    text = item.get("device_time_text", "")
    if isinstance(text, str) and text:
        try:
            return datetime.strptime(text, "%Y %b %d %H:%M:%S UTC").replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.fromisoformat(item["received_at"]).astimezone(timezone.utc)


def inventory(path: Path) -> dict[str, str]:
    """Source IP -> device. Rows without a management IP yet are skipped."""
    with path.open(newline="", encoding="utf-8") as stream:
        return {row["source_ip"].strip(): row["device"] for row in csv.DictReader(stream)
                if row["source_kind"] == "network" and row["environment"] != "test" and row["source_ip"].strip()}


def load_inventory_history(path: Path) -> dict[str, list[tuple[datetime, str]]]:
    """config/inventory-history.csv: source_ip, device, valid_until (ISO 8601 with offset), note. Missing file = none."""
    if not path.exists():
        return {}
    out: dict[str, list[tuple[datetime, str]]] = {}
    with path.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            ip, device, until = (row.get(k, "").strip() for k in ("source_ip", "device", "valid_until"))
            if not (ip and device and until):
                continue
            stamp = datetime.fromisoformat(until)
            if stamp.tzinfo is None:
                raise ValueError(f"inventory history valid_until needs an offset: {until}")
            out.setdefault(ip, []).append((stamp.astimezone(timezone.utc), device))
    return {ip: sorted(rows) for ip, rows in out.items()}


def devices_at(item: dict, devices: dict[str, str]) -> dict[str, str]:
    """The source IP -> device map that was true when this record was received (INVENTORY_HISTORY, else current)."""
    rows = INVENTORY_HISTORY.get(item.get("source_ip", ""))
    if not rows or not item.get("received_at"):
        return devices
    received = datetime.fromisoformat(item["received_at"]).astimezone(timezone.utc)
    for until, device in rows:
        if received < until:
            return {**devices, item["source_ip"]: device}
    return devices


def historic_source_ip(event: dict) -> dict:
    """SNMP-derived events carry the device's current IP; before a re-addressing give them the IP it had then."""
    stamp = event.get("received_at")
    if not stamp:
        return event
    received = datetime.fromisoformat(stamp).astimezone(timezone.utc)
    matches = [(until, ip) for ip, rows in INVENTORY_HISTORY.items() for until, device in rows
               if device == event.get("device") and received < until]
    return {**event, "source_ip": min(matches)[1]} if matches else event


def device_values(path: Path, column: str, allowed: set[str]) -> dict[str, str]:
    """Device -> per-device inventory value. Missing column or blank value = unknown."""
    values = {}
    with path.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            if row["source_kind"] != "network" or row["environment"] == "test":
                continue
            value = (row.get(column) or "").strip()
            if value and value not in allowed:
                raise ValueError(f"invalid {column}: {row}")
            if value and values.setdefault(row["device"], value) != value:
                raise ValueError(f"conflicting {column} for {row['device']}")
    return values


def eem_modes(path: Path) -> dict[str, str]:
    """Device -> eem_mode (full / marker / none)."""
    return device_values(path, "eem_mode", EEM_MODES)


def diag_formats(path: Path) -> dict[str, str]:
    """Device -> NMSDIAG format its applets are expected to send (v1 / v1_space / v1_compact)."""
    return device_values(path, "diag_format", DIAG_FORMATS)


class SnmpUnavailable(Exception):
    """The SNMP source could not be read (InfluxDB down, file missing, bad response)."""


def snmp_point(device, ifname, field, value, stamp) -> dict:
    return {"device": device, "ifName": ifname, "field": field, "value": value, "time": stamp}


def parse_line_protocol(text: str) -> list[dict]:
    """Minimal InfluxDB line protocol reader for snmp_interface points (no escaped spaces/commas)."""
    points = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        head, fields, stamp = line.rsplit(" ", 2)
        measurement, *tags = head.split(",")
        if measurement != "snmp_interface":
            continue
        tags = dict(tag.split("=", 1) for tag in tags)
        ns = int(stamp)
        when = datetime.fromtimestamp(ns // 10**9, timezone.utc) + timedelta(microseconds=(ns % 10**9) // 1000)
        for field in fields.split(","):
            key, value = field.split("=", 1)
            value = int(value[:-1]) if value.endswith("i") else float(value)
            points.append(snmp_point(tags.get("device"), tags.get("ifName"), key, value, when))
    return points


class SnmpFileSource:
    """Line-protocol file (simulator output). Lets tests and offline runs use the same evidence code."""

    def __init__(self, path: Path):
        self.path, self.label, self._points = path, f"file:{path.name}", None

    def query(self, device: str, start: datetime, stop: datetime, ifnames=None) -> list[dict]:
        if self._points is None:
            try:
                self._points = parse_line_protocol(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                raise SnmpUnavailable(f"cannot read {self.path.name}: {error}") from error
        wanted = set(ifnames or ())
        return [p for p in self._points if p["device"] == device and start <= p["time"] <= stop
                and (not wanted or snmp_ifname(device, p["ifName"] or "") in wanted)]


class SnmpInfluxSource:
    """InfluxDB 2.x Flux query for one device and time window. The token is never logged."""

    def __init__(self, url: str, org: str, bucket: str, token: str, tags: dict | None = None, timeout: float = 5):
        """`tags`: extra tag equality filters, e.g. {"sim_run": "<run>.<scenario>"} for the shared synthetic bucket."""
        for key in tags or {}:
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                raise ValueError(f"invalid tag key {key!r}")
        self.url, self.org, self.bucket, self.token, self.timeout = url.rstrip("/"), org, bucket, token, timeout
        self.tags = dict(tags or {})
        self.label = f"influx:{bucket}"

    def flux(self, device: str, start: datetime, stop: datetime, ifnames=None) -> str:
        """One predicate (measurement, device, interfaces, fields) so InfluxDB can push it down to storage.

        2026-11-19: the earlier contains() field filter could not be pushed down and read every interface of
        the device (n9k-1: about 520 ms per query; this form about 20 ms).
        """
        stamp = lambda t: t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        fields = " or ".join(f"r._field == {json.dumps(field)}" for field in SNMP_FIELDS)
        narrow = ""
        if ifnames:
            aliases = [rf"^\s*(?i:{re.escape(alias)})\s*$" for alias, target in INTERFACE_ALIASES.get(device, {}).values()
                       if target in set(ifnames)]
            patterns = [interface_pattern(name).replace("/", "\\/") for name in sorted(set(ifnames))] + sorted(aliases)
            narrow = " and (" + " or ".join(f"r.ifName =~ /{pattern}/" for pattern in patterns) + ")"
        return (f"from(bucket: {json.dumps(self.bucket)})\n"
                f"  |> range(start: {stamp(start)}, stop: {stamp(stop + timedelta(seconds=1))})\n"
                f"  |> filter(fn: (r) => r._measurement == \"snmp_interface\" and r.device == {json.dumps(device)}"
                f"{narrow} and ({fields}))\n"
                + "".join(f"  |> filter(fn: (r) => r.{key} == {json.dumps(value)})\n" for key, value in self.tags.items())
                + f"  |> keep(columns: [\"_time\", \"_field\", \"_value\", \"device\", \"ifName\"])")

    def query(self, device: str, start: datetime, stop: datetime, ifnames=None) -> list[dict]:
        import urllib.error
        import urllib.parse
        import urllib.request
        body = json.dumps({"query": self.flux(device, start, stop, ifnames), "dialect": {"annotations": []}}).encode()
        request = urllib.request.Request(
            f"{self.url}/api/v2/query?org={urllib.parse.quote(self.org)}", data=body, method="POST",
            headers={"Authorization": f"Token {self.token}", "Content-Type": "application/json", "Accept": "application/csv"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                text = response.read().decode("utf-8")
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise SnmpUnavailable(f"influx query failed: {getattr(error, 'reason', error)}") from error
        points = []
        try:
            for block in text.replace("\r\n", "\n").strip().split("\n\n"):
                for row in csv.DictReader(io.StringIO(block)):
                    if not row.get("_time") or row["_time"] == "_time":
                        continue
                    raw = row["_value"]
                    value = int(raw) if raw.lstrip("-").isdigit() else float(raw)
                    points.append(snmp_point(row.get("device"), row.get("ifName"), row["_field"], value,
                                             datetime.fromisoformat(row["_time"].replace("Z", "+00:00"))))
        except (KeyError, ValueError) as error:
            raise SnmpUnavailable(f"unexpected influx response: {error}") from error
        return points


def interface_evidence(points: list[dict], t0: datetime, role: str, window: timedelta, after: timedelta,
                       poll: timedelta) -> dict:
    """State change, average bps before/after and error/discard increase for one interface."""
    lo, hi = t0 - window, t0 + after
    series = {}
    for point in points:
        series.setdefault(point["field"], []).append((point["time"], point["value"]))
    for values in series.values():
        values.sort(key=lambda pair: pair[0])
    if not any(lo <= t <= hi for values in series.values() for t, _ in values):
        return {"status": "missing"}
    evidence, flags = {"status": "ok"}, {"counter_reset": False, "counter_invalid": False}
    suspect = set()
    oper = [(t, v) for t, v in series.get("ifOperStatus", []) if lo <= t <= hi]
    before = [pair for pair in oper if pair[0] < t0]
    later = [pair for pair in oper if pair[0] >= t0]
    evidence["oper_before"] = before[-1][1] if before else None
    evidence["oper_after"] = later[-1][1] if later else None
    change = next((t for t, v in oper if v != 1), None)
    evidence["state_change_at"] = change.isoformat().replace("+00:00", "Z") if change else None
    evidence["state_change_lag_sec"] = round((change - t0).total_seconds(), 3) if change else None
    if role == "target":
        if not oper:
            verdict = "missing"
        elif change is not None:
            lag = change - t0
            verdict = ("consistent" if -poll <= lag <= poll + timedelta(seconds=5)
                       else "consistent_delayed" if lag > timedelta(0) else "snmp_down_earlier")
        elif later and later[-1][0] - t0 >= 2 * poll:
            verdict = "snmp_still_up"
        else:
            verdict = "snmp_not_yet_updated"
        evidence["syslog_vs_snmp"] = verdict
    reference = oper or next(iter(series.values()))
    evidence["gaps"] = [[a.isoformat().replace("+00:00", "Z"), b.isoformat().replace("+00:00", "Z")]
                        for (a, _), (b, _) in zip(reference, reference[1:]) if b - a > poll * 2.5]
    evidence["samples"] = len(oper)
    evidence["after_window_complete"] = bool(oper) and oper[-1][0] >= hi - poll * 1.5

    def deltas(field):
        values = [(t, v) for t, v in series.get(field, []) if lo - poll * 3 <= t <= hi]
        out = []
        for (t1, v1), (t2, v2) in zip(values, values[1:]):
            if v1 >= INT64_MAX or v2 >= INT64_MAX:
                flags["counter_invalid"] = True
            elif v2 < v1:
                flags["counter_reset"] = True
            elif timedelta(0) < t2 - t1 <= poll * 2.5:
                if v2 != v1 and (v2 - v1) % HIGH_WORD == 0:
                    suspect.add(field)
                out.append((t1, t2, v2 - v1))
        return [] if field in suspect else out

    def average_bps(field, start, stop):
        rates = [delta * 8 / (b - a).total_seconds() for a, b, delta in deltas(field) if a >= start and b <= stop]
        return round(sum(rates) / len(rates), 1) if rates else None

    bps = {"in_before": average_bps("ifHCInOctets", lo, t0), "in_after": average_bps("ifHCInOctets", t0, hi),
           "out_before": average_bps("ifHCOutOctets", lo, t0), "out_after": average_bps("ifHCOutOctets", t0, hi)}
    evidence["bps"] = bps
    total = lambda a, b: None if a is None or b is None else a + b
    old, new = total(bps["in_before"], bps["out_before"]), total(bps["in_after"], bps["out_after"])
    if old is None or new is None:
        evidence["traffic_change"], evidence["traffic_change_pct"] = None, None
    else:
        pct = round((new - old) / old * 100, 1) + 0.0 if old else None  # + 0.0 avoids "-0.0"
        evidence["traffic_change_pct"] = pct
        evidence["traffic_change"] = ("idle" if not old and not new else "stopped" if old and not new
                                      else "started" if not old else "maintained" if abs(pct) <= 10
                                      else "increased" if pct > 0 else "decreased")
    evidence["errors"] = {}
    for field in ERROR_FIELDS:
        total_increase = sum(d for a, b, d in deltas(field) if a >= lo) if series.get(field) else "missing"
        evidence["errors"][field] = "counter_suspect" if field in suspect else total_increase
    evidence.update(flags)
    evidence["counter_suspect"] = bool(suspect)
    evidence["counter_suspect_fields"] = sorted(suspect)
    if not oper or None in bps.values() or evidence["gaps"] or flags["counter_invalid"] or suspect:
        evidence["status"] = "partial"
    return evidence


def snmp_interfaces(incident: dict, topology: dict | None) -> list[tuple[str, str, str, datetime]]:
    """(device, ifName, role, t0): link targets, members of a Po target, and the Po of a member target."""
    picked, seen = [], set()

    def pick(device, ifname, role, t0):
        if (device, ifname) not in seen:
            seen.add((device, ifname))
            picked.append((device, ifname, role, t0))
    targets = [(t["device"], t["interface"], datetime.fromisoformat(t["first_at"].replace("Z", "+00:00")))
               for t in incident["targets"] if t["kind"] in LINK_KINDS and t["interface"]]
    for device, ifname, t0 in targets:
        pick(device, ifname, "target", t0)
    for device, ifname, t0 in targets if topology else []:
        if PORT_CHANNEL.fullmatch(ifname):
            for group in topology["po_index"].get((device, ifname), [])[:1]:
                for link in topology["groups"][group]["links"]:
                    for end in topology["links"][link]["ends"]:
                        if end[0] == device:
                            pick(device, end[1], "member", t0)
        elif (link := topology["ports"].get((device, ifname))) is not None:
            group = topology["links"][link]["group"]
            if group is not None:
                pick(device, topology["groups"][group]["po"], "bundle", t0)
    return picked


class SnmpCache:
    """Final SNMP evidence rows, kept in the state SQLite and never queried again (2026-11-19).

    A row is stored only after t0 + after + SNMP_CACHE_GRACE (the window can no longer change) and only when
    the source answered; "unavailable" is never cached. The key does not use the incident id (ids can move).
    """

    def __init__(self, db):
        self.db, self.stored = db, 0
        db.execute("CREATE TABLE IF NOT EXISTS snmp_evidence_cache ("
                   "cache_key TEXT PRIMARY KEY, evidence TEXT NOT NULL, stored_at TEXT NOT NULL)")

    def get(self, key: str) -> dict | None:
        row = self.db.execute("SELECT evidence FROM snmp_evidence_cache WHERE cache_key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, key: str, row: dict, now: datetime) -> None:
        self.stored += self.db.execute("INSERT OR IGNORE INTO snmp_evidence_cache VALUES (?, ?, ?)",
                                       (key, json.dumps(row, ensure_ascii=False), now.isoformat())).rowcount


def snmp_cache_key(source, window, after, poll, device, ifname, role, t0) -> str:
    return json.dumps([source.label, sorted(getattr(source, "tags", {}).items()), window.total_seconds(),
                       after.total_seconds(), poll.total_seconds(), device, ifname, role, t0.isoformat()])


def attach_snmp(incidents: list[dict], topology: dict | None, snmp: dict) -> int:
    """Add incident["snmp_evidence"]. Source failures mark evidence unavailable; incidents are kept.

    snmp: {"source", optional "window"/"after"/"poll", optional "cache" (SnmpCache) and "now" (wall clock)}.
    Cached rows are reused as they were stored; only the remaining interfaces are queried.
    """
    source, cache, now = snmp["source"], snmp.get("cache"), snmp.get("now")
    window, after, poll = snmp.get("window", SNMP_WINDOW), snmp.get("after", SNMP_AFTER), snmp.get("poll", SNMP_POLL)
    broken, unavailable = None, 0
    for incident in incidents:
        wanted = snmp_interfaces(incident, topology)
        if not wanted:
            continue
        header = {"source": source.label, "window_sec": window.total_seconds(), "after_sec": after.total_seconds(),
                  "poll_sec": poll.total_seconds()}
        keys = [snmp_cache_key(source, window, after, poll, *item) for item in wanted]
        rows = [cache.get(key) if cache is not None else None for key in keys]
        todo = [i for i, row in enumerate(rows) if row is None]
        if todo:
            if broken is None:
                try:
                    points_by_device = {}
                    for device in dict.fromkeys(wanted[i][0] for i in todo):
                        items = [wanted[i] for i in todo if wanted[i][0] == device]
                        times = [t0 for *_, t0 in items]
                        points_by_device[device] = source.query(device, min(times) - window - poll * 3,
                                                                max(times) + after, [ifname for _, ifname, _, _ in items])
                except SnmpUnavailable as error:
                    broken = str(error)
            if broken is not None:
                incident["snmp_evidence"] = {**header, "status": "unavailable", "error": broken}
                unavailable += 1
                continue
            for i in todo:
                device, ifname, role, t0 = wanted[i]
                points = [p for p in points_by_device[device] if snmp_ifname(device, p["ifName"] or "") == ifname]
                rows[i] = {"device": device, "ifName": ifname, "role": role,
                           **interface_evidence(points, t0, role, window, after, poll)}
                if cache is not None and now is not None and now >= t0 + after + SNMP_CACHE_GRACE:
                    cache.put(keys[i], rows[i], now)
        statuses = {row["status"] for row in rows}
        incident["snmp_evidence"] = {**header, "status": statuses.pop() if len(statuses) == 1 else "partial",
                                     "interfaces": rows}
    return unavailable


def influx_token(name: str = "INFLUX_TOKEN") -> str | None:
    """Token from the environment, else from the project .env (0600). Never printed."""
    if os.environ.get(name):
        return os.environ[name]
    try:
        for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
            if line.startswith(f"{name}="):
                return line.split("=", 1)[1].strip()
    except OSError:
        return None
    return None


def topology_port_key(interface: str) -> str | None:
    """Comparison key for a topology port name (kept raw in the CSV); None when unknown."""
    value = interface.strip()
    if not value or value.lower() == "unknown":
        return None
    return normalize_interface(value) or value.casefold()


def build_topology(rows) -> dict:
    """Index topology rows. Nothing here depends on specific device, port or bundle names."""
    links, ports, groups, group_ids = [], {}, [], {}
    device_links, po_index, peer_groups = {}, {}, {}
    for row in rows:
        missing = [field for field in TOPOLOGY_FIELDS if field not in row]
        if missing:
            raise ValueError(f"topology row missing {missing}: {row}")
        a = (row["a_device"].strip(), topology_port_key(row["a_if"]))
        b = (row["b_device"].strip(), topology_port_key(row["b_if"]))
        bundle, vpc_id, role = row["bundle"].strip(), row["vpc_id"].strip(), row["link_role"].strip()
        index, group = len(links), None
        if bundle and bundle.lower() != "unknown" and a[1] and b[1]:
            key = ("vpc", bundle, vpc_id) if vpc_id else ("bundle", bundle, frozenset((a[0], b[0])))
            if key not in group_ids:
                group_ids[key] = len(groups)
                groups.append({"bundle": bundle, "vpc_id": vpc_id or None, "link_role": role, "links": [],
                               "devices": set(), "po": normalize_interface(bundle) or bundle.casefold()})
            group = group_ids[key]
            groups[group]["links"].append(index)
            groups[group]["devices"].update((a[0], b[0]))
        links.append({"row": {f: row[f].strip() for f in TOPOLOGY_FIELDS if f not in {"verified", "note"}},
                      "ends": (a, b), "verified": row["verified"].strip().lower() == "true", "group": group})
        for end in (a, b):
            if end[1] is None:
                continue
            if end in ports:
                raise ValueError(f"topology port used by two links: {end}")
            ports[end] = index
        if a[1] and b[1]:
            device_links.setdefault(a[0], []).append(index)
            device_links.setdefault(b[0], []).append(index)
    for number, group in enumerate(groups):
        for device in sorted(group["devices"]):
            po_index.setdefault((device, group["po"]), []).append(number)
            if group["link_role"] == "vpc_peer_link":
                peer_groups.setdefault(device, []).append(number)
    return {"links": links, "ports": ports, "groups": groups, "device_links": device_links,
            "po_index": po_index, "peer_groups": peer_groups}


def load_topology(path: Path) -> dict:
    with path.open(newline="", encoding="utf-8") as stream:
        return build_topology(list(csv.DictReader(stream)))


def restart_signal(facility: str, code: str, message: str) -> bool:
    if (facility, code) not in RESTART_SIGNALS:
        return False
    pattern = RESTART_TEXT.get((facility, code))
    return pattern is None or bool(pattern.search(message))


def diag_event(diag: dict) -> tuple[str, str, str | None, str]:
    """(kind, state, interface, scope) of an NMSDIAG line. v2 heartbeats are their own observation (the builder turns
    silence into an incident); a v2 lab-simulation line (test=1) is an "EEM 모의 시험" incident (Discord only, no AI)."""
    interface = diag.pop("diag_if")
    if diag.get("trig") == "HB" and diag["diag_format"] in {"v2", "v2_compact"}:
        return "heartbeat", "observation", interface, "heartbeat"
    if diag.get("test"):
        return "eem_test", "active", interface, f"test:{diag['trig']}:{interface or '-'}"
    return "eem_diagnostic", "observation", interface, diag["related_event_id"] or diag["trig"]


def classify(item: dict, devices: dict[str, str]) -> dict | None:
    source_ip = item.get("source_ip", "")
    if source_ip not in devices:
        return None
    match = SYSLOG.search(item.get("raw", "")) or NXOS_SYSTEM_READY.search(item.get("raw", ""))
    if not match:
        return None
    facility, severity, code, message = match.groups()
    facility = facility.upper()
    context = {}
    kind = interface = neighbor = scope = state = None
    if facility == "ETHPORT" and code == "IF_DOWN_LINK_FAILURE":
        link = LINK_FAILURE.search(message)
        if link:
            interface = canonical_interface(link[1])
            kind = "interface_link_failure"
            state = "active"
            scope = interface
    elif facility == "ETHPORT" and code in NXOS_PEER_DOWN_CODES and (down := NXOS_DOWN_REASON.search(message)):
        # Ethernet ports only: the port-channel itself is covered by IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN
        interface = canonical_interface(down[1])
        if interface and ETHERNET.fullmatch(interface):
            kind, state, scope = "interface_link_failure", "active", interface
            context["down_reason"] = down[2].strip()
        else:
            interface = None
    elif facility == "ETH_PORT_CHANNEL" and code == "PORT_SUSPENDED" and (susp := NXOS_SUSPENDED.search(message)):
        # NX-OS twin of IOS EC-5-L3DONTBNDL2: the physical link stays up, recovery is the member's IF_UP
        if (interface := canonical_interface(susp[1])) and ETHERNET.fullmatch(interface):
            kind, state, scope = "interface_link_failure", "active", interface
            context["bundle_suspended"] = "suspended (LACP)"
        else:
            interface = None
    elif facility == "ETHPORT" and code == "IF_DOWN_ERROR_DISABLED" and (err := NXOS_ERR_DISABLED.search(message)):
        # unverified_format: NX-OS err-disable (BPDU guard etc.). Recovery is the usual IF_UP.
        if interface := canonical_interface(err[1]):
            kind, state, scope = "interface_link_failure", "active", interface
            context.update(err_disabled=err[2].strip() or "unknown", unverified_format=True)
    elif facility == "ETHPORT" and code == "IF_DOWN_PORT_CHANNEL_MEMBERS_DOWN":
        channel = re.match(r"Interface\s+(\S+)\s+is down\s*\(No operational members\)", message, re.I)
        if channel:
            interface = canonical_interface(channel[1])
            if interface and PORT_CHANNEL.fullmatch(interface):
                kind, state, scope = "port_channel_down", "active", interface
                context["port_channel"] = interface
    elif facility == "ETHPORT" and code == "IF_UP":
        up = INTERFACE_UP.search(message)
        if up:
            interface = canonical_interface(up[1])
            kind, state, scope = "interface_link_failure", "recovered", interface
            if interface and PORT_CHANNEL.fullmatch(interface):
                kind = "port_channel_down"
                context["port_channel"] = interface
    elif facility == "ETH_PORT_CHANNEL" and code in {"PORT_DOWN", "PORT_UP"}:
        member = PORT_MEMBER.match(message)
        if member:
            channel, interface = map(canonical_interface, member.groups()[:2])
            if channel and PORT_CHANNEL.fullmatch(channel) and interface and ETHERNET.fullmatch(interface):
                kind, state, scope = "port_channel_member", "observation", f"{channel}:{interface}"
                context.update(port_channel=channel, observed_state=member[3].lower())
    elif facility == "HSRP_ENGINE" and code == "GRPSTATECHANGE":
        role = HSRP.match(message)
        if role:
            # unverified_format: NX-OS HSRP shape assumed. Losing Active, or taking Active without
            # preempt (peer failure suspected), is an incident; preempt and other moves are observations.
            previous, observed, reason = role[3], role[4], role[5].strip()
            lost = previous.lower() == "active" and observed.lower() != "active"
            takeover = observed.lower() == "active" and "preempt" not in reason.lower()
            kind, scope = "hsrp_role_change", f"{role[1]}:{role[2]}"
            state = "active" if lost or takeover else "observation"
            interface = canonical_interface(role[1]) or role[1]
            context.update(group=role[2], previous_state=previous, observed_state=observed,
                           reason=reason or None, unverified_format=True)
            if zone := vlan_zone(interface):
                context["vrf_zone"] = zone
    elif facility == "HSRP" and code == "STATECHANGE" and (role := IOS_HSRP.match(message.strip())):
        # IOS (WAN Vlan201/202, the ASA outside gateways). No preempt reason in the message, so only losing Active is
        # an incident; taking Active is an observation (it is also what a preempt after recovery looks like).
        previous, observed = role[3], role[4]
        interface = canonical_interface(role[1]) or role[1]
        kind, scope = "hsrp_role_change", f"{role[1]}:{role[2]}"
        state = "active" if previous.lower() == "active" and observed.lower() != "active" else "observation"
        context.update(group=role[2], previous_state=previous, observed_state=observed, reason=None)
        if zone := vlan_zone(interface):
            context["vrf_zone"] = zone
    elif facility == "ASA" and code in {"411001", "411002"} and (
            line := ASA_LINE_PROTOCOL.fullmatch(message.strip())) and (
            interface := canonical_interface(line[1]) or alias_interface(devices[source_ip], line[1])):
        # unverified_format: ASA line protocol up/down. Admin up/down (411003/411004) is not classified.
        kind = "port_channel_down" if PORT_CHANNEL.fullmatch(interface) else "interface_link_failure"
        state, scope = ("active" if line[2].lower() == "down" else "recovered"), interface
        context["unverified_format"] = True
    elif facility == "ASA" and code == "622001" and (track := ASA_ROUTE_TRACK.search(message)):
        # unverified_format: SLA-tracked route removed (ISP1 path lost, outside_b route takes over) / added back.
        nameif = track[4].rstrip(",.")
        interface = alias_interface(devices[source_ip], nameif) or canonical_interface(nameif) or nameif
        kind, scope = "wan_path_switch", f"track:{track[2]}"
        state = "active" if track[1].lower() == "removing" else "recovered"
        context.update(tracked_route=track[2], next_hop=track[3], nameif=nameif, unverified_format=True)
        if zone := VRF_ZONES["nameifs"].get(nameif.casefold()):
            context["vrf_zone"] = zone
    elif facility == "ASA" and code == "405001" and (arp := ASA_ARP_COLLISION.search(message)):
        # Two MACs answer for one IP on an ASA interface. One incident per device and address (point event).
        nameif = arp[3]
        kind, state, scope = "address_conflict", "active", f"ip:{arp[1]}"
        interface = alias_interface(devices[source_ip], nameif)
        context.update(conflict_ip=arp[1], new_mac=arp[2].lower(), old_mac=arp[4].lower(), nameif=nameif,
                       hsrp_virtual_mac=bool(HSRP_VMAC.match(arp[2]) or HSRP_VMAC.match(arp[4])))
        if zone := VRF_ZONES["nameifs"].get(nameif.casefold()):
            context["vrf_zone"] = zone
    elif facility == "IP" and code == "DUPADDR" and (dup := IOS_DUPADDR.search(message)):
        interface = canonical_interface(dup[2]) or dup[2]
        kind, state, scope = "address_conflict", "active", f"ip:{dup[1]}"
        context.update(conflict_ip=dup[1], new_mac=dup[3].lower(), old_mac=None,
                       hsrp_virtual_mac=bool(HSRP_VMAC.match(dup[3])), unverified_format=True)
        if zone := vlan_zone(interface):
            context["vrf_zone"] = zone
    elif facility == "ASA" and code in ASA_FAILOVER_CODES:
        # unverified_format: failover role switch / lost mate. Point events: no recovery message is assumed.
        kind, state, scope = "asa_failover", "active", "failover"
        context.update(failover_event=ASA_FAILOVER_CODES[code], unverified_format=True)
    elif facility == "VPC" and (keepalive := VPC_KEEPALIVE.search(message)):
        # unverified_format: e.g. "%VPC-2-PEER_KEEP_ALIVE_RECV_FAIL: In domain 10, VPC peer keep-alive receive has failed".
        # Keep-alive loss alone does not stop traffic, but a peer-link failure on top of it causes split-brain.
        kind, scope = "vpc_keepalive_down", f"vpc-keepalive:{keepalive[1]}"
        state = "active" if keepalive[2].lower() == "failed" else "recovered"
        context.update(vpc_domain=keepalive[1], vpc_message=True, unverified_format=True)
    elif facility == "VPC" and (peer := VPC_PEER_LINK.search(message)):
        # unverified_format: vPC message codes/shapes not yet captured from PNET.
        kind, scope = "vpc_peer_link_down", "vpc-peer-link"
        state = "recovered" if peer[1].lower() in {"up", "restored"} else "active"
        context.update(vpc_message=True, unverified_format=True)
    elif facility == "EEM_ACTION" and code == "NOTIF" and (diag := parse_nmsdiag(message)):
        kind, state, interface, scope = diag_event(diag)
        context.update(diag)
    elif (facility == "HA_EM" and code == "LOG" and (applet := HA_EM_APPLET.fullmatch(message.strip()))
          and (diag := parse_nmsdiag(applet[2]))):
        # unverified_format: IOS EEM syslog shape assumed, not yet seen from PNET.
        kind, state, interface, scope = diag_event(diag)
        context.update(diag, eem_applet=applet[1], unverified_format=True)
    elif facility in {"LINK", "LINEPROTO"} and code == "UPDOWN":
        # unverified_format: IOS shapes assumed. LINEPROTO also fires on admin shutdown, so it only
        # supports an existing link incident and never creates one.
        ios_link = (IOS_LINK_UPDOWN if facility == "LINK" else IOS_LINEPROTO_UPDOWN).fullmatch(message.strip())
        if ios_link and (interface := canonical_interface(ios_link[1])):
            kind = "port_channel_down" if PORT_CHANNEL.fullmatch(interface) else "interface_link_failure"
            scope = interface
            if facility == "LINK":
                state = "active" if ios_link[2].lower() == "down" else "recovered"
            else:
                state = "supporting"
                context["line_protocol"] = ios_link[2].lower()
            if kind == "port_channel_down":
                context["port_channel"] = interface
            context["unverified_format"] = True
    elif facility == "EC" and code in {"L3DONTBNDL1", "L3DONTBNDL2"} and (ec := IOS_EC_SUSPENDED.match(message.strip())):
        # IOS bundle member suspended (L3DONTBNDL2 = LACP, L1 = PAgP): the physical link stays up, so LINK-3-UPDOWN
        # never comes; this is the only failure signal. Seen on PNET 2026-11-21 (1F1 Et0/1~0/3, all uplinks lost).
        if interface := canonical_interface(ec[1]):
            kind, state, scope = "interface_link_failure", "active", interface
            context["bundle_suspended"] = ec[2].strip()
            if code == "L3DONTBNDL1":
                context["unverified_format"] = True
    elif facility == "EC" and code == "BUNDLE" and (joined := IOS_EC_BUNDLE.search(message)):
        # unverified_format: member joined the bundle again = recovery of a suspended member.
        if interface := canonical_interface(joined[1]):
            kind, state, scope = "interface_link_failure", "recovered", interface
            context.update(port_channel=canonical_interface(joined[2]) or joined[2], unverified_format=True)
    elif facility == "PM" and code == "ERR_DISABLE" and (err := IOS_ERR_DISABLE.search(message)):
        # unverified_format: IOS err-disable. Recovery is LINK-3-UPDOWN up (errdisable recovery or shut/no shut).
        if interface := canonical_interface(err[2]):
            kind, state, scope = "interface_link_failure", "active", interface
            context.update(err_disabled=err[1], unverified_format=True)
    elif facility == "OSPF" and code in {"ADJCHANGE", "NBRSTATE"}:
        # NX-OS ADJCHANGE "went DOWN"; IOS ADJCHANGE and NBRSTATE "from FULL to DOWN" (IOS shape unverified_format)
        ospf = (OSPF_ADJCHANGE.search(message) or OSPF_NBRSTATE.search(message)) if code == "ADJCHANGE" else OSPF_NBRSTATE.search(message)
        if ospf and ospf[3].rstrip(",.;").upper() in {"DOWN", "UP", "FULL"}:
            neighbor, interface = ospf[1].rstrip(",.;"), canonical_interface(ospf[2])
            kind, state = "ospf_neighbor_down", "active" if ospf[3].rstrip(",.;").upper() == "DOWN" else "recovered"
            scope = f"{interface}:{neighbor}" if interface else None
            if process := OSPF_PROCESS.search(message):
                context["process"] = process[1]
            if code == "ADJCHANGE" and not OSPF_ADJCHANGE.search(message):
                context["unverified_format"] = True  # IOS ADJCHANGE shape (2026-11-23), not yet captured
    elif facility == "BGP" and code == "ADJCHANGE":
        bgp = BGP_ADJCHANGE.search(message)
        if bgp:
            neighbor = bgp[1].rstrip(",.;")
            kind, state, scope = "bgp_neighbor_down", "active" if bgp[2].upper() == "DOWN" else "recovered", neighbor
    elif facility in {"STP", "SPANTREE"} and code in {"ROOTGUARD_BLOCK", "ROOTGUARD_UNBLOCK", "LOOPGUARD_BLOCK", "LOOPGUARD_UNBLOCK"}:
        guard = STP_GUARD.search(message)
        if guard:
            interface = canonical_interface(guard[1])
            scope = f"{guard[2].rstrip(',.;')}:{interface}" if interface else None
            kind = "stp_rootguard_block" if code.startswith("ROOTGUARD") else "stp_loopguard_block"
            state = "recovered" if code.endswith("UNBLOCK") else "active"
            if facility == "SPANTREE":
                context["unverified_format"] = True  # IOS facility name (2026-11-23), not yet captured
    elif facility == "PLATFORM" and code in {"MEMORY_ALERT", "MEMORY_ALERT_RECOVERED"}:
        if message.startswith("Memory Status Alert"):
            kind, scope = "system_memory_alert", "memory"
            state = "recovered" if code.endswith("RECOVERED") else "active"
    elif (facility, code) in CONFIG_SIGNALS or (facility == "LINK" and code == "CHANGED" and "administratively down" in message):
        # Observation only: marks config work near an incident (Po created, admin shutdown, config mode exit).
        kind, state, scope = "config_change", "observation", "config"
        named = INTERFACE_NAMED.search(message + " ")
        interface = canonical_interface(named[1]) if named else None
    elif (facility == "SW_MATM" and code == "MACFLAP_NOTIF" and (flap := IOS_MACFLAP.search(message))) or (
            facility == "L2FM" and code.startswith("L2FM_MAC_MOVE") and (flap := NXOS_MACMOVE.search(message))):
        # unverified_format: L2 loop sign. One incident per device and VLAN (a loop moves many MACs).
        ports = sorted({canonical_interface(p.rstrip(",.")) or p.rstrip(",.") for p in (flap[3], flap[4])})
        kind, state, scope = "mac_flapping", "active", f"Vlan{flap[2]}"
        context.update(mac=flap[1], vlan=flap[2], flap_ports=ports, unverified_format=True)
    elif restart_signal(facility, code, message):
        # unverified_format: IOS "%SYS-5-RESTART: System restarted --" and the other RESTART_SIGNALS. Device restart
        # evidence for device-failure candidates (observation; SNMP sysUpTime resets give the same event).
        kind, state, scope = "device_restart", "observation", "restart"
        context["unverified_format"] = True
    if facility in {"OSPF", "BGP"} and (vrf := VRF.search(message)):
        context["vrf"] = vrf[1]
    if not kind or not scope:
        return None
    stamp = event_time(item)
    basis = f"{source_ip}\0{item.get('received_at', '')}\0{item.get('raw', '')}"
    return {
        "event_id": item.get("_record_id") or hashlib.sha256(basis.encode()).hexdigest()[:20],
        "message_code": f"{facility}-{severity}-{code}",
        **context,
        "kind": kind,
        "device": devices[source_ip],
        "source_ip": source_ip,
        "interface": interface,
        "neighbor": neighbor,
        "scope": scope,
        "state": state,
        "severity": int(severity),
        "time": stamp.isoformat().replace("+00:00", "Z"),
        "received_at": item.get("received_at"),
        "device_time_text": item.get("device_time_text"),
        "raw": item["raw"],
        "source_ref": item.get("_source_ref"),
        "processed_at": item.get("_processed_at"),
        "_datetime": stamp,
    }


def neighbor_inventory(path: Path) -> dict:
    mapping = {}
    if path.exists():
        with path.open(newline="", encoding="utf-8") as stream:
            for row in csv.DictReader(stream):
                key = (row["device"], canonical_interface(row["interface"]))
                if key[1] is None or not row["vrf"] or not row["neighbor"]:
                    raise ValueError(f"invalid neighbor mapping: {row}")
                mapping.setdefault(key, []).append(row)
    return mapping


def ospf_mapping(event: dict, mapping: dict) -> list[dict]:
    rows = mapping.get((event["device"], event["interface"]), [])
    return [
        row for row in rows
        if row["neighbor"] == event["neighbor"]
        and event.get("vrf", row["vrf"]) == row["vrf"]
        and event.get("process", row["process"]) == row["process"]
    ]


def ospf_relation(event: dict, mapping: dict) -> str | None:
    if len(ospf_mapping(event, mapping)) == 1:
        return "inventory_neighbor_device_interface_vrf"
    if (event["device"], event["interface"]) not in mapping and not event.get("vrf"):
        return "explicit_device_interface_vrf_unspecified"
    return None


def first_seen(incident: dict) -> datetime:
    return min(e["_datetime"] for e in incident["evidence"] if e["kind"] != "eem_diagnostic")


def last_seen(incident: dict) -> datetime:
    return max(e["_datetime"] for e in incident["evidence"] if e["kind"] != "eem_diagnostic")


def diag_compatible(incident: dict, event: dict) -> bool:
    """A target of the incident on the diagnostic's device (and interface, if given) fits the trig."""
    trig, has_ospf = event["trig"], any(e["kind"] == "ospf_neighbor_down" for e in incident["evidence"])
    for observations in incident["_targets"].values():
        target = observations[0]
        if target["device"] != event["device"]:
            continue
        if event["interface"] is not None and target["interface"] != event["interface"]:
            continue
        if target["kind"] in DIAG_TRIG_KINDS[trig] or (trig == "OSPF" and target["kind"] in LINK_KINDS and has_ospf):
            return True
    return False


def has_device(incident: dict, device: str) -> bool:
    return any(observations[0]["device"] == device for observations in incident["_targets"].values())


def correlate_diagnostics(ordered, incidents: dict, event_owners: dict, attach,
                          formats: dict | None = None) -> list[dict]:
    """Attach EEM diagnostics as evidence only; never create incidents or change status."""
    rows, kept = [], {}
    # Per-device candidate lists in dict order and cached first_seen (diagnostic evidence does not move it).
    by_device, first = {}, {}
    for incident in incidents.values():
        for device in dict.fromkeys(observations[0]["device"] for observations in incident["_targets"].values()):
            by_device.setdefault(device, []).append(incident)

    def seen(incident):
        if id(incident) not in first:
            first[id(incident)] = first_seen(incident)
        return first[id(incident)]

    for _, event in ordered:
        if event["kind"] != "eem_diagnostic":
            continue
        expected_format = (formats or {}).get(event["device"])
        mismatch = (None if expected_format is None or event["diag_format"] == "hex20"
                    else event["diag_format"] != expected_format)
        row = {
            "event_id": event["event_id"], "device": event["device"], "time": event["time"],
            "diag_format": event["diag_format"], "expected_format": expected_format, "format_mismatch": mismatch,
            "unverified_format": event.get("unverified_format", False),
            "trig": event["trig"], "if": event["interface"],
            **({"st": event["st"], "values": event.get("diag_values") or None} if event.get("st") else {}),  # v2 only
            "part": event["part"], "related_event_id": event["related_event_id"],
            "disposition": "orphan", "reason": None, "incident_id": None, "delay_sec": None,
            "candidate_incident_ids": [], "duplicate_of": None,
            "raw": event["raw"], "source_ref": event["source_ref"],
        }
        rows.append(row)
        key = (event["device"], event["trig"], event["interface"], event["part"], event["related_event_id"])
        previous = kept.get(key)
        if previous and event["_datetime"] - previous["_datetime"] <= DIAG_DUPLICATE:
            event["duplicate_of"] = previous["event_id"]
            row.update(disposition="duplicate", duplicate_of=previous["event_id"])
            continue
        kept[key] = event

        def link(incident, association, basis):
            delay = round((event["_datetime"] - seen(incident)).total_seconds(), 3)
            attach(incident, {**event, "association_basis": {**basis, "delay_sec": delay}}, association)
            incident.setdefault("_diag_items", []).append({
                "event_id": event["event_id"], "trig": event["trig"], "if": event["interface"],
                "part": event["part"], "delay_sec": delay, "association": association, "out": event["out"],
                "format": event["diag_format"], **({"st": event["st"]} if event.get("st") else {}),
                **({"values": event["diag_values"]} if event.get("diag_values") else {}),
            })
            row.update(disposition="attached", incident_id=incident["incident_id"], delay_sec=delay)

        if event["diag_format"] == "hex20":
            incident = event_owners.get(event["related_event_id"])
            if incident and has_device(incident, event["device"]):
                link(incident, "explicit_eem_event_reference",
                     {"device": event["device"], "related_event_id": event["related_event_id"]})
            else:
                row["reason"] = "no_incident"
            continue
        if event["trig"] not in DIAG_TRIG_KINDS:
            row["reason"] = "unsupported_trig"
            continue
        matching = [incident for incident in by_device.get(event["device"], []) if diag_compatible(incident, event)]
        if event.get("st") == "UP":  # v2 recovery diagnostic: from detection to 60 s after the incident's last event
            in_window = [incident for incident in matching
                         if seen(incident) + DIAG_WINDOW[0] <= event["_datetime"] <= last_seen(incident) + DIAG_WINDOW[1]]
        else:
            in_window = [incident for incident in matching
                         if DIAG_WINDOW[0] <= event["_datetime"] - seen(incident) <= DIAG_WINDOW[1]]
        if len(in_window) == 1:
            link(in_window[0], "eem_auto_match", {
                "device": event["device"], "trig": event["trig"], "if": event["interface"],
                "if_matched": event["interface"] is not None,
                "window_sec": [DIAG_WINDOW[0].total_seconds(), DIAG_WINDOW[1].total_seconds()],
            })
        elif in_window:
            row.update(reason="ambiguous", candidate_incident_ids=[i["incident_id"] for i in in_window])
            for incident in in_window:
                incident.setdefault("_diag_candidates", []).append(event["event_id"])
        else:
            row["reason"] = "out_of_window" if matching else "no_incident"
    return rows


def diagnostics_summary(items: list[dict], mode: str | None, first: datetime, as_of: datetime | None) -> dict:
    expected = mode in {"full", "marker"}
    if items:
        parts = {}
        for item in items:
            if item["part"]:
                k, n = map(int, item["part"].split("/"))
                parts.setdefault((item["trig"], item["if"], n), set()).add(k)
        if any(seen != set(range(1, n + 1)) for (_, _, n), seen in parts.items()):
            status = "truncated"
        else:
            status = "marker_only" if all(item["out"] is None for item in items) else "received"
    elif not expected:
        status = "not_supported"
    elif as_of is not None and as_of <= first + DIAG_WINDOW[1]:
        status = "pending"
    else:
        status = "missing"
    return {"expected": expected, "eem_mode": mode, "status": status, "items": items}


def topology_touch(incident: dict, topology: dict) -> tuple[set, set]:
    """Topology links and bundle groups an incident's targets (and vPC messages) refer to."""
    links, groups = set(), set()
    for observations in incident["_targets"].values():
        target = observations[0]
        if target["kind"] in LINK_KINDS and target["interface"]:
            port = (target["device"], target["interface"])
            if (link := topology["ports"].get(port)) is not None:
                links.add(link)
                if topology["links"][link]["group"] is not None:
                    groups.add(topology["links"][link]["group"])
            if len(found := topology["po_index"].get(port, [])) == 1:
                groups.add(found[0])
        elif target.get("vpc_message") and len(found := topology["peer_groups"].get(target["device"], [])) == 1:
            groups.add(found[0])
    return links, groups


def link_label(topology: dict, link: int) -> str:
    row = topology["links"][link]["row"]
    return f"{row['a_device']} {row['a_if']} <-> {row['b_device']} {row['b_if']}"


def correlate_topology(incidents: dict, topology: dict, event_owners: dict) -> None:
    """Merge incidents that share a topology link, a bundle, or a device-failure candidate (in WINDOW)."""
    nodes = [incident for incident in incidents.values()]
    touch = {incident["incident_id"]: topology_touch(incident, topology) for incident in nodes}
    nodes = [incident for incident in nodes if any(touch[incident["incident_id"]])]
    first = {incident["incident_id"]: first_seen(incident) for incident in nodes}
    parent = {incident["incident_id"]: incident["incident_id"] for incident in nodes}

    def find(node):
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def union(a, b):
        parent[find(b)] = find(a)

    def verified(link_ids):
        return all(topology["links"][link]["verified"] for link in link_ids)

    # Candidate pairs share a link or a bundle and start within WINDOW (2026-11-19: replaces the all-pairs scan).
    # Pairs are visited in the original (position a, position b) order, so edges come out identical.
    by_link, by_group = {}, {}
    for position, node in enumerate(nodes):
        for link in touch[node["incident_id"]][0]:
            by_link.setdefault(link, []).append(position)
        for group in touch[node["incident_id"]][1]:
            by_group.setdefault(group, []).append(position)
    pairs = set()
    for members in (*by_link.values(), *by_group.values()):
        members = sorted(members, key=lambda p: first[nodes[p]["incident_id"]])
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                if first[nodes[b]["incident_id"]] - first[nodes[a]["incident_id"]] > WINDOW:
                    break
                pairs.add((min(a, b), max(a, b)))
    edges, candidates = [], []
    for pa, pb in sorted(pairs):
        a, b = nodes[pa], nodes[pb]
        ida, idb = a["incident_id"], b["incident_id"]
        if abs(first[ida] - first[idb]) > WINDOW:
            continue
        if shared := touch[ida][0] & touch[idb][0]:
            edges.append({"relation": "topology_same_link", "incident_ids": [ida, idb],
                          "via": "; ".join(link_label(topology, l) for l in sorted(shared)),
                          "verified": verified(shared)})
            union(ida, idb)
        elif shared := touch[ida][1] & touch[idb][1]:
            group_links = [l for g in sorted(shared) for l in topology["groups"][g]["links"]]
            edges.append({"relation": "topology_same_bundle", "incident_ids": [ida, idb],
                          "via": ", ".join(topology["groups"][g]["bundle"] for g in sorted(shared)),
                          "verified": verified(group_links)})
            union(ida, idb)
    for device, device_links in topology["device_links"].items():
        own = set(device_links)
        touching = sorted({p for link in own for p in by_link.get(link, ())},
                          key=lambda p: (first[nodes[p]["incident_id"]], nodes[p]["incident_id"]))
        touching = [nodes[p] for p in touching]
        clusters = []
        for node in touching:
            if clusters and first[node["incident_id"]] - first[clusters[-1][-1]["incident_id"]] <= WINDOW:
                clusters[-1].append(node)
            else:
                clusters.append([node])
        for cluster in clusters:
            down = set().union(*(touch[n["incident_id"]][0] for n in cluster)) & own
            neighbors = {end[0] for link in down for end in topology["links"][link]["ends"] if end[0] != device}
            if (len(down) < DEVICE_CANDIDATE_MIN_LINKS or len(down) < DEVICE_CANDIDATE_MIN_FRACTION * len(own)
                    or len(neighbors) < DEVICE_CANDIDATE_MIN_NEIGHBORS):
                continue
            ids = [n["incident_id"] for n in cluster]
            candidates.append({"device": device, "incident_ids": ids, "links": sorted(down),
                               "links_total": len(own), "neighbors": sorted(neighbors),
                               "device_reported_events": any(has_device(n, device) for n in cluster)})
            edges.append({"relation": "topology_device_candidate", "incident_ids": ids, "via": device,
                          "verified": verified(down)})
            for node in cluster[1:]:
                union(cluster[0]["incident_id"], node["incident_id"])

    members = {}
    for node in nodes:
        members.setdefault(find(node["incident_id"]), []).append(node)
    first_edge, group_edges, group_candidates = {}, {}, {}
    for edge in edges:
        for incident_id in edge["incident_ids"]:
            first_edge.setdefault(incident_id, edge)
        group_edges.setdefault(find(edge["incident_ids"][0]), []).append(edge)  # all ids of an edge are unioned
    for candidate in candidates:
        group_candidates.setdefault(find(candidate["incident_ids"][0]), []).append(candidate)
    for root, group in members.items():
        # Representative = earliest event time, ties by event_id (the incident id is its root event_id).
        # Not arrival order, so reordered input gives the same id and root (2026-11-19).
        winner = min(group, key=lambda n: (first[n["incident_id"]], n["incident_id"]))
        for other in group:
            if other is winner:
                continue
            edge = first_edge[other["incident_id"]]
            relation = {"relation": edge["relation"], "via": edge["via"], "link_verified": edge["verified"]}
            for evidence in other["evidence"]:
                winner["evidence"].append({**evidence, "topology_merged_from": other["incident_id"],
                                           "topology_relation": relation})
                event_owners[evidence["event_id"]] = winner
            for key, observations in other["_targets"].items():
                merged = winner["_targets"].setdefault(key, [])
                merged.extend(observations)
                merged.sort(key=lambda e: e["_datetime"])
            winner["merged_incident_ids"] += [other["incident_id"], *other["merged_incident_ids"]]
            del incidents[other["incident_id"]]
        winner["_topology"] = {"edges": group_edges.get(root, []), "candidates": group_candidates.get(root, [])}


def topology_summary(incident: dict, targets: dict, topology: dict) -> tuple[dict | None, set]:
    """Per-link / per-bundle state from the incident's own targets. Returns (summary, status-excluded keys)."""
    state, groups, member_groups, po_keys, vpc_keys = {}, set(), set(), {}, []
    for key, observations in targets.items():
        target = observations[0]
        if target["kind"] in LINK_KINDS and target["interface"]:
            port = (target["device"], target["interface"])
            if len(found := topology["po_index"].get(port, [])) == 1:
                groups.add(found[0])
                po_keys[key] = found[0]
            link = topology["ports"].get(port)
            if link is None:
                continue
            if topology["links"][link]["group"] is not None:
                groups.add(topology["links"][link]["group"])
                member_groups.add(topology["links"][link]["group"])
            entry = state.setdefault(link, {"peak": False, "last": None})
            for observation in observations:
                entry["peak"] = entry["peak"] or observation["state"] == "active"
                if entry["last"] is None or observation["_datetime"] >= entry["last"][0]:
                    entry["last"] = (observation["_datetime"], observation["state"])
        elif target.get("vpc_message") and len(found := topology["peer_groups"].get(target["device"], [])) == 1:
            groups.add(found[0])
            vpc_keys.append((key, found[0], target["kind"]))
    if not state and not groups:
        return None, set()
    down_now = {link for link, entry in state.items() if entry["last"][1] == "active"}
    links = [{**topology["links"][link]["row"], "verified": topology["links"][link]["verified"],
              "state_now": "down" if link in down_now else "recovered"} for link in sorted(state)]
    bundles = []
    for number in sorted(groups):
        group = topology["groups"][number]
        total = len(group["links"])
        peak = sum(1 for link in group["links"] if state.get(link, {}).get("peak"))
        now = sum(1 for link in group["links"] if link in down_now)
        peak_state = "members_not_observed" if not peak else "down" if peak == total else "redundancy_degraded"
        now_state = ("members_not_observed" if not peak else "down" if now == total
                     else "redundancy_degraded" if now else "recovered")
        bundles.append({"bundle": group["bundle"], "vpc_id": group["vpc_id"], "link_role": group["link_role"],
                        "members_total": total, "members_down_peak": peak, "members_down_now": now,
                        "peak_state": peak_state, "state_now": now_state,
                        "verified": all(topology["links"][link]["verified"] for link in group["links"])})
    internal = incident.pop("_topology", {"edges": [], "candidates": []})
    candidates = [{
        "device": c["device"], "links_down": len(c["links"]), "links_total": c["links_total"],
        "links_still_down": len(set(c["links"]) & down_now), "neighbors": c["neighbors"],
        "device_reported_events": c["device_reported_events"], "confirmed": False, "restart_evidence": [],
        "confirmation_required": "device restart evidence (reload / uptime reset) is not classified yet",
    } for c in internal["candidates"]]
    peer_down = any(b["link_role"] == "vpc_peer_link" and b["peak_state"] == "down" for b in bundles)
    # 2026-11-26: only a peer-link message makes a peer-link failure without member evidence. A keep-alive message
    # still joins the peer-link group (same incident as a later peer-link failure) but is not a peer-link failure.
    peer_message_only = any(b["link_role"] == "vpc_peer_link" and b["peak_state"] == "members_not_observed"
                            for b in bundles) and any(kind == "vpc_peer_link_down" for _, _, kind in vpc_keys)
    assessment = []
    if candidates:
        assessment.append("device_failure_candidate")
    if peer_down or peer_message_only:
        assessment.append("vpc_peer_link_down")
    if any(b["link_role"] != "vpc_peer_link" and b["peak_state"] == "down" for b in bundles):
        assessment.append("port_channel_down")
    if any(b["peak_state"] == "redundancy_degraded" for b in bundles):
        assessment.append("redundancy_degraded")
    # Bundle state comes from member ports; Po interface events and unverified vPC messages are evidence only
    # when members of that bundle were observed in this incident.
    excluded = {key for key, number in po_keys.items() if number in member_groups}
    excluded |= {key for key, number, _ in vpc_keys if number in member_groups}
    unverified = (any(not l["verified"] for l in links) or any(not e["verified"] for e in internal["edges"])
                  or any(not b["verified"] for b in bundles))
    summary = {"assessment": assessment, "links": links, "bundles": bundles,
               "device_failure_candidates": candidates, "relations": internal["edges"],
               "unverified_links_used": unverified}
    if unverified:
        summary["note"] = "grouped with topology rows marked verified=false (not confirmed by show-command evidence)"
    return summary, excluded


def integrate(events: list[dict], mapping: dict, modes: dict | None = None,
              as_of: datetime | None = None, formats: dict | None = None,
              topology: dict | None = None) -> tuple[list[dict], list[dict]]:
    incidents = {}
    owners = {}
    latest = {}
    event_owners = {}
    ordered = sorted(enumerate(events), key=lambda pair: (pair[1]["_datetime"], pair[0]))
    # Indexes replace full scans of `incidents` (2026-11-19). `order` mirrors the dict insertion order (a
    # re-keyed incident moves to the end, like `del` + insert) so every lookup returns what a scan in dict
    # order would have returned.
    order, stamp = {}, [0]
    by_root_entity, by_root_port = {}, {}

    def insert(incident):
        incidents[incident["incident_id"]] = incident
        stamp[0] += 1
        order[id(incident)] = stamp[0]

    def present(entry):
        return incidents.get(entry["incident_id"]) is entry

    def in_dict_order(entries):
        return sorted((entry for entry in entries if present(entry)), key=lambda entry: order[id(entry)])

    def live(index, key):
        """The index list for `key`, pruned in place to incidents that are present and still own a target (2026-12-03).

        Every lookup through by_root_entity / by_root_port keeps only owners (open roots), and an incident that owns
        nothing never becomes an owner again in this loop (events reach an incident only through owners, or as
        supporting lines that do not change ownership), and a removed incident never returns. Dropping such entries
        therefore changes no result; it stops the lists from growing with every flap (CC2 Po30: about 600 entries
        scanned per event, 20 million checks per run)."""
        entries = index.get(key)
        if not entries:
            return ()
        entries[:] = [entry for entry in entries
                      if present(entry) and any(owners.get(target) is entry for target in entry["_targets"])]
        return entries

    def entity(event):
        return (event["device"], event["kind"], event["scope"],
                event.get("vrf"), event.get("process"))

    def add(incident, event, key, reason):
        incident["evidence"].append({**event, "association": reason})
        event_owners[event["event_id"]] = incident
        if key is not None:
            incident["_targets"].setdefault(key, []).append(event)
            latest[key] = incident
            if event["state"] == "active":
                owners[key] = incident
            else:
                owners.pop(key, None)

    def link_matches(link, ospf):
        return (link["device"] == ospf["device"]
                and link["interface"] == ospf["interface"]
                and abs(link["_datetime"] - ospf["_datetime"]) <= WINDOW)

    def order_key(event):
        # Earliest event time, ties by event_id: the same rule as the topology representative. Not arrival
        # order, so reordered input keeps the same incident id (2026-11-19).
        return event["_datetime"], event["event_id"]

    def preserve_earlier_id(incident, event, index):
        if order_key(event) < incident["_key"]:
            old_id = incident["incident_id"]
            del incidents[old_id]
            incident.update(incident_id=event["event_id"], _index=index, _key=order_key(event),
                            created_at=event["processed_at"])
            insert(incident)
            return old_id
        return event["event_id"]

    for index, event in ordered:
        key = entity(event)
        kind = event["kind"]
        if kind == "hsrp_role_change" and (open_role := owners.get(key)) \
                and event["observed_state"].lower() == open_role["_root"]["previous_state"].lower():
            add(open_role, {**event, "state": "recovered"}, key, "hsrp_role_restored")
            continue
        if event["state"] == "observation":
            continue
        if event["state"] == "supporting":
            # Evidence only: open incident for the same resource, or its last observation within WINDOW.
            incident = owners.get(key) or latest.get(key)
            if incident and (owners.get(key) is incident
                             or event["_datetime"] - incident["_targets"][key][-1]["_datetime"] <= WINDOW):
                add(incident, event, None, "supporting_line_protocol")
            continue
        incident = owners.get(key)
        if incident and kind in POINT_KINDS and event["state"] == "active" \
                and event["_datetime"] - incident["_targets"][key][-1]["_datetime"] >= POINT_QUIET:
            # A point incident closed by the quiet period (close_quiet_points) stays closed: a new event after
            # POINT_QUIET starts a new incident instead of reopening the old one (2026-11-23).
            owners.pop(key, None)
            incident = None
        if event["state"] == "recovered":
            if incident:
                add(incident, event, key, "matching_open_resource_recovery")
            continue
        if incident:
            add(incident, event, key, "repeat_observation_of_open_resource")
            continue
        if kind in {"interface_link_failure", "port_channel_down"}:
            open_roots = [entry for entry in in_dict_order(live(by_root_entity, key))
                          if any(owners.get(target) is entry for target in entry["_targets"])]
            partial = open_roots[-1] if open_roots else None  # last in dict order, as the reversed scan
            if partial:
                add(partial, event, key, "root_down_before_all_targets_recovered")
                continue

        relation = ospf_relation(event, mapping) if kind == "ospf_neighbor_down" else None
        if kind == "ospf_neighbor_down":
            links = [entry for entry in in_dict_order(live(by_root_port, (event["device"], event["interface"])))
                     if entry["_root"]["kind"] in {"interface_link_failure", "port_channel_down"}
                     and link_matches(entry["_root"], event)]
            open_links = [entry for entry in links if owners.get(entity(entry["_root"])) is entry]
            if relation and len(open_links) == 1:
                if order_key(event) < open_links[0]["_key"]:
                    retired = preserve_earlier_id(open_links[0], event, index)
                    open_links[0]["merged_incident_ids"].append(retired)
                add(open_links[0], event, key, relation)
                continue

        incident = {
            "incident_id": event["event_id"], "kind": kind,
            **{field: event[field] for field in ("device", "interface", "neighbor", "scope", "time")},
            "_root": event, "_index": index, "_key": order_key(event), "_targets": {}, "evidence": [],
            "merged_incident_ids": [],
            "created_at": event["processed_at"],
        }
        insert(incident)
        by_root_entity.setdefault(key, []).append(incident)
        by_root_port.setdefault((event["device"], event["interface"]), []).append(incident)
        add(incident, event, key, "initial_observation")
        if kind in {"interface_link_failure", "port_channel_down"}:
            for other in in_dict_order(live(by_root_port, (event["device"], event["interface"]))):
                root = other["_root"]
                if root["kind"] != "ospf_neighbor_down" or not link_matches(event, root):
                    continue
                relation = ospf_relation(root, mapping)
                if not relation or owners.get(entity(root)) is not other:
                    continue
                old_id = other["incident_id"]
                del incidents[old_id]
                old_id = preserve_earlier_id(incident, root, other["_index"])
                incident["merged_incident_ids"].append(old_id)
                for evidence in other["evidence"]:
                    add(incident, evidence, entity(evidence), relation)

    if topology:
        correlate_topology(incidents, topology, event_owners)

    # Diagnostics: legacy explicit reference, or device + trig + if + time window (one candidate only).
    diagnostics = correlate_diagnostics(
        ordered, incidents, event_owners,
        lambda incident, event, reason: add(incident, event, None, reason), formats)

    result = []
    link_roots = {}  # (device, interface) -> [(incident_id, root)] in dict order
    for entry in incidents.values():
        if entry["_root"]["kind"] in {"interface_link_failure", "port_channel_down"}:
            link_roots.setdefault((entry["_root"]["device"], entry["_root"]["interface"]), []).append(
                (entry["incident_id"], entry["_root"]))
    for incident in incidents.values():
        targets = incident.pop("_targets")
        root = incident.pop("_root")
        if root["kind"] == "ospf_neighbor_down":
            incident["association_candidates"] = [
                link_id for link_id, link in link_roots.get((root["device"], root["interface"]), [])
                if link_matches(link, root)
            ]
        incident.pop("_index")
        incident.pop("_key")
        if candidates := incident.pop("_diag_candidates", []):
            incident["association_candidates"] = incident.get("association_candidates", []) + candidates
        incident["diagnostics"] = diagnostics_summary(
            incident.pop("_diag_items", []), (modes or {}).get(incident["device"]), first_seen(incident), as_of)
        summary, excluded = topology_summary(incident, targets, topology) if topology else (None, set())
        incident.pop("_topology", None)
        if summary:
            incident["topology"] = summary
            if summary["assessment"]:
                incident["kind"] = summary["assessment"][0]
        target_rows, counted = [], []
        for key, observations in targets.items():
            first, last = observations[0], observations[-1]
            if key not in excluded:
                counted.append(last["state"])
            target_rows.append({
                "device": first["device"],
                **{k: first.get(k) for k in ("kind", "scope", "interface", "neighbor", "vrf", "process")},
                **({"vrf_zone": first["vrf_zone"]} if first.get("vrf_zone") else {}),
                "state": last["state"], "first_at": first["time"], "last_at": last["time"],
                "observations": len(observations),
                "down_observations": sum(e["state"] == "active" for e in observations),
                "recovery_event_ids": [e["event_id"] for e in observations if e["state"] == "recovered"],
                **({"counts_for_status": False} if key in excluded else {}),
            })
        recovered = sum(state == "recovered" for state in counted)
        incident["status"] = "recovered" if recovered == len(counted) else "partial_recovery" if recovered else "open"
        incident["targets"] = target_rows
        incident["evidence"].sort(key=lambda e: e["_datetime"])
        for event in incident["evidence"]:
            del event["_datetime"]
        result.append(incident)
    return sorted(result, key=lambda entry: (entry["time"], entry["incident_id"])), diagnostics


def classify_record(item: dict, devices: dict, mapping: dict):
    """One stored record -> (event, None) or (None, unclassified info). Pure: depends on the record and config."""
    devices = devices_at(item, devices)
    event = classify(item, devices)
    if event:
        if event["kind"] == "ospf_neighbor_down":
            matches = ospf_mapping(event, mapping)
            if len(matches) == 1:
                row = matches[0]
                event.update(vrf=row["vrf"], process=row["process"] or None,
                             neighbor_mapping={k: row[k] for k in ("verified_at", "source")})
        return event, None
    match = SYSLOG.search(item.get("raw", ""))
    source = item.get("source_ip", "")
    device = devices.get(source, source)
    code = "-".join(match.groups()[:3]) if match else "NO_NXOS_CODE"
    reason = ("source_not_in_network_inventory" if source not in devices
              else "missing_nxos_code" if not match else "config_warning" if code in CONFIG_WARNING_CODES
              else "vrf_policy_log" if code in POLICY_LOG_CODES
              else "unsupported_code_or_message_shape")
    timestamp = event_time({"received_at": item["received_at"]}).isoformat()
    return None, ((device, code, reason), timestamp, item.get("raw"), item.get("_source_ref"))


def merge_unclassified(groups: dict, info) -> dict:
    """Add one unclassified record (in record order) to its group; returns the group entry."""
    (device, code, reason), timestamp, raw, source_ref = info
    entry = groups.setdefault((device, code, reason), {
        "device": device, "message_code": code, "reason": reason, "count": 0,
        "first_received_at": timestamp, "last_received_at": timestamp,
        "example": raw, "source_ref": source_ref,
    })
    entry["count"] += 1
    if timestamp < entry["first_received_at"]:
        entry.update(first_received_at=timestamp, example=raw, source_ref=source_ref)
    entry["last_received_at"] = max(entry["last_received_at"], timestamp)
    return entry


def received_time(item: dict) -> datetime:
    return datetime.fromisoformat(item["received_at"]).astimezone(timezone.utc)


def _note(event: dict, t0: datetime) -> dict:
    return {"device": event["device"], "time": event["time"], "offset_sec": round((event["_datetime"] - t0).total_seconds()),
            "message_code": event["message_code"], "interface": event.get("interface"), "raw": event.get("raw")}


def restart_near(event: dict, device: str, t0: datetime) -> bool:
    return event["device"] == device and t0 - RESTART_BEFORE <= event["_datetime"] <= t0 + RESTART_AFTER


def lone_restarts(incidents: list[dict], events: list[dict]) -> set:
    """event_ids of restart observations that no device-failure candidate takes as evidence."""
    candidates = [(c["device"], datetime.fromisoformat(i["time"].replace("Z", "+00:00")))
                  for i in incidents for c in (i.get("topology") or {}).get("device_failure_candidates", [])]
    return {e["event_id"] for e in events if e["kind"] == "device_restart" and e["state"] == "observation"
            and not any(restart_near(e, device, t0) for device, t0 in candidates)}


def _boot_window(restart: dict, event: dict) -> bool:
    return (event["device"] == restart["device"]
            and restart["_datetime"] - BOOT_PORT_BEFORE <= event["_datetime"] <= restart["_datetime"] + BOOT_PORT_AFTER)


def boot_ports(events: list[dict], lone: set) -> set:
    """event_ids of link / Port-channel downs a device reported itself right around its own standalone restart."""
    restarts = [e for e in events if e["event_id"] in lone]
    return {e["event_id"] for e in events if e["kind"] in LINK_KINDS and e["state"] == "active"
            and any(_boot_window(r, e) for r in restarts)}


def attach_boot_ports(incidents: list[dict], events: list[dict]) -> None:
    """Boot-time port reports become evidence and targets (not counted for status) of the restart incident."""
    reports = [e for e in events if e.get("boot_port")]
    for incident in incidents:
        if incident["kind"] != "device_restart" or not reports:
            continue
        restarts = [dict(e, _datetime=datetime.fromisoformat(e["time"].replace("Z", "+00:00")))
                    for e in incident["evidence"] if e["kind"] == "device_restart"]
        found = [e for e in reports if any(_boot_window(r, e) for r in restarts)]
        if not found:
            continue
        reports = [e for e in reports if e not in found]
        for event in found:
            incident["evidence"].append({k: v for k, v in event.items() if k != "_datetime"} | {"association": "port_state_at_boot"})
        incident["evidence"].sort(key=lambda e: (e["time"], e["event_id"]))
        ports = {}
        for event in sorted(found, key=lambda e: (e["_datetime"], e["event_id"])):
            ports.setdefault((event["kind"], event.get("interface")), []).append(event)
        for (kind, interface), seen in sorted(ports.items(), key=lambda item: (item[0][1] or "", item[0][0])):
            incident["targets"].append({
                "device": seen[0]["device"], "kind": kind, "scope": seen[0].get("scope"), "interface": interface,
                "neighbor": None, "vrf": None, "process": None, "state": "active", "first_at": seen[0]["time"],
                "last_at": seen[-1]["time"], "observations": len(seen), "down_observations": len(seen),
                "recovery_event_ids": [], "counts_for_status": False, "boot_report": True})


def annotate(incidents: list[dict], events: list[dict]) -> None:
    """Stage 1 (2026-11-23): context from observation events, without changing grouping or status.

    config_activity: config work on a device of the incident between incident time -300 s and +120 s (nearest 3).
    restart evidence: a device-failure candidate that logged a restart between -60 s and +30 min is confirmed.
    """
    config = [e for e in events if e["kind"] == "config_change"]
    restarts = [e for e in events if e["kind"] == "device_restart"]
    for incident in incidents:
        if incident["kind"] == "device_restart":
            continue
        t0 = datetime.fromisoformat(incident["time"].replace("Z", "+00:00"))
        devices = {e.get("device") for e in incident.get("evidence", [])} | {t.get("device") for t in incident.get("targets", [])}
        near = sorted((e for e in config if e["device"] in devices and t0 - CONFIG_BEFORE <= e["_datetime"] <= t0 + CONFIG_AFTER),
                      key=lambda e: (abs((e["_datetime"] - t0).total_seconds()), e["event_id"]))
        if near:
            incident["config_activity"] = {"window_sec": [-int(CONFIG_BEFORE.total_seconds()), int(CONFIG_AFTER.total_seconds())],
                                           "count": len(near), "nearest": [_note(e, t0) for e in near[:3]]}
        for candidate in (incident.get("topology") or {}).get("device_failure_candidates", []):
            found = [e for e in restarts if restart_near(e, candidate["device"], t0)]
            if found:
                candidate["restart_evidence"] = [_note(e, t0) for e in sorted(found, key=lambda e: e["_datetime"])[:3]]
                candidate["confirmed"] = True
                candidate.pop("confirmation_required", None)


def close_quiet_points(incidents: list[dict], as_of: datetime | None) -> None:
    """Stage 2 (2026-11-23): an incident made only of point events (no recovery message exists) is closed once
    POINT_QUIET passes without a new event. as_of is the newest server receive time, so replays stay deterministic."""
    if as_of is None:
        return
    for incident in incidents:
        counted = [t for t in incident.get("targets", []) if t.get("counts_for_status", True)]
        if incident["status"] == "recovered" or not counted or any(t.get("kind") not in POINT_KINDS for t in counted):
            continue
        last = max(datetime.fromisoformat(t["last_at"].replace("Z", "+00:00")) for t in counted)
        if as_of - last >= POINT_QUIET:
            incident["status"] = "recovered"
            incident["closed_by"] = {"reason": "quiet_period", "quiet_sec": int(POINT_QUIET.total_seconds()),
                                     "last_event_at": last.isoformat().replace("+00:00", "Z")}


def heartbeat_paths(events: list[dict], as_of: datetime | None) -> list[dict]:
    """EEM v2 heartbeats -> "수집 경로 끊김" events (2026-11-27). A device that sent at least one heartbeat and then
    stays silent for HB_SILENCE gets an active event at last beat + HB_SILENCE; the next beat recovers it. Heartbeats
    themselves leave the event list (about 2,000 a day would otherwise grow every run)."""
    beats, kept = {}, []
    for event in events:
        if event["kind"] == "heartbeat":
            beats.setdefault(event["device"], []).append(event)
        else:
            kept.append(event)
    for device, items in sorted(beats.items()):
        items.sort(key=lambda e: e["_datetime"])
        pairs = list(zip(items, items[1:] + [None]))
        for beat, following in pairs:
            end = following["_datetime"] if following else as_of
            if end is None or end - beat["_datetime"] < HB_SILENCE:
                continue
            lost_at = beat["_datetime"] + HB_SILENCE
            base = {k: beat[k] for k in ("device", "source_ip") if k in beat}
            kept.append(path_event(base, "active", lost_at, beat, f"마지막 하트비트 {beat['time']} 이후 {int(HB_SILENCE.total_seconds() // 60)}분 없음"))
            if following:
                kept.append(path_event(base, "recovered", following["_datetime"], following, "하트비트 다시 수신"))
    return kept


def path_event(base: dict, state: str, at: datetime, beat: dict, note: str) -> dict:
    stamp = at.isoformat().replace("+00:00", "Z")
    return {**base, "event_id": hashlib.sha256(f"hb\0{base['device']}\0{state}\0{stamp}".encode()).hexdigest()[:20],
            "message_code": "NMSDIAG-HB", "kind": "collection_path_lost", "interface": None, "neighbor": None,
            "scope": "syslog-path", "state": state, "severity": 4, "time": stamp, "received_at": beat.get("received_at"),
            "device_time_text": "", "raw": f"{note} (heartbeat {beat['event_id']})", "source_ref": beat.get("source_ref"), "processed_at": beat.get("processed_at"),
            "heartbeat_period_sec": int(HB_PERIOD.total_seconds()), "silence_sec": int(HB_SILENCE.total_seconds()),
            "derived": True, "_datetime": at}


def assemble(events: list[dict], unclassified: list[dict], as_of: datetime | None, mapping: dict,
             modes: dict | None = None, formats: dict | None = None, topology: dict | None = None,
             snmp: dict | None = None):
    """Classified events (record order, duplicates allowed) -> (incidents, unclassified, events, diagnostics)."""
    unique, seen = [], set()
    for event in events:
        if event["event_id"] not in seen:
            unique.append(event)
            seen.add(event["event_id"])
    unique = heartbeat_paths(unique, as_of)
    incidents, diagnostics = integrate(unique, mapping, modes, as_of, formats, topology)
    annotate(incidents, unique)
    if lone := lone_restarts(incidents, unique):
        # A restart with no device-failure candidate (few links, e.g. WAN / ASA, or a quick reload) is its own
        # incident. Restart events touch no topology link, so the second pass leaves the other incidents as they were.
        boot = boot_ports(unique, lone)
        unique = [dict(e, state="active", standalone=True) if e["event_id"] in lone
                  else dict(e, state="observation", boot_port=True) if e["event_id"] in boot else e for e in unique]
        incidents, diagnostics = integrate(unique, mapping, modes, as_of, formats, topology)
        annotate(incidents, unique)
        attach_boot_ports(incidents, unique)
    close_quiet_points(incidents, as_of)
    if snmp:
        snmp["unavailable"] = attach_snmp(incidents, topology, snmp)
    return incidents, unclassified, [snapshot_event(event) for event in unique], diagnostics


def analyze(items: list[dict], devices: dict, mapping: dict, modes: dict | None = None,
            formats: dict | None = None, topology: dict | None = None, snmp: dict | None = None):
    """Return (incidents, unclassified, events, diagnostics) recomputed from all records."""
    events, groups = [], {}
    for item in items:
        event, info = classify_record(item, devices, mapping)
        if event:
            events.append(event)
        else:
            merge_unclassified(groups, info)
    # Reference clock for "window still open": newest server receive time, so replays stay deterministic.
    as_of = max((received_time(item) for item in items), default=None)
    return assemble(events, list(groups.values()), as_of, mapping, modes, formats, topology, snmp)


# ---------------------------------------------------------------- classification cache (2026-11-19)

CLASSIFY_SCHEMA = """
CREATE TABLE IF NOT EXISTS builder_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS record_events (seq INTEGER PRIMARY KEY, event TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS unclassified_groups (
  group_key TEXT PRIMARY KEY, first_seq INTEGER NOT NULL, entry TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS run_hourly (
  hour TEXT PRIMARY KEY, runs INTEGER NOT NULL, avg_ms INTEGER NOT NULL, max_ms INTEGER NOT NULL,
  failed INTEGER NOT NULL, slow INTEGER NOT NULL,
  notify_sent INTEGER NOT NULL DEFAULT 0, notify_failed INTEGER NOT NULL DEFAULT 0,
  notify_gave_up INTEGER NOT NULL DEFAULT 0
);
"""
NOTIFY_HOURLY = ("notify_sent", "notify_failed", "notify_gave_up")  # filled by scripts/notify_discord.py


def ensure_run_hourly(db) -> None:
    """Add the notification columns to a run_hourly table created before them (2026-11-19)."""
    present = {row[1] for row in db.execute("PRAGMA table_info(run_hourly)")}
    for column in NOTIFY_HOURLY:
        if column not in present:
            db.execute(f"ALTER TABLE run_hourly ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")


def meta_get(db, key: str):
    row = db.execute("SELECT value FROM builder_meta WHERE key = ?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def meta_set(db, key: str, value) -> None:
    db.execute("INSERT OR REPLACE INTO builder_meta VALUES (?, ?)", (key, json.dumps(value, sort_keys=True)))


def classification_fingerprint(*paths: Path) -> str:
    """Classification depends on the rules (this file), the inventory and the OSPF neighbor mapping."""
    digest = hashlib.sha256(Path(__file__).read_bytes())
    for path in paths:
        digest.update(b"\0" + (path.read_bytes() if path.exists() else b""))
    return digest.hexdigest()


def update_classification(db, devices: dict, mapping: dict, fingerprint: str) -> str:
    """Classify only records not seen before. A changed fingerprint drops the cache and rebuilds it.

    Stored: classified events per record (seq), unclassified groups (same merge rule, record order) and the
    newest receive time. Loading them gives exactly what analyze() computes from all records.
    """
    stored = meta_get(db, "classify_fingerprint")
    status = "incremental"
    if stored != fingerprint:
        db.execute("DELETE FROM record_events")
        db.execute("DELETE FROM unclassified_groups")
        for key in ("classify_last_seq", "classify_as_of"):
            db.execute("DELETE FROM builder_meta WHERE key = ?", (key,))
        status = "built" if stored is None else "rebuilt"
    last_seq = meta_get(db, "classify_last_seq") or 0
    as_of = meta_get(db, "classify_as_of")
    as_of = datetime.fromisoformat(as_of) if as_of else None
    groups, first_seq, touched = {}, {}, set()
    for key, seq, entry in db.execute("SELECT group_key, first_seq, entry FROM unclassified_groups"):
        groups[tuple(json.loads(key))] = json.loads(entry)
        first_seq[tuple(json.loads(key))] = seq
    rows = db.execute("SELECT seq, payload FROM records WHERE seq > ? ORDER BY seq", (last_seq,)).fetchall()
    for seq, payload in rows:
        item = json.loads(payload)
        event, info = classify_record(item, devices, mapping)
        if event:
            stored_event = dict(event, _datetime=event["_datetime"].isoformat())
            db.execute("INSERT OR REPLACE INTO record_events VALUES (?, ?)", (seq, json.dumps(stored_event, ensure_ascii=False)))
        else:
            merge_unclassified(groups, info)
            first_seq.setdefault(info[0], seq)
            touched.add(info[0])
        stamp = received_time(item)
        as_of = stamp if as_of is None or stamp > as_of else as_of
        last_seq = seq
    for key in touched:
        db.execute("INSERT OR REPLACE INTO unclassified_groups VALUES (?, ?, ?)",
                   (json.dumps(list(key)), first_seq[key], json.dumps(groups[key], ensure_ascii=False)))
    meta_set(db, "classify_fingerprint", fingerprint)
    meta_set(db, "classify_last_seq", last_seq)
    meta_set(db, "classify_as_of", as_of.isoformat() if as_of else None)
    return status


class CachedEvent(dict):
    """An event as loaded from record_events (builder speed stage 2, 2026-12-03). `line` is its snapshot line: the stored
    JSON (ensure_ascii=False, like the snapshot) without "_datetime"; `size` its key count when loaded. The builder copies
    the events it changes (dict(e, ...)), so an untouched cached event reaches the snapshot exactly as it was stored."""
    __slots__ = ("line", "size")


DATETIME_FIELD = re.compile(r', "_datetime": "[^"\\]*"|"_datetime": "[^"\\]*", ')


def cached_event(text: str) -> CachedEvent:
    event = CachedEvent(json.loads(text))
    event["_datetime"] = datetime.fromisoformat(event["_datetime"])
    line = None
    if text.count('"_datetime": ') == 1:  # a nested "_datetime" key would make the textual cut ambiguous
        cut_text, cuts = DATETIME_FIELD.subn("", text, count=1)
        line = cut_text if cuts == 1 else None
    event.line, event.size = line, len(event)
    return event


def cached_line(event) -> str | None:
    """The stored snapshot line, only while the event still has the keys it was loaded with."""
    return event.line if type(event) is CachedEvent and len(event) == event.size else None


def snapshot_event(event: dict) -> dict:
    """The snapshot form of an event (no "_datetime"). An unchanged cached event keeps its stored line; anything else is
    a plain dict and is serialized when written."""
    public = {k: v for k, v in event.items() if k != "_datetime"}
    if type(event) is not CachedEvent or event.line is None or len(event) != event.size:
        return public
    out = CachedEvent(public)
    out.line, out.size = event.line, len(public)
    return out


def snapshot_text(rows: list[dict]) -> str:
    return "".join((cached_line(row) or json.dumps(row, ensure_ascii=False)) + "\n" for row in rows)


def load_classified(db):
    """(events in record order, unclassified groups in first-seen order, as_of) from the cache."""
    events = []
    for (text,) in db.execute("SELECT event FROM record_events ORDER BY seq"):
        events.append(cached_event(text))
    unclassified = [json.loads(text) for (text,) in db.execute("SELECT entry FROM unclassified_groups ORDER BY first_seq")]
    as_of = meta_get(db, "classify_as_of")
    return events, unclassified, datetime.fromisoformat(as_of) if as_of else None


def evaluate(items: list[dict], devices: dict, mapping: dict):
    return analyze(items, devices, mapping)[:3]


def build(items: list[dict], devices: dict, mapping: dict | None = None, modes: dict | None = None,
          formats: dict | None = None) -> list[dict]:
    return analyze(items, devices, mapping or {}, modes, formats)[0]


def ingest(db, path: Path) -> tuple[int, int]:
    """Commit complete records and their stream cursor in the same transaction."""
    stream_path = str(path.resolve())
    added = invalid = 0
    with path.open("rb") as stream, db:
        stat = os.fstat(stream.fileno())
        identity = f"{stream_path}:{stat.st_dev}:{stat.st_ino}"
        cursor = db.execute("SELECT offset, anchor FROM cursors WHERE stream = ?", (identity,)).fetchone()
        offset, anchor = cursor or (0, b"")
        stream.seek(max(0, offset - len(anchor)))
        if stat.st_size < offset or stream.read(len(anchor)) != anchor:
            raise ValueError(f"input truncated or overwritten at saved cursor: {stream_path}")
        stream.seek(offset)
        processed_at = datetime.now(timezone.utc).isoformat()
        while stream.tell() < stat.st_size:
            start = stream.tell()
            line = stream.readline(stat.st_size - start)
            if not line.endswith(b"\n"):
                break
            offset = stream.tell()
            if not line.strip():
                continue
            try:
                item = json.loads(line)
                if not isinstance(item, dict) or not isinstance(item.get("raw"), str):
                    raise ValueError("not a syslog record")
                stamp = datetime.fromisoformat(item["received_at"])
                if stamp.tzinfo is None or not isinstance(item.get("source_ip"), str):
                    raise ValueError("missing source or timezone")
            except (UnicodeError, ValueError, TypeError, KeyError):
                invalid += 1
                print(f"invalid_json_record offset={start}")
                continue
            item["_record_id"] = hashlib.sha256(f"{identity}:{start}:".encode() + line).hexdigest()[:20]
            item["_source_ref"] = {"path": stream_path, "device": stat.st_dev, "inode": stat.st_ino, "offset": start}
            item["_processed_at"] = processed_at
            added += db.execute(
                "INSERT OR IGNORE INTO records(record_id, payload) VALUES (?, ?)",
                (item["_record_id"], json.dumps(item)),
            ).rowcount
        stream.seek(max(0, offset - 256))
        anchor = stream.read(min(offset, 256))
        db.execute("INSERT OR REPLACE INTO cursors VALUES (?, ?, ?)", (identity, offset, anchor))
    return added, invalid


def load_incident_state():
    """scripts/incident_state.py, loaded by path like topology_check loads this module."""
    return load_sibling("incident_state")


def load_sibling(name: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_snapshot(path: Path, rows: list[dict]) -> bool:
    """Atomically replace `path`; returns False (and leaves the file alone) when the content is unchanged."""
    data = snapshot_text(rows).encode("utf-8")
    try:  # 2026-12-03 stage 2: a different size is a change without reading the old file; otherwise compare bytes
        if path.stat().st_size == len(data) and path.read_bytes() == data:
            return False
    except OSError:
        pass
    with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, delete=False) as stream:
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            Path(stream.name).replace(path)
        finally:
            Path(stream.name).unlink(missing_ok=True)
    return True


def synthetic_guard(inventory_path: Path, input_path: Path, output_path: Path, state_path: Path) -> str | None:
    """Refuse synthetic inventories (environment=synthetic) on production input/output/state paths."""
    with inventory_path.open(newline="", encoding="utf-8") as stream:
        environments = {row["environment"] for row in csv.DictReader(stream)}
    if "synthetic" not in environments:
        return None
    if environments != {"synthetic"}:
        return f"inventory mixes synthetic and non-synthetic rows: {inventory_path}"
    production = (DEFAULT_OUTPUT.parent.resolve(),)
    for label, path in (("output", output_path), ("state", state_path)):
        if path.resolve().parent in production:
            return f"synthetic inventory must not write production {label}: {path} (use --output/--state elsewhere)"
    if input_path.resolve() == DEFAULT_INPUT.resolve():
        return f"synthetic inventory must not read the production input: {input_path} (use --input)"
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--state", type=Path)
    parser.add_argument("--inventory", type=Path, default=ROOT / "inventory.csv",
                        help="production inventory by default; synthetic tests pass config/inventory.synthetic.csv "
                             "together with separate --input/--output/--state paths")
    parser.add_argument("--inventory-history", type=Path,
                        help="earlier source IP -> device rows with valid_until (re-addressing). Default: "
                             "config/inventory-history.csv, but only with the production inventory.csv; none otherwise")
    parser.add_argument("--neighbors", type=Path, default=ROOT / "config/incident-neighbors.csv")
    parser.add_argument("--snmp-source", choices=["none", "influx", "file"], default="none",
                        help="attach SNMP evidence to incidents (default none)")
    parser.add_argument("--snmp-bucket", default="network-snmp", help="InfluxDB bucket (synthetic: nms_synthetic)")
    parser.add_argument("--snmp-file", type=Path, help="line-protocol file for --snmp-source file")
    parser.add_argument("--snmp-tag", action="append", default=[], metavar="KEY=VALUE",
                        help="extra InfluxDB tag filter (the simulator uses sim_run=<run>.<scenario>)")
    parser.add_argument("--influx-url", default="http://127.0.0.1:8086")
    parser.add_argument("--influx-org", default="network-nms")
    parser.add_argument("--snmp-window", type=float, default=SNMP_WINDOW.total_seconds())
    parser.add_argument("--snmp-after", type=float, default=SNMP_AFTER.total_seconds())
    parser.add_argument("--snmp-poll", type=float, default=SNMP_POLL.total_seconds())
    parser.add_argument("--resource-alerts", choices=["on", "off"], default="on",
                        help="with --snmp-source: CPU / memory threshold incidents from the same source (stage 3)")
    parser.add_argument("--change-results", type=Path, default=None,
                        help="change check results (change_verify.py); default data/verify/results.jsonl with the production inventory only")
    parser.add_argument("--interface-aliases", type=Path, default=ROOT / "config/interface-aliases.csv",
                        help="per-device interface aliases (ASA nameif -> port); a missing file means none")
    parser.add_argument("--vrf-zones", type=Path, default=ROOT / "config/vrf-zones.csv",
                        help="VRF zone map (VLAN / ASA nameif -> zone, 2026-11-25); a missing file means no zones")
    parser.add_argument("--topology", type=Path, default=ROOT / "config/topology-links.csv",
                        help="topology links CSV for chain grouping; a missing or invalid file disables it")
    parser.add_argument("--quiet-unchanged", action="store_true",
                        help="timer mode: print nothing for unchanged runs, journald level prefixes (<5>/<4>/<3>)")
    parser.add_argument("--summary-interval", type=float, default=600,
                        help="seconds between run summaries (runs, changed, duration, slow runs)")
    parser.add_argument("--slow-threshold", type=float, default=5, help="warn when a run takes at least this many seconds")
    parser.add_argument("--run-stats", action="store_true", help="print the stored run statistics as JSON and exit")
    args = parser.parse_args()
    state = args.state or args.output.with_suffix(".sqlite")
    # 2026-12-03 speed stage 2: one short process per 5-second tick that holds ~400k long-lived event dicts; the cyclic
    # GC kept rescanning them (about 10 s of 44 s on the production copy). The process exits after one run, so memory
    # is returned anyway; peak RSS measured the same with GC off (about 3 GB).
    gc.disable()
    if args.run_stats:
        print(json.dumps(read_run_stats(state), sort_keys=True))
        return
    if not args.quiet_unchanged:
        run(args, parser, state)
        return
    try:
        run(args, parser, state)
    except Exception:  # noqa: BLE001 - LogLevelMax=notice would hide an unprefixed traceback
        for line in traceback.format_exc().rstrip().splitlines():
            print(f"<3>{line}")
        record_failure(state, args)
        sys.exit(1)


def run(args, parser, state: Path) -> None:
    if problem := synthetic_guard(args.inventory, args.input, args.output, state):
        parser.error(problem)
    snmp = resource_source = None
    # Stage 3 (2026-11-23): stored CPU / memory threshold records are always replayed; new ones need a source.
    resources = load_sibling("resource_alerts")
    closes = load_sibling("incident_close")  # manual closes (2026-11-30), next to the state database
    if args.snmp_source != "none":
        with args.inventory.open(newline="", encoding="utf-8") as stream:
            synthetic = any(row["environment"] == "synthetic" for row in csv.DictReader(stream))
        if synthetic and args.snmp_source == "influx" and args.snmp_bucket in PRODUCTION_SNMP_BUCKETS:
            parser.error(f"synthetic inventory must not read production SNMP bucket {args.snmp_bucket}")
        if args.snmp_source == "file":
            if not args.snmp_file:
                parser.error("--snmp-source file needs --snmp-file")
            source = SnmpFileSource(args.snmp_file)
        else:
            try:
                tags = dict(item.split("=", 1) for item in args.snmp_tag)
                source = SnmpInfluxSource(args.influx_url, args.influx_org, args.snmp_bucket, influx_token() or "", tags)
            except ValueError as error:
                parser.error(f"--snmp-tag: {error}")
        if args.resource_alerts == "on":
            resource_source = (resources.ResourceFileSource(args.snmp_file) if args.snmp_source == "file" else
                               resources.ResourceInfluxSource(args.influx_url, args.influx_org, args.snmp_bucket,
                                                              influx_token() or "", source.tags))
        snmp = {"source": source, "window": timedelta(seconds=args.snmp_window),
                "after": timedelta(seconds=args.snmp_after), "poll": timedelta(seconds=args.snmp_poll)}
    devices = inventory(args.inventory)
    modes = eem_modes(args.inventory)
    formats = diag_formats(args.inventory)
    mapping = neighbor_inventory(args.neighbors)
    topology, topology_status = None, "missing"
    if args.topology.exists():
        try:
            topology = load_topology(args.topology)
            topology_status = f"{len(topology['links'])}_links"
        except (ValueError, KeyError, UnicodeError, csv.Error) as error:
            # Topology is auxiliary: a bad file must not stop record ingestion or incident building.
            topology_status = "invalid"
            print(f"{'<4>' if args.quiet_unchanged else ''}topology_disabled reason={error}")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    state.parent.mkdir(parents=True, exist_ok=True)
    INTERFACE_ALIASES.clear()
    INTERFACE_ALIASES.update(load_interface_aliases(args.interface_aliases))
    VRF_ZONES.clear()
    VRF_ZONES.update(load_vrf_zones(args.vrf_zones))
    if args.inventory_history is None:
        production = args.inventory.resolve() == (ROOT / "inventory.csv").resolve()
        args.inventory_history = ROOT / ("config/inventory-history.csv" if production else "config/.no-inventory-history")
    INVENTORY_HISTORY.clear()
    INVENTORY_HISTORY.update(load_inventory_history(args.inventory_history))
    fingerprint = classification_fingerprint(args.inventory, args.neighbors, args.interface_aliases, args.vrf_zones,
                                             args.inventory_history)
    quiet = args.quiet_unchanged
    with state.with_suffix(state.suffix + ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with sqlite3.connect(state) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS records (
                    seq INTEGER PRIMARY KEY, record_id TEXT NOT NULL UNIQUE, payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS cursors (
                    stream TEXT PRIMARY KEY, offset INTEGER NOT NULL, anchor BLOB NOT NULL
                );
            """ + CLASSIFY_SCHEMA)
            added, invalid = ingest(db, args.input)
            total = db.execute("SELECT COUNT(*) FROM records").fetchone()[0]
            classify_status = update_classification(db, devices, mapping, fingerprint)
            events, unclassified, as_of = load_classified(db)
            now = datetime.now(timezone.utc)
            resource_status, resource_added = "off", 0
            if resource_source is not None:
                db.execute("SAVEPOINT resources")
                try:
                    result = resources.update(db, resource_source, devices, resources.inventory_oses(args.inventory, devices), now)
                    resource_status, resource_added = result["status"], result["records"]
                except Exception as error:  # noqa: BLE001 - auxiliary: never blocks records or incidents
                    db.execute("ROLLBACK TO resources")
                    print(f"{'<4>' if quiet else ''}resource_error reason={type(error).__name__}: {error}")
                    resource_status = "error"
                finally:
                    db.execute("RELEASE resources")
            resources.ensure_schema(db)
            events = events + [historic_source_ip(e) for e in resources.load_events(db, devices)]
            # 2026-12-06: change check results with differences -> change_verification events (like the resource records)
            changes_path = args.change_results or (ROOT / "data/verify/results.jsonl"
                                                   if args.inventory.resolve() == (ROOT / "inventory.csv").resolve() else None)
            if changes_path is not None:
                events = events + load_sibling("change_verify").load_events(changes_path, devices)
            close_rows, close_bad = closes.load(state.parent / closes.FILE_NAME)
            if close_bad:
                print(f"{'<4>' if quiet else ''}manual_closes_unreadable lines={close_bad}")
            events = events + closes.events(close_rows)
            if snmp:
                snmp.update(cache=SnmpCache(db), now=now)
            incidents, unclassified, events, diagnostics = assemble(
                events, unclassified, as_of, mapping, modes, formats, topology, snmp)
            closes.mark(incidents)
            try:  # 2026-12-02 port-block view + detector automation results (auxiliary, production state only)
                view = load_sibling("remediation_view")
                production_state = state.resolve().parent == (ROOT / "data/incidents").resolve()
                view.mark(incidents, ROOT / "data/automation" / view.FILE_NAME if production_state else None)
            except Exception as error:  # noqa: BLE001 - never blocks incidents
                print(f"{'<4>' if quiet else ''}remediation_view_error reason={type(error).__name__}: {error}")
            files_changed = 0
            for path, rows in (
                (args.output, incidents),
                (args.output.with_suffix(".diagnostics.jsonl"), diagnostics),
                (args.output.with_suffix(".unclassified.jsonl"), unclassified),
                (args.output.with_suffix(".events.jsonl"), events),
            ):
                files_changed += write_snapshot(path, rows)
            # Incident state is auxiliary: a failure here must not block records or snapshots (written above).
            state_changes, state_failed = 0, False
            try:
                incident_state = load_incident_state()
                incident_state.ensure_schema(db)
                db.execute("SAVEPOINT incident_state")
                try:
                    counts = incident_state.reconcile(db, incidents, now)
                except Exception:
                    db.execute("ROLLBACK TO incident_state")
                    raise
                finally:
                    db.execute("RELEASE incident_state")
                state_changes = counts["changes"]
                state_status = (f"state=ok state_changes={counts['changes']} ai_due={counts['ai_due']} "
                                f"notify_due={counts['notify_due']} ")
            except Exception as error:  # noqa: BLE001 - reported, never fatal
                print(f"{'<4>' if quiet else ''}state_error reason={type(error).__name__}: {error}")
                state_status, state_failed = "state=error ", True
            line = (f"new_records={added} total_records={total} invalid_json={invalid} "
                    f"events={len(events)} incidents={len(incidents)} unclassified_groups={len(unclassified)} "
                    f"diagnostics={len(diagnostics)} diag_orphans={sum(d['disposition'] == 'orphan' for d in diagnostics)} "
                    f"topology={topology_status} "
                    + (f"snmp={snmp['source'].label} snmp_unavailable={snmp.get('unavailable', 0)} "
                       f"snmp_cache_stored={snmp['cache'].stored} " if snmp else "")
                    + f"resources={resource_status} resource_records={resource_added} "
                    + state_status + f"classify_cache={classify_status} output={args.output}")
            changed = bool(added or invalid or files_changed or state_changes or state_failed or resource_added
                           or resource_status == "error"
                           or classify_status != "incremental" or topology_status == "invalid")
            messages = record_run(db, now, time.monotonic() - STARTED, changed, args.summary_interval,
                                  args.slow_threshold, bool(snmp and snmp.get("unavailable")) or resource_status == "unavailable",
                                  state_failed)
    if not quiet:
        print(line)
    elif changed:
        print(f"<5>{line}")
    for level, text in messages:
        print(f"<{level}>{text}" if quiet else text)


RUN_STATS_KEY = "run_stats"


RUN_HOURLY_KEEP = timedelta(days=30)


def read_run_stats(state: Path) -> dict:
    """Stored run statistics plus the last 24 hourly summaries."""
    if not state.exists():
        return {}
    with sqlite3.connect(f"file:{state}?mode=ro", uri=True) as db:
        try:
            stats = meta_get(db, RUN_STATS_KEY) or {}
        except sqlite3.OperationalError:
            return {}
        try:
            cursor = db.execute("SELECT * FROM run_hourly ORDER BY hour DESC LIMIT 24")
            names = [c[0] for c in cursor.description]
            rows = [dict(zip(names, row)) for row in cursor]
        except sqlite3.OperationalError:
            rows = []
    stats["hourly_recent"] = rows
    return stats


def hour_label(now: datetime) -> str:
    return now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:00Z")


def roll_hour(db, stats: dict, now: datetime) -> dict:
    """Current-hour bucket; when the hour changes, write the finished hour to run_hourly and prune > 30 days.

    Runs at most once an hour, so the 5-second timer does not pay for retention.
    """
    label, bucket = hour_label(now), stats.get("hour")
    if bucket and bucket["hour"] != label:
        ensure_run_hourly(db)
        db.execute("INSERT OR REPLACE INTO run_hourly (hour, runs, avg_ms, max_ms, failed, slow, notify_sent, "
                   "notify_failed, notify_gave_up) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (bucket["hour"], bucket["runs"], bucket["total_ms"] // max(1, bucket["runs"]), bucket["max_ms"],
                    bucket["failed"], bucket["slow"], *(bucket.get(k, 0) for k in NOTIFY_HOURLY)))
        db.execute("DELETE FROM run_hourly WHERE hour < ?", (hour_label(now - RUN_HOURLY_KEEP),))
        bucket = None
    return bucket or {"hour": label, "runs": 0, "total_ms": 0, "max_ms": 0, "failed": 0, "slow": 0,
                      **{k: 0 for k in NOTIFY_HOURLY}}


def record_notify(db, now: datetime, sent: int = 0, failed: int = 0, gave_up: int = 0) -> None:
    """Notification worker results, counted in the current hour (written to run_hourly at the hour change)."""
    db.executescript(CLASSIFY_SCHEMA)
    stats = meta_get(db, RUN_STATS_KEY) or {}
    bucket = roll_hour(db, stats, now)
    for key, value in zip(NOTIFY_HOURLY, (sent, failed, gave_up)):
        bucket[key] = bucket.get(key, 0) + value
    stats["hour"] = bucket
    meta_set(db, RUN_STATS_KEY, stats)


def record_failure(state: Path, args) -> None:
    """Best effort: count a run that ended with an exception in the current hour (never raises)."""
    try:
        with sqlite3.connect(state, timeout=2) as db:
            db.executescript(CLASSIFY_SCHEMA)
            stats = meta_get(db, RUN_STATS_KEY) or {}
            now = datetime.now(timezone.utc)
            bucket = roll_hour(db, stats, now)
            bucket["runs"] += 1
            bucket["failed"] += 1
            stats["hour"] = bucket
            stats["failed_total"] = stats.get("failed_total", 0) + 1
            stats["last_failure_at"] = now.isoformat()
            meta_set(db, RUN_STATS_KEY, stats)
    except Exception:  # noqa: BLE001 - the failure itself is already logged at <3>
        pass


def record_run(db, now: datetime, duration: float, changed: bool, summary_interval: float, slow_threshold: float,
               snmp_unavailable: bool, failed: bool = False) -> list[tuple[int, str]]:
    """Update run statistics; return (journald level, text) messages: slow runs, streak ends, periodic summary.

    slow_consecutive / slow_max_consecutive / slow_total let WORKLOG report repeated slow runs (--run-stats).
    """
    stats = meta_get(db, RUN_STATS_KEY) or {}
    window = stats.get("window") or {"started_at": now.isoformat(), "runs": 0, "changed": 0, "total_ms": 0,
                                     "max_ms": 0, "slow": 0, "snmp_unavailable_runs": 0}
    ms = round(duration * 1000)
    bucket = roll_hour(db, stats, now)
    bucket["runs"] += 1
    bucket["total_ms"] += ms
    bucket["max_ms"] = max(bucket["max_ms"], ms)
    bucket["failed"] += failed
    bucket["slow"] += duration >= slow_threshold
    stats["hour"] = bucket
    window["runs"] += 1
    window["changed"] += changed
    window["total_ms"] += ms
    window["max_ms"] = max(window["max_ms"], ms)
    window["snmp_unavailable_runs"] += snmp_unavailable
    messages = []
    if duration >= slow_threshold:
        stats["slow_consecutive"] = stats.get("slow_consecutive", 0) + 1
        stats["slow_total"] = stats.get("slow_total", 0) + 1
        stats["slow_max_consecutive"] = max(stats.get("slow_max_consecutive", 0), stats["slow_consecutive"])
        stats["last_slow_at"] = now.isoformat()
        window["slow"] += 1
        messages.append((4, f"slow_run duration_ms={ms} threshold_s={slow_threshold:g} "
                            f"consecutive={stats['slow_consecutive']} slow_total={stats['slow_total']}"))
    elif stats.get("slow_consecutive"):
        messages.append((5, f"slow_streak_end consecutive={stats['slow_consecutive']}"))
        stats["last_slow_streak"] = stats["slow_consecutive"]
        stats["slow_consecutive"] = 0
    stats.setdefault("slow_consecutive", 0)
    stats.setdefault("slow_total", 0)
    stats.setdefault("slow_max_consecutive", 0)
    elapsed = (now - datetime.fromisoformat(window["started_at"])).total_seconds()
    if elapsed >= summary_interval:
        messages.append((5, f"summary runs={window['runs']} changed={window['changed']} "
                            f"avg_ms={window['total_ms'] // window['runs']} max_ms={window['max_ms']} "
                            f"slow={window['slow']} snmp_unavailable_runs={window['snmp_unavailable_runs']} "
                            f"since={window['started_at']}"))
        window = None
    stats["window"] = window
    stats["last_run_at"], stats["last_duration_ms"] = now.isoformat(), ms
    meta_set(db, RUN_STATS_KEY, stats)
    return messages


if __name__ == "__main__":
    main()
