"""HTTP security regression for the rule and recovery routes.

A real ThreadingHTTPServer is started on a loopback port with a disposable state folder. Each test sends
raw requests and checks status codes and that nothing changed on disk.
"""
import contextlib
import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from src.core.engine import Engine
from src.core.server import create_server


class ApiSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='clustriva-api-f1-')
        base = Path(cls.tmp.name)
        cls.src, cls.dst, cls.state = base / 'in', base / 'out', base / 'state'
        cls.src.mkdir()
        cls.dst.mkdir()
        for index in range(3):
            (cls.src / f'x{index}.txt').write_text(f'x{index}', encoding='utf-8')
        cls.engine = Engine(cls.state)
        job = cls.engine.scan_sync(cls.src, cls.dst, {})
        cls.engine.authorize(job['id'], 'AUTHORIZE ' + job['id'])
        cls.rule = cls.engine.save_rule(job['id'], 'SAVE RULE ' + job['id'])['id']
        cls.job = job['id']
        cls.server = create_server(cls.engine, port=0)
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        cls.token = cls.server.session_token
        threading.Thread(target=cls.server.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def request(self, method, route, body=None, token=True, headers=None):
        data = None if body is None else json.dumps(body).encode('utf-8')
        req = urllib.request.Request(self.base + route, data=data, method=method)
        if token:
            req.add_header('X-Clustriva-Token', self.token)
        if body is not None:
            req.add_header('Content-Type', 'application/json')
        for name, value in (headers or {}).items():
            req.add_header(name, value)
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                return response.status, json.loads(response.read() or b'{}')
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b'{}')

    def preview_rows(self):
        with contextlib.closing(sqlite3.connect(self.engine.database)) as db:
            return db.execute('SELECT count(*) FROM rule_previews').fetchone()[0]

    def test_missing_token_is_refused_on_every_rule_and_recovery_route(self):
        for method, route, body in [('GET', '/api/rule/preview?preview=x', None),
                                    ('POST', '/api/rule/preview', {'rule': self.rule, 'wait': 0}),
                                    ('POST', '/api/rule/preview/cancel', {'preview': 'x'}),
                                    ('POST', '/api/rule/run', {'rule': self.rule, 'preview': 'x', 'confirmation': 'x'}),
                                    ('POST', '/api/rule/revoke', {'rule': self.rule}),
                                    ('GET', '/api/recovery?job=' + self.job, None),
                                    ('POST', '/api/recovery/run', {'job': self.job, 'action': 'reconcile', 'confirmation': 'RECOVER ' + self.job})]:
            status, _ = self.request(method, route, body, token=False)
            self.assertEqual(status, 403, route)

    def test_wrong_token_is_refused(self):
        old = self.token
        self.token = 'not-the-session-token'
        try:
            status, _ = self.request('POST', '/api/rule/preview', {'rule': self.rule, 'wait': 0})
            self.assertEqual(status, 403)
        finally:
            self.token = old

    def test_foreign_origin_and_host_are_refused(self):
        status, _ = self.request('GET', '/api/status', headers={'Origin': 'http://evil.example'})
        self.assertEqual(status, 403)
        status, _ = self.request('GET', '/api/status', headers={'Host': 'attacker.example:1'})
        self.assertEqual(status, 403)

    def test_rule_run_with_wrong_confirmation_creates_nothing(self):
        before = self.preview_rows()
        status, body = self.request('POST', '/api/rule/preview', {'rule': self.rule, 'wait': 0})
        self.assertEqual(status, 200)
        pid = body['preview']['id']
        for wrong in ('RUN', f'RUN {self.rule} 99', 'run ' + self.rule, ''):
            status, body = self.request('POST', '/api/rule/run', {'rule': self.rule, 'preview': pid, 'confirmation': wrong})
            self.assertEqual(status, 400, wrong)
        self.assertEqual(sorted(p.name for p in self.src.iterdir()), ['x0.txt', 'x1.txt', 'x2.txt'])
        self.assertEqual(self.preview_rows(), before + 1)

    def test_recovery_run_without_the_exact_phrase_is_refused(self):
        for phrase in ('RECOVER', 'recover ' + self.job, 'RECOVER other-job'):
            status, _ = self.request('POST', '/api/recovery/run', {'job': self.job, 'action': 'reconcile', 'confirmation': phrase})
            self.assertEqual(status, 400, phrase)

    def test_get_routes_never_change_state(self):
        with contextlib.closing(sqlite3.connect(self.engine.database)) as db:
            before = db.execute('SELECT count(*), coalesce(sum(length(status)),0) FROM rule_previews').fetchone()
        for route in ('/api/rule/preview?preview=none', '/api/recovery?job=' + self.job, '/api/rules', '/api/jobs'):
            self.request('GET', route)
        with contextlib.closing(sqlite3.connect(self.engine.database)) as db:
            after = db.execute('SELECT count(*), coalesce(sum(length(status)),0) FROM rule_previews').fetchone()
        self.assertEqual(before, after)

    def test_unknown_route_and_malformed_body_are_rejected(self):
        status, _ = self.request('POST', '/api/no-such-route', {'x': 1})
        self.assertEqual(status, 404)
        status, _ = self.request('POST', '/api/rule/run', {'rule': self.rule})
        self.assertEqual(status, 400)

    def test_preview_wait_parameter_is_clamped(self):
        status, body = self.request('POST', '/api/rule/preview', {'rule': self.rule, 'wait': 10 ** 6})
        self.assertEqual(status, 200)
        pid = body['preview']['id']
        self.request('POST', '/api/rule/preview/cancel', {'preview': pid})


if __name__ == '__main__':
    unittest.main()
