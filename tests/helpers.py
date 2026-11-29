"""Thread-safe transport double for deterministic worker failure tests."""
import json
import threading
import uuid

class MemoryQueue:
    def __init__(self):
        self.messages=[];self.deleted=[];self.lock=threading.Lock();self.fail_send=False;self.fail_delete=False
    def send(self,event):
        if self.fail_send:raise OSError('queue unavailable')
        with self.lock:self.messages.append({'Body':json.dumps(event),'ReceiptHandle':str(uuid.uuid4())})
    def receive(self):
        with self.lock:messages=self.messages[:];self.messages.clear()
        return messages
    def delete(self,message):
        if self.fail_delete:raise OSError('ack lost')
        self.deleted.append(message['ReceiptHandle'])
    def stats(self):return {'ready':len(self.messages),'dead_letters':0}
