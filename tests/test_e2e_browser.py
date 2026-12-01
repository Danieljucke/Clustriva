"""Real-browser end-to-end checks.

Starts the real local server on a free loopback port with a disposable state folder and disposable
fixtures, then drives Chromium through tests/e2e/browser_smoke.js. Skipped automatically when Node,
the Playwright module or a Chromium executable is unavailable. Never touches the user's state folder
or personal media.

Environment overrides:
  CLUSTRIVA_PW       directory containing playwright-core (default: F:\\Clustriva_test_tools\\node_modules)
  CLUSTRIVA_CHROME   chrome.exe to use (default: the cached ms-playwright chromium-1148 build)
"""
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
E2E = ROOT / 'tests' / 'e2e' / 'browser_smoke.js'
HTML = ROOT / 'src' / 'public' / 'index.html'


def _default_chrome():
    local = os.environ.get('LOCALAPPDATA') or str(Path.home() / 'AppData' / 'Local')
    return Path(os.environ.get('CLUSTRIVA_CHROME', Path(local) / 'ms-playwright' / 'chromium-1148' / 'chrome-win' / 'chrome.exe'))


def _default_pw():
    return Path(os.environ.get('CLUSTRIVA_PW', r'F:\Clustriva_test_tools\node_modules\playwright-core'))


def _create_interrupted_job(state, src, dst):
    """Scan and authorize a job, then kill a child process right after the hard-link step."""
    sys.path.insert(0, str(ROOT))
    from src.core.engine import Engine
    engine = Engine(state)
    job = engine.scan_sync(src, dst, {})
    engine.authorize(job['id'], 'AUTHORIZE ' + job['id'])
    code = (f"import sys;sys.path.insert(0,{str(ROOT)!r});from pathlib import Path;"
            f"from src.core.engine import Engine;"
            f"Engine(Path({str(state)!r})).apply_plan({job['id']!r},'APPLY '+{job['id']!r})")
    env = {**os.environ, 'CLUSTRIVA_FAULT_INJECTION': '1', 'CLUSTRIVA_FAULT_POINT': 'after_link',
           'CLUSTRIVA_FAULT_MODE': 'exit'}
    done = subprocess.run([sys.executable, '-c', code], env=env, timeout=180, capture_output=True)
    if done.returncode != 86:
        raise RuntimeError('fault was not injected: ' + done.stderr.decode(errors='replace')[-500:])
    return job['id']


def _free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


@unittest.skipIf(shutil.which('node') is None, 'node not installed')
@unittest.skipIf(not _default_chrome().exists(), 'Chromium executable not available')
@unittest.skipIf(not _default_pw().exists(), 'playwright-core not installed')
class BrowserSmokeTests(unittest.TestCase):
    def test_recovery_panel_drives_real_recovery_in_chromium(self):
        with tempfile.TemporaryDirectory(prefix='clustriva-e2e-rec-') as tmp:
            base = Path(tmp)
            state, src, dst, out = base / 'state', base / 'in', base / 'out', base / 'evidence'
            for folder in (src, dst, out):
                folder.mkdir()
            (src / 'report.pdf').write_bytes(os.urandom(256 * 1024))
            expected_digest = hashlib.sha256((src / 'report.pdf').read_bytes()).hexdigest()
            job = _create_interrupted_job(state, src, dst)
            port = _free_port()
            log = open(base / 'server.log', 'w', encoding='utf-8')
            server = subprocess.Popen(
                [sys.executable, '-m', 'src', '--port', str(port), '--no-browser', '--state', str(state)],
                cwd=str(ROOT), stdout=log, stderr=log)
            try:
                url = f'http://127.0.0.1:{port}/'
                self._wait_ready(url)
                env = {**os.environ, 'CLUSTRIVA_URL': url, 'CLUSTRIVA_HTML': str(HTML),
                       'CLUSTRIVA_CHROME': str(_default_chrome()), 'CLUSTRIVA_PW': str(_default_pw()),
                       'CLUSTRIVA_OUT': str(out), 'CLUSTRIVA_RECOVERY_JOB': job,
                       'CLUSTRIVA_EVIDENCE': str(out / 'evidence.json')}
                env.pop('CLUSTRIVA_SRC', None)
                result = subprocess.run(['node', str(E2E)], env=env, capture_output=True, text=True, timeout=600)
                evidence = json.loads((out / 'evidence.json').read_text(encoding='utf-8'))
                keep = os.environ.get('CLUSTRIVA_E2E_KEEP_RECOVERY')
                if keep:
                    shutil.copy(out / 'evidence.json', keep)
                self.assertEqual(result.returncode, 0, json.dumps(evidence, indent=2)[:3000] + result.stderr[-1500:])
            finally:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                log.close()
            # Filesystem outcome, independent of the UI: exactly one verified copy, no duplicate source.
            target = dst / 'Documents' / 'report.pdf'
            self.assertTrue(target.exists())
            self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), expected_digest)
            self.assertFalse((src / 'report.pdf').exists())

    def test_live_and_offline_journeys_in_chromium(self):
        with tempfile.TemporaryDirectory(prefix='clustriva-e2e-') as tmp:
            base = Path(tmp)
            state = base / 'state'
            src = base / 'in'
            dst = base / 'out'
            out = base / 'evidence'
            for folder in (state, src, dst, out):
                folder.mkdir()
            dup = base / 'dups'
            dup.mkdir()
            (dup / 'copy-a.txt').write_text('identical bytes for duplicate review', encoding='utf-8')
            (dup / 'copy-b.txt').write_text('identical bytes for duplicate review', encoding='utf-8')
            (src / 'alpha.txt').write_text('alpha document', encoding='utf-8')
            (src / 'beta.txt').write_text('beta document', encoding='utf-8')
            port = _free_port()
            log = open(base / 'server.log', 'w', encoding='utf-8')
            server = subprocess.Popen(
                [sys.executable, '-m', 'src', '--port', str(port), '--no-browser', '--state', str(state)],
                cwd=str(ROOT), stdout=log, stderr=log)
            try:
                url = f'http://127.0.0.1:{port}/'
                self._wait_ready(url)
                env = {**os.environ,
                       'CLUSTRIVA_URL': url,
                       'CLUSTRIVA_HTML': str(HTML),
                       'CLUSTRIVA_CHROME': str(_default_chrome()),
                       'CLUSTRIVA_PW': str(_default_pw()),
                       'CLUSTRIVA_SRC': str(src),
                       'CLUSTRIVA_DST': str(dst),
                       'CLUSTRIVA_DUP': str(dup),
                       'CLUSTRIVA_OUT': str(out),
                       'CLUSTRIVA_EVIDENCE': str(out / 'evidence.json')}
                result = subprocess.run(['node', str(E2E)], env=env, capture_output=True, text=True, timeout=600)
                evidence = json.loads((out / 'evidence.json').read_text(encoding='utf-8'))
                failed = [c for c in evidence['checks'] if not c['ok']]
                keep = os.environ.get('CLUSTRIVA_E2E_KEEP')
                if keep:
                    shutil.copy(out / 'evidence.json', keep)
                    for shot in out.glob('*.png'):
                        shutil.copy(shot, Path(keep).parent)
                self.assertEqual(result.returncode, 0, json.dumps(evidence, indent=2)[:4000] + result.stderr[-2000:])
                self.assertTrue(evidence['ok'])
                self.assertFalse(failed)
            finally:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                log.close()

    @staticmethod
    def _wait_ready(url):
        import urllib.request
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                urllib.request.urlopen(url, timeout=1).read()
                return
            except Exception:
                time.sleep(0.2)
        raise RuntimeError('server did not start')


if __name__ == '__main__':
    unittest.main()
