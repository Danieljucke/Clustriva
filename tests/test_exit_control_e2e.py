"""Exit Clustriva browser test.

A disposable state folder holds one authorized rule. The server runs in test mode with a preview hold, so a real
preview job stays active until the browser cancels it. Chromium first tries to exit: the server must refuse and
the UI must name the job. After the cancel, exit must be accepted and the real server process must stop cleanly.
No real library or default state database is used.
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
E2E = ROOT / 'tests' / 'e2e' / 'exit_control.js'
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


def _authorized_rule(state: Path, source: Path, destination: Path) -> str:
    from src.core.engine import Engine
    engine = Engine(state)
    job = engine.scan_sync(source, destination, {})
    engine.authorize(job['id'], 'AUTHORIZE ' + job['id'])
    return engine.save_rule(job['id'], 'SAVE RULE ' + job['id'])['id']


@unittest.skipIf(shutil.which('node') is None, 'node not installed')
@unittest.skipIf(not _chrome().exists(), 'Chromium executable not available')
@unittest.skipIf(not _pw().exists(), 'playwright-core not installed')
class ExitControlBrowserTests(unittest.TestCase):
    def test_exit_is_refused_while_active_then_accepted_and_the_server_stops(self):
        with tempfile.TemporaryDirectory(prefix='clustriva-exit-e2e-') as tmp:
            base = Path(tmp)
            state, src, dst, out = base / 'state', base / 'in', base / 'out', base / 'evidence'
            for folder in (src, dst, out):
                folder.mkdir()
            for index in range(3):
                (src / f'doc{index}.txt').write_text(f'document {index}', encoding='utf-8')
            rule_id = _authorized_rule(state, src, dst)
            port = _free_port()
            env = {**os.environ, 'CLUSTRIVA_TEST_MODE': '1', 'CLUSTRIVA_TEST_PREVIEW_DELAY': '60'}
            log = open(base / 'server.log', 'w', encoding='utf-8')
            server = subprocess.Popen(server_command(port, state),
                                      cwd=str(ROOT), env=env, stdout=log, stderr=log)
            try:
                url = f'http://127.0.0.1:{port}/'
                _wait_ready(url)
                node_env = {**os.environ, 'CLUSTRIVA_URL': url, 'CLUSTRIVA_CHROME': str(_chrome()), 'CLUSTRIVA_PW': str(_pw()),
                            'CLUSTRIVA_RULE': rule_id, 'CLUSTRIVA_EVIDENCE': str(out / 'evidence.json')}
                result = subprocess.run(['node', str(E2E)], env=node_env, capture_output=True, timeout=300)
                evidence_path = out / 'evidence.json'
                evidence = json.loads(evidence_path.read_text(encoding='utf-8')) if evidence_path.exists() else {}
                failures = [c for c in evidence.get('checks', []) if not c['ok']]
                self.assertEqual(result.returncode, 0,
                                 json.dumps({'error': evidence.get('error'), 'failures': failures}, indent=2)[:3000]
                                 + result.stderr.decode('utf-8', 'replace')[-1500:])
                self.assertFalse(failures)
                # The accepted exit must stop the server itself; the harness does not force-kill it.
                server.wait(timeout=30)
                self.assertEqual(server.returncode, 0)
            finally:
                if server.poll() is None:
                    server.terminate()
                    server.wait(timeout=15)
                log.close()
            self.assertEqual(sorted(p.name for p in src.iterdir()), ['doc0.txt', 'doc1.txt', 'doc2.txt'])


if __name__ == '__main__':
    unittest.main()
