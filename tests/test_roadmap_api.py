"""HTTP contracts for interrupted scans and recurring routine previews."""

import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from src.core.engine import Engine
from src.core.server import create_server


class RoadmapApiTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name)
        self.source = self.base / 'source'
        self.source.mkdir()
        (self.source / 'example.pdf').write_bytes(b'disposable content')
        self.state = self.base / 'state'
        self.engine = Engine(self.state)
        self.server = create_server(self.engine)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, path, payload=None, *, authenticated=True):
        headers = {'X-Clustriva-Token': self.server.session_token} if authenticated else {}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode()
            headers['Content-Type'] = 'application/json'
        request = Request(f'http://127.0.0.1:{self.server.server_port}{path}', data=data, headers=headers)
        with urlopen(request, timeout=10) as response:
            return json.load(response)

    def test_schedule_listing_requires_auth_and_starts_empty(self):
        with self.assertRaises(HTTPError) as error:
            self.request('/api/schedules', authenticated=False)
        self.assertEqual(error.exception.code, 403)
        self.assertEqual(self.request('/api/schedules')['schedules'], [])

    def test_resume_keeps_original_job_id_and_rejects_active_job(self):
        job = self.engine.scan_sync(self.source, self.base / 'destination', {})
        with self.engine._db() as db:
            db.execute("UPDATE jobs SET status='interrupted' WHERE id=?", (job['id'],))
        restarted = self.request('/api/scan/resume', {'job': job['id']})['job']
        self.assertEqual(restarted['id'], job['id'])
        self.assertTrue((self.source / 'example.pdf').exists())
        with self.assertRaises(HTTPError) as error:
            self.request('/api/scan/resume', {'job': job['id']})
        self.assertEqual(error.exception.code, 400)

    def test_concurrent_schedule_saves_reuse_the_same_rule_schedule(self):
        job = self.engine.scan_sync(self.source, self.base / 'destination', {})
        self.engine.authorize(job['id'], 'AUTHORIZE ' + job['id'])
        rule = self.engine.save_rule(job['id'], 'SAVE RULE ' + job['id'])
        request = {'rule': rule['id'], 'cadence': {'type': 'daily', 'at': '15:30'}}
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.request('/api/schedules/save', request), range(2)))
        self.assertEqual(results[0]['schedule']['id'], results[1]['schedule']['id'])
        self.assertEqual(len(self.request('/api/schedules')['schedules']), 1)

    def test_schedule_mutations_preserve_omitted_fields(self):
        job = self.engine.scan_sync(self.source, self.base / 'destination', {})
        self.engine.authorize(job['id'], 'AUTHORIZE ' + job['id'])
        rule = self.engine.save_rule(job['id'], 'SAVE RULE ' + job['id'])
        route = '/api/schedules/save'
        request = {'rule': rule['id'], 'cadence': {'type': 'daily', 'at': '15:30'}}
        schedule = self.request(route, request)['schedule']
        update = {'rule': rule['id'], 'schedule': schedule['id']}
        paused = self.request(route, {**update, 'enabled': False})['schedule']
        self.assertEqual(paused['cadence'], request['cadence'])
        self.assertFalse(paused['enabled'])
        weekly = {'type': 'weekly', 'weekday': 4, 'at': '18:30'}
        edited = self.request(route, {**update, 'cadence': weekly})['schedule']
        self.assertFalse(edited['enabled'])
        resumed = self.request(route, {**update, 'enabled': True})['schedule']
        self.assertTrue(resumed['enabled'])
        self.assertEqual(resumed['cadence'], weekly)

    def test_schedule_round_trip_can_pause_and_delete(self):
        job = self.engine.scan_sync(self.source, self.base / 'destination', {})
        self.engine.authorize(job['id'], 'AUTHORIZE ' + job['id'])
        rule = self.engine.save_rule(job['id'], 'SAVE RULE ' + job['id'])
        request = {'rule': rule['id'], 'cadence': {'type': 'weekly', 'weekday': 4, 'at': '18:30'}}
        with self.assertRaises(HTTPError) as error:
            self.request('/api/schedules/save', request, authenticated=False)
        self.assertEqual(error.exception.code, 403)
        schedule = self.request('/api/schedules/save', request)['schedule']
        self.assertEqual(schedule['cadence'], request['cadence'])
        self.assertTrue(schedule['enabled'])
        paused = self.request('/api/schedules/save', {
            **request, 'schedule': schedule['id'], 'enabled': False
        })['schedule']
        self.assertFalse(paused['enabled'])
        self.assertEqual(self.request('/api/schedules')['schedules'][0]['id'], schedule['id'])
        self.assertTrue(self.request('/api/schedules/delete', {'schedule': schedule['id']})['deleted'])
        self.assertEqual(self.request('/api/schedules')['schedules'], [])
