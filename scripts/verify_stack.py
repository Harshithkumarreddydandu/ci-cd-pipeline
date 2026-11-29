"""Black-box smoke test, optionally including real database outage and recreation."""
import argparse
from http.client import HTTPException
import json
from pathlib import Path
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request,urlopen
import uuid

parser=argparse.ArgumentParser()
parser.add_argument('--url',default='http://localhost:8080')
parser.add_argument('--resilience',action='store_true',help='Stop/recreate this project database and restart orders, then verify recovery')
a=parser.parse_args()
key=str(uuid.uuid4());body={'items':[{'product_id':'01','quantity':2},{'product_id':'02','quantity':1}]}

def request(path,method='GET',payload=None):
    data=json.dumps(payload).encode() if payload is not None else None
    req=Request(a.url.rstrip('/')+path,data=data,method=method,headers={'Content-Type':'application/json','Idempotency-Key':key})
    try:
        with urlopen(req,timeout=12) as r:return r.status,json.load(r)
    except HTTPError as error:
        try:return error.code,json.load(error)
        finally:error.close()

def healthy():
    for _ in range(60):
        try:
            code,status=request('/api/status')
            if code==200 and all(d['status']=='ok' for d in status['dependencies'].values()):return
        except (URLError,TimeoutError,ValueError,HTTPException):pass
        time.sleep(1)
    raise RuntimeError('Stack failed to become ready')

healthy()
status,order=request('/api/orders','POST',body)
assert status==201 and order['total_cents']==34700,(status,order)
status,retry=request('/api/orders','POST',body)
assert status==200 and retry['id']==order['id'] and retry['replayed'],(status,retry)
assert request('/api/orders','POST',{'items':[{'product_id':'03','quantity':1}]})[0]==409
assert request('/api/orders/'+order['id'])[1]['id']==order['id']
print('PASS checkout, server pricing, idempotent replay, conflict, and order lookup')
if a.resilience:
    try:
        subprocess.run(['docker','compose','stop','postgres'],check=True)
        assert request('/api/orders/'+order['id'])[0]==503
        assert request('/healthz')[0]==200
        print('PASS database outage returns 503 while gateway remains live')
    finally:
        subprocess.run(['docker','compose','up','-d','--force-recreate','postgres'],check=True)
    healthy()
    subprocess.run(['docker','compose','restart','orders'],check=True)
    healthy()
    assert request('/api/orders/'+order['id'])[1]['total_cents']==34700
    status,recovered=request('/api/orders','POST',body)
    assert status==200 and recovered['id']==order['id']
    print('PASS database recreation and orders restart retain the original order and checkout key')
print('All selected stack checks passed')
