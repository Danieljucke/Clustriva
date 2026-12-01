"""Windowless Windows launcher.

Clustriva.pyw is started with pythonw.exe, which never creates a console window. These tests run the real
launcher on disposable state folders. Test mode suppresses the error dialog so a test can never block.
"""
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / 'Clustriva.pyw'


def _pythonw():
    candidate = Path(sys.executable).with_name('pythonw.exe')
    return str(candidate) if candidate.exists() else None


def _free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


@unittest.skipIf(os.name != 'nt', 'Windows launcher')
@unittest.skipIf(_pythonw() is None, 'pythonw.exe not found beside python.exe')
class SilentLauncherTests(unittest.TestCase):
    def test_launcher_file_uses_the_windowless_entry_point(self):
        self.assertTrue(LAUNCHER.exists())
        text = LAUNCHER.read_text(encoding='utf-8')
        self.assertIn('windows_app', text)
        self.assertNotIn('input(', text)
        self.assertNotIn('pause', text.lower())

    def test_test_mode_without_an_explicit_state_exits_4_and_touches_no_default_folder(self):
        env = {**os.environ, 'CLUSTRIVA_TEST_MODE': '1', 'CLUSTRIVA_NO_DIALOG': '1'}
        default_logs = Path.home() / '.clustriva' / 'logs'
        before = default_logs.exists()
        result = subprocess.run([_pythonw(), str(LAUNCHER), '--no-browser'], env=env,
                                capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 4)
        self.assertEqual(default_logs.exists(), before, 'test mode must not create logs in the default state folder')

    def test_explicit_state_run_starts_writes_a_bounded_log_and_stops_when_terminated(self):
        with tempfile.TemporaryDirectory(prefix='clustriva-silent-') as tmp:
            state = Path(tmp) / 'state'
            port = _free_port()
            env = {**os.environ, 'CLUSTRIVA_NO_DIALOG': '1'}
            env.pop('CLUSTRIVA_TEST_MODE', None)
            proc = subprocess.Popen([_pythonw(), str(LAUNCHER), '--no-browser', '--port', str(port),
                                     '--state', str(state)], env=env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            log = state / 'logs' / 'clustriva.log'
            try:
                deadline = time.time() + 30
                text = ''
                while time.time() < deadline:
                    if log.exists():
                        text = log.read_text(encoding='utf-8', errors='replace')
                        if 'Clustriva local mode' in text:
                            break
                    time.sleep(0.2)
                self.assertIn('Clustriva local mode', text)
                self.assertNotIn('X-Clustriva-Token', text)
            finally:
                proc.terminate()
                proc.wait(timeout=30)
            self.assertLessEqual(log.stat().st_size, 512 * 1024 + 4096)


class LaunchMessageTests(unittest.TestCase):
    def test_exit_code_messages_are_plain_language(self):
        from src import windows_app
        self.assertIn('already running', windows_app.explain(2))
        self.assertIn('port', windows_app.explain(3))
        self.assertIn('explicit', windows_app.explain(4))
        self.assertEqual(windows_app.explain(0), '')


if __name__ == '__main__':
    unittest.main()
