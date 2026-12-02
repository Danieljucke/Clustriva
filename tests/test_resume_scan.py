"""Interrupted read-only scans can be restarted safely without changing job identity."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from src.core import engine as engine_module
from src.core.engine import Config, Engine, ValidationError


class ResumeInterruptedScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='clustriva-resume-')
        self.base = Path(self.tmp.name)
        self.source = self.base / 'source'
        self.destination = self.base / 'destination'
        self.source.mkdir()
        self.destination.mkdir()
        self.engine = Engine(self.base / 'state')

    def tearDown(self):
        self.tmp.cleanup()

    def interrupted(self, kind, *, options=None, destination=False):
        jid = self.engine._new_job(kind, self.source, self.destination if destination else None, options or {})
        self.engine._set(jid, status='interrupted', stage='scanning', scanned=19, ready=7, review=3,
                         unreadable=2, error='old crash detail', authorized=1)
        return jid

    def wait(self, jid):
        job = self.engine.wait_for_job(jid, timeout=10)
        worker = self.engine.workers.get(jid)
        self.assertIsNotNone(worker, 'resumed scans must be registered for wait_for_job')
        self.assertFalse(worker.is_alive(), 'resumed worker did not finish')
        return job

    def test_each_read_only_scan_kind_restarts_with_same_job_and_clean_state(self):
        cases = (
            ('organize', '_scan_worker', Config(), True),
            ('duplicates', '_duplicates_worker', {'keeper_policy': 'neutral-v2'}, False),
            ('images', '_images_worker', {}, False),
            ('audio', '_audio_worker', {}, False),
        )
        for kind, method, options, has_destination in cases:
            with self.subTest(kind=kind):
                jid = self.interrupted(kind, options=options, destination=has_destination)
                entered = threading.Event()
                observed = {}

                def replacement(engine, worker_jid, *args):
                    observed['jid'] = worker_jid
                    observed['job'] = engine.get_job(worker_jid)
                    entered.set()
                    engine._set(worker_jid, status='completed', stage='completed')

                with mock.patch.object(Engine, method, replacement):
                    returned = self.engine.resume_interrupted_scan(jid)
                    self.assertTrue(entered.wait(5))
                    done = self.wait(jid)

                self.assertEqual(returned['id'], jid)
                self.assertEqual(observed['jid'], jid)
                self.assertEqual(done['id'], jid)
                self.assertEqual(done['status'], 'completed')
                for field in ('scanned', 'ready', 'review', 'unreadable', 'authorized'):
                    self.assertEqual(observed['job'][field], 0, (kind, field))
                self.assertIsNone(observed['job']['error'])

    def test_worker_start_failure_does_not_leave_an_unstartable_worker(self):
        jid = self.interrupted('organize', options=Config(), destination=True)
        with mock.patch.object(threading.Thread, 'start', side_effect=RuntimeError('thread limit')):
            with self.assertRaisesRegex(RuntimeError, 'thread limit'):
                self.engine.resume_interrupted_scan(jid)
        job = self.engine.wait_for_job(jid)
        self.assertEqual(job['status'], 'failed')
        self.assertIn('thread limit', job['error'])

    def test_partial_results_are_deleted_before_the_restarted_worker_runs(self):
        checks = {
            'organize': ('plan', '_scan_worker', Config(), True),
            'duplicates': ('dup_files', '_duplicates_worker', {'keeper_policy': 'neutral-v2'}, False),
            'images': ('image_groups', '_images_worker', {}, False),
            'audio': ('audio_matches', '_audio_worker', {}, False),
        }
        for kind, (table, method, options, has_destination) in checks.items():
            with self.subTest(kind=kind):
                jid = self.interrupted(kind, options=options, destination=has_destination)
                with self.engine._db() as db:
                    if kind == 'organize':
                        db.execute('''INSERT INTO plan(job_id,source,destination,size,mtime_ns,status,dest_key)
                                      VALUES(?,?,?,?,?,?,?)''',
                                   (jid, str(self.source / 'stale.txt'), str(self.destination / 'stale.txt'), 1, 1, 'ready', 'stale'))
                    elif kind == 'duplicates':
                        db.execute('INSERT INTO dup_files(job_id,source,size,mtime_ns) VALUES(?,?,?,?)',
                                   (jid, str(self.source / 'stale.bin'), 1, 1))
                        db.execute('INSERT INTO dup_groups(job_id,digest,size,files) VALUES(?,?,?,?)',
                                   (jid, '0' * 64, 1, '[]'))
                    elif kind == 'images':
                        db.execute('INSERT INTO image_groups(job_id,files) VALUES(?,?)', (jid, '[]'))
                    else:
                        db.execute('INSERT INTO audio_matches(job_id,file_a,file_b,kind,similarity) VALUES(?,?,?,?,?)',
                                   (jid, 'a', 'b', 'similar', .9))

                observed = {}

                def replacement(engine, worker_jid, *args):
                    with engine._db() as db:
                        observed['primary'] = db.execute(
                            f'SELECT count(*) FROM {table} WHERE job_id=?', (worker_jid,)
                        ).fetchone()[0]
                        if kind == 'duplicates':
                            observed['groups'] = db.execute(
                                'SELECT count(*) FROM dup_groups WHERE job_id=?', (worker_jid,)
                            ).fetchone()[0]
                    engine._set(worker_jid, status='completed')

                with mock.patch.object(Engine, method, replacement):
                    self.engine.resume_interrupted_scan(jid)
                    self.wait(jid)
                self.assertEqual(observed['primary'], 0)
                if kind == 'duplicates':
                    self.assertEqual(observed['groups'], 0)

    def test_restart_from_beginning_replaces_stale_organizer_plan(self):
        path = self.source / 'fresh.txt'
        path.write_text('current', encoding='utf-8')
        jid = self.interrupted('organize', options=Config(), destination=True)
        with self.engine._db() as db:
            db.execute('''INSERT INTO plan(job_id,source,destination,size,mtime_ns,status,dest_key)
                          VALUES(?,?,?,?,?,?,?)''',
                       (jid, str(path), str(self.destination / 'wrong' / path.name), 999, 1, 'review', 'stale'))

        resumed = self.engine.resume_interrupted_scan(jid)
        done = self.wait(jid)
        listing = self.engine.list_plan(jid, 1, 10)

        self.assertEqual(resumed['id'], jid)
        self.assertEqual(done['status'], 'completed')
        self.assertEqual(listing['total'], 1)
        self.assertEqual(listing['items'][0]['source'], str(path.resolve()))
        self.assertEqual(listing['items'][0]['size'], len(b'current'))
        self.assertNotIn('/wrong/', listing['items'][0]['destination'])

    def test_new_engine_marks_live_scan_interrupted_and_can_resume_it(self):
        jid = self.engine._new_job('duplicates', self.source, None, {'keeper_policy': 'neutral-v2'})
        self.engine._set(jid, status='running', stage='scanning')
        restarted = Engine(self.base / 'state')
        self.assertEqual(restarted.get_job(jid)['status'], 'interrupted')
        with mock.patch.object(Engine, '_duplicates_worker', lambda engine, job, source: engine._set(job, status='completed')):
            resumed = restarted.resume_interrupted_scan(jid)
            restarted.wait_for_job(jid, timeout=10)
        self.assertEqual(resumed['id'], jid)
        self.assertEqual(restarted.get_job(jid)['status'], 'completed')

    def test_active_and_filesystem_mutating_jobs_cannot_be_resumed(self):
        for status in ('queued', 'running', 'paused', 'applying', 'quarantining', 'needs_recovery'):
            with self.subTest(status=status):
                jid = self.engine._new_job('organize', self.source, self.destination, Config())
                self.engine._set(jid, status=status)
                with self.assertRaisesRegex(ValidationError, 'interrupted'):
                    self.engine.resume_interrupted_scan(jid)
                self.assertEqual(self.engine.get_job(jid)['status'], status)

    def test_unknown_and_finished_jobs_cannot_be_resumed(self):
        with self.assertRaises(ValidationError):
            self.engine.resume_interrupted_scan('does-not-exist')
        jid = self.interrupted('audio')
        self.engine._set(jid, status='completed')
        with self.assertRaisesRegex(ValidationError, 'interrupted'):
            self.engine.resume_interrupted_scan(jid)

    def test_two_concurrent_resume_requests_start_exactly_one_worker(self):
        jid = self.interrupted('duplicates', options={'keeper_policy': 'neutral-v2'})
        release = threading.Event()
        entered = threading.Event()
        calls = []

        def blocked(engine, worker_jid, source):
            calls.append(worker_jid)
            entered.set()
            release.wait(10)
            engine._set(worker_jid, status='completed')

        outcomes = []
        barrier = threading.Barrier(3)

        def attempt():
            barrier.wait()
            try:
                outcomes.append(('ok', self.engine.resume_interrupted_scan(jid)['id']))
            except ValidationError as exc:
                outcomes.append(('error', str(exc)))

        with mock.patch.object(Engine, '_duplicates_worker', blocked):
            threads = [threading.Thread(target=attempt) for _ in range(2)]
            for thread in threads:
                thread.start()
            barrier.wait()
            self.assertTrue(entered.wait(5))
            for thread in threads:
                thread.join(5)
            release.set()
            self.wait(jid)

        self.assertEqual(calls, [jid])
        self.assertEqual(sum(result[0] == 'ok' for result in outcomes), 1, outcomes)
        self.assertEqual(sum(result[0] == 'error' for result in outcomes), 1, outcomes)

    def test_worker_failure_is_recorded_after_old_error_is_cleared(self):
        jid = self.interrupted('organize', options=Config(), destination=True)

        def broken_walk(*args, **kwargs):
            raise RuntimeError('resume read failed')

        with mock.patch.object(engine_module, '_safe_walk', broken_walk):
            self.engine.resume_interrupted_scan(jid)
            failed = self.wait(jid)
        self.assertEqual(failed['status'], 'failed')
        self.assertIn('resume read failed', failed['error'])
        self.assertNotIn('old crash detail', failed['error'])

    def test_interrupted_rule_preview_resumes_as_the_same_building_preview(self):
        (self.source / 'document.txt').write_text('preview', encoding='utf-8')
        options = Config({'orgDocs': 'bytype'})
        rid = 'rule-resume'
        jid = self.interrupted('organize', options=options, destination=True)
        rule = {'id': rid, 'source': str(self.source), 'destination': str(self.destination),
                'options': options, 'status': 'authorized'}
        pid = 'preview-resume'
        now = time.time()
        with self.engine._db() as db:
            db.execute('INSERT INTO rules(id,source,destination,options,status,created) VALUES(?,?,?,?,?,?)',
                       (rid, str(self.source), str(self.destination), json.dumps(options), 'authorized', now))
            db.execute('''INSERT INTO rule_previews(
                          preview_id,rule_id,job_id,rule_fingerprint,plan_fingerprint,operation_count,
                          total_bytes,review_count,summary,created,expires,status)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
                       (pid, rid, jid, self.engine._rule_fingerprint(rule), '', 0, 0, 0, '{}',
                        now, now + 1800, 'building'))

        returned = self.engine.resume_interrupted_scan(jid)
        done = self.wait(jid)
        preview = self.engine.get_preview(pid, 1, 10)['preview']
        self.assertEqual(returned['id'], jid)
        self.assertEqual(done['status'], 'completed')
        self.assertEqual(preview['id'], pid)
        self.assertEqual(preview['job_id'], jid)
        self.assertEqual(preview['status'], 'open')
        self.assertEqual(preview['operation_count'], 1)


if __name__ == '__main__':
    unittest.main()
