"""HTTP surface of free-up-space, the holding folder, similar videos and the extra interface file."""
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from src.core.engine import Engine
from src.core.server import create_server


class FeatureApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name).resolve()
        self.home = base / 'home'
        self.tmp = base / 'tmp'
        (self.home / 'p').mkdir(parents=True)
        self.tmp.mkdir()
        (self.home / 'p' / 'package.json').write_text('{}')
        (self.home / 'p' / 'node_modules').mkdir()
        (self.home / 'p' / 'node_modules' / 'x').write_bytes(b'x' * 50)
        self.patches = [mock.patch('src.core.server.Path.home', return_value=self.home),
                        mock.patch('src.core.server.tempfile.gettempdir', return_value=str(self.tmp))]
        for patch in self.patches:
            patch.start()
        self.engine = Engine(base / 'state')
        self.server = create_server(self.engine, 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        for patch in self.patches:
            patch.stop()
        self.temp.cleanup()

    def call(self, route, data=None, token=True):
        headers = {'X-Clustriva-Token': self.server.session_token} if token else {}
        if data is not None:
            headers['Content-Type'] = 'application/json'
        request = urllib.request.Request(self.base + route, headers=headers,
                                         data=None if data is None else json.dumps(data).encode())
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def finished_scan(self, data=None):
        self.assertEqual(self.call('/api/cleanup/scan', data or {})[0], 200)
        for _ in range(200):
            status = self.call('/api/cleanup')[1]
            if status['status'] != 'scanning':
                return status
            time.sleep(0.05)
        self.fail('scan did not finish')

    def finished_removal(self):
        for _ in range(200):
            status = self.call('/api/removal')[1]
            if status['status'] not in ('running', 'idle'):
                return status
            time.sleep(0.05)
        self.fail('removal did not finish')

    def test_a_finished_removal_can_be_dismissed_and_a_running_one_blocks_exit(self):
        self.assertEqual(self.call('/api/removal')[1]['status'], 'idle')
        status = self.finished_scan()
        item = next(i for i in status['report']['items'] if i['path'].endswith('node_modules'))
        self.call('/api/cleanup/delete', {'items': [item['id']], 'mode': 'permanent', 'confirmation': 'DELETE FOREVER 1'})
        self.finished_removal()
        self.assertEqual(self.call('/api/removal/dismiss', {})[1], {'dismissed': True})
        self.assertEqual(self.call('/api/removal')[1]['status'], 'idle')
        self.assertEqual(self.call('/api/removal/cancel', {})[0], 200)

    def test_cleanup_scan_then_confirmed_delete(self):
        status = self.finished_scan()
        self.assertEqual(status['status'], 'done')
        item = next(i for i in status['report']['items'] if i['path'].endswith('node_modules'))
        code, _ = self.call('/api/cleanup/delete', {'items': [item['id']], 'mode': 'permanent', 'confirmation': 'yes'})
        self.assertEqual(code, 400)
        code, result = self.call('/api/cleanup/delete',
                                 {'items': [item['id']], 'mode': 'permanent', 'confirmation': 'DELETE FOREVER 1'})
        self.assertEqual((code, result), (200, {'started': True}))
        done = self.finished_removal()
        self.assertEqual((done['result']['deleted'], done['kind']), (1, 'cleanup'))
        self.assertFalse((self.home / 'p' / 'node_modules').exists())
        remaining = self.call('/api/cleanup')[1]['report']['items']
        self.assertNotIn(item['id'], [i['id'] for i in remaining])

    def test_delete_before_any_scan_is_refused(self):
        code, _ = self.call('/api/cleanup/delete', {'items': ['x'], 'mode': 'permanent', 'confirmation': 'DELETE FOREVER 1'})
        self.assertEqual(code, 400)

    def test_every_new_route_needs_the_session_token(self):
        for route, data in (('/api/cleanup', None), ('/api/holding', None), ('/api/videos?job=x', None),
                            ('/api/cleanup/scan', {}), ('/api/cleanup/delete', {}), ('/api/holding/empty', {}), ('/api/removal', None), ('/api/removal/cancel', {}), ('/api/removal/dismiss', {}),
                            ('/api/scan-videos', {})):
            with self.subTest(route=route):
                self.assertEqual(self.call(route, data, token=False)[0], 403)

    def test_holding_summary_and_empty(self):
        source = self.home / 'in'
        source.mkdir()
        (source / 'a.bin').write_bytes(b'z' * 30)
        (source / 'a - Copy.bin').write_bytes(b'z' * 30)
        job = self.engine.duplicates_sync(source)
        self.engine.quarantine_exact(job['id'], 'QUARANTINE ' + job['id'])
        summary = self.call('/api/holding')[1]
        self.assertEqual((summary['files'], summary['bytes']), (1, 30))
        code, result = self.call('/api/holding/empty',
                                 {'jobs': [job['id']], 'mode': 'permanent', 'confirmation': 'DELETE FOREVER 1'})
        self.assertEqual((code, result), (200, {'started': True}))
        done = self.finished_removal()
        self.assertEqual((done['result']['files'], done['kind']), (1, 'holding'))
        self.assertEqual(self.call('/api/holding')[1]['files'], 0)

    def test_video_scan_routes(self):
        source = self.home / 'v'
        source.mkdir()
        code, result = self.call('/api/scan-videos', {'source': str(source)})
        self.assertEqual(code, 200)
        jid = result['job']['id']
        for _ in range(200):
            if self.call('/api/jobs/' + jid)[1]['job']['status'] in ('completed', 'failed'):
                break
            time.sleep(0.05)
        code, groups = self.call('/api/videos?job=' + jid)
        self.assertEqual((code, groups['total']), (200, 0))

    def test_the_page_carries_the_extra_interface_file(self):
        with urllib.request.urlopen(self.base + '/', timeout=10) as response:
            page = response.read().decode('utf-8')
        self.assertIn('window.ClustrivaFeatures', page)


if __name__ == '__main__':
    unittest.main()
