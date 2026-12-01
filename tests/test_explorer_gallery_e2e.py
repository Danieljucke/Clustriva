"""Explorer and Gallery browser journey.

Creates disposable folders only: 34 text files with known names and sizes (organizer scan) and three textured
pictures (similar-picture scan). The real local server runs on a temporary state folder; Chromium drives
tests/e2e/explorer_gallery.js. Screenshots are saved as evidence, and only real captures are kept.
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
E2E = ROOT / 'tests' / 'e2e' / 'explorer_gallery.js'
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


def _textured(Image, ImageDraw, step, size):
    canvas = Image.new('RGB', size, (0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    for x in range(0, size[0], step):
        draw.rectangle([x, 0, x + step // 2, size[1]], fill=((x * 37) % 256, (x * 91) % 256, (x * 53) % 256))
    draw.ellipse([size[0] // 4, size[1] // 4, size[0] // 2, size[1] // 2], fill=(240, 30, 30))
    return canvas


@unittest.skipIf(shutil.which('node') is None, 'node not installed')
@unittest.skipIf(not _chrome().exists(), 'Chromium executable not available')
@unittest.skipIf(not _pw().exists(), 'playwright-core not installed')
class ExplorerGalleryBrowserTests(unittest.TestCase):
    def test_explorer_and_gallery_show_real_results_in_chromium(self):
        from PIL import Image, ImageDraw
        from src.core.engine import Engine
        with tempfile.TemporaryDirectory(prefix='clustriva-explorer-e2e-') as tmp:
            base = Path(tmp)
            state, src, dst, pics, out = base / 'state', base / 'in', base / 'out', base / 'pics', base / 'evidence'
            for folder in (src, dst, pics, out):
                folder.mkdir()
            for index in range(30):
                (src / f'bulk{index:02d}.txt').write_bytes(b'y' * (index + 1))
            (src / 'Holiday_photo.txt').write_bytes(b'h' * 50)
            (src / 'beta_100%.txt').write_bytes(b'b' * 100)
            (src / 'gamma.txt').write_bytes(b'g' * 200)
            (src / 'alpha.txt').write_bytes(b'a' * 300)
            _textured(Image, ImageDraw, 4, (64, 48)).save(pics / 'Beach sunset.png')
            _textured(Image, ImageDraw, 4, (64, 48)).resize((32, 24)).save(pics / 'Beach sunset small.png')
            other = Image.new('RGB', (40, 40), (0, 0, 0))
            ImageDraw.Draw(other).polygon([(0, 40), (20, 0), (40, 40)], fill=(10, 200, 240))
            other.save(pics / 'Forest.png')

            engine = Engine(state)
            organize = engine.scan_sync(src, dst, {})['id']
            images = engine.images_sync(pics)['id']
            self.assertEqual(engine.get_job(organize)['status'], 'completed')
            self.assertEqual(engine.list_plan(organize, 1, 200)['total'], 34)
            self.assertGreaterEqual(engine.image_groups(images, 1, 30)['total'], 1)

            port = _free_port()
            env = {**os.environ, 'PYTHONUNBUFFERED': '1'}
            log = open(base / 'server.log', 'w', encoding='utf-8')
            server = subprocess.Popen(server_command(port, state),
                                      cwd=str(ROOT), env=env, stdout=log, stderr=log)
            try:
                url = f'http://127.0.0.1:{port}/'
                _wait_ready(url)
                node_env = {**os.environ, 'CLUSTRIVA_URL': url, 'CLUSTRIVA_CHROME': str(_chrome()), 'CLUSTRIVA_PW': str(_pw()),
                            'CLUSTRIVA_SRC': str(src), 'CLUSTRIVA_PICS': str(pics), 'CLUSTRIVA_OUT': str(out),
                            'CLUSTRIVA_ORG_JOB': organize, 'CLUSTRIVA_EVIDENCE': str(out / 'evidence.json')}
                result = subprocess.run(['node', str(E2E)], env=node_env, capture_output=True, timeout=600)
                evidence_path = out / 'evidence.json'
                evidence = json.loads(evidence_path.read_text(encoding='utf-8')) if evidence_path.exists() else {}
                failures = [c for c in evidence.get('checks', []) if not c['ok']]
                self.assertEqual(result.returncode, 0,
                                 json.dumps({'error': evidence.get('error'), 'failures': failures}, indent=2)[:3000]
                                 + result.stderr.decode('utf-8', 'replace')[-1500:])
                self.assertFalse(failures)
                self.assertEqual(len(evidence.get('screenshots', [])), 20)
                # Screenshots show temporary folder paths, so they are only copied to an explicit folder outside the repository.
                keep = os.environ.get('CLUSTRIVA_KEEP_SHOTS')
                if keep:
                    Path(keep).mkdir(parents=True, exist_ok=True)
                    for shot in out.glob('*.png'):
                        shutil.copy(shot, Path(keep) / shot.name)
            finally:
                server.terminate()
                try:
                    server.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    server.kill()
                log.close()
            # Source files are untouched by browsing.
            self.assertEqual(len(list(src.iterdir())), 34)


if __name__ == '__main__':
    unittest.main()
