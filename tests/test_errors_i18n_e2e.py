"""Localized failures in Chromium.

Two real server runs on temporary state folders:
1. A cancelled confirmation, an invalid empty source and a merge conflict, in English, French, Spanish and Simplified
   Chinese.
2. A server started WITHOUT FFmpeg on its PATH (a genuine environment condition), where a merge reports the missing
   media tool in each of the four languages and creates nothing.
Skipped when Node, Chromium or FFmpeg is unavailable.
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
E2E = ROOT / 'tests' / 'e2e' / 'errors_i18n.js'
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


def _without_ffmpeg_path():
    """A PATH with the folder that holds ffmpeg removed (a real environment without the tool)."""
    ffmpeg = shutil.which('ffmpeg')
    folder = os.path.dirname(ffmpeg) if ffmpeg else ''
    kept = [p for p in os.environ.get('PATH', '').split(os.pathsep) if os.path.normcase(p) != os.path.normcase(folder)]
    return os.pathsep.join(kept)


def _make_parts(src):
    for number in (1, 2, 3):
        subprocess.run([shutil.which('ffmpeg'), '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
                        'testsrc=duration=1:size=160x120:rate=10', '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
                        '-y', str(src / f'show_part{number:02d}.mp4')], check=True, timeout=120)


def _run_journey(test, mode, extra_env):
    with tempfile.TemporaryDirectory(prefix='clustriva-errors-e2e-') as tmp:
        base = Path(tmp)
        state, src, dst, out = base / 'state', base / 'in', base / 'out', base / 'evidence'
        for folder in (src, dst, out):
            folder.mkdir()
        for index in range(3):
            (src / f'doc{index}.txt').write_text(f'document {index}', encoding='utf-8')
        _make_parts(src)
        port = _free_port()
        log = open(base / 'server.log', 'w', encoding='utf-8')
        env = {**os.environ, **extra_env}
        server = subprocess.Popen(server_command(port, state),
                                  cwd=str(ROOT), env=env, stdout=log, stderr=log)
        try:
            url = f'http://127.0.0.1:{port}/'
            _wait_ready(url)
            node_env = {**os.environ, 'CLUSTRIVA_URL': url, 'CLUSTRIVA_CHROME': str(_chrome()), 'CLUSTRIVA_PW': str(_pw()),
                        'CLUSTRIVA_SRC': str(src), 'CLUSTRIVA_DST': str(dst), 'CLUSTRIVA_MODE': mode,
                        'CLUSTRIVA_EVIDENCE': str(out / 'evidence.json')}
            result = subprocess.run(['node', str(E2E)], env=node_env, capture_output=True, timeout=900)
            evidence_path = out / 'evidence.json'
            evidence = json.loads(evidence_path.read_text(encoding='utf-8')) if evidence_path.exists() else {}
            failures = [c for c in evidence.get('checks', []) if not c['ok']]
            test.assertEqual(result.returncode, 0,
                             json.dumps({'error': evidence.get('error'), 'failures': failures}, indent=2)[:3000]
                             + result.stderr.decode('utf-8', 'replace')[-1500:])
            test.assertFalse(failures)
        finally:
            server.terminate()
            try:
                server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                server.kill()
            log.close()


@unittest.skipIf(shutil.which('node') is None, 'node not installed')
@unittest.skipIf(not _chrome().exists(), 'Chromium executable not available')
@unittest.skipIf(not _pw().exists(), 'playwright-core not installed')
@unittest.skipIf(shutil.which('ffmpeg') is None or shutil.which('ffprobe') is None, 'ffmpeg/ffprobe not installed')
class LocalizedFailuresBrowserTests(unittest.TestCase):
    def test_failures_are_explained_in_four_languages_without_damage(self):
        _run_journey(self, 'failures', {})

    def test_a_missing_media_tool_is_explained_in_four_languages(self):
        # Real environment condition: the server is started with no FFmpeg on its PATH.
        _run_journey(self, 'missing_tool', {'PATH': _without_ffmpeg_path()})


if __name__ == '__main__':
    unittest.main()
