"""Videos tool browser journey.

Disposable generated clips (FFmpeg, 1 second each): three numbered parts (part01-part03) of one show, a lone clip with a different
name (not a sequence), and two parts of a second sequence with a different resolution (incompatible). Skipped when
Node, Chromium or FFmpeg/FFprobe is unavailable.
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
E2E = ROOT / 'tests' / 'e2e' / 'videos.js'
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


def _clip(ffmpeg, target, size):
    subprocess.run([ffmpeg, '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i', f'testsrc=duration=1:size={size}:rate=10',
                    '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-y', str(target)], check=True, timeout=120)


@unittest.skipIf(shutil.which('node') is None, 'node not installed')
@unittest.skipIf(not _chrome().exists(), 'Chromium executable not available')
@unittest.skipIf(not _pw().exists(), 'playwright-core not installed')
@unittest.skipIf(shutil.which('ffmpeg') is None or shutil.which('ffprobe') is None, 'ffmpeg/ffprobe not installed')
class VideosBrowserTests(unittest.TestCase):
    def test_video_parts_detect_merge_and_refuse_in_chromium(self):
        with tempfile.TemporaryDirectory(prefix='clustriva-videos-e2e-') as tmp:
            base = Path(tmp)
            state, src, out = base / 'state', base / 'in', base / 'evidence'
            src.mkdir()
            out.mkdir()
            ffmpeg = shutil.which('ffmpeg')
            # The conservative rule accepts two-digit numbering (part01, part02); single digits are not guessed.
            for n in (1, 2, 3):
                _clip(ffmpeg, src / f'show_part{n:02d}.mp4', '160x120')
            _clip(ffmpeg, src / 'lone_clip.mp4', '160x120')
            _clip(ffmpeg, src / 'mix_part01.mp4', '160x120')
            _clip(ffmpeg, src / 'mix_part02.mp4', '320x240')

            port = _free_port()
            log = open(base / 'server.log', 'w', encoding='utf-8')
            server = subprocess.Popen(server_command(port, state),
                                      cwd=str(ROOT), stdout=log, stderr=log)
            try:
                url = f'http://127.0.0.1:{port}/'
                _wait_ready(url)
                node_env = {**os.environ, 'CLUSTRIVA_URL': url, 'CLUSTRIVA_CHROME': str(_chrome()), 'CLUSTRIVA_PW': str(_pw()),
                            'CLUSTRIVA_SRC': str(src), 'CLUSTRIVA_OUT_DIR': str(out), 'CLUSTRIVA_EVIDENCE': str(out / 'evidence.json')}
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
