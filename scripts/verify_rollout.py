"""Local kind exercise: continuous checkout traffic across two rolling restarts."""
import argparse
import json
import subprocess
import uuid

parser=argparse.ArgumentParser()
parser.add_argument('--kubeconfig',default='/tmp/orbit-lab-kubeconfig')
args=parser.parse_args()
k=['kubectl','--kubeconfig',args.kubeconfig,'-n','orbit']
name='rollout-check-'+uuid.uuid4().hex[:8]
code='''import json,time,uuid,urllib.request
key=str(uuid.uuid4())
body=json.dumps({"items":[{"product_id":"01","quantity":1}]}).encode()
def call(path,post=False):
 req=urllib.request.Request("http://gateway:8080"+path,data=body if post else None,headers={"Content-Type":"application/json","Idempotency-Key":key})
 with urllib.request.urlopen(req,timeout=3) as r:return json.load(r)
order=call("/api/orders",True)
ok=bad=0
started=time.monotonic()
for index in range(600):
 try:
  if index%3==0:
   if index%30==0:key=str(uuid.uuid4());order=call("/api/orders",True)
   else:result=call("/api/orders",True);assert result["id"]==order["id"]
  elif index%3==1: result=call("/api/orders/"+order["id"]);assert result["total_cents"]==12900
  else: result=call("/api/products");assert len(result["products"])==3
  ok+=1
 except Exception as error:
  bad+=1;print(type(error).__name__,flush=True)
 if (index+1)%50==0:print(json.dumps({"completed":index+1,"failure":bad,"elapsed_seconds":round(time.monotonic()-started,2)}),flush=True)
 time.sleep(.1)
for _ in range(30):
 result=call("/api/orders/"+order["id"])
 if result.get("fulfillment_status")=="fulfilled":break
 time.sleep(.5)
else:bad+=1
print(json.dumps({"success":ok,"failure":bad}),flush=True)
raise SystemExit(bool(bad))
'''
job={'apiVersion':'batch/v1','kind':'Job','metadata':{'name':name,'namespace':'orbit'},'spec':{'backoffLimit':0,'activeDeadlineSeconds':300,'ttlSecondsAfterFinished':300,'template':{'spec':{'restartPolicy':'Never','securityContext':{'runAsNonRoot':True,'runAsUser':10001,'seccompProfile':{'type':'RuntimeDefault'}},'containers':[{'name':'traffic','image':'orbit-gateway:local','imagePullPolicy':'Never','command':['python','-c',code],'securityContext':{'allowPrivilegeEscalation':False,'capabilities':{'drop':['ALL']}},'resources':{'requests':{'cpu':'50m','memory':'32Mi'},'limits':{'cpu':'500m','memory':'96Mi'}}}]}}}}
try:
    subprocess.run(k+['apply','-f','-'],input=json.dumps(job),text=True,check=True)
    subprocess.run(k+['wait','--for=condition=Ready','pod','-l','job-name='+name,'--timeout=60s'],check=True)
    subprocess.run(k+['rollout','restart','deployment/gateway','deployment/orders','deployment/worker'],check=True)
    stream=subprocess.Popen(k+['logs','-f','job/'+name],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    result=subprocess.run(k+['wait','--for=condition=complete','job/'+name,'--timeout=330s'])
    output,_=stream.communicate(timeout=15)
    print(output,flush=True)
    result.check_returncode()
    for service in ('gateway','orders','worker'):
        subprocess.run(k+['rollout','status','deployment/'+service,'--timeout=90s'],check=True)
finally:
    subprocess.run(k+['delete','job',name,'--ignore-not-found'],stdout=subprocess.DEVNULL)
