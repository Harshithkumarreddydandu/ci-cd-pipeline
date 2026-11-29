#!/usr/bin/env bash
set -euo pipefail
# Dedicated kubeconfig keeps the user's current context unchanged.
cluster_name="${ORBIT_CLUSTER_NAME:-orbit-lab}"
kubeconfig_path="${ORBIT_KUBECONFIG:-/tmp/orbit-lab-kubeconfig}"
python3 scripts/setup_env.py
restart_workloads=0
if ! kind get clusters | rg -qx "$cluster_name"; then
  kind create cluster --name "$cluster_name" --kubeconfig "$kubeconfig_path" --wait 90s
else
  restart_workloads=1
  kind export kubeconfig --name "$cluster_name" --kubeconfig "$kubeconfig_path"
fi
for service in gateway catalog orders worker; do
  docker build --build-arg SERVICE_NAME="$service" --build-arg APP_VERSION=local -t "orbit-$service:local" .
  kind load docker-image "orbit-$service:local" --name "$cluster_name"
done
docker build -f messaging/Dockerfile -t orbit-queue:local .
kind load docker-image orbit-queue:local --name "$cluster_name"
k=(kubectl --kubeconfig "$kubeconfig_path")
"${k[@]}" apply -f deploy/base/namespace.yaml
python3 - <<'PY' | "${k[@]}" apply -f -
from pathlib import Path
from urllib.parse import quote
import json
values=dict(line.split('=',1) for line in Path('.env').read_text().splitlines() if '=' in line and not line.startswith('#'))
password=values['POSTGRES_PASSWORD']
print(json.dumps({'apiVersion':'v1','kind':'Secret','metadata':{'name':'orbit-database','namespace':'orbit'},'stringData':{'password':password,'url':'postgresql://orbit:'+quote(password,safe='')+'@postgres:5432/orbit'}}))
PY
"${k[@]}" apply -k deploy/overlays/local
if [ "$restart_workloads" -eq 1 ]; then
  for service in catalog orders worker gateway; do
    "${k[@]}" -n orbit rollout restart "deployment/$service"
  done
fi
"${k[@]}" -n orbit rollout status statefulset/postgres --timeout=180s
"${k[@]}" -n orbit rollout status statefulset/queue --timeout=180s
for service in catalog orders worker gateway; do
  "${k[@]}" -n orbit rollout status "deployment/$service" --timeout=180s
done
printf 'Ready. Open with: kubectl --kubeconfig %s -n orbit port-forward svc/gateway 8085:8080\n' "$kubeconfig_path"
