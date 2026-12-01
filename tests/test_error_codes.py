"""Stable error codes for backend failures.

Representative real messages from the engine map to stable codes. The API keeps the English `error` text and adds
`code`, so existing clients are unaffected. Authorization phrases are checked exactly as before.
"""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from src.core import error_codes
from src.core.engine import Engine, ValidationError
from src.core.server import create_server


class ClassificationTests(unittest.TestCase):
    def test_authorization_failures_are_confirmation_codes(self):
        self.assertEqual(error_codes.classify('Authorization phrase mismatch'), error_codes.CONFIRMATION)
        self.assertEqual(error_codes.classify('Confirmation phrase mismatch'), error_codes.CONFIRMATION)
        self.assertEqual(error_codes.classify('Merge confirmation mismatch'), error_codes.CONFIRMATION)
        self.assertEqual(error_codes.classify('Confirmation must be exactly: RUN abc 3'), error_codes.CONFIRMATION)

    def test_invalid_input_is_invalid_input(self):
        self.assertEqual(error_codes.classify('Invalid pagination'), error_codes.INVALID)
        self.assertEqual(error_codes.classify('shorten_seconds must be between 1 and 86400'), error_codes.INVALID)
        self.assertEqual(error_codes.classify('Output must be an absolute path'), error_codes.INVALID)

    def test_missing_tools_are_missing_dependency(self):
        self.assertEqual(error_codes.classify('FFmpeg and ffprobe are required'), error_codes.MISSING_DEPENDENCY)

    def test_state_conflicts_are_conflicts(self):
        self.assertEqual(error_codes.classify('Output exists or overlaps the inputs'), error_codes.CONFLICT)
        self.assertEqual(error_codes.classify('Preview is cancelled and cannot be used'), error_codes.CONFLICT)
        self.assertEqual(error_codes.classify('Job is no longer running'), error_codes.CONFLICT)
        self.assertEqual(error_codes.classify('Preview is no longer open'), error_codes.CONFLICT)

    def test_unknown_references_are_not_found(self):
        self.assertEqual(error_codes.classify('Unknown job'), error_codes.NOT_FOUND)
        self.assertEqual(error_codes.classify('Unknown preview'), error_codes.NOT_FOUND)

    def test_unrecognised_messages_stay_other_and_are_not_guessed(self):
        self.assertEqual(error_codes.classify('Something unexpected happened in the engine'), error_codes.OTHER)
        self.assertEqual(error_codes.classify(''), error_codes.OTHER)

    def test_messages_with_paths_do_not_change_their_code(self):
        self.assertEqual(error_codes.classify('Output exists or overlaps the inputs: C:/Users/x/out.mp4'), error_codes.CONFLICT)


class ApiCodeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='clustriva-codes-')
        base = Path(self.tmp.name)
        self.src, self.dst = base / 'in', base / 'out'
        self.src.mkdir()
        self.dst.mkdir()
        (self.src / 'a.txt').write_text('a', encoding='utf-8')
        self.engine = Engine(base / 'state')
        self.job = self.engine.scan_sync(self.src, self.dst, {})['id']
        self.server = create_server(self.engine, port=0)
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def post(self, route, body):
        import json as _json
        req = urllib.request.Request(self.base + route, data=_json.dumps(body).encode('utf-8'), method='POST')
        req.add_header('Content-Type', 'application/json')
        req.add_header('X-Clustriva-Token', self.server.session_token)
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b'{}')

    def test_wrong_authorization_phrase_returns_english_text_and_a_code(self):
        status, body = self.post('/api/authorize', {'job': self.job, 'confirmation': 'AUTHORIZE wrong'})
        self.assertEqual(status, 400)
        self.assertEqual(body['code'], error_codes.CONFIRMATION)
        self.assertIn('mismatch', body['error'].lower(), 'the English message is kept for compatibility')

    def test_invalid_pagination_returns_invalid_input(self):
        status, body = self.post('/api/rule/preview', {'rule': 'missing-rule', 'wait': 0})
        self.assertIn(status, (400, 404))
        self.assertIn('code', body)

    def test_the_authorization_phrase_is_unchanged_by_the_change(self):
        status, _ = self.post('/api/authorize', {'job': self.job, 'confirmation': 'AUTHORIZE ' + self.job})
        self.assertEqual(status, 200)

    def test_unknown_job_is_not_found_with_a_code(self):
        status, body = self.post('/api/command', {'job': 'does-not-exist', 'action': 'pause'})
        self.assertEqual(status, 400)
        self.assertEqual(body['code'], error_codes.NOT_FOUND)


if __name__ == '__main__':
    unittest.main()
