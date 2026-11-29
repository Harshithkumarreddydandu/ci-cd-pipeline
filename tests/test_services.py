import json
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import urlopen
from app.server import Server

class ServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = Server(("127.0.0.1", 0), "catalog", "test-catalog")
        cls.gateway = Server(("127.0.0.1", 0), "gateway", "test-gateway", f"http://127.0.0.1:{cls.catalog.server_port}")
        for server in (cls.catalog, cls.gateway):
            threading.Thread(target=server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        for server in (cls.gateway, cls.catalog):
            server.shutdown()
            server.server_close()

    def get(self, path, server=None):
        return urlopen(f"http://127.0.0.1:{(server or self.gateway).server_port}{path}", timeout=3)

    def test_probes_and_version(self):
        for path in ("/healthz", "/readyz"):
            with self.get(path) as response:
                self.assertEqual(json.load(response)["status"], "ok")
        with self.get("/api/version") as response:
            self.assertEqual(json.load(response)["version"], "test-gateway")

    def test_catalog_proxied_through_gateway(self):
        with self.get("/api/products") as response:
            data = json.load(response)
        self.assertEqual(len(data["products"]), 3)
        self.assertEqual(data["version"], "test-catalog")

    def test_unknown_route(self):
        with self.assertRaises(HTTPError) as error:
            self.get("/unknown")
        self.assertEqual(error.exception.code, 404)
        error.exception.close()

    def test_frontend_and_metrics(self):
        with self.get("/") as response:
            self.assertIn(b"Confident releases", response.read())
        with self.get("/metrics") as response:
            metrics = response.read().decode()
        self.assertIn('http_requests_total{', metrics)
        self.assertIn('service="gateway"', metrics)

    def test_upstream_outage_returns_503(self):
        server = Server(("127.0.0.1", 0), "gateway", "outage", "http://127.0.0.1:1")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with self.assertRaises(HTTPError) as error:
                self.get("/api/products", server)
            self.assertEqual(error.exception.code, 503)
            error.exception.close()
        finally:
            server.shutdown()
            server.server_close()

if __name__ == "__main__":
    unittest.main()

class HttpValidationTests(unittest.TestCase):
    def setUp(self):
        self.server=Server(('127.0.0.1',0),'gateway',catalog_url='http://127.0.0.1:1',orders_url='http://127.0.0.1:1')
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
    def tearDown(self):
        self.server.shutdown();self.server.server_close()
    def test_status_exposes_unavailable_dependencies(self):
        with urlopen(f'http://127.0.0.1:{self.server.server_port}/api/status',timeout=5) as response:
            data=json.load(response)
        self.assertEqual(data['dependencies']['catalog']['status'],'unavailable')
        self.assertEqual(data['dependencies']['orders']['status'],'unavailable')
    def test_invalid_json_and_media_type(self):
        from urllib.request import Request
        for body,media_type in [(b'{','application/json'),(b'{}','text/plain'),(b'x'*16385,'application/json')]:
            req=Request(f'http://127.0.0.1:{self.server.server_port}/api/orders',data=body,headers={'Content-Type':media_type},method='POST')
            with self.assertRaises(HTTPError) as error:urlopen(req,timeout=5)
            self.assertEqual(error.exception.code,400);error.exception.close()
    def test_unknown_post_route(self):
        from urllib.request import Request
        req=Request(f'http://127.0.0.1:{self.server.server_port}/unknown',data=b'{}',method='POST')
        with self.assertRaises(HTTPError) as error:urlopen(req,timeout=5)
        self.assertEqual(error.exception.code,405);error.exception.close()
