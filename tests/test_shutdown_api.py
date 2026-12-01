"""Authenticated, conservative shutdown.

POST /api/shutdown stops the local server only when no job is active. It requires the session token and the
Host/Origin checks, and it never interrupts a filesystem operation. Uses disposable folders only.
"""
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from src.core.engine import Engine
from src.core.server import create_server


class ShutdownTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='clustriva-shutdown-')
        base = Path(self.tmp.name)
        self.engine = Engine(base / 'state')
        self.server = create_server(self.engine, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        with self.engine._db() as db:
            db.execute("UPDATE jobs SET status='cancelled' WHERE status IN ('queued','running','paused','applying','quarantining')")
        try:
            self.server.shutdown()
        except Exception:
            pass
        self.server.server_close()
        self.tmp.cleanup()

    def post(self, body, token=True, host=None):
        req = urllib.request.Request(self.base + '/api/shutdown', data=json.dumps(body).encode('utf-8'), method='POST')
        req.add_header('Content-Type', 'application/json')
        if token:
            req.add_header('X-Clustriva-Token', self.server.session_token)
        if host:
            req.add_header('Host', host)
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b'{}')

    def test_shutdown_without_the_session_token_is_refused(self):
        status, _ = self.post({}, token=False)
        self.assertEqual(status, 403)
        self.assertTrue(self.thread.is_alive())

    def test_shutdown_with_a_foreign_host_is_refused(self):
        status, _ = self.post({}, host='attacker.example:1')
        self.assertEqual(status, 403)
        self.assertTrue(self.thread.is_alive())

    def test_shutdown_is_refused_while_a_job_is_active_and_the_job_is_untouched(self):
        jid = self.engine._new_job('organize', Path(self.tmp.name), None, {})
        self.engine._set(jid, status='applying')
        status, body = self.post({})
        self.assertEqual(status, 409)
        self.assertIn(jid, [job['id'] for job in body['active']])
        self.assertEqual(self.engine.get_job(jid)['status'], 'applying')
        self.assertTrue(self.thread.is_alive())

    def test_shutdown_with_no_active_jobs_stops_the_server_cleanly(self):
        status, body = self.post({})
        self.assertEqual(status, 200)
        self.assertTrue(body.get('stopping'))
        self.thread.join(timeout=10)
        self.assertFalse(self.thread.is_alive(), 'server did not stop')

    def test_active_jobs_lists_only_unfinished_work(self):
        done = self.engine._new_job('organize', Path(self.tmp.name), None, {})
        self.engine._set(done, status='completed')
        running = self.engine._new_job('duplicates', Path(self.tmp.name), None, {})
        self.engine._set(running, status='running')
        ids = [job['id'] for job in self.engine.active_jobs()]
        self.assertIn(running, ids)
        self.assertNotIn(done, ids)


if __name__ == '__main__':
    unittest.main()
