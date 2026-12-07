FROM influxdb:2.7.12
ENV INFLUXD_BOLT_PATH=/demo-data/influxdb2/influxd.bolt \
    INFLUXD_ENGINE_PATH=/demo-data/influxdb2/engine \
    INFLUXD_REPORTING_DISABLED=true
COPY data/ /demo-data/influxdb2/
