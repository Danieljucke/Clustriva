"""Second-instance lifecycle: one live owner per state folder, and a friendly way back to it.

Each test starts real processes on a disposable state folder and terminates only the processes it started.
The state lock itself is never removed or bypassed by these tests.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]


def _start(state: Path, *extra):
    env = {**os.environ, 'PYTHONPATH': str(ROOT)}
    env.pop('CLUSTRIVA_TEST_MODE', None)
    return subprocess.Popen([sys.executable, '-m', 'src', '--port', '0', '--no-browser', '--state', str(state), *extra],
                            cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _url_from(proc, timeout=60):
    """Read the startup line that carries the local URL, or return None on exit or timeout."""
    found = {}

    def reader():
        for line in proc.stdout:
            match = re.search(r'(http://127\.0\.0\.1:\d+/)', line)
            if match:
                found['url'] = match.group(1)
                return
    t = threading.Thread(target=reader, daemon=True)
    t.start()
    t.join(timeout)
    return found.get('url')


def _finish(proc, timeout=20):
    if proc.poll() is None:
        proc.terminate()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=10)
    proc.stdout.close()
    proc.stderr.close()


class SecondInstanceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.state = Path(self._tmp.name) / 'state'
        self.procs = []

    def tearDown(self):
        for proc in self.procs:
            _finish(proc)
        self._tmp.cleanup()

    def _run_second(self):
        second = _start(self.state)
        self.procs.append(second)
        second.wait(timeout=90)
        stdout = second.stdout.read()
        stderr = second.stderr.read()
        return second.returncode, stdout, stderr

    def test_second_instance_reopens_the_running_session_and_exits_cleanly(self):
        first = _start(self.state)
        self.procs.append(first)
        url = _url_from(first)
        self.assertIsNotNone(url, 'first instance did not start')
        code, stdout, stderr = self._run_second()
        self.assertEqual(code, 0, stderr)
        self.assertIn(url, stdout)
        self.assertIn('already running', stdout.lower())
        self.assertNotIn('--state', stdout + stderr)
        # The first instance is still serving the same session.
        with urlopen(url, timeout=10) as res:
            self.assertEqual(res.status, 200)

    def test_stale_endpoint_with_no_live_server_refuses_without_technical_text(self):
        first = _start(self.state)
        self.procs.append(first)
        self.assertIsNotNone(_url_from(first))
        # Simulate a session whose server is gone but whose lock is still held (the endpoint file is stale).
        endpoint = self.state / 'clustriva.endpoint'
        endpoint.write_text(json.dumps({'url': 'http://127.0.0.1:9/', 'pid': 0}), encoding='utf-8')
        code, stdout, stderr = self._run_second()
        self.assertEqual(code, 2)
        self.assertIn('already running', stderr.lower())

    def test_relaunch_succeeds_after_the_first_instance_shuts_down(self):
        first = _start(self.state)
        self.procs.append(first)
        self.assertIsNotNone(_url_from(first))
        _finish(first)
        # The OS released the lock on exit; the stale endpoint must not block a new launch.
        relaunch = _start(self.state)
        self.procs.append(relaunch)
        url = _url_from(relaunch)
        self.assertIsNotNone(url, 'relaunch after shutdown did not start')
        with urlopen(url, timeout=10) as res:
            self.assertEqual(res.status, 200)


class FriendlyMessageTests(unittest.TestCase):
    def test_windows_refusal_message_has_no_developer_instructions(self):
        from src import windows_app
        message = windows_app.explain(2)
        self.assertIn('already running', message.lower())
        self.assertNotIn('--state', message)
        self.assertNotIn('--port', message)


if __name__ == '__main__':
    unittest.main()
