"""Continuous catalog traffic, with optional checkout and idempotent replay traffic."""
import argparse
import concurrent.futures
import json
import time
from urllib.request import Request,urlopen
import uuid

parser=argparse.ArgumentParser()
parser.add_argument('url')
parser.add_argument('--seconds',type=int,default=600)
parser.add_argument('--workers',type=int,default=5)
parser.add_argument('--checkout',action='store_true',help='Include demo order creation and replay traffic; creates database rows')
args=parser.parse_args()
end=time.monotonic()+args.seconds

def worker(_):
    ok=bad=index=0
    key=str(uuid.uuid4())
    while time.monotonic()<end:
        try:
            post=args.checkout and index%10==0
            if index%20==0:key=str(uuid.uuid4())
            payload=json.dumps({'items':[{'product_id':'01','quantity':1}]}).encode() if post else None
            request=Request(args.url.rstrip('/')+('/api/orders' if post else '/api/products'),data=payload,
                            headers={'Content-Type':'application/json','Idempotency-Key':key})
            with urlopen(request,timeout=10) as response:
                response.read();ok+=response.status in (200,201)
        except Exception:
            bad+=1
        index+=1
        time.sleep(0.1)
    return ok,bad
with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
    results=list(pool.map(worker,range(args.workers)))
print({'success':sum(x[0] for x in results),'failure':sum(x[1] for x in results)})
raise SystemExit(bool(sum(x[1] for x in results)))
