import concurrent.futures
import json
import os
import threading
import unittest
import uuid
from unittest.mock import patch
import psycopg
from app.store import OrderStore,fingerprint
from app.worker import Worker
from helpers import MemoryQueue

@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'),'Set TEST_DATABASE_URL for transactional event tests')
class TransactionalEventTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store=OrderStore(os.environ['TEST_DATABASE_URL']);cls.store.migrate()
    def setUp(self):
        with self.store.connect() as c:c.execute('TRUNCATE orders CASCADE')
        self.queue=MemoryQueue();self.worker=Worker(self.store,self.queue)
    def order(self):
        items=[{'product_id':'01','quantity':1,'unit_price_cents':12900,'name':'Orbit Headphones'}]
        return self.store.create(str(uuid.uuid4()),fingerprint([{'product_id':'01','quantity':1}]),items)[0]
    def event(self):
        with self.store.connect() as c:return c.execute('SELECT * FROM outbox LIMIT 1').fetchone()
    def test_order_and_event_are_committed_together(self):
        order=self.order();event=self.event()
        self.assertEqual(str(event['order_id']),order['id']);self.assertEqual(order['fulfillment_status'],'pending')
    def test_failed_outbox_insert_rolls_back_order(self):
        with self.store.connect() as c:c.execute('ALTER TABLE outbox ADD CONSTRAINT test_reject_events CHECK (false) NOT VALID')
        try:
            with self.assertRaises(psycopg.errors.CheckViolation):self.order()
            with self.store.connect() as c:self.assertEqual(c.execute('SELECT count(*) AS n FROM orders').fetchone()['n'],0)
        finally:
            with self.store.connect() as c:c.execute('ALTER TABLE outbox DROP CONSTRAINT test_reject_events')
    def test_parallel_publishers_lease_each_event_only_once(self):
        for _ in range(8):self.order()
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            events=list(pool.map(lambda _:self.store.claim_event(),range(8)))
        self.assertEqual(len({e['id'] for e in events}),8);self.assertIsNone(self.store.claim_event())
    def test_expired_lease_is_reclaimed_and_stale_owner_is_fenced(self):
        self.order();old=self.store.claim_event()
        with self.store.connect() as c:c.execute("UPDATE outbox SET lease_until=now()-interval '1 second'")
        new=self.store.claim_event()
        self.assertNotEqual(old['lease_token'],new['lease_token']);self.assertFalse(self.store.published(old));self.assertTrue(self.store.published(new))
    def test_queue_failure_keeps_durable_delivery_intent(self):
        self.order();self.queue.fail_send=True
        with self.assertRaises(OSError):self.worker.publish_one()
        event=self.event();self.assertIsNone(event['published_at']);self.assertIsNone(event['lease_token']);self.assertEqual(event['last_error'],'OSError')
        with self.store.connect() as c:c.execute("UPDATE outbox SET available_at=now()-interval '1 second'")
        self.queue.fail_send=False;self.worker.tick()
        self.assertIsNotNone(self.event()['published_at'])
    def test_duplicate_delivery_produces_one_receipt_and_stable_timestamp(self):
        order=self.order();event=self.event()['payload']
        self.assertTrue(self.store.fulfill(event));first=self.store.get(order['id'])
        self.assertFalse(self.store.fulfill(event));self.assertEqual(self.store.get(order['id'])['fulfilled_at'],first['fulfilled_at'])
        with self.store.connect() as c:self.assertEqual(c.execute('SELECT count(*) AS n FROM consumer_receipts').fetchone()['n'],1)
    def test_parallel_consumers_commit_one_receipt(self):
        self.order();event=self.event()['payload']
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:results=list(pool.map(lambda _:self.store.fulfill(event),range(6)))
        self.assertEqual(sum(results),1)
    def test_lost_ack_replay_does_not_repeat_fulfillment(self):
        order=self.order();self.worker.publish_one();message=self.queue.receive()[0]
        self.queue.fail_delete=True
        self.assertFalse(self.worker.consume(message))
        self.assertEqual(self.store.get(order['id'])['fulfillment_status'],'fulfilled')
        self.queue.fail_delete=False;self.assertTrue(self.worker.consume(message))
        with self.store.connect() as c:self.assertEqual(c.execute('SELECT count(*) AS n FROM consumer_receipts').fetchone()['n'],1)
    def test_invalid_and_uncommitted_events_are_not_acknowledged(self):
        self.order()
        for payload in ['not-json',json.dumps({'type':'unknown'}),json.dumps({'type':'order.confirmed','schema_version':1,'event_id':str(uuid.uuid4()),'order_id':str(uuid.uuid4())})]:
            self.assertFalse(self.worker.consume({'Body':payload,'ReceiptHandle':'invalid'}))
        self.assertEqual(self.queue.deleted,[])
    def test_cycle_exposes_live_stats_and_readiness(self):
        order=self.order()
        with self.assertRaises(RuntimeError):self.worker.ready()
        self.worker.tick();self.worker.ready()
        self.assertEqual(self.worker.snapshot()['pending'],0);self.assertEqual(self.store.get(order['id'])['fulfillment_status'],'fulfilled')
        self.worker.clock=lambda:self.worker.last_success+31
        with self.assertRaises(RuntimeError):self.worker.ready()
        self.assertFalse(self.worker.snapshot()['healthy'])
    def test_worker_loop_recovers_after_dependency_exception(self):
        stop=threading.Event()
        calls=[]
        def cycle():
            calls.append(1)
            if len(calls)==1:raise OSError('down')
            stop.set()
        with patch.object(self.worker,'tick',side_effect=cycle) as tick:
            self.worker.run(stop)
        self.assertEqual(tick.call_count,2)

    def test_legacy_writer_also_creates_delivery_intent(self):
        order_id=uuid.uuid4()
        with self.store.connect() as c:
            c.execute("INSERT INTO orders(id,idempotency_key,payload_hash,items,total_cents) VALUES (%s,%s,%s,'[]',12900)",(order_id,uuid.uuid4(),'a'*64))
        event=self.event()
        self.assertEqual(event['order_id'],order_id)
        self.assertEqual(event['payload']['event_id'],str(order_id))
        self.worker.tick()
        self.assertEqual(self.store.get(str(order_id))['fulfillment_status'],'fulfilled')
