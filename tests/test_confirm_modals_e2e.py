"""Confirmation modal journey in Chromium (RC4). Disposable duplicate files and a temporary state folder only.

Also checks statically that the page no longer asks for typed confirmations through native browser dialogs.
"""
import json
import os
import re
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
E2E = ROOT / 'tests' / 'e2e' / 'confirm_modals.js'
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


def _wait_ready(url, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url, timeout=1).read()
            return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError('server did not start')


class NoNativePromptTests(unittest.TestCase):
    def test_page_source_never_uses_native_prompt_or_confirm(self):
        html = (ROOT / 'src' / 'public' / 'index.html').read_text(encoding='utf-8')
        self.assertIsNone(re.search(r'window\.(prompt|confirm)\(|[^.\w](prompt|confirm)\(', html))

    def test_typed_phrases_are_not_shown_to_users(self):
        html = (ROOT / 'src' / 'public' / 'index.html').read_text(encoding='utf-8')
        # Old translation strings may remain in the dictionary; the code must not render a typed-confirmation field.
        self.assertNotIn('cl-run-confirm', html)
        self.assertNotIn('id="cl-confirm-input"', html)


@unittest.skipIf(shutil.which('node') is None, 'node not installed')
@unittest.skipIf(not _chrome().exists(), 'Chromium executable not available')
@unittest.skipIf(not _pw().exists(), 'playwright-core not installed')
class ConfirmModalBrowserTests(unittest.TestCase):
    def test_quarantine_modal_in_chromium(self):
        with tempfile.TemporaryDirectory(prefix='clustriva-modal-e2e-') as tmp:
            base = Path(tmp)
            dup = base / 'dups'
            out = base / 'evidence'
            for folder in (dup, out):
                folder.mkdir()
            (dup / 'copy-a.txt').write_text('identical bytes for duplicate review', encoding='utf-8')
            (dup / 'copy-b.txt').write_text('identical bytes for duplicate review', encoding='utf-8')
            port = _free_port()
            env = {**os.environ, 'CLUSTRIVA_TEST_MODE': '1'}
            log = open(base / 'server.log', 'w', encoding='utf-8')
            server = subprocess.Popen(server_command(port, base / 'state'), cwd=str(ROOT), env=env, stdout=log, stderr=log)
            try:
                url = f'http://127.0.0.1:{port}/'
                _wait_ready(url)
                node_env = {**os.environ, 'CLUSTRIVA_URL': url, 'CLUSTRIVA_CHROME': str(_chrome()),
                            'CLUSTRIVA_PW': str(_pw()), 'CLUSTRIVA_DUP': str(dup), 'CLUSTRIVA_OUT': str(out),
                            'CLUSTRIVA_EVIDENCE': str(out / 'evidence.json')}
                result = subprocess.run(['node', str(E2E)], env=node_env, capture_output=True, timeout=600)
                evidence_path = out / 'evidence.json'
                evidence = json.loads(evidence_path.read_text(encoding='utf-8')) if evidence_path.exists() else {}
                keep = os.environ.get('CLUSTRIVA_E2E_KEEP_MODAL')
                if keep:
                    Path(keep).mkdir(parents=True, exist_ok=True)
                    for shot in out.glob('*.png'):
                        shutil.copy(shot, keep)
                    shutil.copy(evidence_path, keep)
                failures = [c for c in evidence.get('checks', []) if not c['ok']]
                self.assertEqual(result.returncode, 0, json.dumps({'error': evidence.get('error'), 'failures': failures}, indent=2)[:3000]
                                 + result.stderr.decode('utf-8', 'replace')[-1500:])
                self.assertFalse(failures)
            finally:
                server.terminate()
                try:
                    server.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    server.kill()
                log.close()


if __name__ == '__main__':
    unittest.main()
