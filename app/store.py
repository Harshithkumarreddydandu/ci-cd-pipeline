"""Transactional order storage. No payment or personal data is collected."""
import hashlib
import json
import logging
import time
from pathlib import Path
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


class Conflict(Exception):
    pass


def normalize_items(payload):
    if not isinstance(payload, dict) or set(payload) != {'items'}:
        raise ValueError('Provide an items array only')
    items = payload['items']
    if not isinstance(items, list) or not 1 <= len(items) <= 20:
        raise ValueError('Include between 1 and 20 items')
    quantities = {}
    for item in items:
        if not isinstance(item, dict) or set(item) != {'product_id', 'quantity'}:
            raise ValueError('Each item needs product_id and quantity')
        product, quantity = item['product_id'], item['quantity']
        if not isinstance(product, str) or not 1 <= len(product) <= 32:
            raise ValueError('Invalid product ID')
        if type(quantity) is not int or not 1 <= quantity <= 10:
            raise ValueError('Quantity must be an integer from 1 to 10')
        quantities[product] = quantities.get(product, 0) + quantity
        if quantities[product] > 10:
            raise ValueError('Maximum quantity per product is 10')
    return [{'product_id': key, 'quantity': quantities[key]} for key in sorted(quantities)]


def fingerprint(items):
    return hashlib.sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()


class OrderStore:
    def __init__(self, database_url):
        self.database_url = database_url

    def connect(self):
        # Each request owns its connection/transaction; no cross-thread transactions.
        return psycopg.connect(self.database_url, connect_timeout=2, row_factory=dict_row,
                               options='-c statement_timeout=3000 -c lock_timeout=2000')

    def migrate(self):
        with self.connect() as conn:
            conn.execute('SELECT pg_advisory_xact_lock(746281)')
            conn.execute(Path(__file__).with_name('schema.sql').read_text())

    def migrate_with_retry(self, attempts=20, pause=time.sleep):
        for attempt in range(attempts):
            try:
                self.migrate()
                return
            except (psycopg.OperationalError, psycopg.errors.LockNotAvailable):
                if attempt + 1 == attempts:
                    raise
                logging.info(json.dumps({'event': 'migration_waiting_for_database', 'attempt': attempt + 1}))
                pause(2)

    def ready(self):
        with self.connect() as conn:
            if not conn.execute('SELECT 1 FROM schema_migrations WHERE version = 3').fetchone():
                raise RuntimeError('Migration missing')

    @staticmethod
    def public(row):
        return {'id': str(row['id']), 'status': 'confirmed', 'items': row['items'],
                'total_cents': row['total_cents'], 'currency': 'USD',
                'created_at': row['created_at'].isoformat(),
                'fulfillment_status': row.get('fulfillment_status', 'pending'),
                'fulfilled_at': row['fulfilled_at'].isoformat() if row.get('fulfilled_at') else None}

    def get(self, order_id):
        with self.connect() as conn:
            row = conn.execute('SELECT * FROM orders WHERE id = %s', (order_id,)).fetchone()
        return self.public(row) if row else None

    def replay(self, key, payload_hash):
        with self.connect() as conn:
            row = conn.execute('SELECT * FROM orders WHERE idempotency_key = %s', (key,)).fetchone()
        if row and row['payload_hash'] != payload_hash:
            raise Conflict('Idempotency key already used for different items')
        return self.public(row) if row else None

    def create(self, key, payload_hash, items, correlation_id=None):
        total = sum(item['unit_price_cents'] * item['quantity'] for item in items)
        with self.connect() as conn:
            conn.execute("SELECT set_config('orbit.correlation_id',%s,true)",(correlation_id or str(uuid.uuid4()),))
            row = conn.execute('''INSERT INTO orders (id, idempotency_key, payload_hash, items, total_cents)
                VALUES (%s, %s, %s, %s, %s) ON CONFLICT (idempotency_key) DO NOTHING RETURNING *''',
                (uuid.uuid4(), key, payload_hash, Jsonb(items), total)).fetchone()
            created = row is not None
            if not created:
                row = conn.execute('SELECT * FROM orders WHERE idempotency_key = %s', (key,)).fetchone()
                if row['payload_hash'] != payload_hash:
                    raise Conflict('Idempotency key already used for different items')
        return self.public(row), created

    def claim_event(self):
        token=uuid.uuid4()
        with self.connect() as conn:
            return conn.execute("""WITH candidate AS (
                SELECT id FROM outbox WHERE published_at IS NULL AND available_at <= now()
                AND (lease_until IS NULL OR lease_until < now()) ORDER BY created_at,id
                FOR UPDATE SKIP LOCKED LIMIT 1)
                UPDATE outbox SET lease_token=%s, lease_until=now()+interval '30 seconds', attempts=attempts+1
                FROM candidate WHERE outbox.id=candidate.id RETURNING outbox.*""", (token,)).fetchone()

    def published(self, event):
        with self.connect() as conn:
            return conn.execute("""UPDATE outbox SET published_at=now(),lease_until=NULL,lease_token=NULL,last_error=NULL
                WHERE id=%s AND lease_token=%s AND published_at IS NULL""", (event['id'],event['lease_token'])).rowcount==1

    def retry_event(self,event,error_category):
        delay=min(60,2**min(event['attempts'],6))
        with self.connect() as conn:
            conn.execute("""UPDATE outbox SET lease_until=NULL,lease_token=NULL,
                available_at=now()+(%s * interval '1 second'),last_error=%s
                WHERE id=%s AND lease_token=%s AND published_at IS NULL""",
                (delay,error_category[:80],event['id'],event['lease_token']))

    def fulfill(self,event):
        if not isinstance(event,dict) or event.get('type')!='order.confirmed' or type(event.get('schema_version')) is not int or event['schema_version']!=1:
            raise ValueError('Unsupported event schema')
        if not isinstance(event.get('event_id'),str) or not isinstance(event.get('order_id'),str):
            raise ValueError('Event IDs must be UUID strings')
        event_id,order_id=uuid.UUID(event['event_id']),uuid.UUID(event['order_id'])
        with self.connect() as conn:
            if not conn.execute('SELECT 1 FROM outbox WHERE id=%s AND order_id=%s',(event_id,order_id)).fetchone():
                raise ValueError('Event does not match a committed order')
            receipt=conn.execute('INSERT INTO consumer_receipts(event_id,order_id) VALUES (%s,%s) ON CONFLICT DO NOTHING RETURNING event_id',
                                 (event_id,order_id)).fetchone()
            if receipt:
                conn.execute("UPDATE orders SET fulfillment_status='fulfilled',fulfilled_at=now() WHERE id=%s AND fulfillment_status='pending'",(order_id,))
            return receipt is not None

    def event_stats(self):
        with self.connect() as conn:
            return conn.execute("""SELECT count(*) AS pending,
                coalesce(extract(epoch FROM now()-min(created_at)),0)::float AS oldest_seconds
                FROM outbox WHERE published_at IS NULL""").fetchone()
