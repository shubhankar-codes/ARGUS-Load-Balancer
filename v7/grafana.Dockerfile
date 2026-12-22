FROM grafana/grafana:latest
COPY source.yml /etc/grafana/provisioning/datasources/source.yml
COPY provider.yml /etc/grafana/provisioning/dashboards/provider.yml
COPY v7.json /etc/grafana/dashboards/v7.json
COPY dqn.json /etc/grafana/dashboards/dqn.json
