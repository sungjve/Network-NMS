#!/usr/bin/env python3
"""Verify a marker through Grafana's provisioned Loki data source."""

import base64
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path


def main(marker: str) -> None:
    env = dict(
        line.split("=", 1)
        for line in (Path(__file__).resolve().parents[1] / ".env").read_text().splitlines()
        if line and not line.startswith("#")
    )
    base = f"http://{env['GRAFANA_BIND_IP']}:3000"
    credential = base64.b64encode(
        f"{env.get('GRAFANA_ADMIN_USER', 'admin')}:{env['GRAFANA_ADMIN_PASSWORD']}".encode()
    ).decode()

    def get(path: str) -> object:
        request = urllib.request.Request(
            base + path, headers={"Authorization": "Basic " + credential}
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.load(response)

    datasource = get("/api/datasources/uid/network-loki")
    query = '{job="syslog",source_kind="network"} |= ' + json.dumps(marker)
    end = time.time_ns()
    params = urllib.parse.urlencode(
        {"query": query, "limit": 10, "start": end - 3600 * 10**9, "end": end}
    )
    result = get(
        "/api/datasources/proxy/uid/network-loki/loki/api/v1/query_range?" + params
    )
    streams = result.get("data", {}).get("result", [])
    matches = [
        (labels, timestamp, line)
        for stream in streams
        for labels, entries in [(stream["stream"], stream["values"])]
        for timestamp, line in entries
        if marker in line
    ]
    print("datasource", datasource["name"], datasource["uid"])
    print("marker", marker, "matches", len(matches))
    print("query_status", result.get("status"), "streams", len(streams))
    for labels, timestamp, _ in matches:
        print("entry", timestamp, labels.get("device"), labels.get("source_ip"))
    if not matches:
        raise SystemExit(1)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: verify_grafana.py MARKER")
    main(sys.argv[1])
