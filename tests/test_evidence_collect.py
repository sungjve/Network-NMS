"""Evidence collection and its GPT part (2026-12-01). No device, no container: the runner is a function."""
import importlib.util
import json
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from test_ai_analyze import GOOD, SECRET, FakeServer, Pipe, completion

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ec, ai = load("evidence_collect"), load("ai_analyze")
NOW = datetime(2026, 12, 1, 1, 0, tzinfo=timezone.utc)
CONFIG = ec.load_config() | {"only_os": [], "ai_feed": False, "telnet_devices": []}  # tests do not follow the production switches
INV = {d: {"device": d, "source_ip": "192.0.2.9", "os": o, "role": r} for d, o, r in
       (("CC1", "nxos", "core"), ("1F1", "ios", "access"), ("ASA", "asa", "firewall"), ("WAN1", "ios", "wan"))}
INCIDENT = {"incident_id": "ab" * 10, "kind": "interface_link_failure", "status": "open",
            "targets": [{"device": "CC1", "interface": "Ethernet1/4", "state": "active"}, {"device": "WAN1", "interface": "Ethernet1/0", "state": "active"}],
            "topology": {"links": [{"a_device": "1F1", "b_device": "CC1"}]}}


def good(jobs):
    return {d: {"results": [{"item": c, "stdout": f"out of {c}", "failed": False} for c in commands]} for d, commands in jobs.items()}


class CommandTest(unittest.TestCase):
    def test_only_plain_show_commands(self):
        for bad in ("configure terminal", "show running-config", "show run", "show startup-config", "show tech-support", "show clock | include x",
                    "show clock ; reload", "show clock\nreload", "reload", "show file > x", "Show clock", "show  `x`"):
            with self.assertRaises(ValueError, msg=bad):
                ec.check_command(bad)

    def test_every_configured_command_passes(self):
        incident = {"targets": [{"device": "X", "interface": "Ethernet1/4"}]}
        for kind in CONFIG["commands"]["kinds"]:
            for os_name in ec.NETWORK_OS:
                for command in ec.commands_for(incident | {"kind": kind}, "X", os_name, CONFIG):
                    self.assertNotIn("<", command)

    def test_interface_names_cannot_inject(self):
        incident = {"kind": "interface_link_failure", "targets": [{"device": "X", "interface": "Ethernet1/4 ; reload"}, {"device": "X", "interface": "Ethernet1/5"}]}
        lines = ec.commands_for(incident, "X", "nxos", CONFIG)
        self.assertIn("show interface Ethernet1/5", lines)
        self.assertFalse(any("reload" in c for c in lines))

    def test_playbook_has_no_configuration_module(self):
        text = (ROOT / "ansible/playbooks/collect.yml").read_text(encoding="utf-8")
        modules = set(re.findall(r"^      ?(ansible\.[a-z_.]+|cisco\.[a-z_.]+):", text, re.M))
        self.assertEqual(modules, {"ansible.builtin.assert", "ansible.netcommon.cli_command", "ansible.builtin.copy"})
        self.assertNotIn("config", " ".join(modules))
        self.assertEqual(sorted(p.name for p in (ROOT / "ansible/playbooks").iterdir()), ["backup.yml", "backup_telnet.yml", "collect.yml", "collect_telnet.yml", "port_recover_telnet.yml"])
        telnet = (ROOT / "ansible/playbooks/collect_telnet.yml").read_text(encoding="utf-8")
        self.assertIn("reject('match', '^show [A-Za-z0-9 ./_:-]+$')", telnet)
        self.assertNotRegex(telnet, r"configure|shutdown")
        # the only playbook that changes anything: one interface, shutdown / no shutdown, no save
        recover = "\n".join(l for l in (ROOT / "ansible/playbooks/port_recover_telnet.yml").read_text(encoding="utf-8").splitlines()
                            if not l.lstrip().startswith("#"))
        self.assertIn('command: [terminal length 0, configure terminal, "interface {{ intf }}", shutdown, no shutdown, end]', recover)
        self.assertNotRegex(recover, r"write memory|copy run|reload|switchport|no spanning|errdisable recovery")
        self.assertIn("intf_pattern: '^(Et|Ethernet)[0-9]+/[0-9]+$'", recover)

    def test_start_point_and_host_keys_checked(self):
        self.assertIsNotNone(ec.state.parse_start_after(CONFIG["start_after"]))  # switched on 2026-12-01: never the backlog
        text = (ROOT / "ansible/ansible.cfg").read_text(encoding="utf-8")
        self.assertIn("host_key_checking = True", text)
        unit = (ROOT / "config/systemd/network-nms-collect.service").read_text(encoding="utf-8")
        self.assertIn("ReadWritePaths=/root/Network_NMS/data/evidence\n", unit)
        self.assertNotIn("PASSWORD", unit)


class CollectTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name) / "evidence"

    def tearDown(self):
        self.temp.cleanup()

    def run_one(self, runner=good, incident=INCIDENT, now=NOW, config=CONFIG, literals=()):
        return ec.collect(incident, INV, config, self.dir, now, runner, literals)

    def test_devices_and_excluded_role(self):
        self.assertEqual(ec.choose_devices(INCIDENT, INV, CONFIG), ["CC1", "1F1"])  # WAN left out, neighbour added
        candidate = INCIDENT | {"topology": {"links": [{"a_device": "1F1", "b_device": "CC1"}], "device_failure_candidates": [{"device": "CC1"}]}}
        self.assertEqual(ec.choose_devices(candidate, INV, CONFIG), ["1F1", "CC1"])  # the suspected device last

    def test_only_device_types_with_a_login(self):
        # 2026-12-01: only the Nexus have an account; the others must not be tried (and not counted as failures)
        self.assertEqual(ec.load_config()["only_os"], ["nxos"])
        self.assertEqual(ec.choose_devices(INCIDENT, INV, CONFIG | {"only_os": ["nxos"]}), ["CC1"])
        self.assertEqual(ec.choose_devices(INCIDENT, {"1F1": INV["1F1"]}, CONFIG | {"only_os": ["nxos"]}), [])
        # 2026-12-02: IOS switches with telnet are allowed by name
        self.assertEqual(ec.choose_devices(INCIDENT, INV, CONFIG | {"only_os": ["nxos"], "telnet_devices": ["1F1"]}), ["CC1", "1F1"])
        self.assertEqual(ec.load_config()["telnet_devices"], ["1F1"])

    def test_failure_is_stored_as_failure(self):
        evidence = self.run_one(lambda jobs: {"CC1": {"error": "timeout"}})
        self.assertEqual(evidence["status"], "failed")
        self.assertEqual({r["device"]: r["errors"][0]["error"] for r in evidence["devices"]}, {"CC1": "timeout", "1F1": "no_output"})
        self.assertEqual(ec.load_evidence(INCIDENT["incident_id"], self.dir)["status"], "failed")

    def test_cooldown_reuses_output_and_asks_only_what_is_missing(self):
        calls = []
        runner = lambda jobs: calls.append({d: list(c) for d, c in jobs.items()}) or good(jobs)
        now = datetime.now(timezone.utc)
        self.run_one(runner, now=now)
        second = self.run_one(runner, INCIDENT | {"incident_id": "cd" * 10}, now=now)
        self.assertEqual(len(calls), 1)
        self.assertTrue(all(r["reused"] and r["status"] == "ok" for r in second["devices"]))
        third = self.run_one(runner, INCIDENT | {"incident_id": "ef" * 10, "kind": "cpu_high"}, now=now)
        self.assertEqual(sorted(calls[1]), ["1F1", "CC1"])
        self.assertNotIn("show clock", calls[1]["CC1"])  # already there
        self.assertEqual(third["status"], "ok")
        self.assertIn("show clock", [o["command"] for o in third["devices"][0]["outputs"]])
        self.assertNotIn("show vpc brief", [o["command"] for o in third["devices"][0]["outputs"]])  # only what the kind asks for
        self.run_one(runner, INCIDENT | {"incident_id": "12" * 10, "kind": "device_restart"}, now=now)
        self.assertEqual(len(calls), 3)
        last = self.run_one(runner, INCIDENT | {"incident_id": "34" * 10, "kind": "hsrp_role_change"}, now=now)
        self.assertEqual(len(calls), 3)  # three logins per cooldown
        self.assertEqual({e["error"] for r in last["devices"] for e in r["errors"]}, {"cooldown"})

    def test_split_telnet_session(self):
        text = ("\r\n1F1#terminal length 0\r\n1F1#show clock\r\n*00:09:17.976 UTC Wed Dec 2 2026\r\n1F1#show interfaces status err-disabled\r\n"
                "\r\nPort      Name   Status       Reason\r\nEt2/1            err-disabled bpduguard\r\n1F1#")
        out = ec.split_telnet(text, ["show clock", "show interfaces status err-disabled", "show version"], "1F1")
        self.assertEqual(out[0], {"item": "show clock", "stdout": "*00:09:17.976 UTC Wed Dec 2 2026", "failed": False})
        self.assertIn("Et2/1            err-disabled bpduguard", out[1]["stdout"])
        self.assertTrue(out[2]["failed"])  # never answered

    def test_no_target_is_not_a_failure(self):
        evidence = self.run_one(lambda jobs: self.fail("nothing to ask"), INCIDENT | {"targets": [{"device": "WAN1"}], "topology": {}})
        self.assertEqual((evidence["status"], evidence["devices"]), ("no_target", []))
        self.assertIsNone(ec.ai_part(evidence, 6000, lambda t: t))

    def test_ports_of_the_incident(self):
        incident = {"targets": [{"device": "CC1", "interface": "Ethernet1/4"}], "topology": {"links": [{"a_device": "1F1", "a_if": "e0/0", "b_device": "CC1", "b_if": "E1/5", "bundle": "Po11"}]}}
        self.assertEqual(ec.focus_ports(incident, "CC1"), ["E1/5", "Ethernet1/4", "Po11"])
        self.assertIn("Eth1/5", ec.port_names("E1/5"))
        self.assertIn("port-channel11", ec.port_names("Po11"))
        self.assertEqual(ec.port_names("Vlan10"), {"Vlan10"})

    def test_daily_cap(self):
        evidence = self.run_one(config=CONFIG | {"daily_max_devices": 1})
        self.assertEqual([r["errors"][0]["error"] if r["errors"] else "ok" for r in evidence["devices"]], ["ok", "daily_cap"])
        self.assertEqual(ec.sessions_today(self.dir, NOW), 1)
        self.assertEqual(ec.sessions_today(self.dir, NOW + timedelta(days=1)), 0)

    def test_secrets_are_masked_before_writing(self):
        out = "snmp-server community hunter2 ro\n username a password 7 0822455D0A16\n enable secret 9 $9$abc\nplain KNOWNVALUE here\n key-string zzz\nEthernet1/4 is down"
        self.run_one(lambda jobs: {d: {"results": [{"item": "show clock", "stdout": out}]} for d in jobs}, literals=["KNOWNVALUE"])
        for path in self.dir.rglob("*.json"):
            text = path.read_text()
            for secret in ("hunter2", "0822455D0A16", "$9$abc", "KNOWNVALUE", "zzz"):
                self.assertNotIn(secret, text, path)
            self.assertEqual(path.stat().st_mode & 0o077, 0)
        self.assertIn("Ethernet1/4 is down", (self.dir / INCIDENT["incident_id"] / "evidence.json").read_text())

    def test_no_secret_in_inventory_or_argv(self):
        text = json.dumps(ec.ansible_inventory({"CC1": ["show clock"], "ASA": ["show clock"]}, INV))
        self.assertIn("lookup('env', 'NMS_PASSWORD')", text)
        seen = {}

        def fake(command, **kw):
            seen["command"], seen["env"] = command, kw.get("env")
            raise OSError()
        old, ec.subprocess.run = ec.subprocess.run, fake
        try:
            got = ec.run_ansible({"CC1": ["show clock"]}, INV, CONFIG, Path("/k"), {"user": "u", "password": "Pw-Secret-1"})
        finally:
            ec.subprocess.run = old
        self.assertNotIn("Pw-Secret-1", " ".join(seen["command"]))
        self.assertEqual(seen["env"]["NMS_PASSWORD"], "Pw-Secret-1")
        self.assertEqual(got, {"CC1": {"error": "runner: OSError"}})

    def test_prune_only_own_old_directories(self):
        self.run_one()
        other = self.dir / "notes"
        other.mkdir()
        (other / "evidence.json").write_text("{}")
        self.assertEqual(ec.prune(self.dir, CONFIG, datetime.now(timezone.utc)), 0)
        self.assertEqual(ec.prune(self.dir, CONFIG, datetime.now(timezone.utc) + timedelta(days=15)), 1)
        self.assertTrue(other.exists() and (self.dir / "devices").exists())

    def test_anything_new_is_a_cheap_gate(self):
        path = Path(self.temp.name) / "s.sqlite"
        with ec.sqlite3.connect(path) as db:
            ec.state.ensure_schema(db)
            row = {c: None for c in ec.state.COLUMNS} | {"incident_id": "ab" * 10, "lifecycle": "active", "status": "open", "kind": "interface_link_failure",
                   "root_time": NOW.isoformat(), "detected_at": NOW.isoformat(), "updated_at": NOW.isoformat(), "hash_schema": 1, "analysis_hash": "x",
                   "notify_hash": "x", "analysis_version": 1, "ai_status": "pending", "ai_attempts": 0, "notify_attempts": 0, "analysis_core_hash": "x", "analysis_snmp_part": "none"}
            ec.state._put(db, {k: v for k, v in row.items() if k in ec.state.COLUMNS})
        config = CONFIG | {"start_after": ""}
        new = lambda minutes, c=config: ec.anything_new(path, c, NOW + timedelta(minutes=minutes), self.dir)
        self.assertTrue(new(1))
        self.assertFalse(new(16))  # too old
        self.assertFalse(new(1, config | {"start_after": (NOW + timedelta(hours=1)).isoformat()}))
        ec.write_json(self.dir / ("ab" * 10) / "evidence.json", {})
        self.assertFalse(new(1))

    def test_work_dir_is_not_pruned_or_read(self):
        (self.dir / ".work").mkdir(parents=True)
        self.run_one()
        ec.prune(self.dir, CONFIG, datetime.now(timezone.utc) + timedelta(days=15))
        self.assertTrue((self.dir / ".work").exists())

    def test_bad_incident_id_reads_nothing(self):
        self.assertIsNone(ec.load_evidence("../../etc", self.dir))


class AiPartTest(unittest.TestCase):
    def evidence(self, size=50, status="ok"):
        return {"status": status, "devices": [{"device": d, "collected_at": NOW.isoformat(), "status": status, "errors": [] if status == "ok" else [{"command": None, "error": "timeout"}],
                "outputs": [{"command": c, "output": f"HEAD{'x' * size}TAIL", "truncated": False} for c in ("show vpc brief", "show logging")]} for d in ("CC1", "CC2")]}

    def test_size_and_which_end_is_kept(self):
        part = ec.ai_part(self.evidence(9000), 6000, lambda t: t)
        self.assertLessEqual(len(json.dumps(part, ensure_ascii=False)), 6000)
        first, log = part["devices"][0]["outputs"]
        self.assertTrue(first["output"].startswith("HEAD") and first["truncated"])
        self.assertTrue(log["output"].endswith("TAIL"))
        tiny = ec.ai_part(self.evidence(9000), 200, lambda t: t)
        self.assertEqual(tiny["devices"][0]["not_collected"], ["size_limit"])
        self.assertEqual(ec.ai_part(self.evidence(status="failed"), 6000, lambda t: t)["devices"][0]["not_collected"], ["timeout"])
        self.assertIsNone(ec.ai_part(None, 6000, lambda t: t))

    def test_trim_keeps_the_ports_of_the_incident(self):
        text = ("Flags:  D - Down        P - Up in port-channel (members)\n        s - Suspended\n-----\nGroup Port-  Type Protocol  Member Ports\n-----\n"
                "1     Po1(SU)     Eth      LACP      Eth1/1(P)    Eth1/2(P)\n30    Po30(SU)    Eth      LACP      Eth1/18(P)   Eth1/19(s)\n")
        out, dropped = ec.trim("show port-channel summary", text, ["Ethernet1/18", "Po30"])
        self.assertIn("Eth1/19(s)", out)
        self.assertNotIn("Eth1/2(P)", out)
        self.assertNotIn("Suspended", out)  # legend
        self.assertEqual(dropped, 1)
        status = "Port Name Status\nEth1/1 a connected\nEth1/10 b notconnec\nEth1/18 c connected\n"
        self.assertEqual(ec.trim("show interface status", status, ["Ethernet1/1"]), ("Port Name Status\nEth1/1 a connected", 2))  # not Eth1/10, Eth1/18
        self.assertEqual(ec.trim("show interface Ethernet1/1", "Ethernet1/1 is up\nEthernet1/9 peer", ["Ethernet1/1"])[1], 0)  # not a table
        self.assertEqual(ec.trim("show interface status", status, [])[1], 0)  # nothing known = nothing dropped

    def test_prompt_changes_only_with_collected(self):
        self.assertEqual(ai.system_prompt({}), ai.SYSTEM_PROMPT)
        self.assertTrue(ai.system_prompt({"collected": {"status": "ok"}}).endswith(ai.COLLECTED_PROMPT))
        base = ai.build_payload(INCIDENT, {}, {}, False)
        self.assertNotIn("collected", base)
        self.assertEqual(base | {"collected": {"a": 1}}, ai.build_payload(INCIDENT, {}, {}, False, collected={"a": 1}))

    def test_collected_alone_is_not_direct_evidence(self):
        payload = {"logs": [], "collected": {"devices": [{"outputs": [{"command": "show version", "output": "Last reset: reload"}]}]}}
        self.assertFalse(ai.direct_evidence(payload))

    def test_hold(self):
        row = {"incident_id": "ab" * 10, "kind": "interface_link_failure", "ai_ready_at": NOW.isoformat()}
        on = CONFIG | {"enabled": True, "ai_feed": True}
        with tempfile.TemporaryDirectory() as folder:
            hold = lambda config, sec, r=row: ec.hold_ai(r, Path(folder), config, NOW + timedelta(seconds=sec))
            self.assertTrue(hold(on, 10))
            self.assertFalse(hold(on, 151))  # never forever
            self.assertFalse(hold(CONFIG, 10))
            self.assertFalse(hold(on, 10, row | {"kind": "eem_test"}))
            ec.write_json(Path(folder) / row["incident_id"] / "evidence.json", {})
            ec.write_json(Path(folder) / row["incident_id"] / "evidence.json", {"status": "failed", "devices": []})
            self.assertFalse(hold(on, 10))


class WorkerTest(unittest.TestCase):
    """ai_analyze.py end to end with a fake GPT: the collected output reaches the request, and only when it is switched on."""

    def setUp(self):
        self.openai = FakeServer()
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.p = Pipe(self.folder, self.openai.url)
        self.p.build([{"at": 0, "port_down": {"device": "CC1", "port": "E1/4"}}])
        self.row = next(r for r in self.p.rows() if r["ai_ready_at"])
        self.evidence = self.folder / "evidence"

    def tearDown(self):
        self.openai.close()
        self.temp.cleanup()

    def ai(self, **over):
        config = self.folder / "collect.yaml"
        config.write_text(yaml.safe_dump(CONFIG | over))
        return self.p.ai("--call", "--collect-config", str(config), "--evidence-dir", str(self.evidence))

    def body(self):
        return json.loads(self.openai.requests[-1][2])

    def put(self):
        ec.write_json(self.evidence / self.row["incident_id"] / "evidence.json",
                      {"status": "ok", "devices": [{"device": "CC1", "collected_at": NOW.isoformat(), "status": "ok", "errors": [],
                                                    "outputs": [{"command": "show vpc brief", "output": "MARKER-OUTPUT", "truncated": False}]}]})

    def test_fed_when_on(self):
        self.put()
        self.openai.replies = [(200, completion(GOOD))]
        self.ai(enabled=True, ai_feed=True)
        messages = self.body()["messages"]
        self.assertIn("MARKER-OUTPUT", messages[1]["content"])
        self.assertIn("[수집 출력]", messages[0]["content"])

    def test_not_fed_when_off(self):
        self.put()
        self.openai.replies = [(200, completion(GOOD))]
        self.ai()
        messages = self.body()["messages"]
        self.assertNotIn("MARKER-OUTPUT", messages[1]["content"])
        self.assertEqual(messages[0]["content"], ai.SYSTEM_PROMPT)

    def test_waits_then_goes_on_without(self):
        self.ai(enabled=True, ai_feed=True, ai={"max_wait_sec": 3600, "max_chars": 6000})
        self.assertEqual(self.openai.requests, [])
        self.openai.replies = [(200, completion(GOOD))]
        self.ai(enabled=True, ai_feed=True, ai={"max_wait_sec": 0, "max_chars": 6000})
        self.assertEqual(len(self.openai.requests), 1)

    def test_broken_files_do_not_stop_the_analysis(self):
        path = self.evidence / self.row["incident_id"] / "evidence.json"
        path.parent.mkdir(parents=True)
        path.write_text('{"devices": 5}')
        self.openai.replies = [(200, completion(GOOD))]
        out = self.ai(enabled=True, ai_feed=True).stdout
        self.assertIn("evidence_unreadable", out)
        self.assertEqual(len(self.openai.requests), 1)



class ConcurrentWriteTest(unittest.TestCase):
    def test_parallel_write_json_never_loses_the_file(self):
        # 2026-12-02 운영: 진단 3개가 동시에 usage.json을 쓰다 하나가 FileNotFoundError로 실패
        import tempfile, threading as th
        target = Path(tempfile.mkdtemp()) / "usage.json"
        errors = []
        def work(n):
            try:
                for i in range(50):
                    ec.write_json(target, {"n": n, "i": i})
            except Exception as e:  # noqa: BLE001
                errors.append(e)
        threads = [th.Thread(target=work, args=(n,)) for n in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(errors, [])
        self.assertEqual(sorted(p.name for p in target.parent.iterdir()), ["usage.json"])


if __name__ == "__main__":
    unittest.main()
