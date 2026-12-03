#!/usr/bin/env python3
"""Send two synthetic NetFlow v9 records to the local collector.

Uses RFC 5737 documentation addresses and loopback as the exporter. It does
not represent a real network device.
"""

import ipaddress
import socket
import struct
import time


COLLECTOR = ("192.168.255.254", 2055)
FIELDS = ((8, 4), (12, 4), (7, 2), (11, 2), (4, 1), (1, 4), (2, 4))
TEMPLATE_ID = 256


def header(count: int, sequence: int) -> bytes:
    return struct.pack("!HHIIII", 9, count, 3600000, int(time.time()), sequence, 4242)


def flow_set(set_id: int, body: bytes) -> bytes:
    padding = b"\0" * (-(len(body) + 4) % 4)
    return struct.pack("!HH", set_id, len(body) + 4 + len(padding)) + body + padding


def record(src: str, dst: str, sport: int, dport: int, proto: int, octets: int, packets: int) -> bytes:
    return (
        ipaddress.IPv4Address(src).packed
        + ipaddress.IPv4Address(dst).packed
        + struct.pack("!HHBII", sport, dport, proto, octets, packets)
    )


template = struct.pack("!HH", TEMPLATE_ID, len(FIELDS)) + b"".join(
    struct.pack("!HH", *field) for field in FIELDS
)
records = b"".join(
    (
        record("198.51.100.10", "203.0.113.20", 12345, 443, 6, 1000, 10),
        record("198.51.100.11", "203.0.113.21", 23456, 53, 17, 500, 5),
    )
)

with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
    sock.bind(("127.0.0.1", 0))
    sock.sendto(header(1, 1) + flow_set(0, template), COLLECTOR)
    time.sleep(0.2)
    sock.sendto(header(2, 2) + flow_set(TEMPLATE_ID, records), COLLECTOR)

print("sent synthetic NetFlow v9 template and two records from 127.0.0.1")
