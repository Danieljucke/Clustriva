"""Crash-injection, reconciliation and recovery-API tests.

Process-termination cases run the operation in a disposable child Python process that is
terminated with os._exit at a named boundary. The parent then reopens the state database
(as a restarted application would) and reconciles. Everything happens in temporary folders.
"""
import contextlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from src.core.engine import Engine, ValidationError
from src.core.server import create_server

ROOT = Path(__file__).resolve().parents[1]
FAULT_EXIT_CODE = 86

LINK_POINTS = ['before_link', 'after_link', 'after_verify', 'after_source_removed']
COPY_POINTS = ['before_copy', 'after_copy', 'after_publish']


class CrashCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.state = self.base / 'state'
        self.src = self.base / 'incoming'
        self.dst = self.base / 'organized'
        self.src.mkdir()
        self.dst.mkdir()
        self.engine = Engine(self.state)

    def tearDown(self):
        self.tmp.cleanup()

    def file(self, rel, data):
        p = self.src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p

    def authorized_job(self):
        job = self.engine.scan_sync(self.src, self.dst, {})
        self.engine.authorize(job['id'], 'AUTHORIZE ' + job['id'])
        return job['id']

    def child(self, action, job_id, point, skip=0, force_copy=False, rule_id=None):
        """Run one engine operation in a child process that dies at ``point``."""
        if action == 'apply':
            call = f"e.apply_plan({job_id!r}, 'APPLY '+{job_id!r})"
        elif action == 'quarantine':
            call = f"e.quarantine_exact({job_id!r}, 'QUARANTINE '+{job_id!r})"
        elif action == 'restore':
            call = f"e.restore({job_id!r}, 'RESTORE '+{job_id!r})"
        elif action == 'restore_dup':
            call = f"e.restore_duplicates({job_id!r}, 'RESTORE '+{job_id!r})"
        elif action == 'recover':
            call = f"e.recover({job_id!r}, 'RECOVER '+{job_id!r}, 'complete')"
        elif action == 'rule':
            call = (f"pv = e.preview_rule({rule_id!r})['preview']; "
                    f"e.run_rule_sync({rule_id!r}, pv['id'], 'RUN '+{rule_id!r}+' '+str(pv['operation_count']))")
        else:
            raise AssertionError(action)
        code = textwrap.dedent(f'''
            import sys
            sys.path.insert(0, {str(ROOT)!r})
            from pathlib import Path
            from src.core.engine import Engine
            e = Engine(Path({str(self.state)!r}))
            {call}
        ''')
        env = {**os.environ, 'CLUSTRIVA_FAULT_INJECTION': '1', 'CLUSTRIVA_FAULT_POINT': point,
               'CLUSTRIVA_FAULT_MODE': 'exit', 'CLUSTRIVA_FAULT_SKIP': str(skip)}
        if force_copy:
            env['CLUSTRIVA_FORCE_COPY_PATH'] = '1'
        result = subprocess.run([sys.executable, '-c', code], env=env, capture_output=True,
                                text=True, timeout=180)
        return result.returncode, result.stderr

    def restart(self):
        """Reopen the state database as a restarted application would."""
        self.engine = Engine(self.state)
        return self.engine

    def full_recovery(self, job_id):
        for action in ('reconcile', 'retry', 'complete'):
            self.engine.recover(job_id, 'RECOVER ' + job_id, action)


class OrganizerCrashMatrixTests(CrashCase):
    def assert_single_copy(self, rel, data):
        self.assertFalse((self.src / rel).exists(), 'source must be gone after a completed move')
        self.assertEqual((self.dst / 'Documents' / rel).read_bytes(), data)

    def run_matrix_point(self, point, force_copy=False):
        data = b'payload for ' + point.encode()
        self.file('report.pdf', data)
        job_id = self.authorized_job()
        code, stderr = self.child('apply', job_id, point, force_copy=force_copy)
        self.assertEqual(code, FAULT_EXIT_CODE, stderr)  # the fault fired and the process died
        engine = self.restart()
        self.assertEqual(engine.get_job(job_id)['status'], 'needs_recovery')
        self.full_recovery(job_id)
        self.assertEqual(engine.get_job(job_id)['status'], 'applied')
        self.assert_single_copy('report.pdf', data)
        self.assertEqual(engine.recovery_status(job_id)['unresolved'], 0)

    def test_crash_before_link_is_retried_safely(self):
        self.run_matrix_point('before_link')

    def test_crash_after_link_before_source_removal_completes_without_loss(self):
        self.run_matrix_point('after_link')

    def test_crash_after_verification_completes_removal(self):
        self.run_matrix_point('after_verify')

    def test_crash_after_source_removed_before_journal_update_is_recognized(self):
        self.run_matrix_point('after_source_removed')

    def test_crash_before_copy_is_retried(self):
        self.run_matrix_point('before_copy', force_copy=True)

    def test_crash_after_copy_before_publish_leaves_no_published_partial(self):
        data = b'copy path payload'
        self.file('report.pdf', data)
        job_id = self.authorized_job()
        code, stderr = self.child('apply', job_id, 'after_copy', force_copy=True)
        self.assertEqual(code, FAULT_EXIT_CODE, stderr)
        self.assertFalse((self.dst / 'Documents' / 'report.pdf').exists())
        self.assertEqual((self.src / 'report.pdf').read_bytes(), data)
        self.restart()
        self.full_recovery(job_id)
        self.assert_single_copy('report.pdf', data)

    def test_crash_after_publish_on_copy_path_completes_without_loss(self):
        self.run_matrix_point('after_publish', force_copy=True)

    def test_multi_file_batch_distinguishes_completed_and_incomplete(self):
        for name in ['one.pdf', 'two.pdf', 'three.pdf']:
            self.file(name, name.encode() * 10)
        job_id = self.authorized_job()
        # Files are processed in sorted order: one.pdf, three.pdf, two.pdf.
        # Skip the first 'after_link' hit: one.pdf completes, three.pdf dies mid-move, two.pdf never starts.
        code, stderr = self.child('apply', job_id, 'after_link', skip=1)
        self.assertEqual(code, FAULT_EXIT_CODE, stderr)
        engine = self.restart()
        self.assertEqual(engine.get_job(job_id)['status'], 'needs_recovery')
        self.full_recovery(job_id)
        self.assertEqual((self.dst / 'Documents' / 'one.pdf').read_bytes(), b'one.pdf' * 10)
        self.assertEqual((self.dst / 'Documents' / 'three.pdf').read_bytes(), b'three.pdf' * 10)
        self.assertFalse((self.src / 'one.pdf').exists())
        self.assertFalse((self.src / 'three.pdf').exists())
        self.assertEqual((self.src / 'two.pdf').read_bytes(), b'two.pdf' * 10)
        # The job settles as re-applicable because two.pdf never started.
        self.assertEqual(engine.get_job(job_id)['status'], 'completed')
        engine.apply_plan(job_id, 'APPLY ' + job_id)
        self.assertEqual((self.dst / 'Documents' / 'two.pdf').read_bytes(), b'two.pdf' * 10)
        self.assertFalse((self.src / 'two.pdf').exists())

    def test_repeated_recovery_requests_are_idempotent(self):
        self.file('report.pdf', b'idempotent')
        job_id = self.authorized_job()
        self.child('apply', job_id, 'after_link')
        self.restart()
        first = self.engine.recover(job_id, 'RECOVER ' + job_id, 'complete')
        second = self.engine.recover(job_id, 'RECOVER ' + job_id, 'complete')
        self.assertGreaterEqual(first['completed'], 1)
        self.assertEqual(second['completed'], 0)
        self.assertEqual(second['retried'], 0)
        self.assertEqual((self.dst / 'Documents' / 'report.pdf').read_bytes(), b'idempotent')

    def test_recovery_requires_explicit_confirmation(self):
        self.file('report.pdf', b'guarded')
        job_id = self.authorized_job()
        self.child('apply', job_id, 'after_link')
        self.restart()
        with self.assertRaises(ValidationError):
            self.engine.recover(job_id, 'yes', 'complete')
        self.assertTrue((self.src / 'report.pdf').exists())

    def test_crash_during_authorized_rule_cannot_bypass_journal(self):
        self.file('report.pdf', b'rule payload')
        job_id = self.authorized_job()
        self.engine.save_rule(job_id, 'SAVE RULE ' + job_id)
        rule_id = self.engine.list_rules()[0]['id']
        code, stderr = self.child('rule', job_id, 'after_link', rule_id=rule_id)
        self.assertEqual(code, FAULT_EXIT_CODE, stderr)
        engine = self.restart()
        rule_job = engine.recent_jobs()[0]['id']  # run_rule creates its own organize job
        self.assertNotEqual(rule_job, job_id)
        self.assertEqual(engine.get_job(rule_job)['status'], 'needs_recovery')
        self.assertGreaterEqual(engine.recovery_status(rule_job)['unresolved'], 1)
        self.full_recovery(rule_job)
        moved = list(self.dst.rglob('report.pdf'))
        self.assertEqual(len(moved), 1)
        self.assertEqual(moved[0].read_bytes(), b'rule payload')
        self.assertFalse((self.src / 'report.pdf').exists())


class DuplicateCrashTests(CrashCase):
    def setUp(self):
        super().setUp()
        self.file('Music/Great Song.mp3', b'exact bits')
        self.file('archive/00001.mp3', b'exact bits')
        self.file('archive/00002.mp3', b'exact bits')
        self.dup_src_group = b'exact bits'

    def test_crash_during_quarantine_leaves_a_verified_survivor(self):
        job = self.engine.duplicates_sync(self.src)
        code, stderr = self.child('quarantine', job['id'], 'after_link')
        self.assertEqual(code, FAULT_EXIT_CODE, stderr)
        engine = self.restart()
        keeper = self.src / 'Music' / 'Great Song.mp3'
        # The keeper is never a quarantine candidate, so it survives the crash untouched.
        self.assertEqual(keeper.read_bytes(), self.dup_src_group)
        self.assertEqual(engine.get_job(job['id'])['status'], 'needs_recovery')
        self.full_recovery(job['id'])
        self.assertEqual(engine.get_job(job['id'])['status'], 'quarantined')
        self.assertTrue(keeper.exists())
        # The crashed candidate was completed by reconciliation; the other was never started.
        self.assertFalse((self.src / 'archive' / '00001.mp3').exists())
        self.assertTrue((self.src / 'archive' / '00002.mp3').exists())
        # Re-running the same confirmed quarantine finishes the remaining candidate only.
        engine.quarantine_exact(job['id'], 'QUARANTINE ' + job['id'])
        self.assertFalse((self.src / 'archive' / '00002.mp3').exists())
        quarantined = list((self.state / 'quarantine').rglob('*.mp3'))
        self.assertEqual(len(quarantined), 2)
        restored = engine.restore_duplicates(job['id'], 'RESTORE ' + job['id'])
        self.assertEqual(restored['restored'], 2)
        self.assertEqual((self.src / 'archive' / '00001.mp3').read_bytes(), self.dup_src_group)

    def test_crash_during_restore_is_recoverable_and_restorable(self):
        self.file('report.pdf', b'restore me')
        job_id = self.authorized_job()
        self.engine.apply_plan(job_id, 'APPLY ' + job_id)
        code, stderr = self.child('restore', job_id, 'after_link')
        self.assertEqual(code, FAULT_EXIT_CODE, stderr)
        engine = self.restart()
        self.full_recovery(job_id)
        original = self.src / 'report.pdf'
        organized = self.dst / 'Documents' / 'report.pdf'
        self.assertTrue(original.exists() or organized.exists())
        self.assertFalse(original.exists() and organized.exists() and
                         organized.read_bytes() != b'restore me')
        if not original.exists():
            engine.restore(job_id, 'RESTORE ' + job_id)
        self.assertEqual(original.read_bytes(), b'restore me')
        self.assertFalse(organized.exists())


class ConcurrencyTests(CrashCase):
    def test_two_competing_applies_move_once(self):
        self.file('report.pdf', b'once')
        job_id = self.authorized_job()
        outcomes = []

        def attempt():
            try:
                outcomes.append(self.engine.apply_plan(job_id, 'APPLY ' + job_id)['moved'])
            except ValidationError as exc:
                outcomes.append(str(exc))
        threads = [threading.Thread(target=attempt) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        self.assertEqual(sorted(o for o in outcomes if isinstance(o, int)), [1])
        self.assertEqual(len([o for o in outcomes if isinstance(o, str)]), 1)
        self.assertEqual(len(list(self.dst.rglob('report.pdf'))), 1)


class RecoveryApiTests(CrashCase):
    def setUp(self):
        super().setUp()
        self.server = create_server(self.engine, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
        super().tearDown()

    def call(self, method, route, payload=None, token=True):
        headers = {'Content-Type': 'application/json'} if payload is not None else {}
        if token:
            headers['X-Clustriva-Token'] = self.server.session_token
        data = json.dumps(payload).encode() if payload is not None else None
        req = Request(self.base_url + route, data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=20) as res:
                return res.status, json.loads(res.read().decode('utf-8'))
        except HTTPError as exc:
            return exc.code, json.loads(exc.read().decode('utf-8', 'replace') or '{}')

    def test_recovery_status_requires_token_and_never_mutates(self):
        self.file('report.pdf', b'api read only')
        job_id = self.authorized_job()
        self.child('apply', job_id, 'after_link')
        self.restart()
        self.server.shutdown()
        self.server.server_close()
        self.engine = Engine(self.state)
        self.server = create_server(self.engine, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f'http://127.0.0.1:{self.server.server_port}'

        status, _ = self.call('GET', f'/api/recovery?job={job_id}', token=False)
        self.assertEqual(status, 403)
        status, body = self.call('GET', f'/api/recovery?job={job_id}')
        self.assertEqual(status, 200)
        for key in ('job', 'status', 'unresolved', 'counts', 'items', 'legacy_unjournaled'):
            self.assertIn(key, body)
        self.assertTrue((self.src / 'report.pdf').exists())

    def test_recovery_run_requires_token_and_confirmation(self):
        self.file('report.pdf', b'api run')
        job_id = self.authorized_job()
        self.child('apply', job_id, 'after_link')
        self.restart()
        self.server.shutdown()
        self.server.server_close()
        self.engine = Engine(self.state)
        self.server = create_server(self.engine, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f'http://127.0.0.1:{self.server.server_port}'

        payload = {'job': job_id, 'action': 'complete', 'confirmation': 'RECOVER ' + job_id}
        status, _ = self.call('POST', '/api/recovery/run', payload, token=False)
        self.assertEqual(status, 403)
        status, _ = self.call('POST', '/api/recovery/run', {**payload, 'confirmation': 'nope'})
        self.assertEqual(status, 400)
        self.assertTrue((self.src / 'report.pdf').exists())
        status, body = self.call('POST', '/api/recovery/run', payload)
        self.assertEqual(status, 200)
        self.assertEqual(body['result']['completed'], 1)
        self.assertFalse((self.src / 'report.pdf').exists())


class EdgeCaseTests(CrashCase):
    def test_source_disappears_after_planning_is_reported_not_moved(self):
        p = self.file('report.pdf', b'vanishing')
        job_id = self.authorized_job()
        p.unlink()
        result = self.engine.apply_plan(job_id, 'APPLY ' + job_id)
        self.assertEqual(result['moved'], 0)
        self.assertEqual(result['failed'], 1)
        self.assertEqual(self.engine.recovery_status(job_id)['unresolved'], 0)

    def test_destination_changed_after_planning_is_never_overwritten(self):
        self.file('report.pdf', b'source bytes')
        job_id = self.authorized_job()
        occupant = self.dst / 'Documents' / 'report.pdf'
        occupant.parent.mkdir(parents=True)
        occupant.write_bytes(b'someone else file')
        result = self.engine.apply_plan(job_id, 'APPLY ' + job_id)
        self.assertEqual(result['moved'], 0)
        self.assertEqual(occupant.read_bytes(), b'someone else file')
        self.assertEqual((self.src / 'report.pdf').read_bytes(), b'source bytes')

    def test_destination_folder_blocked_by_a_file_fails_safely(self):
        self.file('report.pdf', b'blocked folder')
        job_id = self.authorized_job()
        (self.dst / 'Documents').write_bytes(b'a file where a folder should be')
        result = self.engine.apply_plan(job_id, 'APPLY ' + job_id)
        self.assertEqual(result['moved'], 0)
        self.assertEqual((self.src / 'report.pdf').read_bytes(), b'blocked folder')
        self.assertEqual(self.engine.recovery_status(job_id)['unresolved'], 0)

    def test_repeated_restore_request_is_idempotent(self):
        self.file('report.pdf', b'restore twice')
        job_id = self.authorized_job()
        self.engine.apply_plan(job_id, 'APPLY ' + job_id)
        first = self.engine.restore(job_id, 'RESTORE ' + job_id)
        second = self.engine.restore(job_id, 'RESTORE ' + job_id)
        self.assertEqual(first['restored'], 1)
        self.assertEqual(second['restored'], 0)
        self.assertEqual((self.src / 'report.pdf').read_bytes(), b'restore twice')


class MultipleRestartTests(CrashCase):
    def test_recovery_interrupted_twice_still_converges(self):
        self.file('report.pdf', b'many restarts')
        job_id = self.authorized_job()
        self.child('apply', job_id, 'after_link')          # first crash: during the move
        self.restart()
        code, stderr = self.child('recover', job_id, 'after_source_removed')  # second crash: during recovery
        self.assertEqual(code, FAULT_EXIT_CODE, stderr)
        engine = self.restart()
        self.assertEqual(engine.get_job(job_id)['status'], 'needs_recovery')
        self.full_recovery(job_id)
        self.assertEqual(engine.get_job(job_id)['status'], 'applied')
        self.assertFalse((self.src / 'report.pdf').exists())
        self.assertEqual((self.dst / 'Documents' / 'report.pdf').read_bytes(), b'many restarts')


class LegacyStateRecoveryTests(unittest.TestCase):
    """A v0.6 database whose apply was interrupted: the unverifiable operation is surfaced, not guessed."""

    def test_v06_interrupted_apply_is_surfaced_and_settled_by_explicit_review(self):
        from tests.test_journal import V06_SCHEMA
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            state = base / 'state'
            state.mkdir()
            src_dir, dst_dir = base / 'in', base / 'out'
            src_dir.mkdir()
            dst_dir.mkdir()
            source_file = src_dir / 'report.pdf'
            source_file.write_bytes(b'legacy pending')
            st = source_file.stat()
            target = dst_dir / 'Documents' / 'report.pdf'
            with contextlib.closing(sqlite3.connect(state / 'clustriva.sqlite3')) as db:
                db.executescript(V06_SCHEMA)
                db.execute("INSERT INTO jobs(id,kind,status,source,destination,options,authorized,created) VALUES('old1','organize','applying',?,?,'{}',1,0)",
                           (str(src_dir), str(dst_dir)))
                db.execute("INSERT INTO plan(job_id,source,destination,size,mtime_ns,status,reason,metadata) VALUES('old1',?,?,?,?,'ready','','{}')",
                           (str(source_file), str(target), st.st_size, st.st_mtime_ns))
                db.execute("INSERT INTO operations(job_id,source,destination,size,mtime_ns,status) VALUES('old1',?,?,?,?,'pending')",
                           (str(source_file), str(target), st.st_size, st.st_mtime_ns))
                db.commit()
            engine = Engine(state)
            self.assertEqual(engine.get_job('old1')['status'], 'needs_recovery')
            status = engine.recovery_status('old1')
            self.assertEqual(status['legacy_unjournaled'], 1)
            self.assertEqual(status['unresolved'], 0)
            result = engine.recover('old1', 'RECOVER old1', 'accept_legacy')
            self.assertEqual(result['accepted_legacy'], 1)
            self.assertEqual(engine.get_job('old1')['status'], 'completed')
            self.assertEqual(source_file.read_bytes(), b'legacy pending')
            self.assertFalse(target.exists())
            # The remaining plan row is still re-applicable under the original authorization.
            engine.apply_plan('old1', 'APPLY old1')
            self.assertTrue(target.exists())
            self.assertFalse(source_file.exists())


if __name__ == '__main__':
    unittest.main()
