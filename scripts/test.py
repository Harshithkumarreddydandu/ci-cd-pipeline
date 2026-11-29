"""Run full integration coverage against a temporary, isolated PostgreSQL container."""
import os
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

queue_name='orbit-queue-test-'+uuid.uuid4().hex[:10]
name='orbit-test-'+uuid.uuid4().hex[:10]
try:
    subprocess.run(['docker','build','-f','messaging/Dockerfile','-t','orbit-queue:local','.'],check=True,stdout=subprocess.DEVNULL)
    subprocess.run(['docker','run','--rm','-d','--name',queue_name,'-p','127.0.0.1::9324','orbit-queue:local'],check=True,stdout=subprocess.DEVNULL)
    queue_port=json.loads(subprocess.check_output(['docker','inspect',queue_name],text=True))[0]['NetworkSettings']['Ports']['9324/tcp'][0]['HostPort']
    from app.messaging import SQSQueue
    probe=SQSQueue(endpoint='http://127.0.0.1:'+queue_port)
    for _ in range(60):
        try:
            probe.client.list_queues();break
        except Exception:time.sleep(1)
    else:raise RuntimeError('Test queue failed to start')
    subprocess.run(['docker','run','--rm','-d','--name',name,
                    '-e','POSTGRES_USER=orbit','-e','POSTGRES_DB=orbit_test',
                    '-e','POSTGRES_PASSWORD=test-only-password',
                    '-p','127.0.0.1::5432','postgres:17-alpine'],check=True,stdout=subprocess.DEVNULL)
    for _ in range(60):
        if subprocess.run(['docker','exec',name,'pg_isready','-U','orbit','-d','orbit_test'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0:
            break
        time.sleep(1)
    else:
        raise RuntimeError('Test database failed to start')
    mapping=json.loads(subprocess.check_output(['docker','inspect',name],text=True))[0]['NetworkSettings']['Ports']['5432/tcp'][0]
    env={**os.environ,'TEST_SQS_ENDPOINT':'http://127.0.0.1:'+queue_port,'TEST_DATABASE_URL':f"postgresql://orbit:test-only-password@127.0.0.1:{mapping['HostPort']}/orbit_test"}
    subprocess.run([sys.executable,'-m','coverage','run','--source=app','-m','unittest','discover','-s','tests','-v'],env=env,check=True)
    subprocess.run([sys.executable,'-m','coverage','report','--fail-under=80'],check=True)
    subprocess.run([sys.executable,'-m','coverage','xml'],check=True)
finally:
    subprocess.run(['docker','rm','-f',queue_name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    subprocess.run(['docker','rm','-f',name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
