"""Offline repository checks; kubectl separately renders both overlays."""
import json
from pathlib import Path
import yaml

root=Path(__file__).resolve().parents[1]
count=0
for pattern in ('*.yaml','*.yml'):
    for path in root.rglob(pattern):
        if any(part in {'.venv','.git','node_modules','.terraform','backups'} for part in path.parts):
            continue
        list(yaml.safe_load_all(path.read_text()))
        count+=1
for path in root.glob('monitoring/grafana/dashboards/*.json'):
    data=json.loads(path.read_text())
    assert data['panels'], f'Empty dashboard: {path}'
for service in ('gateway','catalog','orders','worker'):
    docs=list(yaml.safe_load_all((root/f'deploy/base/{service}.yaml').read_text()))
    deployment=docs[0]
    container=deployment['spec']['template']['spec']['containers'][0]
    assert all(x in container for x in ('startupProbe','readinessProbe','livenessProbe','resources'))
    assert deployment['spec']['strategy']['rollingUpdate']['maxUnavailable']==0
    assert container['securityContext']['allowPrivilegeEscalation'] is False
rollout=yaml.safe_load((root/'deploy/overlays/production/rollout.yaml').read_text())
assert rollout['spec']['progressDeadlineAbort'] is True
assert rollout['spec']['strategy']['canary']['trafficRouting']['alb']['servicePort']==8080
print(f'Validated {count} YAML files, dashboard JSON, and deployment safeguards.')

# Namespace isolation and HPA ownership are required for multi-environment delivery.
for service in ('gateway','catalog','orders'):
    autoscalers=list(yaml.safe_load_all((root/'deploy/overlays/production/autoscaling.yaml').read_text()))
    assert any(h['metadata']['name']==service and h['spec']['minReplicas']>=2 for h in autoscalers)
application=yaml.safe_load((root/'deploy/argocd/application.yaml').read_text())
assert sum('/spec/replicas' in entry.get('jsonPointers',[]) for entry in application['spec']['ignoreDifferences'])==3
assert yaml.safe_load((root/'deploy/overlays/staging/kustomization.yaml').read_text())['namespace']=='orbit-staging'

monitor=list(yaml.safe_load_all((root/'deploy/components/observability/monitoring.yaml').read_text()))[0]
expressions=monitor['spec']['selector']['matchExpressions']
assert all(isinstance(expression,dict) for expression in expressions), 'Malformed PodMonitor selector'
assert set(expressions[0]['values'])=={'gateway','catalog','orders','worker'}, 'Every service must be scraped'
