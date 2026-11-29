"""Lease-based outbox publisher and idempotent SQS consumer in one worker service."""
import json
import logging
import time
from prometheus_client import Counter,Gauge
from botocore.exceptions import BotoCoreError,ClientError
import psycopg

PUBLISHED=Counter('outbox_published_total','Outbox messages accepted by the queue')
PROCESSED=Counter('fulfillment_processed_total','New fulfillment receipts committed')
DUPLICATES=Counter('fulfillment_duplicates_total','Duplicate deliveries safely acknowledged')
FAILED=Counter('fulfillment_failures_total','Failed delivery attempts',['phase'])
PENDING=Gauge('outbox_pending_events','Unpublished committed order events')
AGE=Gauge('outbox_oldest_pending_seconds','Age of oldest unpublished event')
HEALTHY=Gauge('fulfillment_worker_healthy','Last worker cycle succeeded')
QUEUE=Gauge('fulfillment_queue_messages','Approximate visible SQS messages',['queue'])


class Worker:
    def __init__(self,store,queue,clock=time.monotonic):
        self.store,self.queue,self.clock=store,queue,clock
        self.last_success=None
        self.counts={'ready':None,'dead_letters':None}

    def publish_one(self):
        event=self.store.claim_event()
        if event is None:return False
        try:
            self.queue.send(event['payload'])
        except Exception as error:
            self.store.retry_event(event,type(error).__name__)
            FAILED.labels('publish').inc()
            raise
        if self.store.published(event):
            PUBLISHED.inc()
            logging.info(json.dumps({'event':'outbox_published',**event['payload']}))
        return True

    def consume(self,message):
        try:
            event=json.loads(message['Body'])
            created=self.store.fulfill(event)
            # Commit fulfillment and deduplication receipt BEFORE deleting from SQS.
            (PROCESSED if created else DUPLICATES).inc()
            logging.info(json.dumps({**event,'event':'fulfillment_committed','duplicate':not created}))
            self.queue.delete(message)
            return True
        except (ValueError,TypeError,KeyError,OSError,psycopg.Error,BotoCoreError,ClientError):
            FAILED.labels('consume').inc()
            logging.warning(json.dumps({'event':'delivery_retry','reason':'consumer_failed','message_id':message.get('MessageId','unknown')}))
            # Leave unacknowledged. Queue visibility and redrive policy handle retry/DLQ.
            return False

    def tick(self):
        stats=self.store.event_stats();PENDING.set(stats['pending']);AGE.set(stats['oldest_seconds'])
        for _ in range(10):
            if not self.publish_one():break
        for message in self.queue.receive():self.consume(message)
        stats=self.store.event_stats();PENDING.set(stats['pending']);AGE.set(stats['oldest_seconds'])
        counts=self.queue.stats()
        self.counts=counts
        QUEUE.labels('source').set(counts['ready']);QUEUE.labels('dead_letter').set(counts['dead_letters'])
        self.last_success=self.clock()
        HEALTHY.set(1)

    def ready(self):
        if self.last_success is None or self.clock()-self.last_success>30:
            raise RuntimeError('No recent successful worker cycle')

    def snapshot(self):
        healthy=self.last_success is not None and self.clock()-self.last_success<=30
        return {**self.store.event_stats(),'queue':self.counts if healthy else {'ready':None,'dead_letters':None},'healthy':healthy}

    def run(self,stop):
        while not stop.is_set():
            try:self.tick()
            except Exception:
                HEALTHY.set(0)
                FAILED.labels('cycle').inc()
                logging.warning(json.dumps({'event':'worker_dependency_unavailable'}))
            stop.wait(.5)
