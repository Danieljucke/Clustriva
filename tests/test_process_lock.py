"""Single-process ownership of a state directory.

Every scenario uses independently launched Python processes, not threads. Temporary
state folders only; nothing touches the user's library or the default state folder.
"""
import hashlib
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOLD_CODE = textwrap.dedent('''
    import sys, time
    sys.path.insert(0, {root!r})
    from pathlib import Path
    from src.core.instance_lock import StateLock, StateLockError
    lock = StateLock(Path({state!r}))
    try:
        lock.acquire()
    except StateLockError:
        print('REFUSED', flush=True)
        sys.exit(3)
    print('ACQUIRED', flush=True)
    time.sleep({hold!r})
    lock.release()
    print('RELEASED', flush=True)
''')


def run_snippet(code, *args):
    return subprocess.run([sys.executable, '-c', code, *args], capture_output=True, text=True, timeout=120)


def hold_process(state, hold_seconds):
    code = HOLD_CODE.format(root=str(ROOT), state=str(state), hold=hold_seconds)
    return subprocess.Popen([sys.executable, '-c', code], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else 'absent'


class StateLockProcessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.state = self.base / 'state'
        self.procs = []

    def tearDown(self):
        for proc in self.procs:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=30)
            for stream in (proc.stdout, proc.stderr):
                if stream:
                    stream.close()
        self.tmp.cleanup()

    def start_hold(self, state, hold):
        proc = hold_process(state, hold)
        self.procs.append(proc)
        return proc

    def first_line(self, proc):
        return proc.stdout.readline().strip()

    def test_first_process_acquires_and_second_is_rejected(self):
        first = self.start_hold(self.state, 10)
        self.assertEqual(self.first_line(first), 'ACQUIRED')
        second = run_snippet(HOLD_CODE.format(root=str(ROOT), state=str(self.state), hold=0))
        self.assertEqual(second.returncode, 3, second.stderr)
        self.assertIn('REFUSED', second.stdout)

    def test_second_process_does_not_write_to_the_database(self):
        # Start the real application so the database exists, then a second instance must leave it alone.
        env = {**os.environ, 'PYTHONPATH': str(ROOT)}
        first = subprocess.Popen([sys.executable, '-m', 'src', '--no-browser', '--state', str(self.state)],
                                 cwd=self.base, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.procs.append(first)
        self.assertIn('Clustriva local mode', first.stdout.readline())
        db = self.state / 'clustriva.sqlite3'
        before = (digest(db), digest(self.state / 'clustriva.sqlite3-wal'))
        second = subprocess.run([sys.executable, '-m', 'src', '--no-browser', '--state', str(self.state)],
                                cwd=self.base, env=env, capture_output=True, text=True, timeout=120)
        # A reachable running session is reopened (exit 0); the second process must still never write.
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn('already running', second.stdout.lower())
        self.assertEqual(before, (digest(db), digest(self.state / 'clustriva.sqlite3-wal')))

    def test_graceful_release_allows_the_next_process(self):
        holder = self.start_hold(self.state, 0.5)
        self.assertEqual(self.first_line(holder), 'ACQUIRED')
        self.assertEqual(holder.wait(timeout=60), 0)
        again = run_snippet(HOLD_CODE.format(root=str(ROOT), state=str(self.state), hold=0))
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn('ACQUIRED', again.stdout)

    def test_abrupt_termination_releases_ownership(self):
        holder = self.start_hold(self.state, 10)
        self.assertEqual(self.first_line(holder), 'ACQUIRED')
        holder.kill()  # TerminateProcess / SIGKILL: no cleanup code runs
        holder.wait(timeout=60)
        again = run_snippet(HOLD_CODE.format(root=str(ROOT), state=str(self.state), hold=0))
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn('ACQUIRED', again.stdout)

    def test_killed_application_releases_the_state_folder(self):
        env = {**os.environ, 'PYTHONPATH': str(ROOT)}
        first = subprocess.Popen([sys.executable, '-m', 'src', '--no-browser', '--state', str(self.state)],
                                 cwd=self.base, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.procs.append(first)
        self.assertIn('Clustriva local mode', first.stdout.readline())
        first.kill()
        first.wait(timeout=60)
        second = subprocess.Popen([sys.executable, '-m', 'src', '--no-browser', '--state', str(self.state)],
                                  cwd=self.base, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.procs.append(second)
        self.assertIn('Clustriva local mode', second.stdout.readline())

    def test_two_different_state_folders_run_independently(self):
        first = self.start_hold(self.base / 'one', 30)
        second = self.start_hold(self.base / 'two', 30)
        self.assertEqual(self.first_line(first), 'ACQUIRED')
        self.assertEqual(self.first_line(second), 'ACQUIRED')

    def test_simultaneous_startups_yield_exactly_one_owner(self):
        procs = [self.start_hold(self.state, 3) for _ in range(5)]
        outcomes = [self.first_line(p) for p in procs]
        self.assertEqual(outcomes.count('ACQUIRED'), 1, outcomes)
        self.assertEqual(outcomes.count('REFUSED'), 4, outcomes)

    def test_lock_file_presence_alone_does_not_block(self):
        self.state.mkdir(parents=True)
        (self.state / 'clustriva.lock').write_text('stale leftover from a crashed run', encoding='utf-8')
        holder = self.start_hold(self.state, 0.2)
        self.assertEqual(self.first_line(holder), 'ACQUIRED')

    def test_no_force_unlock_api_exists(self):
        from src.core import instance_lock
        names = {n.lower() for n in dir(instance_lock)}
        self.assertFalse(any('force' in n or 'break' in n or 'steal' in n for n in names))


class MainReleasesLockTests(unittest.TestCase):
    def test_application_releases_lock_when_serving_fails(self):
        from unittest import mock
        from src import main as app
        from src.core.instance_lock import StateLock
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'state'
            argv = ['clustriva', '--no-browser', '--state', str(state)]
            with mock.patch.object(sys, 'argv', argv), mock.patch.object(app, '_serve', side_effect=RuntimeError('boom')):
                with self.assertRaises(RuntimeError):
                    app.main()
            # The lock must be free again, so the next instance can start.
            again = StateLock(state)
            again.acquire()
            again.release()


if __name__ == '__main__':
    unittest.main()
