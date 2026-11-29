"""Verify real staged APIs before producing time-bounded promotion evidence."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
import time
from urllib.parse import urlsplit
from urllib.request import Request,urlopen
import uuid
import yaml
from scripts.promote import image_set


def verify(url,release,manifest,requests=100):
    parts=urlsplit(url)
    if parts.scheme!='https' and not (parts.scheme=='http' and parts.hostname in {'localhost','127.0.0.1'}):
        raise ValueError('Use HTTPS for staging; HTTP is allowed only on localhost')
    if requests<100:raise ValueError('At least 100 requests are required')
    refs=image_set(yaml.safe_load(manifest.read_text()))
    if refs!=release['images']:raise ValueError('Release record and staged digests differ')
    commit=release['source_commit']
    def call(path,payload=None,key=None):
        headers={'Content-Type':'application/json'}
        if key:headers['Idempotency-Key']=key
        request=Request(url.rstrip('/')+path,data=json.dumps(payload).encode() if payload is not None else None,headers=headers)
        with urlopen(request,timeout=12) as response:return json.load(response)
    status=call('/api/status')
    versions={'gateway':status['version']}
    for service in ('catalog','orders','worker'):
        if status['dependencies'][service]['status']!='ok':raise ValueError('Dependency is not ready')
        versions[service]=status['dependencies'][service]['version']
    if versions!={service:commit for service in refs}:raise ValueError('Live release versions do not match candidate source commit')
    products=call('/api/products')['products']
    product=products[0]
    key=str(uuid.uuid4());cart={'items':[{'product_id':product['id'],'quantity':1}]}
    order=call('/api/orders',cart,key)
    replay=call('/api/orders',cart,key)
    if order['total_cents']!=product['price_cents'] or replay['id']!=order['id'] or not replay['replayed']:
        raise ValueError('Checkout or idempotency check failed')
    if call('/api/orders/'+order['id'])['id']!=order['id']:raise ValueError('Persisted lookup failed')
    for _ in range(60):
        saved=call('/api/orders/'+order['id'])
        if saved.get('fulfillment_status')=='fulfilled':break
        time.sleep(.5)
    else:raise ValueError('Asynchronous fulfillment did not complete')
    events=call('/api/events')
    if not events.get('healthy') or events['queue']['dead_letters']!=0:
        raise ValueError('Worker is unhealthy or dead letters need investigation')
    latencies=[]
    for _ in range(requests):
        started=time.monotonic();result=call('/api/products')
        if not result['products']:raise ValueError('Empty product response')
        latencies.append(time.monotonic()-started)
    return {'environment':'staging','verified_at':datetime.now(timezone.utc).isoformat(),
            'source_commit':commit,'images':refs,'observed_versions':versions,
            'checks':{'checkout':True,'idempotency':True,'fulfillment':True,'queue_healthy':True,'dead_letters':0,'requests':requests,'failures':0},
            'latency_p95_ms':round(sorted(latencies)[int(.95*(len(latencies)-1))]*1000,2)}


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--url',required=True)
    parser.add_argument('--manifest',type=Path,default=Path('deploy/overlays/staging/kustomization.yaml'))
    parser.add_argument('--release',type=Path,default=Path('deploy/releases/staging.json'))
    parser.add_argument('--output',type=Path,default=Path('artifacts/staging-verification.json'))
    args=parser.parse_args()
    evidence=verify(args.url,json.loads(args.release.read_text()),args.manifest)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(evidence,indent=2)+'\n')
    print('Staging passed checkout, replay, version and 100-request checks; evidence recorded.')
