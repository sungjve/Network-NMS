"""Synthetic tests: link + OSPF merge keeps the id of the earliest event (time, then event_id),
independent of arrival order (changed 2026-11-19, same rule as the topology representative)."""
import importlib.util
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = load("incident_builder")
state = load("incident_state")
DEVICES = {"192.168.255.2": "n9k-1"}
NOW = datetime(2026, 11, 17, 9, 0, 0, tzinfo=timezone.utc)
NEIGHBORS = ("device,interface,vrf,process,neighbor,verified_at,source\n"
             "n9k-1,Ethernet1/2,lab,1,10.0.0.1,2026-11-17,synthetic\n"
             "n9k-1,Ethernet1/2,lab,1,10.0.0.2,2026-11-17,synthetic\n")
LINK = "%ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface Eth1/2 is down (Link failure)"
OSPF1 = "%OSPF-5-ADJCHANGE: Nbr 10.0.0.1 on Eth1/2 went DOWN, VRF lab"
OSPF2 = "%OSPF-5-NBRSTATE: Process 1, Nbr 10.0.0.2 on Eth1/2 from FULL to DOWN, VRF lab"


def event(raw, second):
    return {"source_ip": "192.168.255.2", "received_at": f"2026-11-17T17:00:{second:02d}+09:00",
            "device_time_text": f"2026 Nov 17 08:00:{second:02d} UTC", "raw": raw}


def mapping():
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "n.csv"
        path.write_text(NEIGHBORS)
        return builder.neighbor_inventory(path)


MAPPING = mapping()


def build(rows):
    return builder.analyze(rows, DEVICES, MAPPING)[0]


def event_id(rows, raw, second):
    found = [e for i in build(rows) for e in i["evidence"] if e["raw"] == raw and e["time"].endswith(f":{second:02d}Z")]
    assert len(found) == 1, found
    return found[0]["event_id"]


def shape(incidents):
    return sorted((i["incident_id"], i["kind"], i["device"], i["interface"], i["status"],
                   sorted(e["event_id"] for e in i["evidence"]), state.analysis_hash(i)) for i in incidents)


class LinkOspfOrderTest(unittest.TestCase):
    def assert_order_independent(self, rows, expected_id):
        results = [shape(build(order)) for order in (rows, list(reversed(rows)), rows[1:] + rows[:1])]
        self.assertEqual(len(results[0]), 1, results[0])
        self.assertEqual(results[0][0][0], expected_id)
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0], results[2])

    def test_earlier_link_arriving_after_ospf(self):
        rows = [event(OSPF1, 11), event(LINK, 10), event(OSPF2, 12)]
        self.assert_order_independent(rows, event_id(rows, LINK, 10))
        incident = build(rows)[0]
        self.assertEqual((incident["kind"], incident["device"], incident["interface"]),
                         ("interface_link_failure", "n9k-1", "Ethernet1/2"))
        # Processed in time order the OSPF event only joins the link incident: it was never an id here.
        self.assertIn(event_id(rows, OSPF1, 11), {e["event_id"] for e in incident["evidence"]})

    def test_earlier_ospf_arriving_after_link(self):
        rows = [event(LINK, 10), event(OSPF1, 8), event(OSPF2, 12)]
        self.assert_order_independent(rows, event_id(rows, OSPF1, 8))
        self.assertEqual(build(rows)[0]["kind"], "interface_link_failure")  # root stays the link

    def test_same_second_tie_uses_smallest_event_id(self):
        rows = [event(LINK, 10), event(OSPF1, 10)]
        self.assert_order_independent(rows, min(event_id(rows, LINK, 10), event_id(rows, OSPF1, 10)))

    def test_id_change_moves_state(self):
        db = sqlite3.connect(":memory:")
        state.ensure_schema(db)
        first = build([event(OSPF1, 11)])  # OSPF alone arrives first
        state.reconcile(db, first, NOW)
        old_id = first[0]["incident_id"]
        version = state.ai_claim(db, old_id, NOW)
        state.ai_finish(db, old_id, version, True, NOW)
        state.notify_done(db, old_id, state.notify_claim(db, old_id), True, NOW, message_id="m-ospf")
        merged = build([event(OSPF1, 11), event(LINK, 10)])  # earlier link arrives later
        new_id = merged[0]["incident_id"]
        self.assertNotEqual(new_id, old_id)
        self.assertIn(old_id, {e["event_id"] for e in merged[0]["evidence"]})  # state follows the event
        state.reconcile(db, merged, NOW + timedelta(minutes=1))
        rows = {r["incident_id"]: r for r in state.rows(db)}
        self.assertEqual((rows[old_id]["lifecycle"], rows[old_id]["successor_id"]), ("superseded", new_id))
        alias = db.execute("SELECT reason FROM incident_alias WHERE old_id = ?", (old_id,)).fetchone()
        self.assertEqual(alias, ("earlier_root",))
        self.assertEqual((rows[new_id]["discord_message_id"], rows[new_id]["analysis_version"]), ("m-ospf", 2))
        self.assertEqual(state.notify_due(rows[new_id]), "updated")
        self.assertEqual(state.resolve(db, old_id), new_id)
        self.assertEqual(state.reconcile(db, build([event(LINK, 10), event(OSPF1, 11)]), NOW)["changes"], 0)

    def test_legacy_marker_with_old_id_still_attaches(self):
        rows = [event(OSPF1, 11), event(LINK, 10)]
        old_id = build(rows[:1])[0]["incident_id"]
        marker = event(f"%EEM_ACTION-5-NOTIF: NMSDIAG {old_id}", 40)
        incident = build(rows + [marker])[0]
        self.assertNotEqual(incident["incident_id"], old_id)
        self.assertIn("explicit_eem_event_reference", {e["association"] for e in incident["evidence"]})


if __name__ == "__main__":
    unittest.main()
