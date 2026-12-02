"""Chrome folder-drop regressions against a real local server and disposable folders."""

import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.core import locate
from src.core.engine import Engine
from src.core.server import create_server
from tests.test_redesign_e2e import _chrome, _playwright

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('node') and _chrome().exists() and _playwright().exists(),
                     'Chrome, Node and playwright-core are required')
class FolderDropBrowserTests(unittest.TestCase):
    def test_roots_timeout_and_navigation_with_mock_folders(self):
        with tempfile.TemporaryDirectory() as work:
            base = Path(work)
            home = base / 'home'
            for folder, file in (
                ('Desktop', 'desktop-report.pdf'),
                ('Downloads/Unique', 'report.pdf'),
                ('Downloads/Budget', 'same.txt'),
                ('Documents/Budget', 'same.txt'),
            ):
                target = home / folder
                target.mkdir(parents=True)
                (target / file).write_bytes(b'disposable file')

            real_locate = locate.locate_folder
            real_children = locate._children

            def locate_in_fixture(name, children, folder):
                if name != 'Budget':
                    return real_locate(name, children, folder)
                inspected_candidate = False

                def inspect(path):
                    nonlocal inspected_candidate
                    names = real_children(path)
                    inspected_candidate = True
                    return names

                # Expire after the first possible match, while a duplicate is still unchecked.
                clock = SimpleNamespace(monotonic=lambda: locate.MAX_SECONDS + 1 if inspected_candidate else 0)
                with patch.object(locate, 'time', clock), patch.object(locate, '_children', side_effect=inspect):
                    return real_locate(name, children, folder)

            engine = Engine(base / 'state')
            with patch.object(Path, 'home', return_value=home), \
                    patch.object(locate, 'locate_folder', side_effect=locate_in_fixture), \
                    create_server(engine) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    env = {**os.environ, 'CLUSTRIVA_DROP_URL': f'http://127.0.0.1:{server.server_port}/',
                           'CLUSTRIVA_CHROME': str(_chrome()), 'CLUSTRIVA_PW': str(_playwright())}
                    result = subprocess.run(['node', str(ROOT / 'tests/e2e/folder_drop.js')], env=env,
                                            capture_output=True, text=True, timeout=120)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                finally:
                    server.shutdown()
                    thread.join(timeout=10)
            self.assertEqual((home / 'Desktop/desktop-report.pdf').read_bytes(), b'disposable file')
            self.assertEqual((home / 'Downloads/Unique/report.pdf').read_bytes(), b'disposable file')
