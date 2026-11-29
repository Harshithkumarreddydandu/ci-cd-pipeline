"""Remove only explicitly identified synthetic chaos messages, preserving other DLQ data."""
import json
from pathlib import Path
import re
import time


def cleanup(queue,marker,archive=Path('artifacts/chaos'),seconds=8,clock=time.monotonic,pause=time.sleep):
    if not re.fullmatch(r'[0-9a-f]{32}',marker):raise ValueError('A recorded chaos test UUID is required')
    archive.mkdir(parents=True,exist_ok=True)
    archive.chmod(0o700)
    end=clock()+seconds
    removed=0
    while clock()<end:
        messages=queue.client.receive_message(QueueUrl=queue.dlq_url,MaxNumberOfMessages=10,WaitTimeSeconds=0,VisibilityTimeout=10).get('Messages',[])
        for message in messages:
            try:
                body=json.loads(message['Body'])
                matches=isinstance(body,dict) and body.get('type')=='chaos.invalid' and body.get('test_id')==marker
            except (ValueError,KeyError):matches=False
            if matches:
                target=archive/(marker+'-'+message['MessageId']+'.json')
                target.write_text(json.dumps(message,indent=2)+'\n');target.chmod(0o600)
                queue.client.delete_message(QueueUrl=queue.dlq_url,ReceiptHandle=message['ReceiptHandle'])
                removed+=1
            else:
                queue.client.change_message_visibility(QueueUrl=queue.dlq_url,ReceiptHandle=message['ReceiptHandle'],VisibilityTimeout=0)
        pause(.5)
    return removed
