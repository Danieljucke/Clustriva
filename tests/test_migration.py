"""Migration regression tests for the src/ architecture.

These verify that the relocated code keeps its entrypoints, static assets,
authentication, state locations and launchers, without touching user data.
"""
import contextlib
import importlib
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'

ORIGINAL_MODULES = [
    'src.core.engine', 'src.core.server', 'src.core.media',
    'src.core.installers', 'src.core.audio_matching', 'src.main',
]

API_GET_ROUTES = ['/api/status', '/api/jobs', '/api/rules', '/api/plan',
                  '/api/audio', '/api/images', '/api/duplicates']
# pick-folder is deliberately excluded: calling it opens a native dialog.
API_POST_ROUTES = ['/api/scan', '/api/scan-duplicates', '/api/scan-images', '/api/scan-audio',
                   '/api/install', '/api/video-detect', '/api/video-merge', '/api/rule/save',
                   '/api/rule/run', '/api/rule/revoke', '/api/command', '/api/authorize',
                   '/api/apply', '/api/restore', '/api/quarantine']

EXPECTED_TABLES = {'jobs', 'plan', 'operations', 'dup_files', 'dup_groups',
                   'image_groups', 'audio_matches', 'rules'}


class ImportLayoutTests(unittest.TestCase):
    def test_original_modules_import_from_new_locations(self):
        for name in ORIGINAL_MODULES:
            with self.subTest(module=name):
                importlib.import_module(name)

    def test_package_markers_exist(self):
        for rel in ['__init__.py', '__main__.py', 'main.py', 'core/__init__.py']:
            with self.subTest(file=rel):
                self.assertTrue((SRC / rel).is_file())

    def test_no_reference_to_old_package_remains(self):
        pattern = re.compile(r'^\s*(from|import)\s+clustriva\b', re.M)
        for path in SRC.rglob('*.py'):
            with self.subTest(file=str(path.relative_to(ROOT))):
                self.assertIsNone(pattern.search(path.read_text(encoding='utf-8')))


class AssetPathTests(unittest.TestCase):
    def test_registry_loads_from_assets_directory(self):
        from src.core import engine
        expected = SRC / 'assets' / 'extension_registry_v0.5.json'
        self.assertEqual(Path(engine.REGISTRY_FILE), expected)
        self.assertTrue(expected.is_file())
        self.assertGreater(len(engine.REGISTRY['groups']), 0)
        self.assertIn('.docx', engine.EXTENSIONS)

    def test_index_html_lives_in_public_directory(self):
        from src.core import server
        self.assertEqual(Path(server.INDEX), SRC / 'public' / 'index.html')
        self.assertTrue(Path(server.INDEX).is_file())

    def test_public_css_and_js_directories_exist(self):
        self.assertTrue((SRC / 'public' / 'css').is_dir())
        self.assertTrue((SRC / 'public' / 'js').is_dir())

    @unittest.skipUnless((ROOT / 'doc').is_dir(), 'development documents are not part of the public source')
    def test_legacy_live_extension_files_preserved_under_doc_legacy(self):
        for name in ['live_extension.js', 'live_extension.css']:
            with self.subTest(file=name):
                self.assertTrue((ROOT / 'doc' / 'legacy' / name).is_file())
                self.assertFalse((SRC / 'public' / name).exists())


class ServerTests(unittest.TestCase):
    def setUp(self):
        from src.core.engine import Engine
        from src.core.server import create_server
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = Engine(Path(self.tmp.name) / 'state')
        self.server = create_server(self.engine, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
        self.tmp.cleanup()

    def _get(self, route, token=None):
        headers = {'X-Clustriva-Token': token} if token else {}
        try:
            with urlopen(Request(self.base + route, headers=headers), timeout=10) as res:
                return res.status, res.read().decode('utf-8')
        except HTTPError as exc:
            return exc.code, exc.read().decode('utf-8', 'replace')

    def _post(self, route, payload, token):
        import json
        headers = {'X-Clustriva-Token': token, 'Content-Type': 'application/json'}
        req = Request(self.base + route, data=json.dumps(payload).encode(), headers=headers)
        try:
            with urlopen(req, timeout=10) as res:
                return res.status
        except HTTPError as exc:
            return exc.code

    def test_index_served_from_public_with_session_token_injected(self):
        import json
        from src.core import server
        status, html = self._get('/')
        self.assertEqual(status, 200)
        source = Path(server.INDEX).read_text(encoding='utf-8')
        expected = source.replace('</head>', '<script>window.__clustrivaLocalToken='
                                  + json.dumps(self.server.session_token) + ';</script></head>', 1)
        # The served page also carries the single package version (src/__init__.py), replacing the placeholder.
        expected = expected.replace('__APP_VERSION__', server.APP_VERSION)
        # ... and the extra interface files, just before the end of the body.
        head, end, tail = expected.rpartition('</body>')
        expected = head + server.extras() + end + tail
        self.assertNotIn('__APP_VERSION__', html)
        self.assertEqual(html, expected)

    def test_static_paths_outside_public_are_not_served(self):
        for route in ['/src/core/engine.py', '/../engine.py', '/assets/extension_registry_v0.5.json']:
            with self.subTest(route=route):
                status, _ = self._get(route)
                self.assertEqual(status, 404)

    def test_get_api_routes_require_session_token(self):
        for route in API_GET_ROUTES:
            with self.subTest(route=route):
                status, _ = self._get(route)
                self.assertEqual(status, 403)

    def test_get_api_routes_reachable_with_token(self):
        for route in API_GET_ROUTES:
            with self.subTest(route=route):
                status, _ = self._get(route, token=self.server.session_token)
                self.assertNotIn(status, (403, 404))

    def test_post_api_routes_require_token_and_exist(self):
        for route in API_POST_ROUTES:
            with self.subTest(route=route):
                self.assertEqual(self._post(route, {}, 'wrong-token'), 403)
                self.assertNotEqual(self._post(route, {}, self.server.session_token), 404)

    def test_unknown_api_route_is_not_found_with_token(self):
        self.assertEqual(self._post('/api/does-not-exist', {}, self.server.session_token), 404)


class StatePersistenceTests(unittest.TestCase):
    def test_default_state_directory_unchanged(self):
        from src.main import build_parser
        args = build_parser().parse_args([])
        self.assertEqual(args.state, Path.home() / '.clustriva')
        self.assertEqual(args.port, 0)
        self.assertFalse(args.no_browser)

    def test_schema_and_file_names_unchanged(self):
        from src.core.engine import Engine
        with tempfile.TemporaryDirectory() as tmp:
            engine = Engine(Path(tmp) / 'state')
            self.assertEqual(engine.database, Path(tmp).resolve() / 'state' / 'clustriva.sqlite3')
            with contextlib.closing(sqlite3.connect(engine.database)) as db:
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue(EXPECTED_TABLES.issubset(tables))


class LauncherTests(unittest.TestCase):
    def test_windows_launcher_targets_src_entrypoint(self):
        text = (ROOT / 'run_windows.bat').read_text(encoding='utf-8', errors='replace')
        self.assertIn('-m src', text)
        self.assertNotIn('-m clustriva', text)
        self.assertIn('cd /d "%~dp0"', text)

    def test_posix_launcher_targets_src_entrypoint(self):
        text = (ROOT / 'run_linux_macos.sh').read_text(encoding='utf-8')
        self.assertIn('-m src', text)
        self.assertNotIn('-m clustriva', text)

    def test_python_m_src_help_runs_from_project_root(self):
        result = subprocess.run([sys.executable, '-m', 'src', '--help'], cwd=ROOT,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--state', result.stdout)
        self.assertIn('--no-browser', result.stdout)

    def test_src_directory_runs_from_unrelated_working_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, str(SRC), '--help'], cwd=tmp,
                                    capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--port', result.stdout)

    def test_python_m_src_serves_http_from_unrelated_working_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, 'PYTHONPATH': str(ROOT)}
            proc = subprocess.Popen([sys.executable, '-m', 'src', '--no-browser',
                                     '--state', str(Path(tmp) / 'state')],
                                    cwd=tmp, env=env, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True)
            watchdog = threading.Timer(60, proc.kill)
            watchdog.start()
            try:
                line = proc.stdout.readline()
                match = re.search(r'(http://127\.0\.0\.1:\d+/)', line)
                self.assertIsNotNone(match, line)
                with urlopen(match.group(1), timeout=10) as res:
                    self.assertEqual(res.status, 200)
                    self.assertIn('Clustriva', res.read().decode('utf-8'))
            finally:
                watchdog.cancel()
                proc.terminate()
                proc.wait(timeout=15)
                proc.stdout.close()
                proc.stderr.close()


if __name__ == '__main__':
    unittest.main()
