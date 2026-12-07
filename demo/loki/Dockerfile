FROM grafana/loki:3.7.0
COPY loki-demo.yaml /etc/loki/loki-demo.yaml
COPY --chown=10001:10001 data/ /demo-data/loki/
CMD ["-config.file=/etc/loki/loki-demo.yaml"]
