import concurrent.futures
import json
import os
import threading
import unittest
import uuid
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from app.server import Server
from app.store import OrderStore, normalize_items


class ValidationTests(unittest.TestCase):
    def test_canonical_cart(self):
        self.assertEqual(normalize_items({'items':[{'product_id':'02','quantity':1},{'product_id':'01','quantity':2},{'product_id':'02','quantity':3}]}),
                         [{'product_id':'01','quantity':2},{'product_id':'02','quantity':4}])

    def test_invalid_carts(self):
        for payload in [None, [], {}, {'items':[]}, {'items':[{'product_id':'01','quantity':True}]},
                        {'items':[{'product_id':'01','quantity':11}]}, {'items':[{'product_id':'01','quantity':1,'price':1}]},
                        {'items':[{'product_id':'01','quantity':7}]*2}, {'items':[{'product_id':5,'quantity':1}]}]:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                normalize_items(payload)


@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'), 'Set TEST_DATABASE_URL to run real PostgreSQL integration tests')
class OrderIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = OrderStore(os.environ['TEST_DATABASE_URL'])
        cls.store.migrate()
        cls.catalog = Server(('127.0.0.1',0),'catalog')
        cls.orders = Server(('127.0.0.1',0),'orders',catalog_url=f'http://127.0.0.1:{cls.catalog.server_port}',store=cls.store)
        cls.gateway = Server(('127.0.0.1',0),'gateway',orders_url=f'http://127.0.0.1:{cls.orders.server_port}')
        for server in (cls.catalog,cls.orders,cls.gateway):
            threading.Thread(target=server.serve_forever,daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        for server in (cls.gateway,cls.orders,cls.catalog):
            server.shutdown();server.server_close()

    def setUp(self):
        with self.store.connect() as connection:
            connection.execute('TRUNCATE orders CASCADE')
        self.key = str(uuid.uuid4())
        self.payload = {'items':[{'product_id':'01','quantity':2},{'product_id':'03','quantity':1}]}

    def request(self,path='/api/orders',method='POST',payload=None,key=None):
        request=Request(f'http://127.0.0.1:{self.gateway.server_port}'+path,
                        data=json.dumps(self.payload if payload is None else payload).encode() if method=='POST' else None,
                        method=method,headers={'Content-Type':'application/json','Idempotency-Key':key or self.key})
        try:
            with urlopen(request,timeout=10) as response:
                return response.status,json.load(response),response.headers
        except HTTPError as error:
            try:return error.code,json.load(error),error.headers
            finally:error.close()

    def test_checkout_uses_server_prices_and_can_be_retrieved(self):
        status,order,headers=self.request()
        self.assertEqual(status,201)
        self.assertEqual(order['total_cents'],31700)
        self.assertEqual(str(uuid.UUID(headers['X-Request-ID'])),headers['X-Request-ID'])
        with self.store.connect() as connection:
            event=connection.execute('SELECT payload FROM outbox WHERE order_id=%s',(order['id'],)).fetchone()['payload']
        self.assertEqual(event['correlation_id'],headers['X-Request-ID'])
        status,saved,_=self.request('/api/orders/'+order['id'],'GET')
        self.assertEqual(status,200);self.assertEqual(saved['id'],order['id'])

    def test_retries_return_original_order(self):
        _,first,_=self.request()
        status,retry,_=self.request()
        self.assertEqual(status,200);self.assertTrue(retry['replayed']);self.assertEqual(first['id'],retry['id'])

    def test_reuse_key_with_different_cart_is_conflict(self):
        self.request()
        status,_,_=self.request(payload={'items':[{'product_id':'02','quantity':1}]})
        self.assertEqual(status,409)

    def test_concurrent_retries_create_one_database_row(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            responses=list(pool.map(lambda _:self.request(),range(6)))
        self.assertEqual(sum(r[0]==201 for r in responses),1)
        self.assertEqual(len({r[1]['id'] for r in responses}),1)
        with self.store.connect() as connection:
            self.assertEqual(connection.execute('SELECT count(*) AS n FROM orders').fetchone()['n'],1)

    def test_replay_survives_new_store_instance(self):
        _,order,_=self.request()
        self.assertEqual(OrderStore(os.environ['TEST_DATABASE_URL']).get(order['id'])['total_cents'],31700)

    def test_invalid_product_key_and_missing_order(self):
        self.assertEqual(self.request(payload={'items':[{'product_id':'bad','quantity':1}]})[0],400)
        self.assertEqual(self.request(key='invalid')[0],400)
        self.assertEqual(self.request('/api/orders/'+str(uuid.uuid4()),'GET')[0],404)
        self.assertEqual(self.request('/api/orders/invalid','GET')[0],400)

    def test_migration_is_repeatable(self):
        self.store.migrate();self.store.ready()
        with self.store.connect() as connection:
            self.assertEqual(connection.execute('SELECT count(*) AS n FROM schema_migrations').fetchone()['n'],3)

class MigrationRetryTests(unittest.TestCase):
    def test_transient_database_startup_retries(self):
        from unittest.mock import patch
        import psycopg
        store=OrderStore('unused')
        delays=[]
        with patch.object(store,'migrate',side_effect=[psycopg.OperationalError('starting'),None]) as migrate:
            store.migrate_with_retry(pause=delays.append)
        self.assertEqual(migrate.call_count,2);self.assertEqual(delays,[2])

    def test_startup_retry_is_bounded(self):
        from unittest.mock import patch
        import psycopg
        store=OrderStore('unused')
        with patch.object(store,'migrate',side_effect=psycopg.OperationalError('offline')) as migrate:
            with self.assertRaises(psycopg.OperationalError):store.migrate_with_retry(attempts=2,pause=lambda _:None)
        self.assertEqual(migrate.call_count,2)

@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'), 'Set TEST_DATABASE_URL for live staging verification test')
class LiveStagingVerificationTests(unittest.TestCase):
    def test_real_http_postgres_release_passes_promotion_gate(self):
        from scripts.verify_staging import verify
        from scripts.promote import image_set,promote
        from pathlib import Path
        import tempfile,yaml
        store=OrderStore(os.environ['TEST_DATABASE_URL']);store.migrate()
        sha='f'*40
        catalog=Server(('127.0.0.1',0),'catalog',sha)
        orders=Server(('127.0.0.1',0),'orders',sha,catalog_url=f'http://127.0.0.1:{catalog.server_port}',store=store)
        from app.worker import Worker
        from helpers import MemoryQueue
        engine=Worker(store,MemoryQueue());stop=threading.Event()
        worker=Server(('127.0.0.1',0),'worker',sha,store=store)
        worker.ready_hook=engine.ready;worker.event_hook=engine.snapshot
        engine.tick()
        engine_thread=threading.Thread(target=engine.run,args=(stop,),daemon=True);engine_thread.start()
        gateway=Server(('127.0.0.1',0),'gateway',sha,catalog_url=f'http://127.0.0.1:{catalog.server_port}',orders_url=f'http://127.0.0.1:{orders.server_port}',worker_url=f'http://127.0.0.1:{worker.server_port}')
        servers=[catalog,orders,worker,gateway]
        for server in servers:threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as directory:
                staging=Path(directory)/'staging.yaml';production=Path(directory)/'production.yaml'
                config={'images':[{'name':'orbit-'+s,'newName':'ghcr.io/test/orbit-'+s,'digest':'sha256:'+sha+sha[:24]} for s in ['gateway','catalog','orders','worker']]}
                staging.write_text(yaml.safe_dump(config));production.write_text(yaml.safe_dump({'resources':['production.yaml'],'images':[]}))
                evidence=verify(f'http://127.0.0.1:{gateway.server_port}',{'source_commit':sha,'images':image_set(config)},staging)
                self.assertEqual(evidence['checks']['requests'],100)
                promote(staging,production,evidence)
                self.assertEqual(yaml.safe_load(production.read_text())['images'],config['images'])
        finally:
            stop.set();engine_thread.join(timeout=5)
            for server in reversed(servers):server.shutdown();server.server_close()
