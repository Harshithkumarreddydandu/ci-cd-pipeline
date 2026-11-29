import json
from pathlib import Path
import tempfile
import unittest
from scripts.chaos_cleanup import cleanup

class Queue:
    dlq_url='dead-letters'
    def __init__(self,batches):self.client=self;self.batches=list(batches);self.deleted=[];self.returned=[]
    def receive_message(self,**_):return {'Messages':self.batches.pop(0) if self.batches else []}
    def delete_message(self,**arguments):self.deleted.append(arguments['ReceiptHandle'])
    def change_message_visibility(self,**arguments):self.returned.append(arguments['ReceiptHandle'])

class ChaosCleanupTests(unittest.TestCase):
    def test_matching_duplicate_copies_are_archived_and_unrelated_messages_preserved(self):
        marker='a'*32
        def message(name,body):return {'MessageId':name,'ReceiptHandle':name,'Body':body}
        q=Queue([[message('first',json.dumps({'type':'chaos.invalid','test_id':marker})),message('unrelated','not-json')],
                 [message('duplicate',json.dumps({'type':'chaos.invalid','test_id':marker})),message('other-test',json.dumps({'type':'chaos.invalid','test_id':'b'*32}))]])
        now=[0]
        with tempfile.TemporaryDirectory() as directory:
            removed=cleanup(q,marker,Path(directory),seconds=2,clock=lambda:now[0],pause=lambda delay:now.__setitem__(0,now[0]+delay))
            self.assertEqual(removed,2);self.assertEqual(len(list(Path(directory).glob('*.json'))),2)
        self.assertEqual(q.deleted,['first','duplicate']);self.assertEqual(q.returned,['unrelated','other-test'])
    def test_unknown_marker_cannot_remove_messages(self):
        with self.assertRaises(ValueError):cleanup(Queue([]),'unknown')
