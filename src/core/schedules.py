"""Durable schedules that create rule previews, never execute rule plans.

Wall-clock cadences are evaluated in the manager's local timezone.  A missed backlog is collapsed to its oldest due
occurrence; the following occurrence is advanced beyond ``now``.  Each due
occurrence is claimed in SQLite before calling the engine, and an interrupted
claim is reconciled with the engine's durable preview table on restart.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from .engine import ValidationError


class ScheduleManager:
    """Persist and service schedules for already-authorized rules.

    ``tick`` only calls ``engine.start_preview``.  Approval and execution remain
    exclusively in the engine's existing preview-bound ``run_rule`` API.
    """

    def __init__(self, engine, state_dir: Path | None = None,
                 clock: Callable[[], float] = time.time, poll_seconds: float = 30,
                 timezone: dt.tzinfo | None = None):
        self.engine = engine
        self.state_dir = Path(state_dir or engine.state_dir).expanduser().resolve()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.database = self.state_dir / 'schedules.sqlite3'
        self.clock = clock
        # ``None`` deliberately means the operating system's dynamic local
        # timezone; datetime.timestamp then observes DST rules. Tests may inject
        # a concrete tzinfo for deterministic wall-clock calculations.
        self.timezone = timezone
        self.poll_seconds = max(.01, float(poll_seconds))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._thread_lock = threading.Lock()
        self._init_db()
        # A process that opens the manager owns recovery of work left between
        # the durable claim and recording engine.start_preview's return value.
        with self._db() as db:
            db.execute("UPDATE schedule_occurrences SET status='claimed' WHERE status IN ('processing','launching')")

    def _connect(self):
        db = sqlite3.connect(self.database, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA busy_timeout=30000')
        db.execute('PRAGMA synchronous=FULL')
        db.execute('PRAGMA fullfsync=ON')
        return db

    def _db(self):
        class Transaction:
            def __init__(inner, manager): inner.manager = manager
            def __enter__(inner):
                inner.db = inner.manager._connect()
                inner.db.__enter__()
                return inner.db
            def __exit__(inner, typ, value, trace):
                try: return inner.db.__exit__(typ, value, trace)
                finally: inner.db.close()
        return Transaction(self)

    def _init_db(self):
        with self._db() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('''
              CREATE TABLE IF NOT EXISTS schedules(
                id TEXT PRIMARY KEY,
                rule_id TEXT NOT NULL,
                cadence TEXT NOT NULL,
                enabled INTEGER NOT NULL,
                next_run REAL,
                last_due REAL,
                last_preview_id TEXT,
                last_error TEXT,
                created REAL NOT NULL,
                updated REAL NOT NULL
              );
              CREATE INDEX IF NOT EXISTS schedules_due ON schedules(enabled,next_run);
              CREATE TABLE IF NOT EXISTS schedule_occurrences(
                schedule_id TEXT NOT NULL,
                due_at REAL NOT NULL,
                rule_id TEXT NOT NULL,
                status TEXT NOT NULL,
                claimed_at REAL NOT NULL,
                preview_id TEXT,
                error TEXT,
                PRIMARY KEY(schedule_id,due_at),
                UNIQUE(rule_id,due_at)
              );
              CREATE INDEX IF NOT EXISTS schedule_occurrence_status ON schedule_occurrences(status,due_at);
            ''')

    @staticmethod
    def _validate_cadence(cadence: Any) -> dict:
        if not isinstance(cadence, dict):
            raise ValidationError('Invalid schedule cadence')
        kind = cadence.get('type')
        if kind == 'interval':
            seconds = cadence.get('seconds')
            if type(seconds) is not int or seconds < 1 or seconds > 366 * 86400:
                raise ValidationError('Interval seconds must be between 1 and 31622400')
            if set(cadence) != {'type', 'seconds'}:
                raise ValidationError('Unknown interval cadence field')
            return {'type': 'interval', 'seconds': seconds}
        if kind not in ('daily', 'weekly'):
            raise ValidationError('Cadence type must be interval, daily, or weekly')
        expected = {'type', 'at'} if kind == 'daily' else {'type', 'weekday', 'at'}
        if set(cadence) != expected:
            raise ValidationError(f'Invalid {kind} cadence fields')
        raw = cadence.get('at')
        try:
            if not isinstance(raw, str) or len(raw) != 5 or raw[2] != ':': raise ValueError
            hour, minute = (int(part) for part in raw.split(':'))
            if not 0 <= hour <= 23 or not 0 <= minute <= 59: raise ValueError
        except (TypeError, ValueError):
            raise ValidationError('Schedule time must be HH:MM')
        clean = {'type': kind, 'at': f'{hour:02d}:{minute:02d}'}
        if kind == 'weekly':
            weekday = cadence.get('weekday')
            if type(weekday) is not int or not 0 <= weekday <= 6:
                raise ValidationError('Weekday must be between 0 (Monday) and 6 (Sunday)')
            clean['weekday'] = weekday
        return clean

    def _next_run(self, cadence: dict, after: float) -> float:
        """First cadence occurrence strictly after ``after`` in local wall time."""
        if cadence['type'] == 'interval':
            return after + cadence['seconds']
        current = dt.datetime.fromtimestamp(after, tz=self.timezone)
        hour, minute = (int(part) for part in cadence['at'].split(':'))
        candidate = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if cadence['type'] == 'daily':
            if candidate.timestamp() <= after: candidate += dt.timedelta(days=1)
            return candidate.timestamp()
        candidate += dt.timedelta(days=(cadence['weekday'] - candidate.weekday()) % 7)
        if candidate.timestamp() <= after: candidate += dt.timedelta(days=7)
        return candidate.timestamp()

    def _advance_past(self, cadence: dict, due_at: float, now: float) -> float:
        if cadence['type'] == 'interval':
            seconds = cadence['seconds']
            return due_at + (int((now - due_at) // seconds) + 1) * seconds
        candidate = due_at
        while candidate <= now:
            candidate = self._next_run(cadence, candidate)
        return candidate

    @staticmethod
    def _view(row) -> dict:
        return {'id': row['id'], 'rule_id': row['rule_id'],
                'cadence': json.loads(row['cadence']), 'enabled': bool(row['enabled']),
                'next_run': row['next_run'], 'last_due': row['last_due'],
                'last_preview_id': row['last_preview_id'], 'last_error': row['last_error'],
                'created': row['created'], 'updated': row['updated']}

    def list(self) -> list[dict]:
        with self._db() as db:
            rows = db.execute('SELECT * FROM schedules ORDER BY created,id').fetchall()
        return [self._view(row) for row in rows]

    def save(self, rule_id: str, cadence: dict | None, enabled: bool | None = None,
             schedule_id: str | None = None, now: float | None = None,
             upsert_rule: bool = False) -> dict:
        if enabled is not None and type(enabled) is not bool:
            raise ValidationError('Schedule enabled must be boolean')
        if type(upsert_rule) is not bool: raise ValidationError('Schedule upsert_rule must be boolean')
        if cadence is not None: cadence = self._validate_cadence(cadence)
        rule = self.engine.get_rule(rule_id)
        if rule.get('status') != 'authorized': raise ValidationError('Rule is revoked')
        current = float(self.clock() if now is None else now)
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            sid = schedule_id
            if sid is None and upsert_rule:
                matched = db.execute('SELECT id FROM schedules WHERE rule_id=? ORDER BY created,id LIMIT 1',
                                     (rule_id,)).fetchone()
                if matched is not None: sid = matched['id']
            sid = sid or uuid.uuid4().hex[:12]
            existing = db.execute('SELECT created,rule_id,cadence,enabled FROM schedules WHERE id=?', (sid,)).fetchone()
            if schedule_id is not None and existing is None: raise ValidationError('Unknown schedule')
            if existing is not None and existing['rule_id'] != rule_id:
                raise ValidationError('A schedule cannot be changed to a different rule')
            if cadence is None:
                if existing is None: raise ValidationError('Schedule cadence is required')
                cadence = json.loads(existing['cadence'])
            if enabled is None:
                enabled = bool(existing['enabled']) if existing is not None else True
            next_run = self._next_run(cadence, current) if enabled else None
            created = existing['created'] if existing else current
            db.execute('''INSERT INTO schedules(id,rule_id,cadence,enabled,next_run,last_due,
                         last_preview_id,last_error,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?)
                         ON CONFLICT(id) DO UPDATE SET rule_id=excluded.rule_id,
                         cadence=excluded.cadence,enabled=excluded.enabled,next_run=excluded.next_run,
                         last_error=NULL,updated=excluded.updated''',
                       (sid, rule_id, json.dumps(cadence, sort_keys=True), int(enabled), next_run,
                        None, None, None, created, current))
            if not enabled:
                db.execute("UPDATE schedule_occurrences SET status='cancelled',error='Schedule disabled' "
                           "WHERE schedule_id=? AND status IN ('claimed','processing')", (sid,))
            return self._view(db.execute('SELECT * FROM schedules WHERE id=?', (sid,)).fetchone())

    def delete(self, schedule_id: str) -> bool:
        with self._db() as db:
            exists = db.execute('SELECT 1 FROM schedules WHERE id=?', (schedule_id,)).fetchone()
            if exists is None: raise ValidationError('Unknown schedule')
            db.execute("UPDATE schedule_occurrences SET status='cancelled',error='Schedule deleted' "
                       "WHERE schedule_id=? AND status IN ('claimed','processing')", (schedule_id,))
            found = db.execute('DELETE FROM schedules WHERE id=?', (schedule_id,)).rowcount
        return bool(found)

    @staticmethod
    def _preview_id(schedule_id: str, due_at: float) -> str:
        identity = f'clustriva-schedule\0{schedule_id}\0{due_at:.6f}'
        return hashlib.sha256(identity.encode('utf-8')).hexdigest()[:12]

    def _claim_due(self, now: float) -> list[dict]:
        events = []
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            rows = db.execute('''SELECT * FROM schedules
                                 WHERE enabled=1 AND next_run IS NOT NULL AND next_run<=?
                                 ORDER BY next_run,created,id''', (now,)).fetchall()
            for row in rows:
                due = row['next_run']; cadence = json.loads(row['cadence'])
                next_run = self._advance_past(cadence, due, now)
                preview_id = self._preview_id(row['id'], due)
                try:
                    db.execute('''INSERT INTO schedule_occurrences
                                  (schedule_id,due_at,rule_id,status,claimed_at,preview_id)
                                  VALUES(?,?,?,'claimed',?,?)''',
                               (row['id'], due, row['rule_id'], now, preview_id))
                    error = None
                except sqlite3.IntegrityError:
                    error = 'Another schedule already claimed this rule occurrence'
                    events.append({'schedule_id': row['id'], 'rule_id': row['rule_id'],
                                   'due_at': due, 'status': 'conflict', 'error': error})
                db.execute('''UPDATE schedules SET next_run=?,last_due=?,last_error=?,updated=?
                              WHERE id=?''', (next_run, due, error, now, row['id']))
        return events

    def _take_claim(self) -> dict | None:
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('''SELECT o.* FROM schedule_occurrences o JOIN schedules s ON s.id=o.schedule_id
                                 WHERE o.status='claimed' AND s.enabled=1 AND s.rule_id=o.rule_id
                                 ORDER BY o.due_at,o.schedule_id LIMIT 1''').fetchone()
            if row is None: return None
            taken = db.execute("UPDATE schedule_occurrences SET status='processing' WHERE schedule_id=? AND due_at=? AND status='claimed'",
                               (row['schedule_id'], row['due_at'])).rowcount
        return dict(row) if taken else None

    def _recover_preview(self, occurrence: dict) -> tuple[str | None, str | None]:
        database = getattr(self.engine, 'database', None)
        if not database or not Path(database).exists(): return None, None
        try:
            db = sqlite3.connect(database)
            db.row_factory = sqlite3.Row
            try:
                row = db.execute('''SELECT preview_id,rule_id,job_id,status FROM rule_previews
                                    WHERE preview_id=?''', (occurrence['preview_id'],)).fetchone()
            finally:
                db.close()
            if row is None: return None, None
            if row['rule_id'] != occurrence['rule_id']:
                raise ValidationError('Scheduled preview id belongs to a different rule')
            if row['status'] == 'building':
                job = self.engine.get_job(row['job_id'])
                if job['status'] == 'interrupted':
                    self.engine.resume_interrupted_scan(row['job_id'])
                    return row['preview_id'], 'preview_resumed'
                if job['status'] == 'completed':
                    worker = getattr(self.engine, 'workers', {}).get(row['job_id'])
                    if worker is not None and worker.is_alive():
                        return row['preview_id'], None
                    summary = self.engine._summarize_plan(row['job_id'])
                    if summary is None: raise ValidationError('Completed preview summary is unavailable')
                    self.engine._finish_preview(row['preview_id'], 'open', summary)
                    return row['preview_id'], 'preview_settled'
                if job['status'] == 'failed':
                    self.engine._finish_preview(row['preview_id'], 'failed',
                                                {'error': str(job.get('error') or 'Preview scan failed')})
                    return row['preview_id'], 'preview_settled'
                if job['status'] == 'cancelled':
                    self.engine._finish_preview(row['preview_id'], 'cancelled')
                    return row['preview_id'], 'preview_settled'
                return row['preview_id'], None
            return row['preview_id'], 'preview_terminal'
        except sqlite3.Error:
            return None, None

    def _finish(self, occurrence: dict, status: str, now: float,
                preview_id: str | None = None, error: str | None = None,
                disable: bool = False, expected: str = 'processing', db=None,
                touch_schedule: bool = True):
        def write(target):
            changed = target.execute('''UPDATE schedule_occurrences SET status=?,preview_id=?,error=?
                                        WHERE schedule_id=? AND due_at=? AND status=?''',
                                     (status, preview_id, error, occurrence['schedule_id'],
                                      occurrence['due_at'], expected)).rowcount
            if not changed: return False
            if touch_schedule:
                target.execute('''UPDATE schedules SET enabled=CASE WHEN ? THEN 0 ELSE enabled END,
                                  next_run=CASE WHEN ? THEN NULL ELSE next_run END,
                                  last_preview_id=coalesce(?,last_preview_id),last_error=?,updated=? WHERE id=?''',
                               (int(disable), int(disable), preview_id, error, now,
                                occurrence['schedule_id']))
            return True
        if db is not None: return write(db)
        with self._db() as owned:
            return write(owned)

    def _process(self, occurrence: dict, now: float) -> dict:
        base = {'schedule_id': occurrence['schedule_id'], 'rule_id': occurrence['rule_id'],
                'due_at': occurrence['due_at']}
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            live = db.execute('''SELECT o.status,s.enabled,s.rule_id AS scheduled_rule
                                 FROM schedule_occurrences o LEFT JOIN schedules s ON s.id=o.schedule_id
                                 WHERE o.schedule_id=? AND o.due_at=?''',
                              (occurrence['schedule_id'], occurrence['due_at'])).fetchone()
            if live is None or live['status'] != 'processing' or not live['enabled'] or live['scheduled_rule'] != occurrence['rule_id']:
                return {**base, 'status': 'cancelled'}
            launched = db.execute("UPDATE schedule_occurrences SET status='launching' WHERE schedule_id=? AND due_at=? AND status='processing'",
                                  (occurrence['schedule_id'], occurrence['due_at'])).rowcount
            if not launched: return {**base, 'status': 'cancelled'}
        try:
            reconciled, recovery = self._recover_preview(occurrence)
            if reconciled:
                receipt_status = 'settled' if recovery in ('preview_terminal', 'preview_settled') else 'preview_started'
                self._finish(occurrence, receipt_status, now, preview_id=reconciled,
                             expected='launching')
                return {**base, 'status': 'preview_reconciled', 'preview_id': reconciled}
            rule = self.engine.get_rule(occurrence['rule_id'])
            if rule.get('status') != 'authorized': raise ValidationError('Rule is revoked')
            preview = self.engine.start_preview(occurrence['rule_id'],
                                                preview_id=occurrence['preview_id'])['preview']
            preview_id = preview['id']
        except ValidationError as exc:
            error = str(exc)
            self._fail_building_preview(occurrence, error)
            self._finish(occurrence, 'disabled', now, error=error, disable=True, expected='launching')
            return {**base, 'status': 'disabled', 'error': error}
        except Exception as exc:
            error = f'{type(exc).__name__}: {str(exc)[:400]}'
            self._fail_building_preview(occurrence, error)
            self._finish(occurrence, 'failed', now, error=error, expected='launching')
            return {**base, 'status': 'failed', 'error': error}
        self._finish(occurrence, 'preview_started', now, preview_id=preview_id, expected='launching')
        return {**base, 'status': 'preview_started', 'preview_id': preview_id}

    def _fail_building_preview(self, occurrence: dict, error: str):
        database = getattr(self.engine, 'database', None)
        if not database or not Path(database).exists(): return
        try:
            db = sqlite3.connect(database)
            try:
                row = db.execute('''SELECT status FROM rule_previews
                                    WHERE preview_id=? AND rule_id=?''',
                                 (occurrence['preview_id'], occurrence['rule_id'])).fetchone()
            finally:
                db.close()
            if row is not None and row[0] == 'building':
                self.engine._finish_preview(occurrence['preview_id'], 'failed', {'error': error})
        except Exception:
            return  # failure reporting must never strand other claimed occurrences

    def _audit_started(self, now: float) -> list[dict]:
        with self._db() as db:
            rows = [dict(row) for row in db.execute(
                "SELECT * FROM schedule_occurrences WHERE status='preview_started' ORDER BY due_at,schedule_id")]
        events = []
        for occurrence in rows:
            base = {'schedule_id': occurrence['schedule_id'], 'rule_id': occurrence['rule_id'],
                    'due_at': occurrence['due_at'], 'preview_id': occurrence['preview_id']}
            try:
                preview_id, action = self._recover_preview(occurrence)
                if action == 'preview_terminal':
                    self._finish(occurrence, 'settled', now, preview_id=preview_id,
                                 expected='preview_started', touch_schedule=False)
                elif preview_id and action:
                    receipt_status = 'settled' if action == 'preview_settled' else 'preview_started'
                    self._finish(occurrence, receipt_status, now, preview_id=preview_id,
                                 expected='preview_started', touch_schedule=False)
                    events.append({**base, 'status': action})
            except Exception as exc:
                error = f'{type(exc).__name__}: {str(exc)[:400]}'
                self._fail_building_preview(occurrence, error)
                self._finish(occurrence, 'failed', now, preview_id=occurrence['preview_id'],
                             error=error, expected='preview_started', touch_schedule=False)
                events.append({**base, 'status': 'failed', 'error': error})
        return events

    def tick(self, now: float | None = None) -> list[dict]:
        current = float(self.clock() if now is None else now)
        events = self._claim_due(current)
        events.extend(self._audit_started(current))
        while True:
            occurrence = self._take_claim()
            if occurrence is None: break
            events.append(self._process(occurrence, current))
        return events

    def _run(self):
        while not self._stop.is_set():
            try: self.tick()
            except Exception: pass  # one failed tick must not terminate future scheduling
            self._stop.wait(self.poll_seconds)

    def start(self):
        with self._thread_lock:
            if self._thread is not None and self._thread.is_alive(): return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name='clustriva-schedules', daemon=True)
            self._thread.start()

    def stop(self):
        with self._thread_lock:
            thread = self._thread
            self._stop.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=max(1, self.poll_seconds + .1))
        with self._thread_lock:
            if self._thread is thread: self._thread = None
