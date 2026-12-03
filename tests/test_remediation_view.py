import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import incident_state  # noqa: E402
import remediation_view as view  # noqa: E402


def incident(intf, t, cause="bpduguard", device="1F1"):
    return {"incident_id": intf, "kind": "interface_link_failure", "device": device, "interface": intf, "time": t,
            "status": "open", "targets": [],
            "evidence": [{"device": device, "message_code": "PM-4-ERR_DISABLE", "err_disabled": cause, "time": t}]}


def line(event_id, phase, ts, intf="Et2/1", job="recover", status=None, **extra):
    row = {"ts": ts, "event_id": event_id, "device": "1F1", "job": job, "intf": intf, "ports": [], "phase": phase,
           "status": status or ("running" if phase == "start" else "recovered"), "mode": "auto", **extra}
    return json.dumps(row)


class RemediationViewTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / view.FILE_NAME

    def tearDown(self):
        self.dir.cleanup()

    def write(self, *lines):
        self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_port_key(self):
        self.assertEqual(view.port_key("Ethernet2/1"), "et2/1")
        self.assertEqual(view.port_key("Et2/1"), "et2/1")
        self.assertEqual(view.port_key("Port-channel11"), "po11")

    def test_single_port_auto_recovered(self):
        # 2026-12-02 13:58 S2: block 04:58:39Z, job 13:59:10 KST, recovered 14:00:09 KST
        self.write(line("rem-1", "start", "2026-12-02T13:59:10+09:00"),
                   line("rem-1", "end", "2026-12-02T14:00:09+09:00", duration_sec=59.1))
        rows = [incident("Ethernet2/1", "2026-12-02T04:58:39Z")]
        self.assertEqual(view.mark(rows, self.path), 1)
        self.assertEqual(rows[0]["port_block"], {"cause": "bpduguard", "loop": False, "loop_ports": []})
        self.assertEqual((rows[0]["remediation"]["status"], rows[0]["remediation"]["mode"], rows[0]["remediation"]["duration_sec"]),
                         ("recovered", "auto", 59.1))

    def test_running_then_reblocked(self):
        self.write(line("rem-2", "start", "2026-12-02T09:57:34+09:00"))
        rows = [incident("Ethernet2/1", "2026-12-02T00:57:28Z")]
        view.mark(rows, self.path)
        self.assertEqual(rows[0]["remediation"]["status"], "running")
        self.write(line("rem-2", "start", "2026-12-02T09:57:34+09:00"),
                   line("rem-2", "end", "2026-12-02T09:58:34+09:00", status="reblocked"))
        rows = [incident("Ethernet2/1", "2026-12-02T00:57:28Z")]
        view.mark(rows, self.path)
        self.assertEqual(rows[0]["remediation"]["status"], "reblocked")

    def test_loop_two_ports_then_approved_recovery(self):
        self.write(line("diag-9", "start", "2026-12-02T10:02:00+09:00", intf="", job="loop", ports=["Et2/3", "Et2/2"]),
                   line("diag-9", "end", "2026-12-02T10:02:18+09:00", intf="", job="loop", status="ok", ports=["Et2/3", "Et2/2"]),
                   line("rem-manual-1", "start", "2026-12-02T10:03:19+09:00", intf="Et2/2", mode="manual", approved_by="User"),
                   line("rem-manual-1", "end", "2026-12-02T10:04:19+09:00", intf="Et2/2", mode="manual", approved_by="User"))
        rows = [incident("Ethernet2/3", "2026-12-02T01:01:55Z"), incident("Ethernet2/2", "2026-12-02T01:01:56Z")]
        view.mark(rows, self.path)
        for row in rows:
            self.assertTrue(row["port_block"]["loop"])
            self.assertEqual(row["port_block"]["loop_ports"], ["Ethernet2/2", "Ethernet2/3"])
        self.assertEqual((rows[0]["remediation"]["job"], rows[0]["remediation"]["status"]), ("loop", "ok"))
        self.assertEqual((rows[1]["remediation"]["mode"], rows[1]["remediation"]["approved_by"]), ("manual", "User"))

    def test_job_belongs_to_its_own_block_only(self):
        # 2026-12-02 replay: 13:51:55 block (skipped, admin change) took the 13:59:10 job of the 13:58:39 block
        self.write(line("rem-5", "start", "2026-12-02T13:59:10+09:00"),
                   line("rem-5", "end", "2026-12-02T14:00:09+09:00"))
        rows = [incident("Ethernet2/1", "2026-12-02T04:51:55Z"), incident("Ethernet2/1", "2026-12-02T04:58:39Z")]
        rows[1]["incident_id"] = "second"
        self.assertEqual(view.mark(rows, self.path), 1)
        self.assertNotIn("remediation", rows[0])
        self.assertEqual(rows[1]["remediation"]["event_id"], "rem-5")

    def test_other_device_port_or_old_job_not_matched(self):
        self.write(line("rem-3", "start", "2026-12-02T08:00:00+09:00"),           # before the block
                   line("rem-4", "start", "2026-12-02T09:57:34+09:00", intf="Et2/3"))  # other port
        rows = [incident("Ethernet2/1", "2026-12-02T00:57:28Z"), incident("Ethernet2/1", "2026-12-02T00:57:28Z", device="1F2")]
        self.assertEqual(view.mark(rows, self.path), 0)
        self.assertNotIn("remediation", rows[0])
        self.assertNotIn("remediation", rows[1])

    def test_no_file_and_non_block_incident(self):
        rows = [incident("Ethernet2/1", "2026-12-02T00:57:28Z"),
                {"incident_id": "x", "kind": "interface_link_failure", "device": "CC1", "interface": "Ethernet1/1",
                 "time": "2026-12-02T00:57:28Z", "evidence": [{"device": "CC1", "message_code": "ETHPORT-5-IF_DOWN_LINK_FAILURE"}]}]
        self.assertEqual(view.mark(rows, None), 0)
        self.assertIn("port_block", rows[0])
        self.assertNotIn("port_block", rows[1])
        self.assertEqual(view.mark(rows, self.path), 0)          # missing file: nothing, no error

    def test_pagp_err_disable_is_not_a_loop(self):
        rows = [incident("Ethernet2/1", "2026-12-02T00:57:28Z", cause="pagp-flap"),
                incident("Ethernet2/2", "2026-12-02T00:57:29Z", cause="pagp-flap")]
        view.mark(rows, None)
        self.assertFalse(rows[0]["port_block"]["loop"])

    def test_notify_hash_unchanged_without_remediation(self):
        base = {"status": "open", "targets": []}
        plain = incident_state.notify_hash(base, "a")
        self.assertEqual(plain, incident_state._digest({"analysis": "a", "status": "open", "targets": []}))
        with_result = incident_state.notify_hash({**base, "remediation": {"event_id": "rem-1", "status": "recovered"}}, "a")
        self.assertNotEqual(plain, with_result)
        running = incident_state.notify_hash({**base, "remediation": {"event_id": "rem-1", "status": "running"}}, "a")
        self.assertNotEqual(running, with_result)


if __name__ == "__main__":
    unittest.main()
