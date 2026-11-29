"""Promote the exact staged digests after fresh, successful staging verification."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import yaml

from app.config import SERVICES


def image_set(manifest):
    images={}
    for image in manifest['images']:
        service=image['name'].removeprefix('orbit-')
        if image['name']!='orbit-'+service or service not in SERVICES or service in images or 'newTag' in image or not re.fullmatch(r'sha256:[0-9a-f]{64}',image.get('digest','')):
            raise ValueError('A complete immutable digest set is required')
        if not re.fullmatch(r'ghcr\.io/[a-z0-9_.-]+/[a-z0-9_.-]+',image.get('newName','')):
            raise ValueError('Unexpected image registry/reference')
        images[service]={'name':image['newName'],'digest':image['digest']}
    if set(images)!=SERVICES:raise ValueError('Missing service image')
    return images


def promote(staging,production,evidence,now=None):
    staged=yaml.safe_load(staging.read_text())
    refs=image_set(staged)
    now=now or datetime.now(timezone.utc)
    verified=datetime.fromisoformat(evidence['verified_at'])
    if verified.tzinfo is None or not 0 <= (now-verified).total_seconds() <= 1800:
        raise ValueError('Verification must be from the last 30 minutes')
    commit=evidence.get('source_commit','')
    if not re.fullmatch(r'[0-9a-f]{40}',commit):raise ValueError('Invalid source commit')
    if evidence.get('environment')!='staging' or evidence.get('images')!=refs:
        raise ValueError('Evidence does not match current staging digests')
    if evidence.get('observed_versions')!={service:commit for service in SERVICES}:
        raise ValueError('Running versions did not match the release')
    checks=evidence.get('checks',{})
    if checks.get('checkout') is not True or checks.get('idempotency') is not True or checks.get('fulfillment') is not True or checks.get('queue_healthy') is not True or type(checks.get('dead_letters')) is not int or checks['dead_letters']!=0 or type(checks.get('requests')) is not int or checks['requests']<100 or type(checks.get('failures')) is not int or checks['failures']!=0:
        raise ValueError('Staging functional and availability gates did not pass')
    config=yaml.safe_load(production.read_text())
    config['images']=staged['images']
    temporary=production.with_suffix('.tmp')
    temporary.write_text(yaml.safe_dump(config,sort_keys=False))
    temporary.replace(production)
    return {'source_commit':commit,'images':refs,'staging_verified_at':evidence['verified_at']}


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--staging',type=Path,default=Path('deploy/overlays/staging/kustomization.yaml'))
    parser.add_argument('--production',type=Path,default=Path('deploy/overlays/production/kustomization.yaml'))
    parser.add_argument('--evidence',type=Path,required=True)
    args=parser.parse_args()
    record=promote(args.staging,args.production,json.loads(args.evidence.read_text()))
    Path('deploy/releases').mkdir(parents=True,exist_ok=True)
    Path('deploy/releases/production.json').write_text(json.dumps(record,indent=2)+'\n')
    print('Production desired state now references the verified staging digests; review the GitOps PR before merging.')
