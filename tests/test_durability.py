"""Durability boundaries and cross-volume crash tests.

Process termination (os._exit) is exercised in child processes. Physical power loss and operating
system crashes are NOT tested here and must not be claimed as validated. Every test uses
disposable folders. The cross-volume test creates its own folder on a second drive, when one exists,
and removes only that folder. It never touches existing files.
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from src.core import journal
from src.core.engine import Engine

ROOT = Path(__file__).resolve().parents[1]
EXIT = journal.FAULT_EXIT_CODE


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def other_volume_root():
    local = os.stat(tempfile.gettempdir()).st_dev
    for letter in ('D', 'E', 'F', 'G'):
        root = f'{letter}:{os.sep}'
        if os.path.isdir(root) and os.stat(root).st_dev != local:
            try:
                probe = tempfile.mkdtemp(prefix='clustriva-durability-', dir=root)
            except OSError:
                continue
            os.rmdir(probe)
            return root
    return None


class DurabilityCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.state = self.base / 'state'
        self.src = self.base / 'in'
        self.dst = self.base / 'out'
        self.src.mkdir()
        self.dst.mkdir()
        self.payload = os.urandom(3 * 1024 * 1024)
        (self.src / 'report.pdf').write_bytes(self.payload)
        self.engine = Engine(self.state)
        job = self.engine.scan_sync(self.src, self.dst, {})
        self.engine.authorize(job['id'], 'AUTHORIZE ' + job['id'])
        self.job = job['id']

    def tearDown(self):
        self.tmp.cleanup()

    def child_apply(self, point, force_copy=False, state=None):
        code = textwrap.dedent(f'''
            import sys
            sys.path.insert(0, {str(ROOT)!r})
            from pathlib import Path
            from src.core.engine import Engine
            Engine(Path({str(state or self.state)!r})).apply_plan({self.job!r}, 'APPLY ' + {self.job!r})
        ''')
        env = {**os.environ, 'CLUSTRIVA_FAULT_INJECTION': '1', 'CLUSTRIVA_FAULT_POINT': point,
               'CLUSTRIVA_FAULT_MODE': 'exit'}
        if force_copy:
            env['CLUSTRIVA_FORCE_COPY_PATH'] = '1'
        return subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True, timeout=180)

    def reconcile_and_check(self, expected_sha, dst_path):
        engine = Engine(self.state)  # restart: journal and status are reconciled on the next explicit RECOVER
        for action in ('reconcile', 'retry', 'complete'):
            engine.recover(self.job, 'RECOVER ' + self.job, action)
        self.assertEqual(engine.recovery_status(self.job)['unresolved'], 0)
        self.assertEqual(sha(dst_path), expected_sha)
        self.assertFalse((self.src / 'report.pdf').exists())


class BoundaryTests(DurabilityCase):
    def test_failure_before_journal_commit_leaves_the_original_untouched(self):
        result = self.child_apply('before_journal_commit')
        self.assertEqual(result.returncode, EXIT, result.stderr)
        self.assertEqual(sha(self.src / 'report.pdf'), hashlib.sha256(self.payload).hexdigest())
        with __import__('contextlib').closing(__import__('sqlite3').connect(self.state / 'clustriva.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM journal').fetchone()[0], 0)
        # No journal row exists, so nothing needs reconciling: the job settles as re-applicable.
        restarted = Engine(self.state)
        restarted.recover(self.job, 'RECOVER ' + self.job, 'reconcile')
        self.assertEqual(restarted.get_job(self.job)['status'], 'completed')
        restarted.apply_plan(self.job, 'APPLY ' + self.job)
        self.assertEqual(sha(self.dst / 'Documents' / 'report.pdf'), hashlib.sha256(self.payload).hexdigest())

    def test_failure_before_flush_never_publishes_a_partial_copy(self):
        result = self.child_apply('before_flush', force_copy=True)
        self.assertEqual(result.returncode, EXIT, result.stderr)
        self.assertFalse((self.dst / 'Documents' / 'report.pdf').exists())
        self.reconcile_and_check(hashlib.sha256(self.payload).hexdigest(), self.dst / 'Documents' / 'report.pdf')

    def test_failure_after_flush_before_publication_is_recoverable(self):
        result = self.child_apply('after_flush', force_copy=True)
        self.assertEqual(result.returncode, EXIT, result.stderr)
        self.assertFalse((self.dst / 'Documents' / 'report.pdf').exists())
        self.reconcile_and_check(hashlib.sha256(self.payload).hexdigest(), self.dst / 'Documents' / 'report.pdf')

    def test_failure_after_publication_before_source_removal_keeps_both_copies(self):
        result = self.child_apply('after_publish', force_copy=True)
        self.assertEqual(result.returncode, EXIT, result.stderr)
        self.assertTrue((self.src / 'report.pdf').exists())
        self.assertEqual(sha(self.dst / 'Documents' / 'report.pdf'), hashlib.sha256(self.payload).hexdigest())
        self.reconcile_and_check(hashlib.sha256(self.payload).hexdigest(), self.dst / 'Documents' / 'report.pdf')

    def test_failure_during_recovery_is_itself_recoverable(self):
        self.child_apply('after_link')
        code = textwrap.dedent(f'''
            import sys
            sys.path.insert(0, {str(ROOT)!r})
            from pathlib import Path
            from src.core.engine import Engine
            Engine(Path({str(self.state)!r})).recover({self.job!r}, 'RECOVER ' + {self.job!r}, 'complete')
        ''')
        env = {**os.environ, 'CLUSTRIVA_FAULT_INJECTION': '1', 'CLUSTRIVA_FAULT_POINT': 'after_source_removed',
               'CLUSTRIVA_FAULT_MODE': 'exit'}
        self.assertEqual(subprocess.run([sys.executable, '-c', code], env=env, timeout=180).returncode, EXIT)
        self.reconcile_and_check(hashlib.sha256(self.payload).hexdigest(), self.dst / 'Documents' / 'report.pdf')


class CrossVolumeTests(unittest.TestCase):
    def test_child_termination_on_a_real_second_volume_is_reconciled(self):
        remote_root = other_volume_root()
        if remote_root is None:
            self.skipTest('no second writable local volume available')
        tmp = tempfile.TemporaryDirectory()
        remote = tempfile.mkdtemp(prefix='clustriva-xvol-', dir=remote_root)
        try:
            base = Path(tmp.name)
            src = base / 'in'
            src.mkdir()
            payload = os.urandom(2 * 1024 * 1024)
            (src / 'report.pdf').write_bytes(payload)
            engine = Engine(base / 'state')
            job = engine.scan_sync(src, Path(remote) / 'out', {})
            engine.authorize(job['id'], 'AUTHORIZE ' + job['id'])
            code = textwrap.dedent(f'''
                import sys
                sys.path.insert(0, {str(ROOT)!r})
                from pathlib import Path
                from src.core.engine import Engine
                Engine(Path({str(base / 'state')!r})).apply_plan({job['id']!r}, 'APPLY ' + {job['id']!r})
            ''')
            env = {**os.environ, 'CLUSTRIVA_FAULT_INJECTION': '1', 'CLUSTRIVA_FAULT_POINT': 'after_copy',
                   'CLUSTRIVA_FAULT_MODE': 'exit'}
            result = subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True, timeout=180)
            self.assertEqual(result.returncode, EXIT, result.stderr)
            target = Path(remote) / 'out' / 'Documents' / 'report.pdf'
            self.assertFalse(target.exists())
            restarted = Engine(base / 'state')
            for action in ('reconcile', 'retry', 'complete'):
                restarted.recover(job['id'], 'RECOVER ' + job['id'], action)
            self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), hashlib.sha256(payload).hexdigest())
            self.assertFalse((src / 'report.pdf').exists())
        finally:
            shutil.rmtree(remote, ignore_errors=True)  # our own disposable folder only
            tmp.cleanup()


if __name__ == '__main__':
    unittest.main()
