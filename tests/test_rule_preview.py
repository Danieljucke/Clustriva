"""Authorized-rule preview and preview-bound execution. Temporary folders only."""
import contextlib
import json
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from src.core.engine import Engine, ValidationError
from src.core.server import create_server


class RuleCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.src = self.base / 'incoming'
        self.dst = self.base / 'organized'
        self.src.mkdir()
        self.dst.mkdir()
        self.engine = Engine(self.base / 'state')

    def tearDown(self):
        self.tmp.cleanup()

    def file(self, name, data=b'x'):
        p = self.src / name
        p.write_bytes(data)
        return p

    def authorized_rule(self, options=None):
        job = self.engine.scan_sync(self.src, self.dst, options or {'orgDocs': 'bytype'})
        self.engine.authorize(job['id'], 'AUTHORIZE ' + job['id'])
        return self.engine.save_rule(job['id'], 'SAVE RULE ' + job['id'])

    def wait_for(self, job_id):
        return self.engine.wait_for_job(job_id, timeout=60)

    def db(self):
        return contextlib.closing(sqlite3.connect(self.engine.database))


class PreviewContentTests(RuleCase):
    def test_preview_describes_exactly_the_plan_that_runs(self):
        self.file('a.pdf', b'aaa')
        self.file('b.docx', b'bbbb')
        rule = self.authorized_rule()
        preview = self.engine.preview_rule(rule['id'])['preview']
        self.assertEqual(preview['operation_count'], 2)
        self.assertEqual(preview['total_bytes'], 7)
        self.assertEqual(preview['rule_id'], rule['id'])
        self.assertTrue(preview['plan_fingerprint'])
        self.assertTrue(preview['configuration_version'])
        listed = self.engine.rule_preview_page(preview['id'], 1, 50)
        self.assertEqual(sorted(Path(i['source']).name for i in listed['items']), ['a.pdf', 'b.docx'])
        run = self.engine.run_rule(rule['id'], preview['id'], f"RUN {rule['id']} 2")
        self.wait_for(run['id'])
        self.assertEqual(self.engine.get_job(run['id'])['status'], 'applied')
        moved = sorted(p.name for p in self.dst.rglob('*') if p.is_file())
        self.assertEqual(moved, ['a.pdf', 'b.docx'])
        self.assertEqual(list(self.src.iterdir()), [])

    def test_worker_start_failure_settles_preview_and_job(self):
        self.file('keep.pdf', b'stay')
        rule = self.authorized_rule()
        preview_id = '0123456789ab'
        with patch.object(threading.Thread, 'start', side_effect=RuntimeError('thread limit')):
            with self.assertRaisesRegex(RuntimeError, 'thread limit'):
                self.engine.start_preview(rule['id'], preview_id=preview_id)
        preview = self.engine.wait_for_preview(preview_id)['preview']
        self.assertEqual(preview['status'], 'failed')
        self.assertIn('thread limit', preview['error'])
        self.assertEqual(self.engine.get_job(preview['job_id'])['status'], 'failed')
        self.assertEqual((self.src / 'keep.pdf').read_bytes(), b'stay')

    def test_preview_pagination_is_bounded(self):
        for i in range(3):
            self.file(f'doc{i}.pdf')
        rule = self.authorized_rule()
        preview = self.engine.preview_rule(rule['id'])['preview']
        first = self.engine.rule_preview_page(preview['id'], 1, 2)
        second = self.engine.rule_preview_page(preview['id'], 2, 2)
        self.assertEqual(len(first['items']), 2)
        self.assertEqual(len(second['items']), 1)
        with self.assertRaises(ValidationError):
            self.engine.rule_preview_page(preview['id'], 1, 500)

    def test_preview_writes_nothing_to_the_filesystem_sources(self):
        p = self.file('keep.pdf', b'stay')
        rule = self.authorized_rule()
        self.engine.preview_rule(rule['id'])
        self.assertEqual(p.read_bytes(), b'stay')
        self.assertEqual(list(self.dst.rglob('*')), [])


class ConfirmationBindingTests(RuleCase):
    def setUp(self):
        super().setUp()
        self.file('a.pdf')
        self.rule = self.authorized_rule()
        self.preview = self.engine.preview_rule(self.rule['id'])['preview']

    def test_rule_preview_cannot_be_applied_through_normal_organizer(self):
        job_id = self.preview['job_id']
        self.assertTrue(self.engine.get_job(job_id)['rule_preview'])
        self.engine.revoke_rule(self.rule['id'])
        with self.assertRaises(ValidationError):
            self.engine.authorize(job_id, 'AUTHORIZE ' + job_id)
        self.engine._set(job_id, authorized=1)
        with self.assertRaises(ValidationError):
            self.engine.apply_plan(job_id, 'APPLY ' + job_id)
        self.assertTrue((self.src / 'a.pdf').exists())

    def test_wrong_confirmations_are_rejected_and_do_not_consume_the_preview(self):
        rid, pid = self.rule['id'], self.preview['id']
        for bad in [f'RUN {rid}', f'RUN {rid} 3', f'RUN {rid} 0', 'RUN other 1', 'WRONG', f'run {rid} 1']:
            with self.subTest(confirmation=bad), self.assertRaises(ValidationError):
                self.engine.run_rule(rid, pid, bad)
        self.assertTrue((self.src / 'a.pdf').exists())
        run = self.engine.run_rule(rid, pid, f'RUN {rid} 1')  # still usable
        self.assertEqual(self.wait_for(run['id'])['status'], 'applied')

    def test_old_form_without_preview_is_refused(self):
        with self.assertRaises(ValidationError):
            self.engine.run_rule(self.rule['id'], '', f"RUN {self.rule['id']}")
        self.assertTrue((self.src / 'a.pdf').exists())

    def test_preview_cannot_be_reused_after_execution(self):
        rid, pid = self.rule['id'], self.preview['id']
        run = self.engine.run_rule(rid, pid, f'RUN {rid} 1')
        self.wait_for(run['id'])
        with self.assertRaises(ValidationError):
            self.engine.run_rule(rid, pid, f'RUN {rid} 1')

    def test_expired_preview_is_rejected(self):
        with self.db() as db:
            db.execute('UPDATE rule_previews SET expires=0 WHERE preview_id=?', (self.preview['id'],))
            db.commit()
        with self.assertRaises(ValidationError):
            self.engine.run_rule(self.rule['id'], self.preview['id'], f"RUN {self.rule['id']} 1")
        self.assertTrue((self.src / 'a.pdf').exists())

    def test_revoked_rule_is_rejected(self):
        self.engine.revoke_rule(self.rule['id'])
        with self.assertRaises(ValidationError):
            self.engine.run_rule(self.rule['id'], self.preview['id'], f"RUN {self.rule['id']} 1")
        self.assertTrue((self.src / 'a.pdf').exists())

    def test_preview_of_one_rule_cannot_run_another_rule(self):
        self.file('b.pdf')
        other_job = self.engine.scan_sync(self.src, self.base / 'elsewhere', {'orgDocs': 'flat'})
        self.engine.authorize(other_job['id'], 'AUTHORIZE ' + other_job['id'])
        other = self.engine.save_rule(other_job['id'], 'SAVE RULE ' + other_job['id'])
        with self.assertRaises(ValidationError):
            self.engine.run_rule(other['id'], self.preview['id'], f"RUN {other['id']} 1")
        self.assertTrue((self.src / 'a.pdf').exists())


class PlanChangeTests(RuleCase):
    def test_changed_plan_cannot_execute_under_an_old_preview(self):
        self.file('a.pdf')
        rule = self.authorized_rule()
        preview = self.engine.preview_rule(rule['id'])['preview']
        with self.db() as db:  # the stored plan no longer matches what was reviewed
            db.execute("UPDATE plan SET destination=? WHERE job_id=?", (str(self.dst / 'Elsewhere' / 'a.pdf'), preview['job_id']))
            db.commit()
        with self.assertRaises(ValidationError):
            self.engine.run_rule(rule['id'], preview['id'], f"RUN {rule['id']} 1")
        self.assertTrue((self.src / 'a.pdf').exists())
        self.assertFalse((self.dst / 'Elsewhere').exists())

    def test_file_added_after_preview_is_not_moved(self):
        self.file('a.pdf')
        rule = self.authorized_rule()
        preview = self.engine.preview_rule(rule['id'])['preview']
        late = self.file('late.pdf', b'arrived later')
        run = self.engine.run_rule(rule['id'], preview['id'], f"RUN {rule['id']} 1")
        self.wait_for(run['id'])
        self.assertTrue(late.exists())
        self.assertEqual(late.read_bytes(), b'arrived later')
        self.assertEqual(len([p for p in self.dst.rglob('*') if p.is_file()]), 1)

    def test_rule_modified_after_preview_is_rejected(self):
        self.file('a.pdf')
        rule = self.authorized_rule()
        preview = self.engine.preview_rule(rule['id'])['preview']
        with self.db() as db:
            options = json.loads(db.execute('SELECT options FROM rules WHERE id=?', (rule['id'],)).fetchone()[0])
            options['orgDocs'] = 'flat'
            db.execute('UPDATE rules SET options=? WHERE id=?', (json.dumps(options), rule['id']))
            db.commit()
        with self.assertRaises(ValidationError):
            self.engine.run_rule(rule['id'], preview['id'], f"RUN {rule['id']} 1")
        self.assertTrue((self.src / 'a.pdf').exists())

    def test_changed_destination_scope_is_rejected(self):
        self.file('a.pdf')
        rule = self.authorized_rule()
        preview = self.engine.preview_rule(rule['id'])['preview']
        with self.db() as db:
            db.execute('UPDATE rules SET destination=? WHERE id=?', (str(self.base / 'other'), rule['id']))
            db.commit()
        with self.assertRaises(ValidationError):
            self.engine.run_rule(rule['id'], preview['id'], f"RUN {rule['id']} 1")
        self.assertTrue((self.src / 'a.pdf').exists())

    def test_plan_row_escaping_authorized_destination_is_never_applied(self):
        self.file('a.pdf')
        rule = self.authorized_rule()
        preview = self.engine.preview_rule(rule['id'])['preview']
        outside = self.base / 'outside' / 'a.pdf'
        with self.db() as db:
            db.execute('UPDATE plan SET destination=? WHERE job_id=?', (str(outside), preview['job_id']))
            db.commit()
        with self.assertRaises(ValidationError):
            self.engine.run_rule(rule['id'], preview['id'], f"RUN {rule['id']} 1")
        self.assertFalse(outside.exists())


class RuleRecoveryTests(RuleCase):
    def test_rule_execution_uses_the_journal(self):
        self.file('a.pdf', b'journaled')
        rule = self.authorized_rule()
        preview = self.engine.preview_rule(rule['id'])['preview']
        run = self.engine.run_rule(rule['id'], preview['id'], f"RUN {rule['id']} 1")
        self.wait_for(run['id'])
        with self.db() as db:
            rows = db.execute("SELECT kind,phase,rule_id FROM journal WHERE job_id=?", (run['id'],)).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], 'organize')
        self.assertEqual(rows[0][1], 'completed')
        self.assertEqual(rows[0][2], rule['id'])


class RuleApiTests(RuleCase):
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
        try:
            with urlopen(Request(self.base_url + route, data=data, headers=headers, method=method), timeout=30) as res:
                return res.status, json.loads(res.read().decode('utf-8'))
        except HTTPError as exc:
            return exc.code, json.loads(exc.read().decode('utf-8', 'replace') or '{}')

    def test_preview_and_run_endpoints_enforce_token_and_confirmation(self):
        self.file('a.pdf')
        rule = self.authorized_rule()
        status, _ = self.call('POST', '/api/rule/preview', {'rule': rule['id']}, token=False)
        self.assertEqual(status, 403)
        status, body = self.call('POST', '/api/rule/preview', {'rule': rule['id']})
        self.assertEqual(status, 200)
        pid = body['preview']['id']
        status, body = self.call('GET', f'/api/rule/preview?preview={pid}&page=1&limit=10')
        self.assertEqual(status, 200)
        self.assertEqual(len(body['items']), 1)
        status, _ = self.call('POST', '/api/rule/run', {'rule': rule['id'], 'confirmation': f"RUN {rule['id']}"})
        self.assertEqual(status, 400)
        status, _ = self.call('POST', '/api/rule/run', {'rule': rule['id'], 'preview': pid,
                                                        'confirmation': f"RUN {rule['id']} 9"})
        self.assertEqual(status, 400)
        self.assertTrue((self.src / 'a.pdf').exists())
        status, body = self.call('POST', '/api/rule/run', {'rule': rule['id'], 'preview': pid,
                                                           'confirmation': f"RUN {rule['id']} 1"})
        self.assertEqual(status, 200)
        self.wait_for(body['job']['id'])
        self.assertFalse((self.src / 'a.pdf').exists())


if __name__ == '__main__':
    unittest.main()
