#!/usr/bin/env bash
# Installs platform components into an explicitly selected cluster. Does not create EKS.
set -euo pipefail
: "${KUBE_CONTEXT:?Set KUBE_CONTEXT to the intended cluster context}"
: "${ARGOCD_VERSION:?Set a tested ArgoCD release, e.g. vX.Y.Z}"
: "${ROLLOUTS_VERSION:?Set a tested Argo Rollouts release, e.g. vX.Y.Z}"
: "${MONITORING_CHART_VERSION:?Set a tested kube-prometheus-stack chart version}"
: "${GRAFANA_PASSWORD:?Set a strong Grafana admin password}"
k=(kubectl --context "$KUBE_CONTEXT")
"${k[@]}" create namespace argocd --dry-run=client -o yaml | "${k[@]}" apply -f -
"${k[@]}" apply -n argocd --server-side --force-conflicts -f "https://raw.githubusercontent.com/argoproj/argo-cd/${ARGOCD_VERSION}/manifests/install.yaml"
"${k[@]}" create namespace argo-rollouts --dry-run=client -o yaml | "${k[@]}" apply -f -
"${k[@]}" apply -n argo-rollouts -f "https://github.com/argoproj/argo-rollouts/releases/download/${ROLLOUTS_VERSION}/install.yaml"
"${k[@]}" create namespace monitoring --dry-run=client -o yaml | "${k[@]}" apply -f -
# Use stdin so the password is not present in kubectl's process arguments.
python3 - <<'SECRET' | "${k[@]}" apply -f -
import os,json
print(json.dumps({'apiVersion':'v1','kind':'Secret','metadata':{'name':'grafana-admin','namespace':'monitoring'},'stringData':{'admin-user':'admin','admin-password':os.environ['GRAFANA_PASSWORD']}}))
SECRET
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm repo update prometheus-community
monitoring_values=(-f monitoring/values.yaml)
if [ "${CLOUD_MODE:-false}" = true ]; then
  monitoring_values+=(-f monitoring/cloud-values.yaml)
fi
helm upgrade --install monitoring prometheus-community/kube-prometheus-stack \
  --kube-context "$KUBE_CONTEXT" -n monitoring --version "$MONITORING_CHART_VERSION" \
  "${monitoring_values[@]}" --wait --timeout 10m
"${k[@]}" -n monitoring create configmap orbit-dashboard \
  --from-file=orbit.json=monitoring/grafana/dashboards/orbit.json --dry-run=client -o yaml | "${k[@]}" apply -f -
"${k[@]}" -n monitoring label configmap orbit-dashboard grafana_dashboard=1 --overwrite
"${k[@]}" -n argo-rollouts rollout status deployment/argo-rollouts --timeout=180s
"${k[@]}" -n argocd rollout status deployment/argocd-server --timeout=180s
