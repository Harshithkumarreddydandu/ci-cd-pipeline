import json
import os
import time
import unittest
import uuid
from unittest.mock import patch
from botocore.exceptions import BotoCoreError
from app.messaging import SQSQueue
from app.store import OrderStore,fingerprint
from app.worker import Worker

@unittest.skipUnless(os.getenv('TEST_DATABASE_URL') and os.getenv('TEST_SQS_ENDPOINT'),'Set database and queue endpoints for real SQS-protocol integration')
class SQSProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store=OrderStore(os.environ['TEST_DATABASE_URL']);cls.store.migrate()
    def setUp(self):
        with self.store.connect() as c:c.execute('TRUNCATE orders CASCADE')
        suffix=uuid.uuid4().hex[:10]
        self.queue=SQSQueue(endpoint=os.environ['TEST_SQS_ENDPOINT'],queue_name='events-'+suffix,dlq_name='dead-'+suffix)
        client=self.queue.client
        self.queue.dlq_url=client.create_queue(QueueName=self.queue.dlq_name)['QueueUrl']
        arn=client.get_queue_attributes(QueueUrl=self.queue.dlq_url,AttributeNames=['QueueArn'])['Attributes']['QueueArn']
        self.queue.queue_url=client.create_queue(QueueName=self.queue.queue_name,Attributes={'VisibilityTimeout':'1','RedrivePolicy':json.dumps({'deadLetterTargetArn':arn,'maxReceiveCount':2})})['QueueUrl']
        self.worker=Worker(self.store,self.queue)
    def tearDown(self):
        for url in [self.queue.queue_url,self.queue.dlq_url]:self.queue.client.delete_queue(QueueUrl=url)
    def order(self):
        return self.store.create(str(uuid.uuid4()),fingerprint([{'product_id':'01','quantity':1}]),[{'product_id':'01','quantity':1,'unit_price_cents':12900,'name':'Headphones'}])[0]
    def test_real_queue_publishes_fulfills_and_acknowledges(self):
        order=self.order();self.worker.tick()
        self.assertEqual(self.store.get(order['id'])['fulfillment_status'],'fulfilled')
        self.assertEqual(self.queue.stats(),{'ready':0,'dead_letters':0})
    def test_receipt_commit_survives_lost_queue_ack(self):
        order=self.order();self.worker.publish_one();message=self.queue.receive()[0]
        with patch.object(self.queue,'delete',side_effect=BotoCoreError()):self.assertFalse(self.worker.consume(message))
        before=self.store.get(order['id'])['fulfilled_at']
        self.queue.client.change_message_visibility(QueueUrl=self.queue.queue_url,ReceiptHandle=message['ReceiptHandle'],VisibilityTimeout=0)
        replay=self.queue.receive()[0];self.assertTrue(self.worker.consume(replay))
        self.assertEqual(self.store.get(order['id'])['fulfilled_at'],before)
        with self.store.connect() as c:self.assertEqual(c.execute('SELECT count(*) AS n FROM consumer_receipts').fetchone()['n'],1)
    def test_poison_message_redrives_to_dead_letter_queue(self):
        self.queue.client.send_message(QueueUrl=self.queue.queue_url,MessageBody='not valid json')
        end=time.monotonic()+15
        while time.monotonic()<end:
            for message in self.queue.receive():
                self.assertFalse(self.worker.consume(message))
                self.queue.client.change_message_visibility(QueueUrl=self.queue.queue_url,ReceiptHandle=message['ReceiptHandle'],VisibilityTimeout=0)
            if self.queue.stats()['dead_letters']==1:break
        self.assertEqual(self.queue.stats()['dead_letters'],1)
    def test_network_publish_failure_preserves_pending_intent(self):
        order=self.order();bad=Worker(self.store,SQSQueue(endpoint='http://127.0.0.1:1',queue_url='http://127.0.0.1:1/source',dlq_url='http://127.0.0.1:1/dead'))
        with self.assertRaises(BotoCoreError):bad.publish_one()
        self.assertEqual(self.store.event_stats()['pending'],1)
        with self.store.connect() as c:c.execute('UPDATE outbox SET available_at=now()')
        self.worker.tick();self.assertEqual(self.store.get(order['id'])['fulfillment_status'],'fulfilled')
    def test_environment_configuration_resolves_queue_names(self):
        with patch.dict(os.environ,{'SQS_ENDPOINT_URL':os.environ['TEST_SQS_ENDPOINT'],'SQS_QUEUE_NAME':self.queue.queue_name,'SQS_DLQ_NAME':self.queue.dlq_name}):
            queue=SQSQueue.from_env();queue.resolve()
        self.assertEqual(queue.queue_url,self.queue.queue_url)
