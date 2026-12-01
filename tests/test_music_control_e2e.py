"""Music live-scan pause, resume and cancel.

Eight generated tones are scanned while a test-only pacing seam (CLUSTRIVA_TEST_AUDIO_DELAY, honoured only under
CLUSTRIVA_TEST_MODE) keeps the real Chromaprint scan active. Chromium pauses, resumes and cancels it through the UI,
and every state is checked against the backend. Skipped when Node, Chromium, FFmpeg or fpcalc is unavailable.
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
E2E = ROOT / 'tests' / 'e2e' / 'music_control.js'
sys.path.insert(0, str(ROOT))
from tests.server_cmd import server_command


def _chrome():
    local = os.environ.get('LOCALAPPDATA') or str(Path.home() / 'AppData' / 'Local')
    return Path(os.environ.get('CLUSTRIVA_CHROME', Path(local) / 'ms-playwright' / 'chromium-1148' / 'chrome-win' / 'chrome.exe'))


def _pw():
    return Path(os.environ.get('CLUSTRIVA_PW', r'F:\Clustriva_test_tools\node_modules\playwright-core'))


def _fpcalc_available():
    from src.core import audio_matching as acoustic
    try:
        acoustic.find_fpcalc('fpcalc')
        return True
    except Exception:
        return False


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
@unittest.skipIf(shutil.which('ffmpeg') is None, 'ffmpeg not installed')
@unittest.skipIf(not _fpcalc_available(), 'fpcalc (Chromaprint) not installed')
class MusicControlBrowserTests(unittest.TestCase):
    def test_pause_resume_and_cancel_a_live_audio_scan_in_chromium(self):
        with tempfile.TemporaryDirectory(prefix='clustriva-music-control-') as tmp:
            base = Path(tmp)
            state, src, out = base / 'state', base / 'in', base / 'evidence'
            src.mkdir()
            out.mkdir()
            ffmpeg = shutil.which('ffmpeg')
            subprocess.run([ffmpeg, '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=3',
                            '-y', str(src / 'tone00.wav')], check=True, timeout=120)
            for index in range(1, 8):
                shutil.copy(src / 'tone00.wav', src / f'tone{index:02d}.wav')

            port = _free_port()
            env = {**os.environ, 'CLUSTRIVA_TEST_MODE': '1', 'CLUSTRIVA_TEST_AUDIO_DELAY': '2'}
            log = open(base / 'server.log', 'w', encoding='utf-8')
            server = subprocess.Popen(server_command(port, state),
                                      cwd=str(ROOT), env=env, stdout=log, stderr=log)
            try:
                url = f'http://127.0.0.1:{port}/'
                _wait_ready(url)
                node_env = {**os.environ, 'CLUSTRIVA_URL': url, 'CLUSTRIVA_CHROME': str(_chrome()), 'CLUSTRIVA_PW': str(_pw()),
                            'CLUSTRIVA_SRC': str(src), 'CLUSTRIVA_EVIDENCE': str(out / 'evidence.json')}
                result = subprocess.run(['node', str(E2E)], env=node_env, capture_output=True, timeout=900)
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
