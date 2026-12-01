"""The backend, not the page, decides which dependency installs are offered.

A packaged (frozen) build is not a Python interpreter, so pip-based installs are unavailable there and the status
endpoint must say so with a readable reason. Supported installs (winget for FFmpeg/Chromaprint on Windows) stay available.
"""
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.core import installers  # noqa: E402
from src.core.engine import Engine  # noqa: E402
from src.core.server import create_server  # noqa: E402

PACKAGED_EXE = r'C:\Users\someone\AppData\Local\Programs\Clustriva\Clustriva.exe'


class AvailabilityTests(unittest.TestCase):
    def test_packaged_build_offers_only_supported_installs(self):
        with mock.patch.object(sys, 'frozen', True, create=True), mock.patch.object(sys, 'executable', PACKAGED_EXE):
            found = installers.availability(platform='win32')
        self.assertTrue(found['ffmpeg']['available'])
        self.assertTrue(found['chromaprint']['available'])
        for tool in ('pillow', 'imagehash', 'opencv'):
            with self.subTest(tool=tool):
                self.assertFalse(found[tool]['available'])
                self.assertIn('packaged', found[tool]['reason'].lower())
                self.assertNotIn(PACKAGED_EXE, found[tool]['reason'])

    def test_development_runtime_offers_pip_installs(self):
        with mock.patch.object(sys, 'frozen', False, create=True):
            found = installers.availability(platform='win32')
        for tool in ('pillow', 'imagehash', 'opencv', 'ffmpeg', 'chromaprint'):
            with self.subTest(tool=tool):
                self.assertTrue(found[tool]['available'])
                self.assertEqual(found[tool]['reason'], '')

    def test_system_packages_are_unavailable_off_windows(self):
        with mock.patch.object(sys, 'frozen', False, create=True):
            found = installers.availability(platform='linux')
        self.assertFalse(found['ffmpeg']['available'])
        self.assertTrue(found['pillow']['available'])


class StatusEndpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.server = create_server(Engine(Path(self.tmp.name) / 'state'), port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
        self.tmp.cleanup()

    def _status(self):
        req = Request(f'http://127.0.0.1:{self.server.server_port}/api/status',
                      headers={'X-Clustriva-Token': self.server.session_token})
        with urlopen(req, timeout=10) as res:
            return json.loads(res.read().decode('utf-8'))

    def test_status_reports_install_availability_from_the_backend(self):
        with mock.patch.object(sys, 'frozen', True, create=True), mock.patch.object(sys, 'executable', PACKAGED_EXE):
            status = self._status()
        self.assertIn('installers', status)
        self.assertFalse(status['installers']['imagehash']['available'])
        self.assertTrue(status['installers']['imagehash']['reason'])
        self.assertIn('ffmpeg', status['installers'])

    def test_install_request_in_a_packaged_build_is_refused_without_running_anything(self):
        body = json.dumps({'tool': 'imagehash', 'confirmation': 'INSTALL imagehash'}).encode()
        req = Request(f'http://127.0.0.1:{self.server.server_port}/api/install', data=body,
                      headers={'X-Clustriva-Token': self.server.session_token, 'Content-Type': 'application/json'})
        with mock.patch.object(sys, 'frozen', True, create=True), mock.patch.object(sys, 'executable', PACKAGED_EXE), \
                mock.patch('src.core.process.run') as run:
            from urllib.error import HTTPError
            with self.assertRaises(HTTPError) as caught:
                urlopen(req, timeout=10)
            run.assert_not_called()
        self.assertEqual(caught.exception.code, 400)
        message = json.loads(caught.exception.read().decode('utf-8'))['error']
        self.assertIn('packaged', message.lower())


if __name__ == '__main__':
    unittest.main()
