FROM prom/prometheus:v3.1.0
COPY monitoring/prometheus-local.yml /etc/prometheus/prometheus.yml
COPY monitoring/alerts.yml /etc/prometheus/alerts.yml
