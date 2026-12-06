"""Daily configuration backup (scripts/config_backup.py, 2026-12-06). No device, no container: the runner is a function."""
import importlib.util
import json
import os
import re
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


cb, ec = load("config_backup"), load("evidence_collect")
NOW = datetime(2026, 12, 5, 19, 0, tzinfo=timezone.utc)  # 2026-12-06 04:00 KST
INV = {"CC1": {"device": "CC1", "source_ip": "192.0.2.2", "os": "nxos", "role": "core"},
       "1F1": {"device": "1F1", "source_ip": "192.0.2.101", "os": "ios", "role": "access"}}
CONFIG = cb.load_config() | {"devices": ["CC1", "1F1"], "telnet_devices": ["1F1"]}

NXOS_RUN = """!Command: show running-config
!Running configuration last done at: Sat Dec  6 03:10:00 2026
!Time: {time}

version 10.5(2) Bios:version
hostname CC1
username admin password 5 $5$KLMNOP$abcdefghijklmnopqrstuvwxyz0123456789ABCD  role network-admin
snmp-server user admin network-admin auth md5 0x1234567890abcdef1234567890abcdef priv aes-128 0xfedcba0987654321fedcba0987654321 localizedkey
snmp-server community Sup3rCommunity group network-operator
interface Ethernet1/4
  description to 1F1
  channel-group 11 mode active
"""
NXOS_START = NXOS_RUN.replace("!Running configuration last done at: Sat Dec  6 03:10:00 2026", "!Startup config saved at: Sat Dec  6 03:10:00 2026") \
                     .replace("!Command: show running-config", "!Command: show startup-config")
IOS_RUN = """Building configuration...

Current configuration : {size} bytes
!
! Last configuration change at {time}
!
hostname 1F1
enable secret 9 $9$abcdEFGHijkl$mnopQRSTuvwxYZ0123456789abcdefghijklmnopq
username cisco privilege 15 secret 9 $9$zzzz$yyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyy
key chain HSRP
 key 1
  key-string 7 0822455D0A16
interface Ethernet0/0
 channel-group 11 mode active
line vty 0 4
 password 7 060506324F41
 login local
end"""
NXOS_VERSION = "Cisco Nexus Operating System (NX-OS) Software\nNXOS: version 10.5(2)\nKernel uptime is 2 day(s), 3 hour(s), {time} minute(s)\nLast reset at 1 usecs after Wed Dec 3 2026"
IOS_VERSION = "Cisco IOS Software, Linux Software (I86BI_LINUX_L2-ADVENTERPRISEK9-M), Version 15.2\n1F1 uptime is 3 days, {time} minutes"


def outputs(stamp="1"):
    return {"CC1": {"show running-config": NXOS_RUN.format(time=f"Sat Dec  6 04:00:0{stamp} 2026"), "show startup-config": NXOS_START.format(time=stamp),
                    "show version": NXOS_VERSION.format(time=stamp)},
            "1F1": {"show running-config": IOS_RUN.format(size=1000 + int(stamp), time=f"04:00:0{stamp}"),
                    "show startup-config": IOS_RUN.format(size=1000, time="03:00:00"), "show version": IOS_VERSION.format(time=stamp)}}


def runner_from(table, calls=None):
    def run(jobs):
        if calls is not None:
            calls.append(jobs)
        return {d: {"results": [{"item": c, "stdout": table[d][c], "failed": False} for c in commands]} for d, commands in jobs.items()}
    return run


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "configs"

    def tearDown(self):
        self.tmp.cleanup()

    def run_once(self, runner, now=NOW, config=CONFIG, disk=lambda: 40.0, stopped=lambda: None, literals=("Selftest-Pw-91",)):
        return cb.backup(INV, config, self.out, now, runner, literals, disk=disk, stopped=stopped)

    def files(self, device, kind="running"):
        return sorted((self.out / device).glob(f"*-{kind}.txt"))


class CommandTest(Base):
    def test_only_the_three_commands(self):
        for good in ("show running-config", "show startup-config", "show version"):
            self.assertEqual(cb.check_backup_command(good), good)
        for bad in ("show running-config | include password", "show running-config all", "show run", "show clock", "show startup-config ; reload",
                    "show running-config\nreload", "configure terminal", "copy running-config startup-config", "Show version", " show version"):
            with self.assertRaises(ValueError, msg=bad):
                cb.check_backup_command(bad)

    def test_config_with_another_command_is_refused_before_any_login(self):
        calls = []
        bad = CONFIG | {"commands": {"nxos": ["show running-config", "show clock"], "ios": ["show version"]}}
        with self.assertRaises(ValueError):
            self.run_once(runner_from(outputs(), calls), config=bad)
        self.assertEqual(calls, [])

    def test_production_config_lists_exactly_the_approved_devices_and_commands(self):
        real = cb.load_config()
        self.assertEqual(sorted(real["devices"]), ["1F1", "CC1", "CC2", "SRV1", "SRV2"])
        for os_name, commands in real["commands"].items():
            self.assertEqual(sorted(commands), ["show running-config", "show startup-config", "show version"], os_name)

    def test_playbooks_assert_the_allow_list_and_change_nothing(self):
        for name in ("backup.yml", "backup_telnet.yml"):
            text = (ROOT / "ansible/playbooks" / name).read_text(encoding="utf-8")
            code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
            self.assertIn("nms_backup_allowed: [show running-config, show startup-config, show version]", code, name)
            self.assertIn("nms_commands | reject('in', nms_backup_allowed) | reject('match', '^show [A-Za-z0-9 ./_:-]+$') | list | length == 0", code, name)
            self.assertIn("nms_commands | reject('in', nms_backup_allowed) | select('search', '(?i)running-config|startup-config|tech-support') | list | length == 0", code, name)
            self.assertNotRegex(code, r"configure|shutdown|_config:|cli_config|write memory|copy run|reload", name)
        ssh = (ROOT / "ansible/playbooks/backup.yml").read_text(encoding="utf-8")
        modules = set(re.findall(r"^      ?(ansible\.[a-z_.]+|cisco\.[a-z_.]+):", ssh, re.M))
        self.assertEqual(modules, {"ansible.builtin.assert", "ansible.netcommon.cli_command", "ansible.builtin.copy"})

    def test_incident_collection_still_refuses_running_config(self):
        for bad in ("show running-config", "show startup-config"):
            with self.assertRaises(ValueError):
                ec.check_command(bad)
            with self.assertRaises(ValueError):
                ec.ansible_inventory({"CC1": [bad]}, INV)
        collect = (ROOT / "ansible/playbooks/collect.yml").read_text(encoding="utf-8")
        self.assertIn("select('search', '(?i)running-config|startup-config|tech-support') | list | length == 0", collect)

    def test_backup_inventory_uses_its_own_check(self):
        inv = ec.ansible_inventory({"CC1": ["show running-config"]}, INV, checker=cb.check_backup_command)
        self.assertEqual(inv["all"]["hosts"]["CC1"]["nms_commands"], ["show running-config"])
        self.assertNotIn("Selftest", json.dumps(inv))
        with self.assertRaises(ValueError):
            ec.ansible_inventory({"CC1": ["show clock"]}, INV, checker=cb.check_backup_command)

    def test_nothing_goes_to_ai_discord_or_loki(self):
        text = (ROOT / "scripts/config_backup.py").read_text(encoding="utf-8")
        self.assertNotRegex(text.lower(), r"discord|webhook|loki|openai|urllib|requests|http://")


class MaskTest(Base):
    def test_secrets_are_masked(self):
        nx = cb.mask_config(NXOS_RUN.format(time="x"), ["Selftest-Pw-91"])
        ios = cb.mask_config(IOS_RUN.format(size=1, time="x") + "\n snmp-server community Selftest-Pw-91 RO", ["Selftest-Pw-91"])
        for leaked in ("$5$", "abcdefghijklmnopqrstuvwxyz0123456789ABCD", "0x1234567890abcdef", "0xfedcba", "Sup3rCommunity", "$9$", "0822455D0A16",
                       "060506324F41", "Selftest-Pw-91"):
            self.assertNotIn(leaked, nx + ios, leaked)
        self.assertIn("username admin password ***", nx)
        self.assertIn("snmp-server community ***", nx)
        self.assertIn("snmp-server user admin network-admin auth md5 ***", nx)
        self.assertIn("enable secret ***", ios)
        self.assertIn("  key-string ***", ios)
        self.assertIn(" password ***", ios)
        self.assertIn("channel-group 11 mode active", nx)   # ordinary lines stay
        self.assertIn("hostname 1F1", ios)

    def test_secrets_without_a_keyword(self):
        text = cb.mask_config("snmp-server host 192.0.2.254 traps version 2c PubComm1\n"
                              "snmp-server host 192.0.2.254 version 2c PubComm2 udp-port 162\n"
                              " standby 110 authentication Hs3\n standby 110 ip 192.0.2.1\n"
                              "rmon event 1 log trap RmonComm description FATAL(1) owner PMON@FATAL\n")
        self.assertNotRegex(text, r"PubComm|Hs3|RmonComm")
        self.assertIn("rmon event 1 log trap *** description FATAL(1) owner PMON@FATAL", text)
        self.assertIn("snmp-server host 192.0.2.254 traps version 2c ***", text)
        self.assertIn("version 2c *** udp-port 162", text)
        self.assertIn(" standby 110 authentication ***", text)
        self.assertIn(" standby 110 ip 192.0.2.1", text)

    def test_saved_files_hold_only_masked_text(self):
        self.run_once(runner_from(outputs()))
        text = "".join(p.read_text(encoding="utf-8") for p in self.out.rglob("*.txt"))
        self.assertNotRegex(text, r"\$[59]\$|Sup3rCommunity|0822455D0A16|0x[0-9a-f]{16}")
        self.assertIn("***", text)


class StoreTest(Base):
    def test_first_run_saves_with_private_modes(self):
        summary = self.run_once(runner_from(outputs()))
        self.assertEqual(summary["status"], "ok")
        for device in ("CC1", "1F1"):
            self.assertEqual(summary["devices"][device]["status"], "ok")
            for kind in ("running", "startup", "version"):
                files = self.files(device, kind)
                self.assertEqual(len(files), 1, (device, kind))
                self.assertEqual(files[0].stat().st_mode & 0o777, 0o600)
                self.assertTrue(summary["devices"][device]["files"][kind]["changed"])
            self.assertEqual((self.out / device).stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o700)
        self.assertRegex(self.files("CC1")[0].name, r"^20261206-040000-running\.txt$")  # KST
        last = json.loads((self.out / "last_run.json").read_text(encoding="utf-8"))
        self.assertEqual(last["status"], "ok")
        self.assertEqual((self.out / "last_run.json").stat().st_mode & 0o777, 0o600)

    def test_unchanged_config_is_not_saved_again(self):
        self.run_once(runner_from(outputs("1")))
        summary = self.run_once(runner_from(outputs("2")), now=NOW + timedelta(days=1))  # only time / uptime / size lines differ
        for device in ("CC1", "1F1"):
            for kind in ("running", "startup", "version"):
                self.assertEqual(len(self.files(device, kind)), 1, (device, kind))
                self.assertIs(summary["devices"][device]["files"][kind]["changed"], False)

    def test_header_lines_of_real_devices_are_ignored(self):
        # 2026-12-06 PNET: NX-OS running-config has "!No configuration change since last restart" (no space), startup does not
        ignore = cb.load_config()["ignore_lines"]
        self.assertEqual(cb.normalized("!No configuration change since last restart\n! No configuration change since last restart\nhostname X\n", ignore),
                         ["hostname X"])

    def test_changed_config_is_saved(self):
        self.run_once(runner_from(outputs()))
        table = outputs()
        table["CC1"]["show running-config"] += "interface Ethernet1/5\n  description new\n"
        summary = self.run_once(runner_from(table), now=NOW + timedelta(days=1))
        self.assertEqual(len(self.files("CC1")), 2)
        self.assertTrue(summary["devices"]["CC1"]["files"]["running"]["changed"])
        self.assertEqual(summary["devices"]["CC1"]["files"]["running"]["diff_lines"], 2)
        self.assertEqual(len(self.files("1F1")), 1)

    def test_keeps_thirty_per_device_and_kind(self):
        for day in range(33):
            table = outputs()
            table["CC1"]["show running-config"] += f"! change {day}\n"
            self.run_once(runner_from(table), now=NOW + timedelta(days=day))
        files = self.files("CC1")
        self.assertEqual(len(files), 30)
        self.assertIn("! change 32", files[-1].read_text(encoding="utf-8"))
        self.assertNotIn("! change 2\n", files[0].read_text(encoding="utf-8"))
        (self.out / "CC1" / "notes.txt").write_text("not ours")
        self.run_once(runner_from(outputs()), now=NOW + timedelta(days=40))
        self.assertTrue((self.out / "CC1" / "notes.txt").exists())   # only files this script made are pruned

    def test_running_and_startup_difference_is_reported(self):
        summary = self.run_once(runner_from(outputs()))
        self.assertEqual(summary["devices"]["CC1"]["startup_differs_lines"], 0)
        table = outputs()
        table["CC1"]["show running-config"] += "interface Ethernet1/9\n"
        summary = self.run_once(runner_from(table), now=NOW + timedelta(days=1))
        self.assertEqual(summary["devices"]["CC1"]["startup_differs_lines"], 1)


class FailureTest(Base):
    def test_unreachable_device_is_not_unchanged(self):
        def run(jobs):
            out = runner_from(outputs())(jobs)
            out["CC1"] = {"error": "unreachable"}
            return out
        self.run_once(runner_from(outputs()))
        summary = self.run_once(run, now=NOW + timedelta(days=1))
        cc1 = summary["devices"]["CC1"]
        self.assertEqual(cc1["status"], "unreachable")
        for kind in ("running", "startup", "version"):
            self.assertEqual(cc1["files"][kind], {"changed": None, "error": "unreachable"})
        self.assertEqual(summary["status"], "partial")
        self.assertEqual(len(self.files("CC1")), 1)

    def test_unreachable_per_command_is_unreachable(self):
        def run(jobs):
            out = runner_from(outputs())(jobs)
            out["CC1"] = {"results": [{"item": c, "unreachable": True, "failed": True} for c in jobs["CC1"]]}
            return out
        summary = self.run_once(run)
        self.assertEqual(summary["devices"]["CC1"]["status"], "unreachable")
        self.assertEqual(summary["devices"]["CC1"]["files"]["running"], {"changed": None, "error": "unreachable"})

    def test_one_failed_command_is_missing_not_unchanged(self):
        def run(jobs):
            out = runner_from(outputs())(jobs)
            out["1F1"]["results"][1] = {"item": "show startup-config", "failed": True, "msg": "no_output"}
            out["1F1"]["results"][2] = {"item": "show version", "stdout": "", "failed": False}
            return out
        summary = self.run_once(run)
        f1 = summary["devices"]["1F1"]
        self.assertEqual(f1["status"], "partial")
        self.assertIsNone(f1["files"]["startup"]["changed"])
        self.assertEqual(f1["files"]["version"], {"changed": None, "error": "missing"})
        self.assertIsNone(f1["startup_differs_lines"])
        self.assertEqual(self.files("1F1", "startup"), [])

    def test_invalid_command_output_is_not_saved(self):
        table = outputs()
        table["1F1"]["show startup-config"] = "% Invalid input detected at '^' marker."
        summary = self.run_once(runner_from(table))
        self.assertEqual(summary["devices"]["1F1"]["files"]["startup"]["error"], "invalid_command")
        self.assertEqual(self.files("1F1", "startup"), [])

    def test_device_not_in_inventory_is_missing(self):
        summary = self.run_once(runner_from(outputs()), config=CONFIG | {"devices": ["CC1", "1F1", "CC9"]})
        self.assertEqual(summary["devices"]["CC9"]["status"], "missing")
        self.assertEqual(summary["status"], "partial")

    def test_full_disk_stops_before_login(self):
        calls = []
        summary = self.run_once(runner_from(outputs(), calls), disk=lambda: 95.5)
        self.assertEqual(calls, [])
        self.assertEqual(summary["status"], "stopped")
        self.assertEqual(summary["reason"], "disk_full")
        self.assertEqual(list(self.out.rglob("*.txt")), [])

    def test_stop_switch_is_respected(self):
        calls = []
        summary = self.run_once(runner_from(outputs(), calls), stopped=lambda: "remediation.yaml enabled: false")
        self.assertEqual((calls, summary["status"]), ([], "stopped"))
        with tempfile.TemporaryDirectory() as folder:
            cfg = Path(folder) / "remediation.yaml"
            cfg.write_text("enabled: false\n")
            self.assertEqual(cb.stop_reason(cfg, Path(folder) / "STOP"), "remediation.yaml enabled: false")
            cfg.write_text("enabled: true\n")
            self.assertIsNone(cb.stop_reason(cfg, Path(folder) / "STOP"))
            (Path(folder) / "STOP").write_text("")
            self.assertEqual(cb.stop_reason(cfg, Path(folder) / "STOP"), "STOP file")

    def test_jobs_split_ssh_and_telnet(self):
        seen = []
        def fake(jobs, inventory, config, known_hosts, credentials, work_dir=None, playbook="collect.yml", extra=None, checker=None):
            seen.append((sorted(jobs), playbook, checker))
            return {}
        cb.run_backup({"CC1": ["show version"], "1F1": ["show version"]}, INV, CONFIG, Path("/k"), {}, None, run=fake)
        self.assertEqual([(s[0], s[1]) for s in seen], [(["CC1"], "backup.yml"), (["1F1"], "backup_telnet.yml")])
        self.assertTrue(all(s[2] is cb.check_job_command for s in seen))

    def test_state_commands_ride_along_but_stay_plain_show(self):
        for good in ("show running-config", "show vpc brief", "show cdp neighbors"):
            self.assertEqual(cb.check_job_command(good), good)
        for bad in ("show running-config all", "show run", "show tech-support", "show vpc brief | include x", "configure terminal"):
            with self.assertRaises(ValueError, msg=bad):
                cb.check_job_command(bad)
        calls, seen = [], {}
        table = outputs()
        table["CC1"]["show vpc brief"] = "Peer status : peer adjacency formed ok"
        summary = cb.backup(
            INV, CONFIG, self.out, NOW, runner_from(table, calls), (), disk=lambda: 1.0, stopped=lambda: None,
            state={"nxos": ["show vpc brief"]}, on_state=lambda d, o, out: seen.update({d: (o, out)}))
        self.assertEqual(calls[0]["CC1"], ["show running-config", "show startup-config", "show version", "show vpc brief"])
        self.assertEqual(seen["CC1"][0], "nxos")
        self.assertIn("peer adjacency", seen["CC1"][1]["show vpc brief"]["text"])
        self.assertEqual(sorted(summary["devices"]["CC1"]["files"]), ["running", "startup", "version"])
        with self.assertRaises(ValueError):
            cb.backup(INV, CONFIG, self.out, NOW, runner_from(table), (), disk=lambda: 1.0, stopped=lambda: None,
                      state={"nxos": ["show tech-support"]})


if __name__ == "__main__":
    unittest.main()
