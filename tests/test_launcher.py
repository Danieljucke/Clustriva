"""Launcher regression tests.

Every test uses a temporary state folder and a free loopback port. The user's default state folder
(~/.clustriva) is never read or written: tests set CLUSTRIVA_TEST_MODE=1 (which forbids the implicit
default) and point USERPROFILE/HOME at a disposable folder.
"""
import contextlib
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
BAT = ROOT / 'run_windows.bat'
WINDOWS = os.name == 'nt'


def free_port():
    with contextlib.closing(socket.socket()) as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def test_env(fake_home: Path) -> dict:
    env = {**os.environ, 'CLUSTRIVA_TEST_MODE': '1', 'CLUSTRIVA_NO_PAUSE': '1',
           'USERPROFILE': str(fake_home), 'HOME': str(fake_home)}
    env.pop('CLUSTRIVA_PYTHON', None)
    return env


test_env.__test__ = False  # a helper, not a test case


def run_module(args, env, timeout=60):
    return subprocess.run([sys.executable, '-m', 'src', *args], cwd=str(ROOT), env=env,
                          capture_output=True, text=True, timeout=timeout)


def wait_http(url, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                return response.status
        except Exception:
            time.sleep(0.2)
    raise RuntimeError('server did not answer at ' + url)


class StateSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='clustriva-launch-')
        self.home = Path(self.tmp.name) / 'home'
        self.home.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_test_mode_refuses_the_implicit_default_state_folder(self):
        result = run_module(['--no-browser', '--port', '0'], test_env(self.home))
        self.assertEqual(result.returncode, 4, result.stderr)
        self.assertIn('--state', result.stderr)
        self.assertFalse((self.home / '.clustriva').exists(), 'default state folder must not be created')

    def test_explicit_state_is_used_and_default_folder_is_untouched(self):
        state = Path(self.tmp.name) / 'explicit state'
        port = free_port()
        proc = subprocess.Popen([sys.executable, '-m', 'src', '--no-browser', '--port', str(port), '--state', str(state)],
                                cwd=str(ROOT), env=test_env(self.home), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            self.assertEqual(wait_http(f'http://127.0.0.1:{port}/'), 200)
            self.assertTrue((state / 'clustriva.sqlite3').exists())
        finally:
            proc.terminate()
            proc.wait(timeout=15)
        self.assertFalse((self.home / '.clustriva').exists())


class InstanceAndPortTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='clustriva-launch-')
        self.home = Path(self.tmp.name) / 'home'
        self.home.mkdir()
        self.state = Path(self.tmp.name) / 'state'

    def tearDown(self):
        self.tmp.cleanup()

    def test_second_instance_on_the_same_state_is_rejected(self):
        port = free_port()
        first = subprocess.Popen([sys.executable, '-m', 'src', '--no-browser', '--port', str(port), '--state', str(self.state)],
                                 cwd=str(ROOT), env=test_env(self.home), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            wait_http(f'http://127.0.0.1:{port}/')
            second = run_module(['--no-browser', '--port', '0', '--state', str(self.state)], test_env(self.home))
            # The running session is reopened, not duplicated: exit 0, no technical wording.
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertIn('already running', second.stdout.lower())
            self.assertNotIn('--state', second.stdout + second.stderr)
        finally:
            first.terminate()
            first.wait(timeout=15)

    def test_port_already_in_use_gives_an_actionable_message(self):
        blocker = socket.socket()
        blocker.bind(('127.0.0.1', 0))
        blocker.listen(1)
        try:
            port = blocker.getsockname()[1]
            result = run_module(['--no-browser', '--port', str(port), '--state', str(self.state)], test_env(self.home))
            self.assertEqual(result.returncode, 3, result.stderr)
            self.assertIn('--port', result.stderr)
            self.assertNotIn('Traceback', result.stderr)
        finally:
            blocker.close()

    def test_lock_is_released_after_a_clean_exit(self):
        port = free_port()
        proc = subprocess.Popen([sys.executable, '-m', 'src', '--no-browser', '--port', str(port), '--state', str(self.state)],
                                cwd=str(ROOT), env=test_env(self.home), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        wait_http(f'http://127.0.0.1:{port}/')
        proc.terminate()
        proc.wait(timeout=15)
        from src.core.instance_lock import StateLock
        lock = StateLock(self.state)
        lock.acquire()
        lock.release()


class BrowserLaunchTests(unittest.TestCase):
    def test_browser_opens_the_local_page_only_when_enabled(self):
        from src import main as main_module
        args = main_module.build_parser().parse_args(['--port', '0', '--state', tempfile.gettempdir()])
        with mock.patch.object(main_module, 'Engine'), \
                mock.patch.object(main_module, 'create_server') as create, \
                mock.patch.object(main_module.webbrowser, 'open') as opener:
            create.return_value.server_port = 5555
            create.return_value.serve_forever.side_effect = KeyboardInterrupt
            main_module._serve(args)
            opener.assert_called_once_with('http://127.0.0.1:5555/')
            opener.reset_mock()
            args.no_browser = True
            main_module._serve(args)
            opener.assert_not_called()


@unittest.skipUnless(WINDOWS, 'run_windows.bat is a Windows launcher')
class WindowsLauncherTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='clustriva-bat-')
        self.home = Path(self.tmp.name) / 'home'
        self.home.mkdir()
        self.state = Path(self.tmp.name) / 'État d état avec espaces'
        self.procs = []

    def tearDown(self):
        for proc in self.procs:
            if proc.poll() is None:
                subprocess.run(['taskkill', '/T', '/F', '/PID', str(proc.pid)], capture_output=True)
        self.tmp.cleanup()

    def bat(self, extra, env=None):
        # A single command string: a list would be re-escaped by Popen and cmd would not parse the quotes.
        quoted = ' '.join(f'"{a}"' if ' ' in a or not a.isascii() else a for a in extra)
        command = f'cmd /d /s /c ""{BAT}" {quoted}"'
        proc = subprocess.Popen(command, cwd=str(ROOT), env=env or test_env(self.home),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.procs.append(proc)
        return proc

    def test_launcher_starts_on_a_unicode_state_folder_with_spaces_and_stops_cleanly(self):
        port = free_port()
        proc = self.bat(['--no-browser', '--port', str(port), '--state', str(self.state)])
        try:
            self.assertEqual(wait_http(f'http://127.0.0.1:{port}/'), 200)
            self.assertTrue((self.state / 'clustriva.sqlite3').exists())
            self.assertFalse((self.home / '.clustriva').exists(), 'the default state folder must not be used')
        finally:
            subprocess.run(['taskkill', '/T', '/F', '/PID', str(proc.pid)], capture_output=True)
            proc.wait(timeout=20)
        with self.assertRaises(urllib.error.URLError):
            urllib.request.urlopen(f'http://127.0.0.1:{port}/', timeout=2)

    def test_launcher_refuses_a_second_instance_and_propagates_the_exit_code(self):
        port = free_port()
        first = self.bat(['--no-browser', '--port', str(port), '--state', str(self.state)])
        try:
            wait_http(f'http://127.0.0.1:{port}/')
            second = self.bat(['--no-browser', '--port', '0', '--state', str(self.state)])
            out, err = (part.decode('utf-8', 'replace') for part in second.communicate(timeout=60))
            self.assertEqual(second.returncode, 0, err)
            self.assertIn('already running', (out + err).lower())
        finally:
            subprocess.run(['taskkill', '/T', '/F', '/PID', str(first.pid)], capture_output=True)
            first.wait(timeout=20)

    def test_missing_python_shows_an_actionable_message(self):
        env = test_env(self.home)
        env['CLUSTRIVA_PYTHON'] = str(Path(self.tmp.name) / 'no-such-python.exe')
        proc = self.bat(['--no-browser', '--state', str(self.state)], env=env)
        out, err = (part.decode('utf-8', 'replace') for part in proc.communicate(timeout=60))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('Python 3.10 or newer', out + err)

    def test_launcher_in_test_mode_refuses_the_implicit_default_state(self):
        proc = self.bat(['--no-browser', '--port', '0'])
        out, err = (part.decode('utf-8', 'replace') for part in proc.communicate(timeout=60))
        self.assertEqual(proc.returncode, 4, err)
        self.assertFalse((self.home / '.clustriva').exists())

    def test_launcher_uses_the_documented_default_when_no_arguments_are_given(self):
        command_lines = [line for line in BAT.read_text(encoding='utf-8').splitlines()
                         if '-m src' in line and not line.lstrip().lower().startswith('rem')
                         and not line.lstrip().lower().startswith('echo')]
        self.assertEqual(len(command_lines), 1)
        self.assertIn('-m src %*', command_lines[0])
        self.assertNotIn('--state', command_lines[0])


if __name__ == '__main__':
    unittest.main()
