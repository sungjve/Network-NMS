"""Incident state kept between incident_builder runs (design approved 2026-11-19).

Incident snapshots stay a pure function of the stored records. This module only keeps the values that must
survive between runs, in the same SQLite file:
  incident_state      one row per incident id: hashes, analysis version, AI state, Discord message/notification
  incident_alias      old incident id -> current id (chains are kept pointing at the latest id)
  incident_state_log  append-only audit of what reconcile / workers changed

analysis_hash decides AI re-analysis (cause-relevant evidence only; no status, no per-target recovery state,
except recurrence/flapping). notify_hash = analysis_hash + incident status + per-target current state and
decides notification edits. reconcile() writes nothing when nothing changed, so re-runs and cursor rewinds
leave the tables byte-identical. AI and Discord are never called from here.
"""

import hashlib
import json
from datetime import datetime, timedelta, timezone

HASH_SCHEMA = 1
FLAP_DOWN_OBSERVATIONS = 3          # a target with this many down observations is "flapping"
AI_MAX_ATTEMPTS = 3
AI_BACKOFF_SEC = (60, 300, 900)     # wait after failed attempt 1, 2 (3 = give up for this version)
AI_RUNNING_TIMEOUT_SEC = 600        # a claim older than this counts as a failed attempt
AI_FIRST_WAIT_SEC = 60              # first analysis at the latest this long after detection (2026-11-19)
# 2026-11-23 (WAN2 reload gave 8 incidents and 7 calls): one AI analysis per burst of incidents, never re-analysed.
# A new incident joins the burst whose last member was detected within AI_GROUP_GAP_SEC (and whose leader within
# AI_GROUP_MAX_SEC). Only the leader is called, once the burst has been quiet for AI_GROUP_GAP_SEC (at the latest
# AI_GROUP_MAX_SEC after the leader); members show the leader's result. Proposals (INTEGRATION_CHECKLIST F-26).
AI_GROUP_GAP_SEC = 90
AI_GROUP_MAX_SEC = 300
# 2026-12-02: a BPDU Guard port block (incident["port_block"], remediation_view.py) has a known cause and its own AI rules.
# It never shares an AI burst with other incidents (S1 rehearsal: the loop joined an unrelated CC2 Po30 burst and the AI
# answered about CC2). Port blocks of one device still share one burst (the two loop ports). They skip the SNMP wait and
# their burst is quiet after PORT_BLOCK_GAP_SEC (loop ports block within 10 s).
PORT_BLOCK_GAP_SEC = 15


def burst_key(incident: dict | None) -> tuple:
    """Incidents may share an AI burst only with the same key."""
    if incident and incident.get("port_block"):
        return ("port_block", incident.get("device"))
    return ("general",)
NOTIFY_MAX_ATTEMPTS = 3              # failed attempts per notification before giving up (non-critical states)
NOTIFY_BACKOFF_SEC = (60, 300, 900)  # wait after failed attempt 1, 2, 3
NOTIFY_PERSIST_SEC = 900             # detected / recovered keep retrying at this interval after that
NOTIFY_PERSISTENT = {"detected", "recovered"}
NOTIFY_STATES = ("detected", "updated", "partial_recovery", "recovered", "reclassified", "merged")

COLUMNS = ("incident_id", "lifecycle", "successor_id", "root_time", "kind", "status", "hash_schema",
           "analysis_hash", "analysis_snmp_part", "notify_hash", "analysis_version", "analyzed_hash",
           "ai_status", "ai_attempts", "ai_next_retry_at", "ai_last_error", "ai_updated_at", "detected_at",
           "ai_ready_at", "ai_group",
           "discord_message_id", "notified_state", "notified_hash", "notified_ai_version", "notified_ai_status", "notified_at",
           "notify_attempts", "notify_last_error", "notify_failed_key", "notify_next_retry_at", "updated_at")

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS incident_state (
  incident_id         TEXT PRIMARY KEY,
  lifecycle           TEXT NOT NULL CHECK (lifecycle IN ('active','superseded','merged','orphaned')),
  successor_id        TEXT,
  root_time           TEXT NOT NULL,
  kind                TEXT NOT NULL,
  status              TEXT NOT NULL,
  hash_schema         INTEGER NOT NULL,
  analysis_hash       TEXT NOT NULL,
  analysis_snmp_part  TEXT NOT NULL,
  notify_hash         TEXT NOT NULL,
  analysis_version    INTEGER NOT NULL,
  analyzed_hash       TEXT,
  ai_status           TEXT NOT NULL CHECK (ai_status IN ('pending','running','success','failed','skipped')),
  ai_attempts         INTEGER NOT NULL DEFAULT 0,
  ai_next_retry_at    TEXT,
  ai_last_error       TEXT,
  ai_updated_at       TEXT,
  detected_at         TEXT,
  ai_ready_at         TEXT,
  ai_group            TEXT,
  discord_message_id  TEXT,
  notified_state      TEXT CHECK (notified_state IN ({",".join(f"'{s}'" for s in NOTIFY_STATES)})),
  notified_hash       TEXT,
  notified_ai_version INTEGER,
  notified_ai_status  TEXT,
  notified_at         TEXT,
  notify_attempts     INTEGER NOT NULL DEFAULT 0,
  notify_last_error   TEXT,
  notify_failed_key   TEXT,
  notify_next_retry_at TEXT,
  updated_at          TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS incident_alias (
  old_id TEXT PRIMARY KEY, current_id TEXT NOT NULL, reason TEXT NOT NULL, at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS incident_state_log (
  seq INTEGER PRIMARY KEY, at TEXT NOT NULL, incident_id TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL
);
"""


# ---------------------------------------------------------------- hashes

def _digest(value) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _target_key(target: dict) -> list:
    return [target.get(k) for k in ("device", "kind", "scope", "interface", "neighbor", "vrf", "process")]


def _recurred(incident: dict) -> set:
    """Entity keys that went down again after a recovery inside this incident (evidence is time ordered)."""
    seen_recovery, recurred = set(), set()
    for event in incident.get("evidence", []):
        key = tuple(event.get(k) for k in ("device", "kind", "scope", "vrf", "process"))
        if event.get("state") == "recovered":
            seen_recovery.add(key)
        elif event.get("state") == "active" and key in seen_recovery:
            recurred.add(key)
    return recurred


def analysis_core(incident: dict) -> dict:
    """Cause-relevant evidence without SNMP. No status, no current per-target state, no times or ids."""
    recurred = _recurred(incident)
    targets = sorted([*_target_key(t), t.get("counts_for_status", True),
                      t.get("down_observations", 0) >= FLAP_DOWN_OBSERVATIONS,
                      tuple(t.get(k) for k in ("device", "kind", "scope", "vrf", "process")) in recurred]
                     for t in incident.get("targets", []))
    topology = incident.get("topology")
    if topology:
        topology = {
            "assessment": topology.get("assessment", []),  # peak-based; does not change on recovery
            "links": sorted([l.get("a_device"), l.get("a_if"), l.get("b_device"), l.get("b_if"),
                             l.get("link_role"), l.get("verified")] for l in topology.get("links", [])),
            "bundles": sorted([b.get("bundle"), b.get("vpc_id"), b.get("link_role"), b.get("members_total"),
                               b.get("members_down_peak"), b.get("peak_state"), b.get("verified")]
                              for b in topology.get("bundles", [])),
            "candidates": sorted([c.get("device"), c.get("links_down"), c.get("links_total"), c.get("neighbors"),
                                  c.get("confirmed")] for c in topology.get("device_failure_candidates", [])),
            "relations": sorted({r.get("relation") for r in topology.get("relations", [])}),
            "unverified": topology.get("unverified_links_used"),
        }
    diagnostics = incident.get("diagnostics") or {}
    return {
        "kind": incident.get("kind"),
        # The root event is not hashed: which event becomes root/id can depend on arrival order (topology merge
        # winner = first arrived). The target set below already carries every device/interface.
        "targets": targets,
        "topology": topology,
        "diagnostics": {"status": diagnostics.get("status"),
                        "items": sorted([i.get("trig"), i.get("if"), i.get("part"), i.get("out")]
                                        for i in diagnostics.get("items", []))},
        "association_candidates": len(incident.get("association_candidates", [])),
        # 2026-11-23: only present when config work is near the incident, so other incidents keep their hash
        **({"config_work": sorted({n.get("device") for n in incident["config_activity"].get("nearest", [])})}
           if incident.get("config_activity") else {}),
    }


def snmp_part(incident: dict) -> str | None:
    """Digest of SNMP judgements; None when the source was unavailable (caller keeps the previous part)."""
    evidence = incident.get("snmp_evidence")
    if not evidence:
        return "none"
    if evidence.get("status") == "unavailable":
        return None
    rows = []
    for row in evidence.get("interfaces", []):
        head = [row.get("device"), row.get("ifName"), row.get("role"), row.get("status")]
        if row.get("status") == "missing":
            rows.append(head)
            continue
        errors = {k: (v > 0 if isinstance(v, (int, float)) else v) for k, v in (row.get("errors") or {}).items()}
        rows.append(head + [row.get(k) for k in ("syslog_vs_snmp", "oper_before", "traffic_change", "counter_invalid",
                                                 "counter_reset", "counter_suspect", "after_window_complete")]
                    + [bool(row.get("gaps")), sorted(errors.items())])
    return _digest(sorted(rows, key=json.dumps))


def analysis_hash(incident: dict, snmp: str | None = None) -> str:
    part = snmp_part(incident) if snmp is None else snmp
    return _digest({"schema": HASH_SCHEMA, "core": analysis_core(incident),
                    "snmp": "unavailable" if part is None else part})


def notify_hash(incident: dict, analysis: str) -> str:
    body = {"analysis": analysis, "status": incident.get("status"),
            "targets": sorted([*_target_key(t), t.get("state")] for t in incident.get("targets", []))}
    if remediation := incident.get("remediation"):
        # 2026-12-02: a new automation result edits the Discord message. Only when present, so other hashes stay the same.
        body["remediation"] = [remediation.get("event_id"), remediation.get("status")]
    if (incident.get("port_block") or {}).get("loop"):
        body["loop"] = True
    return _digest(body)


# ---------------------------------------------------------------- storage helpers

def ensure_schema(db) -> None:
    db.executescript(SCHEMA)
    present = {row[1] for row in db.execute("PRAGMA table_info(incident_state)")}
    for column in ("detected_at", "ai_ready_at", "notify_failed_key", "notify_next_retry_at",
                   "notified_ai_status", "ai_group"):  # added 2026-11-19 (ai_group 2026-11-23)
        if column not in present:
            db.execute(f"ALTER TABLE incident_state ADD COLUMN {column} TEXT")
    db.commit()


def snmp_gate_open(incident: dict) -> bool:
    """AI may start once SNMP no longer says snmp_not_yet_updated for any target interface.

    No SNMP evidence (no link targets, or no SNMP source) means there is nothing to wait for. An unavailable
    source keeps the gate closed; the AI_FIRST_WAIT_SEC fallback still opens it.
    """
    evidence = incident.get("snmp_evidence")
    if not evidence:
        return True
    if evidence.get("status") == "unavailable":
        return False
    targets = [row for row in evidence.get("interfaces", []) if row.get("role") == "target"]
    return all(row.get("syslog_vs_snmp") != "snmp_not_yet_updated" for row in targets)


def ai_gate_open(incident: dict) -> bool:
    """First AI analysis: SNMP has left snmp_not_yet_updated AND EEM diagnostics are no longer pending
    (2026-11-19, so the 60-second diagnostics window closing does not cause a second analysis right away).
    The AI_FIRST_WAIT_SEC fallback in reconcile() opens it regardless."""
    return snmp_gate_open(incident) and (incident.get("diagnostics") or {}).get("status") != "pending"


def rows(db) -> list[dict]:
    cursor = db.execute(f"SELECT {', '.join(COLUMNS)} FROM incident_state ORDER BY incident_id")
    return [dict(zip(COLUMNS, row)) for row in cursor]


def _get(db, incident_id: str) -> dict | None:
    row = db.execute(f"SELECT {', '.join(COLUMNS)} FROM incident_state WHERE incident_id = ?", (incident_id,)).fetchone()
    return dict(zip(COLUMNS, row)) if row else None


def _put(db, row: dict) -> None:
    db.execute(f"INSERT OR REPLACE INTO incident_state ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})",
               [row[c] for c in COLUMNS])


def _log(db, at: str, incident_id: str, action: str, **detail) -> None:
    db.execute("INSERT INTO incident_state_log (at, incident_id, action, detail) VALUES (?, ?, ?, ?)",
               (at, incident_id, action, json.dumps(detail, sort_keys=True, ensure_ascii=False)))


def _stamp(now: datetime) -> str:
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    return now.isoformat()


def resolve(db, incident_id: str) -> str:
    """Current incident id for an old one (itself when it never moved)."""
    row = db.execute("SELECT current_id FROM incident_alias WHERE old_id = ?", (incident_id,)).fetchone()
    return row[0] if row else incident_id


# ---------------------------------------------------------------- reconcile

# 2026-11-27 (user decision): EEM lab simulations and "수집 경로 끊김" go to Discord only, never to the AI worker.
AI_SKIP_KINDS = {"eem_test", "collection_path_lost", "change_verification"}  # 2026-12-06: change check = Discord only


def reconcile(db, incidents: list[dict], now: datetime) -> dict:
    """Carry stored state onto the recomputed incidents. Returns counters; writes only real changes.

    Call ensure_schema() first (executescript commits, so it must not run inside the caller's savepoint).
    """
    at = _stamp(now)
    previous = {row["incident_id"]: row for row in rows(db)}
    by_id = {incident["incident_id"]: incident for incident in incidents}
    via_merged, via_event = {}, {}
    for incident in sorted(incidents, key=lambda i: i["incident_id"]):
        for old in incident.get("merged_incident_ids", []):
            via_merged.setdefault(old, incident["incident_id"])
        for event in incident.get("evidence", []):
            via_event.setdefault(event.get("event_id"), incident["incident_id"])

    groups, orphans = {}, []
    for row in previous.values():
        if row["lifecycle"] not in {"active", "orphaned"}:
            continue
        old = row["incident_id"]
        target = old if old in by_id else via_merged.get(old) or via_event.get(old)
        if target is None:
            orphans.append(row)
        else:
            groups.setdefault(target, []).append(row)

    changes, writes, gate_open, keys = 0, {}, {}, {}

    def stage(row):
        writes[row["incident_id"]] = row

    for incident_id, incident in sorted(by_id.items()):
        group = sorted(groups.get(incident_id, []), key=lambda r: (r["incident_id"] != incident_id, r["root_time"],
                                                                    r["incident_id"]))
        primary = group[0] if group else None
        part = snmp_part(incident)
        if part is None:
            part = primary["analysis_snmp_part"] if primary else "unavailable"
        a_hash = analysis_hash(incident, part)
        n_hash = notify_hash(incident, a_hash)
        if primary is None:
            row = {c: None for c in COLUMNS}
            row.update(incident_id=incident_id, lifecycle="active", analysis_version=1,
                       ai_status="skipped" if incident.get("kind") in AI_SKIP_KINDS else "pending",
                       ai_attempts=0, notify_attempts=0, hash_schema=HASH_SCHEMA, detected_at=at)
            _log(db, at, incident_id, "created", analysis_hash=a_hash)
        else:
            row = dict(primary, incident_id=incident_id, lifecycle="active", successor_id=None)
            if primary["incident_id"] != incident_id:
                reason = "merged" if primary["incident_id"] in incident.get("merged_incident_ids", []) else "earlier_root"
                stage(dict(primary, lifecycle="superseded", successor_id=incident_id, discord_message_id=None))
                _alias(db, primary["incident_id"], incident_id, reason, at)
                _log(db, at, incident_id, "id_moved", old_id=primary["incident_id"], reason=reason)
            if primary["lifecycle"] == "orphaned":
                _log(db, at, incident_id, "revived")
                if row["notified_state"] in {"reclassified", "merged"}:
                    row["notified_hash"] = None
            for other in group[1:]:
                stage(dict(other, lifecycle="merged", successor_id=incident_id))
                _alias(db, other["incident_id"], incident_id, "merged", at)
                _log(db, at, incident_id, "merged", old_id=other["incident_id"])
            if row["hash_schema"] != HASH_SCHEMA:  # new hash definition: rebaseline without re-analysis
                if row["notified_hash"] == row["notify_hash"]:
                    row["notified_hash"] = n_hash
                if row["analyzed_hash"] == row["analysis_hash"]:
                    row["analyzed_hash"] = a_hash
                row["hash_schema"] = HASH_SCHEMA
                _log(db, at, incident_id, "rehash_schema", schema=HASH_SCHEMA)
            elif row["analysis_hash"] != a_hash and row["ai_ready_at"] is None and row["ai_status"] != "skipped":
                # 2026-11-23: once AI may start, the incident is analysed once; later changes do not re-analyse.
                row.update(analysis_version=row["analysis_version"] + 1, ai_status="pending", ai_attempts=0,
                           ai_next_retry_at=None, ai_last_error=None)
                _log(db, at, incident_id, "reanalyze", version=row["analysis_version"], analysis_hash=a_hash)
        row.update(root_time=incident.get("time") or "", kind=incident.get("kind") or "",
                   status=incident.get("status") or "", analysis_hash=a_hash, analysis_snmp_part=part, notify_hash=n_hash)
        keys[incident_id] = burst_key(incident)
        if row["ai_ready_at"] is None:
            detected = _parse(row["detected_at"])
            if detected is None or ai_gate_open(incident) or now - detected >= timedelta(seconds=AI_FIRST_WAIT_SEC) \
                    or incident.get("port_block"):
                gate_open[incident_id] = True
        _db_alias_drop(db, incident_id)
        stage(row)

    assign_groups(writes, previous, now, keys)
    for incident_id, row in writes.items():
        if row["lifecycle"] == "active" and row["ai_ready_at"] is None and gate_open.get(incident_id) \
                and group_quiet(writes, row, now, PORT_BLOCK_GAP_SEC if keys.get(incident_id, ("general",))[0] == "port_block"
                                else AI_GROUP_GAP_SEC):
            row["ai_ready_at"] = at
            _log(db, at, incident_id, "ai_ready", version=row["analysis_version"], group=row.get("ai_group"))
    for incident_id, row in writes.items():
        leader = writes.get(row.get("ai_group") or "")
        if row["lifecycle"] != "active" or leader is None or leader is row:
            continue
        if row["ai_ready_at"] is None and leader["ai_ready_at"] is not None:
            row["ai_ready_at"] = at  # never called itself; ready only stops re-analysis of a member
            _log(db, at, incident_id, "ai_grouped", leader=leader["incident_id"])
        if leader["ai_status"] in ("success", "failed") and row["ai_status"] != leader["ai_status"]:
            copy_outcome(row, leader, at)

    for row in orphans:
        if row["lifecycle"] != "orphaned":
            stage(dict(row, lifecycle="orphaned"))
            _log(db, at, row["incident_id"], "orphaned")

    for incident_id, row in writes.items():
        old = previous.get(incident_id)
        if old is not None and all(old[c] == row[c] for c in COLUMNS if c != "updated_at"):
            continue
        row["updated_at"] = at
        _put(db, row)
        changes += 1
    current = rows(db)
    return {"changes": changes, "ai_due": sum(bool(ai_due(r, now)) for r in current),
            "notify_due": sum(bool(notify_due(r)) for r in current)}


def _leader(row: dict) -> str:
    return row.get("ai_group") or row["incident_id"]


def assign_groups(writes: dict, previous: dict, now: datetime, keys: dict | None = None) -> None:
    """AI bursts (2026-11-23). A member whose leader is no longer an active incident follows the leader's successor,
    or becomes its own leader. A new incident (no AI attempt yet, not ready) joins the newest open burst."""
    active = {i: r for i, r in writes.items() if r["lifecycle"] == "active"}
    for row in active.values():
        if row.get("ai_group") and row["ai_group"] != row["incident_id"] and row["ai_group"] not in active:
            successor = (writes.get(row["ai_group"]) or previous.get(row["ai_group"]) or {}).get("successor_id")
            row["ai_group"] = successor if successor in active and successor != row["incident_id"] else None
    for row in active.values():
        if row.get("ai_group") and active.get(row["ai_group"], {}).get("ai_group") not in (None, row["ai_group"]):
            row["ai_group"] = None  # the leader itself joined another burst (merge): start over
    fresh = sorted((r for r in active.values() if r.get("ai_group") is None and r["ai_ready_at"] is None
                    and not r["ai_attempts"] and r.get("detected_at") and r.get("ai_status") != "skipped"),
                   key=lambda r: (r["detected_at"], r["root_time"], r["incident_id"]))
    waiting = {id(r) for r in fresh}
    for row in fresh:
        waiting.discard(id(row))
        detected = _parse(row["detected_at"])
        best = None
        for leader in active.values():
            if id(leader) in waiting or leader is row or _leader(leader) != leader["incident_id"] or not leader.get("detected_at") \
                    or leader.get("ai_status") == "skipped":
                continue
            if keys is not None and keys.get(leader["incident_id"], ("general",)) != keys.get(row["incident_id"], ("general",)):
                continue  # 2026-12-02: port blocks and other incidents never share a burst
            members = [r for r in active.values() if _leader(r) == leader["incident_id"] and r is not row]
            if detected - _parse(leader["detected_at"]) > timedelta(seconds=AI_GROUP_MAX_SEC) \
                    or _parse(leader["detected_at"]) > detected:
                continue
            last = max(_parse(r["detected_at"]) for r in members if r.get("detected_at"))
            if detected - last <= timedelta(seconds=AI_GROUP_GAP_SEC) and (
                    best is None or (leader["detected_at"], leader["incident_id"]) < (best["detected_at"], best["incident_id"])):
                best = leader
        if best is not None:
            row["ai_group"] = best["incident_id"]
        else:
            row["ai_group"] = row["incident_id"]


def group_quiet(writes: dict, row: dict, now: datetime, gap: int = AI_GROUP_GAP_SEC) -> bool:
    """A leader is ready once its burst had no new member for AI_GROUP_GAP_SEC (or AI_GROUP_MAX_SEC passed)."""
    if _leader(row) != row["incident_id"] or row.get("ai_group") is None:
        return row.get("ai_group") is None  # rows without a burst (no detected_at): as before
    detected = [_parse(r["detected_at"]) for r in writes.values()
                if r["lifecycle"] == "active" and _leader(r) == row["incident_id"] and r.get("detected_at")]
    return (now - max(detected) >= timedelta(seconds=gap)
            or now - min(detected) >= timedelta(seconds=AI_GROUP_MAX_SEC))


def copy_outcome(row: dict, leader: dict, at: str) -> None:
    """A burst member shows the leader's AI outcome (same analyzed_hash, so the stored result is found)."""
    row.update(ai_status=leader["ai_status"], analyzed_hash=leader["analyzed_hash"], ai_last_error=leader["ai_last_error"],
               ai_updated_at=at)


def members(all_rows: list[dict], leader_id: str) -> list[dict]:
    """Active members of a burst other than the leader."""
    return [r for r in all_rows if r["lifecycle"] == "active" and r.get("ai_group") == leader_id
            and r["incident_id"] != leader_id]


def _alias(db, old_id: str, current_id: str, reason: str, at: str) -> None:
    db.execute("UPDATE incident_alias SET current_id = ? WHERE current_id = ?", (current_id, old_id))
    db.execute("INSERT OR REPLACE INTO incident_alias (old_id, current_id, reason, at) VALUES (?, ?, ?, ?)",
               (old_id, current_id, reason, at))


def _db_alias_drop(db, incident_id: str) -> None:
    db.execute("DELETE FROM incident_alias WHERE old_id = ?", (incident_id,))  # the id is current again


# ---------------------------------------------------------------- AI worker side

def _parse(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text) if text else None


def parse_start_after(value) -> datetime | None:
    """config start_after (notify.yaml / ai.yaml): ISO 8601 with offset. Empty = no cutoff."""
    if not value:
        return None
    stamp = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if stamp.tzinfo is None:
        raise ValueError(f"start_after needs an offset: {value}")
    return stamp.astimezone(timezone.utc)


def started(row: dict, start_after: datetime | None) -> bool:
    """False for an incident detected before the cutoff: the workers leave it alone (its row is not changed)."""
    if start_after is None:
        return True
    detected = _parse(row.get("detected_at"))
    return detected is not None and detected >= start_after


def ai_due(row: dict, now: datetime) -> bool:
    """Due for the (later) AI worker. The builder only marks readiness (ai_ready_at); it never calls AI."""
    if row["lifecycle"] != "active" or row.get("ai_ready_at") is None:
        return False
    if row.get("ai_group") not in (None, row["incident_id"]):
        return False  # burst member: the leader's single analysis covers it (2026-11-23)
    if row["ai_status"] == "pending":
        retry = _parse(row["ai_next_retry_at"])
        return retry is None or retry <= now
    if row["ai_status"] == "running":
        started = _parse(row["ai_updated_at"])
        return (started is None or now - started > timedelta(seconds=AI_RUNNING_TIMEOUT_SEC)) \
            and row["ai_attempts"] < AI_MAX_ATTEMPTS
    return False


AI_CAP_ERROR = "daily_cap"


def ai_effective_status(row: dict) -> str:
    """ai_status as the notification side sees it: a pending row deferred by the daily call cap is "capped"."""
    if row.get("ai_status") == "pending" and row.get("ai_last_error") == AI_CAP_ERROR:
        return "capped"
    return row.get("ai_status")


def ai_defer_cap(db, incident_id: str, now: datetime, until: datetime) -> bool:
    """Daily call cap reached: keep the incident pending (no attempt counted) and retry after `until`."""
    row = _get(db, incident_id)
    if row is None or row["ai_status"] != "pending" or not ai_due(row, now):
        return False
    at = _stamp(now)
    row.update(ai_last_error=AI_CAP_ERROR, ai_next_retry_at=until.isoformat(), ai_updated_at=at, updated_at=at)
    _put(db, row)
    _log(db, at, incident_id, "ai_daily_cap", until=until.isoformat())
    return True


def ai_claim(db, incident_id: str, now: datetime) -> int | None:
    """Mark running and return the analysis_version to analyze; None when not due."""
    row = _get(db, incident_id)
    if row is None or not ai_due(row, now):
        return None
    row.update(ai_status="running", ai_attempts=row["ai_attempts"] + 1, ai_updated_at=_stamp(now),
               ai_next_retry_at=None, updated_at=_stamp(now))
    _put(db, row)
    _log(db, _stamp(now), incident_id, "ai_claim", version=row["analysis_version"], attempt=row["ai_attempts"])
    return row["analysis_version"]


def ai_finish(db, incident_id: str, version: int, ok: bool, now: datetime, error: str | None = None) -> bool:
    """Record an AI outcome. Results for an older analysis_version are discarded (returns False)."""
    row = _get(db, incident_id)
    at = _stamp(now)
    if row is None or row["analysis_version"] != version or row["ai_status"] != "running":
        _log(db, at, incident_id, "ai_stale", version=version)
        return False
    if ok:
        row.update(ai_status="success", analyzed_hash=row["analysis_hash"], ai_last_error=None)
    elif row["ai_attempts"] >= AI_MAX_ATTEMPTS:
        row.update(ai_status="failed", ai_last_error=(error or "")[:200])
    else:
        wait = AI_BACKOFF_SEC[min(row["ai_attempts"], len(AI_BACKOFF_SEC)) - 1]
        row.update(ai_status="pending", ai_last_error=(error or "")[:200],
                   ai_next_retry_at=(now + timedelta(seconds=wait)).isoformat())
    row.update(ai_updated_at=at, updated_at=at)
    _put(db, row)
    _log(db, at, incident_id, "ai_success" if ok else "ai_failure", version=version, attempt=row["ai_attempts"])
    if row["ai_status"] in ("success", "failed"):
        for member in members(rows(db), incident_id):
            copy_outcome(member, row, at)
            member["updated_at"] = at
            _put(db, member)
            _log(db, at, member["incident_id"], "ai_group_outcome", leader=incident_id, status=row["ai_status"])
    return True


# ---------------------------------------------------------------- notification worker side

def _wanted(row: dict) -> str | None:
    if row["lifecycle"] == "active":
        return {"recovered": "recovered", "partial_recovery": "partial_recovery"}.get(
            row["status"], "detected" if row["notified_state"] is None else "updated")
    if row["lifecycle"] == "merged":
        return "merged" if row["discord_message_id"] else None
    if row["lifecycle"] == "orphaned":
        return "reclassified" if row["discord_message_id"] else None
    return None


def notify_due(row: dict) -> str | None:
    """Notification state to send now, or None. Detection does not wait for AI; an AI result, a final AI failure or a
    daily-cap deferral edits the message (once per analysis version and AI state)."""
    wanted = _wanted(row)
    if wanted is None:
        return None
    if row["lifecycle"] != "active":
        return wanted if row["notified_state"] != wanted else None
    # An AI result (success) or a final AI failure edits the same message once per analysis version.
    ai_state = ai_effective_status(row)
    ai_new = ai_state in ("success", "failed", "capped") and (
        row["notified_ai_version"] != row["analysis_version"] or row.get("notified_ai_status") != ai_state)
    if row["notified_state"] is None or row["notified_hash"] != row["notify_hash"] or ai_new:
        return wanted
    return None


def _notify_key(state: str, notify_hash: str | None) -> str:
    return json.dumps([state, notify_hash])


def notify_ready(row: dict, now: datetime) -> str | None:
    """notify_due() plus the retry schedule. Attempts are counted per (state, notify_hash): a new notification
    starts fresh. detected / recovered never give up (every NOTIFY_PERSIST_SEC after the backoff); other states
    give up after NOTIFY_MAX_ATTEMPTS failures."""
    wanted = notify_due(row)
    if wanted is None:
        return None
    if row.get("notify_failed_key") != _notify_key(wanted, row["notify_hash"]):
        return wanted
    if row["notify_attempts"] >= NOTIFY_MAX_ATTEMPTS and wanted not in NOTIFY_PERSISTENT:
        return None
    retry = _parse(row.get("notify_next_retry_at"))
    return wanted if retry is None or retry <= now else None


def notify_claim(db, incident_id: str) -> dict | None:
    row = _get(db, incident_id)
    wanted = notify_due(row) if row else None
    if wanted is None:
        return None
    return {"state": wanted, "notify_hash": row["notify_hash"], "message_id": row["discord_message_id"],
            "ai_version": row["analysis_version"] if ai_effective_status(row) in ("success", "failed", "capped") else None,
            "ai_status": ai_effective_status(row) if ai_effective_status(row) in ("success", "failed", "capped") else None}


def notify_done(db, incident_id: str, claim: dict, ok: bool, now: datetime, message_id: str | None = None,
                error: str | None = None) -> dict:
    """Record a send result. Returns {"gave_up": bool} (True once, when a non-critical state stops retrying)."""
    row = _get(db, incident_id)
    at = _stamp(now)
    if row is None:
        return {"gave_up": False}
    gave_up = False
    if ok:
        row.update(notified_state=claim["state"], notified_hash=claim["notify_hash"],
                   notified_ai_version=claim["ai_version"], notified_ai_status=claim.get("ai_status"), notified_at=at,
                   notify_attempts=0, notify_last_error=None,
                   notify_failed_key=None, notify_next_retry_at=None,
                   discord_message_id=message_id or row["discord_message_id"])
    else:
        key = _notify_key(claim["state"], claim["notify_hash"])
        attempts = (row["notify_attempts"] if row.get("notify_failed_key") == key else 0) + 1
        wait = NOTIFY_BACKOFF_SEC[attempts - 1] if attempts <= len(NOTIFY_BACKOFF_SEC) else NOTIFY_PERSIST_SEC
        gave_up = attempts >= NOTIFY_MAX_ATTEMPTS and claim["state"] not in NOTIFY_PERSISTENT
        row.update(notify_attempts=attempts, notify_last_error=(error or "")[:200], notify_failed_key=key,
                   notify_next_retry_at=None if gave_up else (now + timedelta(seconds=wait)).isoformat())
        if message_id:  # a replacement message was created before the failure was known
            row["discord_message_id"] = message_id
    row["updated_at"] = at
    _put(db, row)
    _log(db, at, incident_id, "notify_sent" if ok else ("notify_gave_up" if gave_up else "notify_failure"),
         state=claim["state"])
    return {"gave_up": gave_up}
