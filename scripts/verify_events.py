"""Local-only event delivery drill: broker outage, durable replay and poison DLQ."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time
from urllib.request import Request,urlopen
import uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.messaging import SQSQueue
from scripts.chaos_cleanup import cleanup

parser=argparse.ArgumentParser()
parser.add_argument('--chaos',action='store_true',help='Briefly stop the local broker and inject a tracked poison message')
args=parser.parse_args()
base='http://127.0.0.1:8080'
queue=SQSQueue(endpoint='http://127.0.0.1:9324');queue.resolve()
key=str(uuid.uuid4());cart={'items':[{'product_id':'01','quantity':1}]}
def api(path,payload=None):
    request=Request(base+path,data=json.dumps(payload).encode() if payload is not None else None,headers={'Content-Type':'application/json','Idempotency-Key':key})
    with urlopen(request,timeout=10) as response:return json.load(response)
def wait_order(order_id):
    end=time.monotonic()+90
    while time.monotonic()<end:
        order=api('/api/orders/'+order_id)
        if order['fulfillment_status']=='fulfilled':return order
        time.sleep(1)
    raise RuntimeError('Fulfillment did not recover')
def query(sql):
    return subprocess.check_output(['docker','compose','exec','-T','postgres','psql','-U','orbit','-d','orbit','-At','-c',sql],text=True).strip()
if args.chaos:
    try:
        subprocess.run(['docker','compose','stop','queue'],check=True)
        order=api('/api/orders',cart)
        assert order['fulfillment_status']=='pending'
        assert api('/healthz')['status']=='ok'
        assert api('/api/orders',cart)['id']==order['id']
        print('PASS checkout and idempotent replay remain available during broker outage',flush=True)
    finally:
        subprocess.run(['docker','compose','up','-d','queue'],check=True)
else:order=api('/api/orders',cart)
fulfilled=wait_order(order['id'])
order_id=str(uuid.UUID(order['id']))
event=json.loads(query("SELECT payload FROM outbox WHERE order_id='"+order_id+"'"))
queue.send(event)
time.sleep(3)
assert api('/api/orders/'+order_id)['fulfilled_at']==fulfilled['fulfilled_at']
assert query("SELECT count(*) FROM consumer_receipts WHERE order_id='"+order_id+"'")=='1'
print('PASS asynchronous fulfillment and duplicate delivery retain one durable receipt',flush=True)
if args.chaos:
    old=queue.client.get_queue_attributes(QueueUrl=queue.queue_url,AttributeNames=['VisibilityTimeout'])['Attributes']['VisibilityTimeout']
    marker=uuid.uuid4().hex;found=False
    Path('artifacts/chaos').mkdir(parents=True,exist_ok=True)
    Path('artifacts/chaos/'+marker+'.test.json').write_text(json.dumps({'test_id':marker,'type':'chaos.invalid'})+'\n')
    try:
        queue.client.set_queue_attributes(QueueUrl=queue.queue_url,Attributes={'VisibilityTimeout':'1'})
        queue.client.send_message(QueueUrl=queue.queue_url,MessageBody=json.dumps({'type':'chaos.invalid','test_id':marker}))
        end=time.monotonic()+45
        while time.monotonic()<end and not found:
            messages=queue.client.receive_message(QueueUrl=queue.dlq_url,MaxNumberOfMessages=10,WaitTimeSeconds=1).get('Messages',[])
            for message in messages:
                try:matches=json.loads(message['Body']).get('test_id')==marker
                except (ValueError,AttributeError):matches=False
                if matches:
                    queue.client.delete_message(QueueUrl=queue.dlq_url,ReceiptHandle=message['ReceiptHandle']);found=True
                else:
                    queue.client.change_message_visibility(QueueUrl=queue.dlq_url,ReceiptHandle=message['ReceiptHandle'],VisibilityTimeout=0)
        assert found,'Tracked poison message was not redriven to DLQ'
        removed=cleanup(queue,marker)
        print('PASS poison message reached DLQ; all observed matching test copies were cleaned (additional copies: '+str(removed)+')',flush=True)
    finally:
        queue.client.set_queue_attributes(QueueUrl=queue.queue_url,Attributes={'VisibilityTimeout':old})
print('Event delivery checks passed')
