"""Durable scheduled rule previews; schedules never execute a rule."""
from __future__ import annotations

import datetime as dt
import contextlib
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from src.core.engine import Engine, ValidationError
from src.core.schedules import ScheduleManager


def epoch(day=1, hour=9, minute=0):
    return dt.datetime(2026, 12, day, hour, minute, tzinfo=dt.timezone.utc).timestamp()


class FakeEngine:
    def __init__(self, state_dir: Path):
        self.state_dir = state_dir
        self.database = state_dir / 'engine.sqlite3'
        self.rules = {'rule-1': {'id': 'rule-1', 'status': 'authorized'},
                      'rule-2': {'id': 'rule-2', 'status': 'authorized'}}
        self.previews = []
        self.runs = []
        self.job_status = 'running'
        self.resumed = []
        self.finished = []
        with contextlib.closing(sqlite3.connect(self.database)) as db, db:
            db.execute('''CREATE TABLE rule_previews(preview_id TEXT PRIMARY KEY, rule_id TEXT,
                         job_id TEXT, status TEXT, created REAL)''')

    def get_rule(self, rule_id):
        try:
            return dict(self.rules[rule_id])
        except KeyError:
            raise ValidationError('Unknown rule')

    def start_preview(self, rule_id, preview_id=None):
        rule = self.get_rule(rule_id)
        if rule['status'] != 'authorized':
            raise ValidationError('Rule is revoked')
        preview = {'id': preview_id or f'preview-{len(self.previews) + 1}', 'rule_id': rule_id,
                   'status': 'building'}
        self.previews.append(preview)
        with contextlib.closing(sqlite3.connect(self.database)) as db, db:
            db.execute('INSERT INTO rule_previews VALUES(?,?,?,?,?)',
                       (preview['id'], rule_id, 'fake-job', 'building', dt.datetime.now().timestamp()))
        return {'preview': preview}

    def get_job(self, job_id):
        return {'id': job_id, 'status': self.job_status}

    def resume_interrupted_scan(self, job_id):
        self.resumed.append(job_id)
        self.job_status = 'queued'
        return self.get_job(job_id)

    def _summarize_plan(self, job_id):
        return {'plan_fingerprint': 'fake-plan', 'operation_count': 0, 'total_bytes': 0,
                'review_count': 0, 'destination_folders': {}, 'risk_conditions': []}

    def _finish_preview(self, preview_id, status, summary=None):
        self.finished.append((preview_id, status))
        with contextlib.closing(sqlite3.connect(self.database)) as db, db:
            db.execute('UPDATE rule_previews SET status=? WHERE preview_id=?', (status, preview_id))

    def run_rule(self, *args, **kwargs):
        self.runs.append((args, kwargs))
        raise AssertionError('a schedule must never execute a rule')


class ScheduleManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.state = Path(self.temp.name)
        self.engine = FakeEngine(self.state)
        self.now = epoch()
        self.manager = ScheduleManager(self.engine, clock=lambda: self.now, poll_seconds=.01,
                                       timezone=dt.timezone.utc)

    def tearDown(self):
        self.manager.stop()
        self.temp.cleanup()

    def test_schedule_database_requests_full_sync_durability(self):
        with contextlib.closing(self.manager._connect()) as db:
            synchronous = db.execute('PRAGMA synchronous').fetchone()[0]
            fullfsync = db.execute('PRAGMA fullfsync').fetchone()[0]
        self.assertEqual(synchronous, 2)  # SQLite FULL
        self.assertEqual(fullfsync, 1)

    def test_due_occurrence_creates_fresh_preview_only(self):
        saved = self.manager.save('rule-1', {'type': 'interval', 'seconds': 3600}, now=self.now)
        self.now = saved['next_run']
        events = self.manager.tick()
        self.assertEqual(events[0]['status'], 'preview_started')
        self.assertEqual(events[0]['preview_id'], self.manager._preview_id(saved['id'], saved['next_run']))
        self.assertEqual(len(self.engine.previews), 1)
        self.assertEqual(self.engine.runs, [])
        self.assertEqual(self.manager.list()[0]['last_preview_id'], events[0]['preview_id'])

    def test_restart_collapses_missed_backlog_to_one_fresh_preview(self):
        schedule = self.manager.save('rule-1', {'type': 'interval', 'seconds': 3600}, now=self.now)
        self.now += 3 * 3600 + 15
        restarted = ScheduleManager(self.engine, state_dir=self.state, clock=lambda: self.now,
                                    timezone=dt.timezone.utc)
        events = restarted.tick()
        current = restarted.list()[0]
        self.assertEqual(len(events), 1)
        self.assertEqual(len(self.engine.previews), 1)
        self.assertEqual(current['last_due'], schedule['next_run'])
        self.assertGreater(current['next_run'], self.now)

    def test_replayed_tick_and_restart_do_not_duplicate_preview(self):
        schedule = self.manager.save('rule-1', {'type': 'interval', 'seconds': 60}, now=self.now)
        self.now = schedule['next_run']
        self.manager.tick()
        self.manager.tick()
        ScheduleManager(self.engine, state_dir=self.state, clock=lambda: self.now,
                        timezone=dt.timezone.utc).tick()
        self.assertEqual(len(self.engine.previews), 1)

    def test_power_loss_before_preview_commit_retries_claimed_occurrence(self):
        real_start = self.engine.start_preview
        def power_loss(rule_id, preview_id=None):
            raise KeyboardInterrupt('before engine commit')
        self.engine.start_preview = power_loss
        schedule = self.manager.save('rule-1', {'type': 'interval', 'seconds': 60}, now=self.now)
        self.now = schedule['next_run']
        with self.assertRaises(KeyboardInterrupt):
            self.manager.tick()
        self.engine.start_preview = real_start
        events = ScheduleManager(self.engine, state_dir=self.state, clock=lambda: self.now,
                                 timezone=dt.timezone.utc).tick()
        self.assertEqual(events[0]['status'], 'preview_started')
        self.assertEqual(len(self.engine.previews), 1)

    def test_power_loss_after_preview_commit_reconciles_without_duplicate(self):
        real_start = self.engine.start_preview
        def committed_then_lost(rule_id, preview_id=None):
            real_start(rule_id, preview_id=preview_id)
            raise KeyboardInterrupt('after engine commit')
        self.engine.start_preview = committed_then_lost
        schedule = self.manager.save('rule-1', {'type': 'interval', 'seconds': 60}, now=self.now)
        schedule_preview_id = self.manager._preview_id(schedule['id'], schedule['next_run'])
        self.now = schedule['next_run']
        with self.assertRaises(KeyboardInterrupt):
            self.manager.tick()
        self.engine.start_preview = real_start
        self.engine.job_status = 'interrupted'
        events = ScheduleManager(self.engine, state_dir=self.state, clock=lambda: self.now,
                                 timezone=dt.timezone.utc).tick()
        self.assertEqual(events[0]['status'], 'preview_reconciled')
        self.assertEqual(events[0]['preview_id'], schedule_preview_id)
        self.assertEqual(len(self.engine.previews), 1)
        self.assertEqual(self.engine.resumed, ['fake-job'])

    def test_restart_audits_started_receipt_and_resumes_interrupted_preview(self):
        schedule = self.manager.save('rule-1', {'type': 'interval', 'seconds': 60}, now=self.now)
        self.manager.tick(now=schedule['next_run'])
        self.engine.job_status = 'interrupted'

        restarted = ScheduleManager(self.engine, state_dir=self.state, clock=lambda: self.now,
                                    timezone=dt.timezone.utc)
        events = restarted.tick(now=schedule['next_run'])

        self.assertEqual(events[0]['status'], 'preview_resumed')
        self.assertEqual(self.engine.resumed, ['fake-job'])
        self.assertEqual(len(self.engine.previews), 1)

    def test_restart_settles_building_preview_whose_scan_completed(self):
        schedule = self.manager.save('rule-1', {'type': 'interval', 'seconds': 60}, now=self.now)
        event = self.manager.tick(now=schedule['next_run'])[0]
        self.engine.job_status = 'completed'

        restarted = ScheduleManager(self.engine, state_dir=self.state, clock=lambda: self.now,
                                    timezone=dt.timezone.utc)
        events = restarted.tick(now=schedule['next_run'])

        self.assertEqual(events[0]['status'], 'preview_settled')
        self.assertEqual(self.engine.finished, [(event['preview_id'], 'open')])
        self.assertEqual(len(self.engine.previews), 1)

    def test_live_preview_worker_owns_summary_after_scan_marks_completed(self):
        class LiveWorker:
            def is_alive(self): return True

        schedule = self.manager.save('rule-1', {'type': 'interval', 'seconds': 60}, now=self.now)
        self.manager.tick(now=schedule['next_run'])
        self.engine.job_status = 'completed'
        self.engine.workers = {'fake-job': LiveWorker()}
        self.engine._summarize_plan = lambda job_id: (_ for _ in ()).throw(
            AssertionError('live worker must own summarization'))

        self.assertEqual(self.manager.tick(now=schedule['next_run']), [])
        self.assertEqual(self.engine.finished, [])

    def test_restart_settles_building_preview_after_failed_job(self):
        schedule = self.manager.save('rule-1', {'type': 'interval', 'seconds': 60}, now=self.now)
        event = self.manager.tick(now=schedule['next_run'])[0]
        self.engine.job_status = 'failed'
        recovered = self.manager.tick(now=schedule['next_run'])
        self.assertEqual(recovered[0]['status'], 'preview_settled')
        self.assertEqual(self.engine.finished, [(event['preview_id'], 'failed')])

    def test_restart_settles_building_preview_after_cancelled_job(self):
        schedule = self.manager.save('rule-1', {'type': 'interval', 'seconds': 60}, now=self.now)
        event = self.manager.tick(now=schedule['next_run'])[0]
        self.engine.job_status = 'cancelled'
        recovered = self.manager.tick(now=schedule['next_run'])
        self.assertEqual(recovered[0]['status'], 'preview_settled')
        self.assertEqual(self.engine.finished, [(event['preview_id'], 'cancelled')])

    def test_terminal_preview_receipt_is_settled_and_not_reaudited(self):
        schedule = self.manager.save('rule-1', {'type': 'interval', 'seconds': 60}, now=self.now)
        event = self.manager.tick(now=schedule['next_run'])[0]
        with contextlib.closing(sqlite3.connect(self.engine.database)) as db, db:
            db.execute("UPDATE rule_previews SET status='open' WHERE preview_id=?", (event['preview_id'],))
        self.assertEqual(self.manager.tick(now=schedule['next_run']), [])
        with contextlib.closing(sqlite3.connect(self.manager.database)) as db:
            status = db.execute('SELECT status FROM schedule_occurrences WHERE preview_id=?',
                                (event['preview_id'],)).fetchone()[0]
        self.assertEqual(status, 'settled')
        with contextlib.closing(sqlite3.connect(self.engine.database)) as db, db:
            db.execute('DROP TABLE rule_previews')
        self.assertEqual(self.manager.tick(now=schedule['next_run']), [])

    def test_permanent_resume_error_fails_building_preview_receipt(self):
        schedule = self.manager.save('rule-1', {'type': 'interval', 'seconds': 60}, now=self.now)
        event = self.manager.tick(now=schedule['next_run'])[0]
        self.engine.job_status = 'interrupted'
        self.engine.resume_interrupted_scan = lambda job_id: (_ for _ in ()).throw(
            ValidationError('Source must be an existing ordinary folder'))
        restarted = ScheduleManager(self.engine, state_dir=self.state, clock=lambda: self.now,
                                    timezone=dt.timezone.utc)
        failed = restarted.tick(now=schedule['next_run'])[0]
        self.assertEqual(failed['status'], 'failed')
        self.assertEqual(self.engine.finished, [(event['preview_id'], 'failed')])
        with contextlib.closing(sqlite3.connect(restarted.database)) as db:
            status = db.execute('SELECT status FROM schedule_occurrences WHERE preview_id=?',
                                (event['preview_id'],)).fetchone()[0]
        self.assertEqual(status, 'failed')

    def test_one_reconciliation_error_does_not_strand_later_claim(self):
        one = self.manager.save('rule-1', {'type': 'interval', 'seconds': 60}, now=self.now)
        two = self.manager.save('rule-2', {'type': 'interval', 'seconds': 60}, now=self.now)
        first, second = sorted((one, two), key=lambda item: item['id'])
        first_preview = self.manager._preview_id(first['id'], first['next_run'])
        self.engine.start_preview(first['rule_id'], preview_id=first_preview)
        self.engine.job_status = 'interrupted'
        self.engine.resume_interrupted_scan = lambda job_id: (_ for _ in ()).throw(
            ValidationError('Source must be an existing ordinary folder'))

        events = self.manager.tick(now=first['next_run'])

        self.assertEqual({event['schedule_id'] for event in events}, {first['id'], second['id']})
        self.assertIn('disabled', {event['status'] for event in events})
        self.assertIn(second['rule_id'], [preview['rule_id'] for preview in self.engine.previews])

    def test_rule_id_collision_is_not_failed_by_wrong_occurrence(self):
        schedule = self.manager.save('rule-1', {'type': 'interval', 'seconds': 60}, now=self.now)
        preview_id = self.manager._preview_id(schedule['id'], schedule['next_run'])
        self.engine.start_preview('rule-1', preview_id=preview_id)
        with contextlib.closing(sqlite3.connect(self.engine.database)) as db, db:
            db.execute("UPDATE rule_previews SET rule_id='rule-2' WHERE preview_id=?", (preview_id,))

        events = self.manager.tick(now=schedule['next_run'])

        self.assertEqual(events[0]['status'], 'disabled')
        self.assertEqual(self.engine.finished, [])
        with contextlib.closing(sqlite3.connect(self.engine.database)) as db:
            status = db.execute('SELECT status FROM rule_previews WHERE preview_id=?',
                                (preview_id,)).fetchone()[0]
        self.assertEqual(status, 'building')

    def test_unrelated_manual_preview_cannot_be_bound_to_occurrence(self):
        real_start = self.engine.start_preview
        schedule = self.manager.save('rule-1', {'type': 'interval', 'seconds': 60}, now=self.now)
        expected = self.manager._preview_id(schedule['id'], schedule['next_run'])

        def manual_then_scheduled(rule_id, preview_id=None):
            real_start(rule_id)  # unrelated preview created inside the former heuristic window
            return real_start(rule_id, preview_id=preview_id)

        self.engine.start_preview = manual_then_scheduled
        event = self.manager.tick(now=schedule['next_run'])[0]
        self.assertEqual(event['preview_id'], expected)
        self.assertEqual([preview['id'] for preview in self.engine.previews], ['preview-1', expected])
        self.assertEqual(self.manager.list()[0]['last_preview_id'], expected)

    def test_disabled_and_revoked_rules_never_create_previews(self):
        disabled = self.manager.save('rule-1', {'type': 'daily', 'at': '10:00'},
                                     enabled=False, now=self.now)
        self.assertIsNone(disabled['next_run'])
        self.now += 2 * 86400
        self.assertEqual(self.manager.tick(), [])
        revoked = self.manager.save('rule-1', {'type': 'interval', 'seconds': 60}, now=self.now)
        self.engine.rules['rule-1']['status'] = 'revoked'
        self.now = revoked['next_run']
        events = self.manager.tick()
        self.assertEqual(events[0]['status'], 'disabled')
        self.assertIn('revoked', events[0]['error'].lower())
        self.assertFalse(self.manager.list()[1]['enabled'])
        self.assertEqual(self.engine.previews, [])

    def test_disabling_schedule_cancels_interrupted_pending_occurrence(self):
        real_start = self.engine.start_preview
        self.engine.start_preview = lambda rule_id, preview_id=None: (_ for _ in ()).throw(KeyboardInterrupt())
        schedule = self.manager.save('rule-1', {'type': 'interval', 'seconds': 60}, now=self.now)
        self.now = schedule['next_run']
        with self.assertRaises(KeyboardInterrupt):
            self.manager.tick()
        self.engine.start_preview = real_start
        self.manager.save('rule-1', schedule['cadence'], enabled=False,
                          schedule_id=schedule['id'], now=self.now)
        restarted = ScheduleManager(self.engine, state_dir=self.state, clock=lambda: self.now,
                                    timezone=dt.timezone.utc)
        self.assertEqual(restarted.tick(), [])
        self.assertEqual(self.engine.previews, [])

    def test_invalid_cadences_and_unknown_rules_are_rejected(self):
        bad = [{}, {'type': 'interval', 'seconds': 0}, {'type': 'interval', 'seconds': True},
               {'type': 'daily', 'at': '25:00'},
               {'type': 'weekly', 'weekday': 7, 'at': '09:00'},
               {'type': 'monthly', 'at': '09:00'}]
        for cadence in bad:
            with self.subTest(cadence=cadence), self.assertRaises(ValidationError):
                self.manager.save('rule-1', cadence, now=self.now)
        with self.assertRaises(ValidationError):
            self.manager.save('missing', {'type': 'interval', 'seconds': 60}, now=self.now)

    def test_daily_and_weekly_compute_next_local_occurrence(self):
        self.manager.timezone = dt.timezone(dt.timedelta(hours=2))
        daily = self.manager.save('rule-1', {'type': 'daily', 'at': '11:30'}, now=self.now)
        weekly = self.manager.save('rule-1', {'type': 'weekly', 'weekday': 4, 'at': '10:15'}, now=self.now)
        self.assertEqual(daily['next_run'], epoch(hour=9, minute=30))
        self.assertEqual(weekly['next_run'], epoch(day=4, hour=8, minute=15))

    def test_same_rule_same_due_time_conflict_creates_one_preview(self):
        cadence = {'type': 'interval', 'seconds': 60}
        a = self.manager.save('rule-1', cadence, now=self.now)
        b = self.manager.save('rule-1', cadence, now=self.now)
        self.assertEqual(a['next_run'], b['next_run'])
        self.now = a['next_run']
        events = self.manager.tick()
        self.assertEqual(len(self.engine.previews), 1)
        self.assertEqual({event['status'] for event in events}, {'preview_started', 'conflict'})
        self.assertTrue(all(item['next_run'] > self.now for item in self.manager.list()))

    def test_two_managers_cannot_claim_same_occurrence(self):
        schedule = self.manager.save('rule-1', {'type': 'interval', 'seconds': 60}, now=self.now)
        self.now = schedule['next_run']
        other = ScheduleManager(self.engine, state_dir=self.state, clock=lambda: self.now,
                                timezone=dt.timezone.utc)
        barrier = threading.Barrier(2)
        results = []
        def tick(manager):
            barrier.wait()
            results.extend(manager.tick())
        threads = [threading.Thread(target=tick, args=(item,)) for item in (self.manager, other)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        self.assertEqual(len(self.engine.previews), 1)
        self.assertEqual(sum(event['status'] == 'preview_started' for event in results), 1)

    def test_disabling_second_claim_while_first_launch_waits_prevents_launch(self):
        first = self.manager.save('rule-1', {'type': 'interval', 'seconds': 60}, now=self.now)
        second = self.manager.save('rule-2', {'type': 'interval', 'seconds': 60}, now=self.now)
        ordered = sorted((first, second), key=lambda item: item['id'])
        blocked, cancelled = ordered
        entered, release = threading.Event(), threading.Event()
        real_start = self.engine.start_preview

        def held_start(rule_id, preview_id=None):
            if rule_id == blocked['rule_id']:
                entered.set()
                self.assertTrue(release.wait(5))
            return real_start(rule_id, preview_id=preview_id)

        self.engine.start_preview = held_start
        thread = threading.Thread(target=lambda: self.manager.tick(now=first['next_run']))
        thread.start()
        self.assertTrue(entered.wait(5))
        self.manager.save(cancelled['rule_id'], cancelled['cadence'], enabled=False,
                          schedule_id=cancelled['id'], now=cancelled['next_run'])
        release.set()
        thread.join(5)

        self.assertFalse(thread.is_alive())
        self.assertEqual([preview['rule_id'] for preview in self.engine.previews], [blocked['rule_id']])

    def test_rule_upsert_is_atomic_across_managers(self):
        other = ScheduleManager(self.engine, state_dir=self.state, clock=lambda: self.now,
                                timezone=dt.timezone.utc)
        barrier = threading.Barrier(2)
        returned = []

        def save(manager, at):
            barrier.wait()
            returned.append(manager.save('rule-1', {'type': 'daily', 'at': at},
                                         upsert_rule=True, now=self.now))

        threads = [threading.Thread(target=save, args=(self.manager, '09:30')),
                   threading.Thread(target=save, args=(other, '10:30'))]
        for thread in threads: thread.start()
        for thread in threads: thread.join()

        self.assertEqual(len(returned), 2)
        self.assertEqual(returned[0]['id'], returned[1]['id'])
        self.assertEqual(len(self.manager.list()), 1)

    def test_update_delete_and_background_lifecycle(self):
        original = self.manager.save('rule-1', {'type': 'daily', 'at': '10:00'}, now=self.now)
        self.now = original['next_run']
        self.manager.tick()
        history = self.manager.list()[0]
        updated = self.manager.save('rule-1', {'type': 'weekly', 'weekday': 0, 'at': '08:00'},
                                    enabled=False, schedule_id=original['id'], now=self.now)
        self.assertEqual(updated['id'], original['id'])
        self.assertFalse(updated['enabled'])
        self.assertEqual(updated['last_due'], history['last_due'])
        self.assertEqual(updated['last_preview_id'], history['last_preview_id'])
        with self.assertRaises(ValidationError):
            self.manager.save('rule-2', updated['cadence'], schedule_id=updated['id'], now=self.now)
        restarted = ScheduleManager(self.engine, state_dir=self.state, clock=lambda: self.now,
                                    timezone=dt.timezone.utc)
        self.assertEqual(restarted.list(), [updated])
        self.manager.start()
        self.manager.start()
        self.manager.stop()
        self.assertTrue(restarted.delete(updated['id']))
        with self.assertRaises(ValidationError): restarted.delete(updated['id'])


class RealEngineScheduleTests(unittest.TestCase):
    def test_preview_id_collision_rolls_back_job_and_preview_together(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            source, destination = base / 'incoming', base / 'organized'
            source.mkdir(); destination.mkdir()
            (source / 'report.pdf').write_bytes(b'x')
            engine = Engine(base / 'state')
            job = engine.scan_sync(source, destination, {})
            engine.authorize(job['id'], 'AUTHORIZE ' + job['id'])
            rule = engine.save_rule(job['id'], 'SAVE RULE ' + job['id'])
            preview_id = '0123456789ab'
            first = engine.start_preview(rule['id'], preview_id=preview_id)['preview']
            engine.wait_for_preview(first['id'], timeout=10)
            with engine._db() as db:
                before = db.execute('SELECT count(*) FROM jobs').fetchone()[0]

            with self.assertRaises(ValidationError):
                engine.start_preview(rule['id'], preview_id=preview_id)

            with engine._db() as db:
                after = db.execute('SELECT count(*) FROM jobs').fetchone()[0]
                previews = db.execute('SELECT count(*) FROM rule_previews WHERE preview_id=?',
                                      (preview_id,)).fetchone()[0]
            self.assertEqual(after, before)
            self.assertEqual(previews, 1)

    def test_real_engine_schedule_creates_preview_without_moving_file(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            source, destination = base / 'incoming', base / 'organized'
            source.mkdir(); destination.mkdir()
            original = source / 'report.pdf'
            original.write_bytes(b'keep in place until approval')
            engine = Engine(base / 'state')
            job = engine.scan_sync(source, destination, {'orgDocs': 'bytype'})
            engine.authorize(job['id'], 'AUTHORIZE ' + job['id'])
            rule = engine.save_rule(job['id'], 'SAVE RULE ' + job['id'])
            now = epoch()
            manager = ScheduleManager(engine, clock=lambda: now, timezone=dt.timezone.utc)
            schedule = manager.save(rule['id'], {'type': 'interval', 'seconds': 1}, now=now)

            event = manager.tick(now=schedule['next_run'])[0]
            preview = engine.wait_for_preview(event['preview_id'], timeout=10)['preview']

            self.assertEqual(event['status'], 'preview_started')
            self.assertEqual(preview['status'], 'open')
            self.assertTrue(original.exists())
            self.assertEqual(list(destination.rglob('*.pdf')), [])


if __name__ == '__main__':
    unittest.main()
