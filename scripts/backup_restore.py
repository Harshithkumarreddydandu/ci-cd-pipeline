"""Demonstrate actual logical backup/restore into an isolated temporary database."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import time
import uuid

parser=argparse.ArgumentParser()
parser.add_argument('--output',type=Path,default=Path('backups'))
args=parser.parse_args()
args.output.mkdir(parents=True,exist_ok=True)
args.output.chmod(0o700)
name='orbit-restore-'+uuid.uuid4().hex[:8]
archive=args.output/('orbit-'+time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())+'-'+uuid.uuid4().hex[:6]+'.dump')

def snapshot(command):
    query="SELECT json_build_object('orders',(SELECT coalesce(json_agg(t ORDER BY id),'[]') FROM orders t),'outbox',(SELECT coalesce(json_agg(t ORDER BY id),'[]') FROM outbox t),'receipts',(SELECT coalesce(json_agg(t ORDER BY event_id),'[]') FROM consumer_receipts t))::text;"
    return subprocess.check_output(command+['psql','-U','orbit','-d','orbit','-At','-c',query]).strip()

try:
    # Quiesce order writers so the source comparison and pg_dump represent the same data.
    subprocess.run(['docker','compose','stop','orders','worker'],check=True)
    try:
        before=snapshot(['docker','compose','exec','-T','postgres'])
        with archive.open('wb') as output:
            subprocess.run(['docker','compose','exec','-T','postgres','pg_dump','-U','orbit','-d','orbit','-Fc','--no-owner','--no-privileges'],stdout=output,check=True)
        archive.chmod(0o600)
    finally:
        subprocess.run(['docker','compose','up','-d','orders','worker'],check=True)
    subprocess.run(['docker','run','--rm','-d','--name',name,'-e','POSTGRES_USER=orbit','-e','POSTGRES_DB=orbit','-e','POSTGRES_PASSWORD=restore-test-only','postgres:17-alpine'],stdout=subprocess.DEVNULL,check=True)
    for _ in range(60):
        if subprocess.run(['docker','exec',name,'pg_isready','-U','orbit','-d','orbit'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0:break
        time.sleep(1)
    else:raise RuntimeError('Restore target failed to start')
    with archive.open('rb') as source:
        subprocess.run(['docker','exec','-i',name,'pg_restore','-U','orbit','-d','orbit','--no-owner','--no-privileges','--exit-on-error'],stdin=source,check=True)
    restored=snapshot(['docker','exec',name])
    if before!=restored:raise RuntimeError('Restored order records differ from the backup snapshot')
    # Verify restored database behavior too, not only its existing row contents.
    probe_id=str(uuid.uuid4())
    probe_sql="INSERT INTO orders(id,idempotency_key,payload_hash,items,total_cents) VALUES ('"+probe_id+"','"+str(uuid.uuid4())+"','"+('a'*64)+"','[]',1); SELECT count(*) FROM outbox WHERE order_id='"+probe_id+"';"
    result=subprocess.check_output(['docker','exec',name,'psql','-U','orbit','-d','orbit','-At','-c',probe_sql],text=True)
    if result.strip().splitlines()[-1]!='1':raise RuntimeError('Restored outbox trigger did not execute')
    proof={'restored_trigger_verified':True,'verified_at':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),'orders':len(json.loads(restored)['orders']),
           'source_sha256':hashlib.sha256(before).hexdigest(),'restored_sha256':hashlib.sha256(restored).hexdigest(),
           'archive_sha256':hashlib.sha256(archive.read_bytes()).hexdigest(),'result':'passed'}
    archive.with_suffix('.verification.json').write_text(json.dumps(proof,indent=2)+'\n')
    print('Backup/restore verified: '+str(proof['orders'])+' orders exactly matched. Private archive: '+str(archive))
finally:
    subprocess.run(['docker','rm','-f',name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
