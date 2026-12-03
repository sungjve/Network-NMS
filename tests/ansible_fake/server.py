"""Fake NX-OS / IOS / ASA SSH devices for scripts/ansible_selftest.py. Runs inside the Ansible image (paramiko is there).

  server.py HOSTKEY_DIR name:os:port ...      user/password come from FAKE_USER / FAKE_PASSWORD
Every received line is appended to HOSTKEY_DIR/received.log so the test can prove that only show commands arrived.
"""
import os
import socket
import sys
import threading

import paramiko

folder = sys.argv[1]
USER, PASSWORD = os.environ["FAKE_USER"], os.environ["FAKE_PASSWORD"]
OUT = {"show clock": "09:00:00.000 UTC Tue Dec 1 2026", "show port-channel summary": "11    Po11(SD)    Eth      LACP      Eth1/4(D)    Eth1/5(s)",
       "show etherchannel summary": "11     Po11(SU)         LACP      Et0/0(P)    Et0/1(s)",
       "show interface status": "Eth1/4        LACP-Po11          notconnec trunk     full    1000\n" * 3,
       "show interface Ethernet1/4": "Ethernet1/4 is down (Link not connected)\nsnmp-server community LEAKED-COMMUNITY ro",
       "show interfaces Ethernet0/0": "Ethernet0/0 is up, line protocol is up\n username x secret 5 LEAKED-HASH",
       "show failover": "Failover On\nThis host: Primary - Active"}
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
