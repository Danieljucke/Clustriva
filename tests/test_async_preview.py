"""Asynchronous rule previews. Disposable temporary folders only."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from src.core import engine as engine_module
from src.core.engine import Engine, ValidationError


class PreviewCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.src = self.base / 'incoming'
        self.dst = self.base / 'organized'
        self.src.mkdir()
        self.dst.mkdir()
        self.engine = Engine(self.base / 'state')

    def tearDown(self):
        self.tmp.cleanup()

    def file(self, name, data=b'x'):
        (self.src / name).write_bytes(data)

    def rule(self):
        job = self.engine.scan_sync(self.src, self.dst, {'orgDocs': 'bytype'})
        self.engine.authorize(job['id'], 'AUTHORIZE ' + job['id'])
        return self.engine.save_rule(job['id'], 'SAVE RULE ' + job['id'])

    def gate_scan(self):
        """Replace the scan with one that waits on an event, so a preview stays 'building'."""
        release = threading.Event()
        real_scan = Engine._scan_worker

        def gated(engine_self, jid, src, dst, opts):
            release.wait(60)
            return real_scan(engine_self, jid, src, dst, opts)
        return release, mock.patch.object(Engine, '_scan_worker', gated)


class AsyncPreviewTests(PreviewCase):
    def test_start_preview_returns_immediately_while_building(self):
        self.file('a.pdf')
        rule = self.rule()
        release, patch = self.gate_scan()
        with patch:
            started = time.monotonic()
            pv = self.engine.start_preview(rule['id'])['preview']
            self.assertLess(time.monotonic() - started, 5)
            self.assertEqual(pv['status'], 'building')
            release.set()
            done = self.engine.wait_for_preview(pv['id'], timeout=60)
        self.assertEqual(done['preview']['status'], 'open')
        self.assertEqual(done['preview']['operation_count'], 1)

    def test_read_only_requests_stay_responsive_during_a_large_preview(self):
        self.file('a.pdf')
        rule = self.rule()
        release, patch = self.gate_scan()
        with patch:
            pv = self.engine.start_preview(rule['id'])['preview']
            answered = {}

            def read_only():
                answered['jobs'] = len(self.engine.recent_jobs())
                answered['plan'] = self.engine.list_plan(pv['job_id'], 1, 10)['total']
                answered['preview'] = self.engine.get_preview(pv['id'], 1, 10)['preview']['status']
            reader = threading.Thread(target=read_only)
            reader.start()
            reader.join(10)
            self.assertFalse(reader.is_alive(), 'read-only request blocked behind the preview')
            self.assertEqual(answered['preview'], 'building')
            release.set()
            self.engine.wait_for_preview(pv['id'], timeout=60)

    def test_cancel_during_building_prevents_execution(self):
        self.file('a.pdf')
        rule = self.rule()
        release, patch = self.gate_scan()
        with patch:
            pv = self.engine.start_preview(rule['id'])['preview']
            cancelled = self.engine.cancel_preview(pv['id'])['preview']
            release.set()
            self.engine.wait_for_preview(pv['id'], timeout=60)
        self.assertEqual(cancelled['status'], 'cancelled')
        self.assertEqual(self.engine.get_preview(pv['id'], 1, 10)['preview']['status'], 'cancelled')
        with self.assertRaises(ValidationError):
            self.engine.run_rule(rule['id'], pv['id'], f"RUN {rule['id']} 1")
        self.assertTrue((self.src / 'a.pdf').exists())

    def test_revocation_during_building_invalidates_the_preview(self):
        self.file('a.pdf')
        rule = self.rule()
        release, patch = self.gate_scan()
        with patch:
            pv = self.engine.start_preview(rule['id'])['preview']
            self.engine.revoke_rule(rule['id'])
            release.set()
            self.engine.wait_for_preview(pv['id'], timeout=60)
        self.assertNotEqual(self.engine.get_preview(pv['id'], 1, 10)['preview']['status'], 'open')
        with self.assertRaises(ValidationError):
            self.engine.run_rule(rule['id'], pv['id'], f"RUN {rule['id']} 1")
        self.assertTrue((self.src / 'a.pdf').exists())

    def test_two_previews_of_one_rule_are_independent(self):
        self.file('a.pdf')
        rule = self.rule()
        first = self.engine.preview_rule(rule['id'])['preview']
        second = self.engine.preview_rule(rule['id'])['preview']
        self.assertNotEqual(first['job_id'], second['job_id'])
        self.assertEqual(first['operation_count'], second['operation_count'])
        run = self.engine.run_rule(rule['id'], first['id'], f"RUN {rule['id']} 1")
        self.engine.wait_for_job(run['id'], timeout=60)
        self.assertEqual(self.engine.get_preview(second['id'], 1, 10)['preview']['status'], 'open')

    def test_two_concurrent_runs_cannot_consume_the_same_preview(self):
        self.file('a.pdf')
        rule = self.rule()
        pv = self.engine.preview_rule(rule['id'])['preview']
        outcomes = []

        def attempt():
            try:
                outcomes.append(self.engine.run_rule(rule['id'], pv['id'], f"RUN {rule['id']} 1")['id'])
            except ValidationError as exc:
                outcomes.append(str(exc))
        threads = [threading.Thread(target=attempt) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        jobs = [o for o in outcomes if len(o) == 12]
        self.assertEqual(len(jobs), 1, outcomes)
        self.engine.wait_for_job(jobs[0], timeout=60)

    def test_cancelling_preview_does_not_cancel_other_previews(self):
        self.file('a.pdf')
        rule = self.rule()
        keep = self.engine.preview_rule(rule['id'])['preview']
        release, patch = self.gate_scan()
        with patch:
            pv = self.engine.start_preview(rule['id'])['preview']
            self.engine.cancel_preview(pv['id'])
            release.set()
            self.engine.wait_for_preview(pv['id'], timeout=60)
        self.assertEqual(self.engine.get_preview(keep['id'], 1, 10)['preview']['status'], 'open')


class AsyncPreviewApiTests(PreviewCase):
    def setUp(self):
        super().setUp()
        from src.core.server import create_server
        self.server = create_server(self.engine, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
        super().tearDown()

    def call(self, method, route, payload=None):
        from urllib.error import HTTPError
        from urllib.request import Request, urlopen
        headers = {'X-Clustriva-Token': self.server.session_token}
        data = None
        if payload is not None:
            headers['Content-Type'] = 'application/json'
            data = json.dumps(payload).encode()
        try:
            with urlopen(Request(self.base_url + route, data=data, headers=headers, method=method), timeout=60) as res:
                return res.status, json.loads(res.read().decode('utf-8'))
        except HTTPError as exc:
            return exc.code, json.loads(exc.read().decode('utf-8', 'replace') or '{}')

    def test_post_returns_promptly_with_building_status_for_a_large_preview(self):
        self.file('a.pdf')
        rule = self.rule()
        release, patch = self.gate_scan()
        with patch:
            started = time.monotonic()
            status, body = self.call('POST', '/api/rule/preview', {'rule': rule['id'], 'wait': 0.2})
            elapsed = time.monotonic() - started
            self.assertEqual(status, 200)
            self.assertLess(elapsed, 10)
            self.assertEqual(body['preview']['status'], 'building')
            pid = body['preview']['id']
            status, body = self.call('GET', f'/api/rule/preview?preview={pid}&page=1&limit=5')
            self.assertEqual(body['preview']['status'], 'building')
            status, body = self.call('POST', '/api/rule/preview/cancel', {'preview': pid})
            self.assertEqual(status, 200)
            self.assertEqual(body['preview']['status'], 'cancelled')
            release.set()
            self.engine.wait_for_preview(pid, timeout=60)

    def test_small_preview_still_completes_within_the_request(self):
        self.file('a.pdf')
        rule = self.rule()
        status, body = self.call('POST', '/api/rule/preview', {'rule': rule['id']})
        self.assertEqual(status, 200)
        self.assertEqual(body['preview']['status'], 'open')


if __name__ == '__main__':
    unittest.main()
