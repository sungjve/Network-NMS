#!/usr/bin/env python3
"""build/loki/*.jsonl.gz 를 빈 데모 Loki 에 원래 시각 그대로 다시 넣는다 (build_images.sh 가 호출)."""
import glob, gzip, json, sys, urllib.request

base, src = sys.argv[1].rstrip("/"), sys.argv[2]

def push(streams):
    body = json.dumps({"streams": streams}).encode()
    req = urllib.request.Request(base + "/loki/api/v1/push", body, {"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=120).read()

total = 0
for path in sorted(glob.glob(src + "/*.jsonl.gz")):
    batch, size = [], 0
    for line in gzip.open(path, "rt", encoding="utf-8"):
        s = json.loads(line)
        batch.append(s)
        size += len(line)
        total += len(s["values"])
        if size > 2_000_000:
            push(batch); batch, size = [], 0
    if batch:
        push(batch)
    print(f"  {path.split('/')[-1]} 완료 (누적 {total}줄)", flush=True)
