"""Real Chromium coverage for the task-first redesign.

The server, state, HOME and all files are disposable.  In particular, state lives beside the
isolated HOME rather than under Downloads, so the 1,001-file scan cannot inspect its own database.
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
E2E = ROOT / 'tests' / 'e2e' / 'redesign.js'

sys.path.insert(0, str(ROOT))
from tests.server_cmd import server_command
from src.core.engine import Config, Engine


def _chrome():
    local = os.environ.get('LOCALAPPDATA') or str(Path.home() / 'AppData' / 'Local')
    default = (Path(local) / 'ms-playwright' / 'chromium-1148' / 'chrome-win' / 'chrome.exe' if os.name == 'nt'
               else Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'))
    return Path(os.environ.get('CLUSTRIVA_CHROME', default))


def _playwright():
    default = ('F:/Clustriva_test_tools/node_modules/playwright-core' if os.name == 'nt'
               else '/private/tmp/clustriva-ux-test/node_modules/playwright-core')
    return Path(os.environ.get('CLUSTRIVA_PW', default))


def _free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def _wait_ready(url, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=1).read()
            return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError('server did not start')


@unittest.skipIf(shutil.which('node') is None, 'node not installed')
@unittest.skipIf(not _chrome().exists(), 'Google Chrome not installed')
@unittest.skipIf(not _playwright().exists(), 'playwright-core scratch install not available')
class RedesignBrowserTests(unittest.TestCase):
    def test_task_first_four_click_journeys_in_chromium(self):
        with tempfile.TemporaryDirectory(prefix='clustriva-redesign-e2e-') as tmp:
            base = Path(tmp)
            home = base / 'home'
            downloads = home / 'Downloads'
            state = base / 'state'
            evidence_path = base / 'evidence.json'
            downloads.mkdir(parents=True)
            for folder in ('Desktop', 'Documents', 'Pictures'):
                (home / folder).mkdir()

            # Exactly 1,000 organizer-ready files, including two independently selectable
            # duplicate groups, plus one ambiguous exception which must never move.
            for index in range(996):
                payload = (f'unique-{index:04d}-' + ('x' * (index + 1))).encode()
                (downloads / f'document-{index:04d}.pdf').write_bytes(payload)
            for name, payload in (
                ('keep-alpha.pdf', b'alpha duplicate payload'),
                ('copy-alpha.pdf', b'alpha duplicate payload'),
                ('keep-beta.pdf', b'beta duplicate payload'),
                ('copy-beta.pdf', b'beta duplicate payload'),
            ):
                (downloads / name).write_bytes(payload)
            exception = downloads / 'ambiguous.ts'
            exception.write_bytes(b'must stay in Downloads')

            interrupted_source = home / 'Documents'
            interrupted_file = interrupted_source / 'resume-me.pdf'
            interrupted_file.write_bytes(b'mock interrupted document')
            engine = Engine(state)
            interrupted = engine._new_job('organize', interrupted_source, home / 'Recovered preview', Config())
            engine._set(interrupted, status='interrupted', created=1)
            for _ in range(15):
                job = engine._new_job('duplicates', home / 'Pictures', None, {})
                engine._set(job, status='failed')

            port = _free_port()
            url = f'http://127.0.0.1:{port}/'
            # Windows resolves the home folder from USERPROFILE, not HOME. Both must point at the disposable
            # folder, or the quick-folder chips would scan (and could move) the real user's files.
            server_env = {**os.environ, 'HOME': str(home), 'USERPROFILE': str(home),
                          'PYTHONIOENCODING': 'utf-8', 'CLUSTRIVA_TEST_MODE': '1'}
            resolved_home = subprocess.run(
                [sys.executable, '-c', 'from pathlib import Path; print(Path.home())'],
                env=server_env, capture_output=True, text=True, encoding='utf-8', check=True,
            ).stdout.strip()
            self.assertEqual(Path(resolved_home), home, 'refusing to run against a real home folder')
            log_path = base / 'server.log'
            with log_path.open('w', encoding='utf-8') as log:
                server = subprocess.Popen(
                    server_command(port, state), cwd=str(ROOT), env=server_env,
                    stdout=log, stderr=log,
                )
                try:
                    _wait_ready(url)
                    node_env = {
                        **os.environ,
                        'CLUSTRIVA_URL': url,
                        'CLUSTRIVA_CHROME': str(_chrome()),
                        'CLUSTRIVA_PW': str(_playwright()),
                        'CLUSTRIVA_DOWNLOADS': str(downloads),
                        'CLUSTRIVA_INTERRUPTED_JOB': interrupted,
                        'CLUSTRIVA_MAQUETTE': str(ROOT / 'docs' / 'maquette' / 'clustriva-redesign.html'),
                        'CLUSTRIVA_EVIDENCE': str(evidence_path),
                    }
                    result = subprocess.run(
                        ['node', str(E2E)], env=node_env, capture_output=True,
                        text=True, encoding='utf-8', errors='replace', timeout=900,
                    )
                    evidence = json.loads(evidence_path.read_text(encoding='utf-8')) if evidence_path.exists() else {}
                    failures = [item for item in evidence.get('checks', []) if not item.get('ok')]
                    self.assertEqual(
                        result.returncode, 0,
                        json.dumps({'error': evidence.get('error'), 'failures': failures,
                                    'last_passed': [item['name'] for item in evidence.get('checks', [])][-3:]}, indent=2)[:5000]
                        + result.stderr[-2000:] + '\nserver log:\n' + log_path.read_text(encoding='utf-8', errors='replace')[-2000:],
                    )
                    self.assertFalse(failures)
                    self.assertTrue(exception.exists())
                    self.assertEqual(interrupted_file.read_bytes(), b'mock interrupted document')
                finally:
                    server.terminate()
                    try:
                        server.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        server.kill()


if __name__ == '__main__':
    unittest.main()
