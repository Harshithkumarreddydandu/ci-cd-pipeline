import unittest
from http.client import IncompleteRead, RemoteDisconnected
from unittest.mock import patch
from urllib.error import HTTPError
from io import BytesIO
from app.client import Client, Unavailable, UpstreamResponse


class CircuitBreakerTests(unittest.TestCase):
    def test_interrupted_response_opens_circuit_and_allows_recovery(self):
        now = [10]
        client = Client('http://dependency', threshold=1, recovery_seconds=5, clock=lambda: now[0])
        with patch('app.client.urlopen') as request:
            request.return_value.__enter__.return_value.read.side_effect = IncompleteRead(b'{', 20)
            with self.assertRaises(Unavailable):
                client.request('/api/products')
        self.assertEqual(client.open_until, 15)
        now[0] = 16
        with patch('app.client.urlopen', side_effect=RemoteDisconnected('connection lost')):
            with self.assertRaises(Unavailable):
                client.request('/api/products')
        self.assertFalse(client.probing)
        self.assertEqual(client.open_until, 21)
        now[0] = 22
        with patch('app.client.urlopen') as request:
            request.return_value.__enter__.return_value.read.return_value = b'{"ok":true}'
            self.assertEqual(client.request('/api/products'), {'ok': True})
        self.assertEqual(client.open_until, 0)

    def test_opens_then_recovers_with_one_probe(self):
        now=[10]
        client=Client('http://127.0.0.1:1',threshold=2,recovery_seconds=5,clock=lambda:now[0])
        for _ in range(2):
            with self.assertRaises(Unavailable):client.request('/api/products')
        self.assertEqual(client.open_until,15)
        with patch('app.client.urlopen') as request:
            with self.assertRaises(Unavailable):client.request('/api/products')
            request.assert_not_called()
        now[0]=16
        with patch('app.client.urlopen') as request:
            request.return_value.__enter__.return_value.read.return_value=b'{"ok": true}'
            self.assertEqual(client.request('/api/products'),{'ok':True})
        self.assertEqual(client.open_until,0)

    def test_client_error_is_preserved_without_tripping_circuit(self):
        client=Client('http://dependency')
        error=HTTPError('http://dependency',409,'conflict',{},BytesIO(b'{"error":"conflict"}'))
        with patch('app.client.urlopen',side_effect=error):
            with self.assertRaises(UpstreamResponse) as result:client.request('/api/orders')
        self.assertEqual(result.exception.status,409);self.assertEqual(client.failures,0)

    def test_5xx_and_invalid_payload_count_as_failures(self):
        for result in [HTTPError('http://dependency',503,'down',{},BytesIO(b'not json')), ValueError('invalid')]:
            client=Client('http://dependency')
            with patch('app.client.urlopen',side_effect=result),self.assertRaises(Unavailable):client.request('/')
            self.assertEqual(client.failures,1)
