#!/bin/sh
set -eu
cd "$(dirname "$0")"
test -f checkpoint.pt || cp ../../../outputs/override-v6/checkpoint.pt .
if ! docker image inspect argus-load-balancer-gpu-agent:latest >/dev/null 2>&1; then
  docker build -f ../gpu_agent/Dockerfile -t argus-load-balancer-gpu-agent:latest ..
fi
docker compose build
docker compose up -d --pull never
echo "Student portal   http://localhost:18700"
echo "Demo controls    http://localhost:18702"
echo "Live Grafana     http://localhost:13700/d/argus7"
