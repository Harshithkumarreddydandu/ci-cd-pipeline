"""Bounded downstream HTTP with a thread-safe, single-probe circuit breaker."""
import json
from http.client import HTTPException
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class Unavailable(Exception):
    pass


class UpstreamResponse(Exception):
    def __init__(self, status, payload):
        self.status, self.payload = status, payload


class Client:
    def __init__(self, base_url, threshold=3, recovery_seconds=10, clock=time.monotonic):
        self.base_url = base_url.rstrip('/')
        self.threshold, self.recovery_seconds, self.clock = threshold, recovery_seconds, clock
        self.failures, self.open_until, self.probing = 0, 0, False
        self.lock = threading.Lock()

    def request(self, path, request_id='', method='GET', payload=None, key=None):
        with self.lock:
            if self.open_until:
                if self.clock() < self.open_until or self.probing:
                    raise Unavailable('Dependency circuit is open')
                self.probing = True
        headers = {'X-Request-ID': request_id, 'Content-Type': 'application/json'}
        if key:
            headers['Idempotency-Key'] = key
        data = None if payload is None else json.dumps(payload).encode()
        try:
            request = Request(self.base_url + path, data=data, headers=headers, method=method)
            with urlopen(request, timeout=4) as response:
                body = json.loads(response.read(262145))
            self.success()
            return body
        except HTTPError as error:
            try:
                body = json.loads(error.read(65536))
            except (ValueError, OSError, HTTPException):
                body = {'error': 'Dependency request failed'}
            finally:
                error.close()
            if error.code < 500:
                self.success()
                raise UpstreamResponse(error.code, body)
            self.failure()
            raise Unavailable('Dependency is unavailable') from None
        except (URLError, TimeoutError, OSError, ValueError, HTTPException):
            self.failure()
            raise Unavailable('Dependency is unavailable') from None

    def success(self):
        with self.lock:
            self.failures, self.open_until, self.probing = 0, 0, False

    def failure(self):
        with self.lock:
            self.failures += 1
            if self.failures >= self.threshold or self.probing:
                self.open_until = self.clock() + self.recovery_seconds
            self.probing = False
