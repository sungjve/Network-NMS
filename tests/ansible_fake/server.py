"""Fake NX-OS / IOS / ASA SSH devices for scripts/ansible_selftest.py. Runs inside the Ansible image (paramiko is there).

  server.py HOSTKEY_DIR name:os:port ...      user/password come from FAKE_USER / FAKE_PASSWORD
Every received line is appended to HOSTKEY_DIR/received.log so the test can prove that only show commands arrived.
"""
import os
import socket
import sys
import threading
import time

import paramiko

folder = sys.argv[1]
USER, PASSWORD = os.environ["FAKE_USER"], os.environ["FAKE_PASSWORD"]
OUT = {"show clock": "09:00:00.000 UTC Tue Dec 1 2026", "show port-channel summary": "11    Po11(SD)    Eth      LACP      Eth1/4(D)    Eth1/5(s)",
       "show etherchannel summary": "11     Po11(SU)         LACP      Et0/0(P)    Et0/1(s)",
       "show interface status": "Eth1/4        LACP-Po11          notconnec trunk     full    1000\n" * 3,
       "show interface Ethernet1/4": "Ethernet1/4 is down (Link not connected)\nsnmp-server community LEAKED-COMMUNITY ro",
       "show interfaces Ethernet0/0": "Ethernet0/0 is up, line protocol is up\n username x secret 5 LEAKED-HASH",
       "show failover": "Failover On\nThis host: Primary - Active"}
# 2026-12-06 config backup (scripts/config_backup.py): per OS, with secrets that must be masked and a time line that changes
OUT_OS = {("nxos", "show running-config"): "!Command: show running-config\n!Time: {now}\nversion 10.5(2)\nhostname FNX\n"
                                           "username admin password 5 $5$FAKEHASH$LEAKEDHASHLEAKEDHASH  role network-admin\n"
                                           "snmp-server community LEAKED-COMMUNITY group network-operator\ninterface Ethernet1/4\n  channel-group 11 mode active",
          ("nxos", "show startup-config"): "!Command: show startup-config\n!Time: {now}\nversion 10.5(2)\nhostname FNX",
          ("nxos", "show version"): "NXOS: version 10.5(2)\nKernel uptime is 0 day(s), 0 hour(s), {now}",
          ("ios", "show running-config"): "Building configuration...\n\nCurrent configuration : 999 bytes\n! Last configuration change at {now}\n"
                                          "hostname FIOS\nenable secret 9 $9$LEAKEDHASH\nline vty 0 4\n password 7 LEAKED0822\nend",
          ("ios", "show startup-config"): "Using 999 out of 262144 bytes\nhostname FIOS\nend",
          ("ios", "show version"): "Cisco IOS Software, Version 15.2\nFIOS uptime is {now}",
          # 2026-12-06 change check (change_verify.py): state commands
          ("nxos", "show vpc brief"): "Peer status                       : peer adjacency formed ok\nvPC keep-alive status             : peer is alive\n"
                                      "vPC status\n----\nId    Port          Status Consistency Reason                Active vlans\n"
                                      "11    Po11          up     success     success               110",
          ("nxos", "show hsrp brief"): " Interface   Grp  Prio P State    Active addr      Standby addr     Group addr\n"
                                       "  Vlan110     110  110  P Active   local            192.0.2.3        192.0.2.1       (conf)",
          ("nxos", "show mac address-table count"): "Total MAC Addresses in Use:             25",
          ("nxos", "show cdp neighbors"): "Device-ID          Local Intrfce  Hldtme Capability  Platform      Port ID\n"
                                          "FIOS               Eth1/4         170    R S I     Linux Unix    Eth0/0",
          ("ios", "show standby brief"): "Interface   Grp  Pri P State   Active          Standby         Virtual IP\n"
                                         "Vl110       110  100 P Standby 192.0.2.2       local           192.0.2.1",
          ("ios", "show cdp neighbors"): "Device ID        Local Intrfce     Holdtme    Capability  Platform  Port ID\n"
                                         "FNX              Eth 0/0           155             R S C  N9K-C9300 Eth 1/4"}
lock = threading.Lock()


class Server(paramiko.ServerInterface):
    def __init__(self):
        self.shell = threading.Event()

    def get_allowed_auths(self, username):
        return "password"

    def check_auth_password(self, username, password):
        return paramiko.AUTH_SUCCESSFUL if (username, password) == (USER, PASSWORD) else paramiko.AUTH_FAILED

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED

    def check_channel_pty_request(self, *args):
        return True

    def check_channel_shell_request(self, channel):
        self.shell.set()
        return True


def serve(conn, name, os_name, key):
    try:
        transport = paramiko.Transport(conn)
        transport.add_server_key(key)
        server = Server()
        transport.start_server(server=server)
        channel = transport.accept(20)
        if channel is None or not server.shell.wait(10):
            return
        mode = ">" if os_name == "asa" else "#"
        prompt = lambda: f"\r\n{name}{mode} " if os_name != "ios" else f"\r\n{name}{mode}"
        channel.sendall(prompt())
        buffer, waiting = b"", False
        while True:
            data = channel.recv(1024)
            if not data:
                return
            buffer += data
            while b"\n" in buffer or b"\r" in buffer:
                cut = min(i for i in (buffer.find(b"\n"), buffer.find(b"\r")) if i >= 0)
                line, buffer = buffer[:cut].decode(errors="replace").strip(), buffer[cut + 1:]
                if not line:
                    continue
                if waiting:
                    waiting, mode = False, "#" if line == PASSWORD else mode
                    channel.sendall(prompt())
                    continue
                with lock, open(f"{folder}/received.log", "a") as log:
                    log.write(f"{name}\t{line}\n")
                if line == "enable":
                    waiting = True
                    channel.sendall("enable\r\nPassword: ")
                    continue
                if line.startswith("terminal"):
                    body = ""
                elif line == "show privilege":
                    body = "Current privilege level is 15"
                elif (os_name, line) in OUT_OS:
                    body = OUT_OS[(os_name, line)].format(now=time.strftime("%H:%M:%S") + f".{time.time_ns() % 10**6}")
                elif line.startswith("show "):
                    body = OUT.get(line, "% Invalid command at '^' marker.")
                else:
                    body = "% Invalid command"
                channel.sendall(line + "\r\n" + body.replace("\n", "\r\n") + prompt())
    except Exception as problem:
        print(name, type(problem).__name__, flush=True)
    finally:
        conn.close()


def listen(name, os_name, port):
    path = f"{folder}/{name}.key"
    if not os.path.exists(path):
        paramiko.RSAKey.generate(2048).write_private_key_file(path)
    key = paramiko.RSAKey(filename=path)
    with lock, open(f"{folder}/keys.txt", "a") as out:
        out.write(f"{name} {port} {key.get_name()} {key.get_base64()}\n")
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", port))
    sock.listen(8)
    while True:
        conn, _ = sock.accept()
        threading.Thread(target=serve, args=(conn, name, os_name, key), daemon=True).start()


for spec in sys.argv[2:]:
    n, o, p = spec.split(":")
    threading.Thread(target=listen, args=(n, o, int(p)), daemon=True).start()
threading.Event().wait()
