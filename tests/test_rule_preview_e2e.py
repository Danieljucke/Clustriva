"""Rule-preview browser tests.

Creates an authorized rule in a disposable state folder, starts the real local server with a test-only
preview hold (CLUSTRIVA_TEST_PREVIEW_DELAY, honoured only under CLUSTRIVA_TEST_MODE), and drives Chromium
through tests/e2e/rule_preview.js. Only temporary folders are used.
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
E2E = ROOT / 'tests' / 'e2e' / 'rule_preview.js'
sys.path.insert(0, str(ROOT))
from src.core.engine import Engine
from src.core.schedules import ScheduleManager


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
    engine = Engine(state)
    job = engine.scan_sync(source, destination, {})
    engine.authorize(job['id'], 'AUTHORIZE ' + job['id'])
    return engine.save_rule(job['id'], 'SAVE RULE ' + job['id'])['id']


@unittest.skipIf(shutil.which('node') is None, 'node not installed')
@unittest.skipIf(not _chrome().exists(), 'Chromium executable not available')
@unittest.skipIf(not _pw().exists(), 'playwright-core not installed')
class RulePreviewBrowserTests(unittest.TestCase):
    def test_rule_preview_lifecycle_in_chromium(self):
        with tempfile.TemporaryDirectory(prefix='clustriva-rule-e2e-') as tmp:
            base = Path(tmp)
            state = base / 'state'
            src = base / 'in'
            dst = base / 'out'
            gone = base / 'gone'
            out = base / 'evidence'
            for folder in (src, dst, gone, out):
                folder.mkdir()
            for index in range(40):
                (src / f'doc{index:03d}.txt').write_text(f'document {index}', encoding='utf-8')
            (gone / 'temporary.txt').write_text('will be removed', encoding='utf-8')

            # Disposable state: one good rule, one rule whose source disappears before its preview.
            rule_id = _authorized_rule(state, src, dst)
            ScheduleManager(Engine(state)).save(
                rule_id, {'type': 'daily', 'at': '09:00'}, now=time.time()-86400 * 2)
            broken_rule = _authorized_rule(state, gone, base / 'out2')
            shutil.rmtree(gone)

            port = _free_port()
            env = {**os.environ, 'CLUSTRIVA_TEST_MODE': '1', 'CLUSTRIVA_TEST_PREVIEW_DELAY': '2.5'}
            log = open(base / 'server.log', 'w', encoding='utf-8')
            server = subprocess.Popen(
                [sys.executable, '-m', 'src', '--port', str(port), '--no-browser', '--state', str(state)],
                cwd=str(ROOT), env=env, stdout=log, stderr=log)
            try:
                url = f'http://127.0.0.1:{port}/'
                _wait_ready(url)
                node_env = {**os.environ,
                            'CLUSTRIVA_URL': url,
                            'CLUSTRIVA_CHROME': str(_chrome()),
                            'CLUSTRIVA_PW': str(_pw()),
                            'CLUSTRIVA_RULE': rule_id,
                            'CLUSTRIVA_BROKEN_RULE': broken_rule,
                            'CLUSTRIVA_DST': str(dst),
                            'CLUSTRIVA_SRC': str(src),
                            'CLUSTRIVA_OUT': str(out),
                            'CLUSTRIVA_EVIDENCE': str(out / 'evidence.json')}
                result = subprocess.run(['node', str(E2E)], env=node_env, capture_output=True, timeout=900)
                evidence_path = out / 'evidence.json'
                evidence = json.loads(evidence_path.read_text(encoding='utf-8')) if evidence_path.exists() else {}
                keep = os.environ.get('CLUSTRIVA_E2E_KEEP_RULE')
                if keep and evidence_path.exists():
                    shutil.copy(evidence_path, keep)
                    for shot in out.glob('*.png'):
                        shutil.copy(shot, Path(keep).parent)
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
            # Filesystem truth after the UI run: every planned file moved exactly once, none left in the source.
            self.assertEqual(sum(1 for _ in dst.rglob('doc*.txt')), 40)
            self.assertEqual(list(src.glob('doc*.txt')), [])


if __name__ == '__main__':
    unittest.main()
