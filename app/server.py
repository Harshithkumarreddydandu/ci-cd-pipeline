"""Orbit gateway, catalog and orders services with observable failure behavior."""
import json
import concurrent.futures
import logging
import os
from pathlib import Path
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import uuid

import psycopg
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, Gauge, generate_latest
from app.client import Client, Unavailable, UpstreamResponse
from app.store import Conflict, OrderStore, fingerprint, normalize_items

REQUESTS = Counter('http_requests_total', 'Completed HTTP requests', ['service', 'route', 'status', 'version'])
LATENCY = Histogram('http_request_duration_seconds', 'HTTP request latency', ['service', 'route', 'version'])
ORDERS = Counter('orders_created_total', 'Committed new orders')
REPLAYS = Counter('order_replays_total', 'Idempotent checkout replays')
DEPENDENCY_READY = Gauge('dependency_ready', 'Dependency readiness (1 ready, 0 unavailable)', ['service', 'dependency'])
PRODUCTS = [
    {'id': '01', 'name': 'Orbit Headphones', 'category': 'AUDIO', 'price': 129, 'price_cents': 12900, 'icon': '◉', 'color': '#dff4d8'},
    {'id': '02', 'name': 'Arc Desk Light', 'category': 'WORKSPACE', 'price': 89, 'price_cents': 8900, 'icon': '⌁', 'color': '#f9e6cf'},
    {'id': '03', 'name': 'Pocket Speaker', 'category': 'AUDIO', 'price': 59, 'price_cents': 5900, 'icon': '▥', 'color': '#e5def7'},
]


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def do_GET(self):
        self.handle_request('GET')

    def do_POST(self):
        self.handle_request('POST')

    def handle_request(self, method):
        started = time.monotonic()
        self.request_id = self.headers.get('X-Request-ID', '')
        try:
            self.request_id = str(uuid.UUID(self.request_id))
        except (ValueError, AttributeError):
            self.request_id = str(uuid.uuid4())
        path = self.path.split('?', 1)[0]
        route = '/api/orders/:id' if path.startswith('/api/orders/') else path
        if route not in {'/', '/healthz', '/readyz', '/metrics', '/api/version', '/api/products', '/api/orders', '/api/orders/:id', '/api/status', '/api/events'}:
            route = 'other'
        status, content_type = 200, 'application/json'
        try:
            payload = None
            if method == 'POST':
                if path != '/api/orders':
                    status, payload = 405, {'error': 'Method not allowed'}
                else:
                    payload = self.read_json()
                    status, payload = self.place_order(payload)
            elif path == '/healthz':
                payload = {'status': 'ok', 'service': self.server.service}
            elif path == '/readyz':
                if self.server.store:
                    self.server.check_database()
                if self.server.ready_hook:
                    self.server.ready_hook()
                payload = {'status': 'ok', 'service': self.server.service}
            elif path == '/metrics':
                if self.server.store:
                    try:
                        self.server.check_database()
                    except (psycopg.Error, RuntimeError):
                        pass
                payload, content_type = generate_latest(), CONTENT_TYPE_LATEST
            elif path == '/api/version':
                payload = {'service': self.server.service, 'version': self.server.version}
            elif path == '/api/products' and self.server.service in {'catalog', 'gateway'}:
                payload = ({'products': PRODUCTS, 'version': self.server.version} if self.server.service == 'catalog'
                           else self.server.catalog.request(path, self.request_id))
            elif path.startswith('/api/orders/') and self.server.service in {'gateway', 'orders'}:
                order_id = str(uuid.UUID(path.removeprefix('/api/orders/')))
                payload = (self.server.store.get(order_id) if self.server.service == 'orders'
                           else self.server.orders.request('/api/orders/' + order_id, self.request_id))
                if payload is None:
                    status, payload = 404, {'error': 'Order not found'}
            elif path == '/api/events' and self.server.service in {'gateway','worker'}:
                payload = (self.server.event_hook() if self.server.service=='worker'
                           else self.server.worker.request('/api/events',self.request_id))
            elif path == '/api/status' and self.server.service == 'gateway':
                def inspect_dependency(entry):
                    name, client = entry
                    try:
                        return name, {**client.request('/api/version', self.request_id),
                                      **client.request('/readyz', self.request_id)}
                    except (Unavailable, UpstreamResponse):
                        return name, {'status': 'unavailable'}
                with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
                    dependencies = dict(pool.map(inspect_dependency, [('catalog', self.server.catalog), ('orders', self.server.orders), ('worker', self.server.worker)]))
                payload = {'service': 'gateway', 'version': self.server.version, 'dependencies': dependencies}
            elif path == '/' and self.server.service == 'gateway':
                payload, content_type = Path(__file__).with_name('index.html').read_bytes(), 'text/html; charset=utf-8'
            else:
                status, payload = 404, {'error': 'Not found'}
        except ValueError as error:
            status, payload = 400, {'error': str(error)}
        except Conflict as error:
            status, payload = 409, {'error': str(error)}
        except UpstreamResponse as error:
            status, payload = error.status, error.payload
        except (Unavailable, psycopg.Error, RuntimeError):
            status, payload = 503, {'error': 'A required service is temporarily unavailable; retry with the same idempotency key'}
        except Exception:
            logging.exception('Unhandled request error request_id=%s', self.request_id)
            status, payload = 500, {'error': 'Internal server error'}
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        try:
            self.respond(status, data, content_type)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        finally:
            elapsed = time.monotonic() - started
            if route != '/metrics':
                REQUESTS.labels(self.server.service, route, str(status), self.server.version).inc()
                LATENCY.labels(self.server.service, route, self.server.version).observe(elapsed)
            logging.info(json.dumps({'event': 'http_request', 'request_id': self.request_id,
                                     'service': self.server.service, 'method': method, 'route': route,
                                     'status': status, 'duration_ms': round(elapsed * 1000, 2)}))

    def read_json(self):
        if self.headers.get('Transfer-Encoding'):
            raise ValueError('Transfer-Encoding is unsupported')
        if self.headers.get_content_type() != 'application/json':
            raise ValueError('Content-Type must be application/json')
        try:
            length = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            raise ValueError('Invalid Content-Length') from None
        if not 1 <= length <= 16384:
            raise ValueError('Request body must be between 1 and 16384 bytes')
        try:
            return json.loads(self.rfile.read(length))
        except (ValueError, UnicodeDecodeError):
            raise ValueError('Invalid JSON body') from None

    def place_order(self, payload):
        if self.server.service not in {'gateway', 'orders'}:
            return 405, {'error': 'Method not allowed'}
        try:
            key = str(uuid.UUID(self.headers.get('Idempotency-Key', '')))
        except ValueError:
            raise ValueError('Idempotency-Key must be a UUID') from None
        items = normalize_items(payload)
        if self.server.service == 'gateway':
            result = self.server.orders.request('/api/orders', self.request_id, 'POST', {'items': items}, key)
            return (200 if result.get('replayed') else 201), result
        hashed = fingerprint(items)
        previous = self.server.store.replay(key, hashed)
        if previous:
            REPLAYS.inc()
            return 200, {**previous, 'replayed': True}
        catalog = self.server.catalog.request('/api/products', self.request_id)
        products = {product['id']: product for product in catalog['products']}
        priced = []
        for item in items:
            if item['product_id'] not in products:
                raise ValueError('Unknown product ID')
            product = products[item['product_id']]
            priced.append({**item, 'name': product['name'], 'unit_price_cents': product['price_cents']})
        order, created = self.server.store.create(key, hashed, priced, correlation_id=self.request_id)
        (ORDERS if created else REPLAYS).inc()
        return (201 if created else 200), {**order, 'replayed': not created}

    def respond(self, status, data, content_type):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('X-Request-ID', self.request_id)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Connection', 'close')
        self.end_headers()
        self.close_connection = True
        self.wfile.write(data)

    def log_message(self, *_):
        pass  # Structured completion log is emitted once per request.


class Server(ThreadingHTTPServer):
    daemon_threads = False
    block_on_close = True

    def __init__(self, address, service='gateway', version='dev', catalog_url='http://catalog:8080',
                 orders_url='http://orders:8080', store=None, worker_url='http://worker:8080'):
        self.service, self.version, self.store = service, version, store
        self.ready_hook = None
        self.event_hook = None
        self.worker = Client(worker_url)
        self.catalog, self.orders = Client(catalog_url), Client(orders_url)
        super().__init__(address, Handler)

    def check_database(self):
        try:
            self.store.ready()
        except (psycopg.Error, RuntimeError):
            DEPENDENCY_READY.labels(self.service, 'postgres').set(0)
            raise
        DEPENDENCY_READY.labels(self.service, 'postgres').set(1)


def main():
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    service = os.getenv('SERVICE_NAME', 'gateway')
    store = None
    if service in {'orders','worker'}:
        database_url = os.environ.get('DATABASE_URL') or psycopg.conninfo.make_conninfo(
            host=os.environ['PGHOST'], dbname=os.environ['PGDATABASE'],
            user=os.environ['PGUSER'], password=os.environ['PGPASSWORD'])
        store = OrderStore(database_url)
        store.migrate_with_retry()
    server = Server(('0.0.0.0', int(os.getenv('PORT', '8080'))), service, os.getenv('APP_VERSION', 'dev'),
                    os.getenv('CATALOG_URL', 'http://catalog:8080'), os.getenv('ORDERS_URL', 'http://orders:8080'), store, os.getenv('WORKER_URL','http://worker:8080'))
    stop_event=threading.Event()
    worker_thread=None
    if service=='worker':
        from app.messaging import SQSQueue
        from app.worker import Worker
        worker=Worker(store,SQSQueue.from_env())
        server.ready_hook=worker.ready
        server.event_hook=worker.snapshot
        worker_thread=threading.Thread(target=worker.run,args=(stop_event,),daemon=True)
        worker_thread.start()
    def stop(*_):
        stop_event.set()
        threading.Thread(target=server.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    logging.info(json.dumps({'event': 'server_started', 'service': service, 'version': server.version}))
    try:
        server.serve_forever()
    finally:
        server.server_close()
        stop_event.set()
        if worker_thread:worker_thread.join(timeout=15)


if __name__ == '__main__':
    main()
