#!/bin/sh
set -eu
cd "$(dirname "$0")"
docker compose pull --policy missing db
docker compose build
docker compose up -d --pull never
echo "Student portal   http://localhost:18700"
echo "Demo controls    http://localhost:18702"
echo "Live Grafana     http://localhost:13700/d/argus7"
