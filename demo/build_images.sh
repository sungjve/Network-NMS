#!/usr/bin/env bash
# export_snapshot.py 결과(build/)로 데모 이미지 3개를 만든다. 운영 컨테이너는 건드리지 않는다.
set -euo pipefail
cd "$(dirname "$0")"
TAG="${1:-$(date +%Y-%m-%d)}"
REPO=ghcr.io/sungjve/network-nms-demo
B=$PWD/build
DEMO_TOKEN=nms-demo-public-token
[ -f "$B/snapshot.json" ] || { echo "먼저 python3 export_snapshot.py 실행"; exit 1; }
cleanup() { docker rm -f nms-demo-import-loki nms-demo-import-influx >/dev/null 2>&1 || true; }
trap cleanup EXIT
cleanup

ip() { docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$1"; }
waiturl() { for i in $(seq 1 90); do python3 -c "import urllib.request,sys;urllib.request.urlopen(sys.argv[1],timeout=3)" "$1" 2>/dev/null && return 0; sleep 2; done; echo "응답 없음: $1"; return 1; }

echo "== Loki 적재"
rm -rf "$B/ctx-loki"; mkdir -p "$B/ctx-loki/data"; chown 10001:10001 "$B/ctx-loki/data"
cp loki/Dockerfile loki/loki-demo.yaml "$B/ctx-loki/"
docker run -d --name nms-demo-import-loki -v "$B/ctx-loki/data:/demo-data/loki" \
  -v "$PWD/loki/loki-demo.yaml:/etc/loki/loki-demo.yaml:ro" grafana/loki:3.7.0 -config.file=/etc/loki/loki-demo.yaml >/dev/null
L="http://$(ip nms-demo-import-loki):3100"; waiturl "$L/ready"
python3 -I import_loki.py "$L" "$B/loki"
python3 -c "import urllib.request,sys;urllib.request.urlopen(urllib.request.Request(sys.argv[1]+'/flush',method='POST'))" "$L"
sleep 15; docker stop -t 60 nms-demo-import-loki >/dev/null

echo "== InfluxDB 적재"
rm -rf "$B/ctx-influxdb"; mkdir -p "$B/ctx-influxdb/data"
cp influxdb/Dockerfile "$B/ctx-influxdb/"
docker run -d --name nms-demo-import-influx -v "$B/ctx-influxdb/data:/demo-data/influxdb2" -v "$B/influx:/import:ro" \
  -e INFLUXD_BOLT_PATH=/demo-data/influxdb2/influxd.bolt -e INFLUXD_ENGINE_PATH=/demo-data/influxdb2/engine \
  -e DOCKER_INFLUXDB_INIT_MODE=setup -e DOCKER_INFLUXDB_INIT_USERNAME=demo -e DOCKER_INFLUXDB_INIT_PASSWORD=nms-demo-pass \
  -e DOCKER_INFLUXDB_INIT_ORG=network-nms -e DOCKER_INFLUXDB_INIT_BUCKET=network-snmp \
  -e DOCKER_INFLUXDB_INIT_ADMIN_TOKEN=$DEMO_TOKEN influxdb:2.7.12 >/dev/null
waiturl "http://$(ip nms-demo-import-influx):8086/health"
for i in $(seq 1 60); do docker exec nms-demo-import-influx influx bucket list -n network-snmp >/dev/null 2>&1 && break; sleep 2; done
docker exec nms-demo-import-influx influx bucket create -n nms_synthetic -r 0 >/dev/null
docker exec nms-demo-import-influx influx write -b network-snmp --compression gzip -f /import/snmp.lp.gz
docker stop -t 60 nms-demo-import-influx >/dev/null

echo "== Grafana"
rm -rf "$B/ctx-grafana"; mkdir -p "$B/ctx-grafana"
cp grafana/Dockerfile "$B/ctx-grafana/"; cp -r "$B/grafana/provisioning" "$B/ctx-grafana/"

for s in loki influxdb grafana; do
  docker build -q -t "$REPO-$s:$TAG" -t "$REPO-$s:latest" \
    --label org.opencontainers.image.source=https://github.com/sungjve/Network-NMS \
    --label org.opencontainers.image.description="Network_NMS demo snapshot ($s)" "$B/ctx-$s" >/dev/null
  echo "  $REPO-$s:$TAG  $(docker image inspect -f '{{.Size}}' $REPO-$s:$TAG | awk '{printf "%.0fMB",$1/1e6}')"
done
