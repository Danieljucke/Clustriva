"""Connected Dashboard browser test.

Starts the real local server on a disposable state folder with one completed organizer job and one
authorized rule, then drives Chromium through tests/e2e/dashboard.js. The connected Dashboard must show
only values derived from backend data (no demonstration counts, no demo-only actions).
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
E2E = ROOT / 'tests' / 'e2e' / 'dashboard.js'
sys.path.insert(0, str(ROOT))
from tests.server_cmd import server_command


def _chrome():
    local = os.environ.get('LOCALAPPDATA') or str(Path.home() / 'AppData' / 'Local')
    return Path(os.environ.get('CLUSTRIVA_CHROME', Path(local) / 'ms-playwright' / 'chromium-1148' / 'chrome-win' / 'chrome.exe'))


def _pw():
    return Path(os.environ.get('CLUSTRIVA_PW', r'F:\Clustriva_test_tools\node_modules\playwright-core'))


def _free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def _wait_ready(url, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=1).read()
            return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError('server did not start')


@unittest.skipIf(shutil.which('node') is None, 'node not installed')
@unittest.skipIf(not _chrome().exists(), 'Chromium executable not available')
@unittest.skipIf(not _pw().exists(), 'playwright-core not installed')
class DashboardBrowserTests(unittest.TestCase):
    def test_connected_dashboard_shows_only_real_data(self):
        with tempfile.TemporaryDirectory(prefix='clustriva-dash-e2e-') as tmp:
            base = Path(tmp)
            state, src, dst, out = base / 'state', base / 'in', base / 'out', base / 'evidence'
            for folder in (src, dst, out):
                folder.mkdir()
            for index in range(5):
                (src / f'note{index}.txt').write_text(f'note {index}', encoding='utf-8')

            from src.core.engine import Engine
            engine = Engine(state)
            job = engine.scan_sync(src, dst, {})
            engine.authorize(job['id'], 'AUTHORIZE ' + job['id'])
            engine.save_rule(job['id'], 'SAVE RULE ' + job['id'])

            port = _free_port()
            env = {**os.environ, 'PYTHONUNBUFFERED': '1'}
            log = open(base / 'server.log', 'w', encoding='utf-8')
            server = subprocess.Popen(
                server_command(port, state),
                cwd=str(ROOT), env=env, stdout=log, stderr=log)
            try:
                url = f'http://127.0.0.1:{port}/'
                _wait_ready(url)
                node_env = {**os.environ,
                            'CLUSTRIVA_URL': url,
                            'CLUSTRIVA_CHROME': str(_chrome()),
                            'CLUSTRIVA_PW': str(_pw()),
                            'CLUSTRIVA_EVIDENCE': str(out / 'evidence.json')}
                result = subprocess.run(['node', str(E2E)], env=node_env, capture_output=True, timeout=180)
                evidence_path = out / 'evidence.json'
                evidence = json.loads(evidence_path.read_text(encoding='utf-8')) if evidence_path.exists() else {}
                failures = [c for c in evidence.get('checks', []) if not c['ok']]
                self.assertEqual(result.returncode, 0,
                                 json.dumps({'error': evidence.get('error'), 'failures': failures}, indent=2)[:3000]
                                 + result.stderr.decode('utf-8', 'replace')[-1500:])
                self.assertFalse(failures)
            finally:
                server.terminate()
                try:
                    server.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    server.kill()
                log.close()
            # The disposable source files were not touched by the dashboard.
            self.assertEqual(sorted(p.name for p in src.iterdir()), [f'note{i}.txt' for i in range(5)])


if __name__ == '__main__':
    unittest.main()
