#!/usr/bin/env bash
# GHCR 에 데모 이미지를 올린다. 먼저: echo <PAT(write:packages)> | docker login ghcr.io -u sungjve --password-stdin
set -euo pipefail
TAG="${1:?사용법: ./push_images.sh <태그, 예: 2026-12-07>}"
for s in loki influxdb grafana; do
  docker push ghcr.io/sungjve/network-nms-demo-$s:$TAG
  docker push ghcr.io/sungjve/network-nms-demo-$s:latest
done
echo "GitHub → Packages 에서 세 패키지를 Public 으로 바꿔야 다른 사람이 받을 수 있습니다."
