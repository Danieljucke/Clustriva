"""Loopback integration coverage for the redesign's read-only API routes."""
from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.parse
import urllib.request

from PIL import Image, ImageDraw

from src.core.engine import Engine
from src.core.server import create_server


class RedesignApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='clustriva-redesign-api-')
        self.base = Path(self.temp.name)
        self.source = self.base / 'incoming'
        self.source.mkdir()
        self.destination = self.base / 'Organized' / self.source.name
        (self.source / 'report.pdf').write_bytes(b'report')
        (self.source / 'notes.txt').write_bytes(b'notes')
        self.engine = Engine(self.base / 'state')
        self.organizer = self.engine.scan_sync(
            self.source, self.destination, {}
        )
        self.server = create_server(self.engine, port=0)
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True
        )
        self.thread.start()
        self.base_url = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
        self.temp.cleanup()

    def request(self, route, *, token=True):
        headers = {'X-Clustriva-Token': self.server.session_token} if token else {}
        return urllib.request.urlopen(
            urllib.request.Request(self.base_url + route, headers=headers), timeout=10
        )

    def json(self, route):
        with self.request(route) as response:
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
            return json.loads(response.read())

    def post_json(self, route, body):
        request = urllib.request.Request(
            self.base_url + route,
            data=json.dumps(body).encode('utf-8'),
            headers={
                'X-Clustriva-Token': self.server.session_token,
                'Content-Type': 'application/json',
            },
            method='POST',
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read())

    def test_video_merge_request_is_visible_to_shutdown_and_native_close(self):
        entered, release = threading.Event(), threading.Event()

        def pending_merge(*_):
            entered.set()
            release.wait(5)
            return {'output': 'finished.mp4'}

        with mock.patch('src.core.server.merge_videos', side_effect=pending_merge):
            worker = threading.Thread(target=self.post_json, args=('/api/video-merge', {
                'parts': ['first', 'second'], 'output': 'finished.mp4', 'confirmation': 'MERGE finished.mp4',
            }))
            worker.start()
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(self.server.active_jobs()[0]['kind'], 'video')
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    self.post_json('/api/shutdown', {})
                self.assertEqual(caught.exception.code, 409)
            finally:
                release.set()
                worker.join(10)
            self.assertFalse(worker.is_alive())
            self.assertEqual(self.server.active_jobs(), [])

    def test_all_new_routes_reject_a_missing_session_token(self):
        routes = (
            '/api/folders',
            '/api/organizer-summary?job=' + self.organizer['id'],
            '/api/media-preview?job=missing&page=1&limit=30&item=0&member=0',
        )
        for route in routes:
            with self.subTest(route=route), self.assertRaises(urllib.error.HTTPError) as caught:
                self.request(route, token=False)
            self.assertEqual(caught.exception.code, 403)
            self.assertEqual(json.loads(caught.exception.read())['error'], 'Session authorization required')

    def test_folders_route_is_authenticated_and_read_only(self):
        source_before = self.source.stat()
        state_before = self.engine.get_job(self.organizer['id'])
        body = self.json('/api/folders')
        self.assertIsInstance(body['folders'], list)
        self.assertTrue(all(set(folder) == {'name', 'path'} for folder in body['folders']))
        self.assertTrue(all(Path(folder['path']).is_absolute() for folder in body['folders']))
        self.assertEqual(self.engine.get_job(self.organizer['id']), state_before)
        source_after = self.source.stat()
        self.assertEqual((source_after.st_mtime_ns, source_after.st_size),
                         (source_before.st_mtime_ns, source_before.st_size))

    def test_organizer_summary_preserves_separate_preview(self):
        self.assertFalse(self.destination.exists())
        files_before = {p.relative_to(self.source): p.read_bytes() for p in self.source.rglob('*') if p.is_file()}
        job_before = self.engine.get_job(self.organizer['id'])
        query = urllib.parse.urlencode({'job': self.organizer['id']})
        body = self.json('/api/organizer-summary?' + query)
        self.assertEqual(body['ready']['count'], 2)
        self.assertEqual(body['ready']['bytes'], len(b'report') + len(b'notes'))
        self.assertEqual(body['review']['count'], 0)
        self.assertEqual({category['category'] for category in body['ready']['categories']},
                         {'Documents'})
        self.assertFalse(self.destination.exists(), 'a GET summary must not create the destination')
        self.assertEqual(
            {p.relative_to(self.source): p.read_bytes() for p in self.source.rglob('*') if p.is_file()},
            files_before,
        )
        self.assertEqual(self.engine.get_job(self.organizer['id']), job_before)

    def test_media_preview_returns_a_real_bounded_jpeg(self):
        pictures = self.base / 'pictures'
        pictures.mkdir()

        def textured(size):
            image = Image.new('RGB', size, 'black')
            draw = ImageDraw.Draw(image)
            for x in range(0, size[0], 4):
                draw.rectangle((x, 0, x + 1, size[1]), fill=((x * 37) % 256, 80, 180))
            draw.ellipse((size[0] // 4, size[1] // 4, size[0] // 2, size[1] // 2), fill='red')
            return image

        original = textured((128, 96))
        original.save(pictures / 'original.png')
        original.resize((64, 48)).save(pictures / 'small.png')
        job = self.engine.images_sync(pictures)
        groups = self.engine.image_groups(job['id'], 1, 30)
        self.assertGreaterEqual(groups['total'], 1, 'fixture must produce a stored similarity group')
        query = urllib.parse.urlencode({
            'job': job['id'], 'page': 1, 'limit': 30, 'item': 0, 'member': 0,
        })
        with self.request('/api/media-preview?' + query) as response:
            data = response.read()
            self.assertEqual(response.headers.get_content_type(), 'image/jpeg')
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
            self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')
        with Image.open(BytesIO(data)) as preview:
            self.assertEqual(preview.format, 'JPEG')
            self.assertLessEqual(max(preview.size), 1600)

    def test_routes_report_invalid_selection_without_leaking_server_errors(self):
        routes = (
            '/api/organizer-summary?job=unknown',
            '/api/media-preview?job=' + self.organizer['id'] + '&page=1&item=0&member=0',
        )
        for route in routes:
            with self.subTest(route=route), self.assertRaises(urllib.error.HTTPError) as caught:
                self.request(route)
            self.assertEqual(caught.exception.code, 400)
            body = json.loads(caught.exception.read())
            self.assertTrue(body['error'])
            self.assertNotIn('Traceback', body['error'])

    def test_quarantine_forwards_all_minus_exclusions_and_keeper_override(self):
        duplicates = self.base / 'duplicates'
        duplicates.mkdir()
        keep = duplicates / 'z-keep.txt'; move = duplicates / 'a-move.txt'
        excluded_a = duplicates / 'excluded-a.txt'; excluded_b = duplicates / 'excluded-b.txt'
        keep.write_bytes(b'group one')
        move.write_bytes(b'group one')
        excluded_a.write_bytes(b'group two')
        excluded_b.write_bytes(b'group two')
        job = self.engine.duplicates_sync(duplicates)
        page = self.engine.duplicate_groups(job['id'], 1, 30)
        groups = {Path(item['files'][0]).read_bytes(): item for item in page['items']}
        selected = groups[b'group one']
        excluded = groups[b'group two']

        response = self.post_json('/api/quarantine', {
            'job': job['id'],
            'confirmation': 'QUARANTINE ' + job['id'],
            'excluded_digests': [excluded['digest']],
            'keepers': {selected['digest']: str(keep)},
        })
        self.assertEqual(response['result']['quarantined'], 1)
        self.assertTrue(keep.exists(), 'the explicitly chosen keeper must remain')
        self.assertFalse(move.exists(), 'the other selected-group copy is quarantined')
        self.assertTrue(excluded_a.exists())
        self.assertTrue(excluded_b.exists())

    def test_open_job_folder_route_uses_the_stored_job(self):
        with mock.patch('src.core.server.open_job_folder') as opened:
            response = self.post_json('/api/open-job-folder', {'job': self.organizer['id']})
        self.assertEqual(response, {'opened': True})
        opened.assert_called_once()
        self.assertEqual(opened.call_args.args[0]['id'], self.organizer['id'])
        self.assertEqual(Path(opened.call_args.args[0]['destination']).resolve(), self.destination.resolve())


if __name__ == '__main__':
    unittest.main()
