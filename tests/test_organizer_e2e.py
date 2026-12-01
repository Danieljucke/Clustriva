"""Organizer browser journey.

Disposable folders only: documents, a 2-second and a 5-second generated clip (FFmpeg), and one picture whose
filesystem modified date is set to 2021-05-07. The real local server runs on a temporary state folder.
Skipped when Node, Chromium, FFmpeg or Pillow is unavailable.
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
E2E = ROOT / 'tests' / 'e2e' / 'organizer.js'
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


def _clip(ffmpeg, target, seconds):
    subprocess.run([ffmpeg, '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
                    f'testsrc=duration={seconds}:size=160x120:rate=5', '-y', str(target)],
                   check=True, timeout=120, capture_output=True)


@unittest.skipIf(shutil.which('node') is None, 'node not installed')
@unittest.skipIf(not _chrome().exists(), 'Chromium executable not available')
@unittest.skipIf(not _pw().exists(), 'playwright-core not installed')
@unittest.skipIf(shutil.which('ffmpeg') is None, 'ffmpeg not installed')
class OrganizerBrowserTests(unittest.TestCase):
    def test_organizer_options_scan_apply_and_restore_in_chromium(self):
        from PIL import Image
        with tempfile.TemporaryDirectory(prefix='clustriva-organizer-e2e-') as tmp:
            base = Path(tmp)
            destination_name = 'out ' if sys.platform == 'darwin' else 'out'
            state, src, dst, out = base / 'state', base / 'in', base / destination_name, base / 'evidence'
            for folder in (src, dst, out):
                folder.mkdir()
            (src / 'report.pdf').write_bytes(b'%PDF-1.4 disposable')
            (src / 'notes.txt').write_text('notes', encoding='utf-8')
            (src / 'sheet.xlsx').write_bytes(b'PK disposable sheet')
            _clip(shutil.which('ffmpeg'), src / 'clip_short.mp4', 2)
            _clip(shutil.which('ffmpeg'), src / 'clip_long.mp4', 5)
            picture = src / 'shot.jpg'
            Image.new('RGB', (48, 32), (30, 140, 200)).save(picture, 'JPEG')
            stamp = time.mktime((2021, 5, 7, 12, 0, 0, 0, 0, -1))
            os.utime(picture, (stamp, stamp))

            port = _free_port()
            log = open(base / 'server.log', 'w', encoding='utf-8')
            server = subprocess.Popen(server_command(port, state),
                                      cwd=str(ROOT), stdout=log, stderr=log)
            try:
                url = f'http://127.0.0.1:{port}/'
                _wait_ready(url)
                node_env = {**os.environ, 'CLUSTRIVA_URL': url, 'CLUSTRIVA_CHROME': str(_chrome()), 'CLUSTRIVA_PW': str(_pw()),
                            'CLUSTRIVA_SRC': str(src), 'CLUSTRIVA_DST': str(dst), 'CLUSTRIVA_EVIDENCE': str(out / 'evidence.json')}
                result = subprocess.run(['node', str(E2E)], env=node_env, capture_output=True, timeout=600)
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


if __name__ == '__main__':
    unittest.main()
