"""Rule-preview authorization invariants at the API boundary.

Each test uses a disposable state folder and disposable source files. The preview hold seam is set per
test (CLUSTRIVA_TEST_MODE + CLUSTRIVA_TEST_PREVIEW_DELAY) and restored afterwards.
"""
import contextlib
import json
import os
import shutil
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from src.core.engine import Engine, ValidationError


class RulePreviewApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='clustriva-rule-api-')
        self.base = Path(self.tmp.name)
        self.state = self.base / 'state'
        self.src = self.base / 'in'
        self.dst = self.base / 'out'
        self.other_src = self.base / 'in2'
        self.other_dst = self.base / 'out2'
        for folder in (self.src, self.dst, self.other_src, self.other_dst):
            folder.mkdir()
        for index in range(12):
            (self.src / f'f{index:02d}.txt').write_text(f'file {index}', encoding='utf-8')
        (self.other_src / 'other.txt').write_text('other rule file', encoding='utf-8')
        self.engine = Engine(self.state)
        self.rule = self._authorized_rule(self.src, self.dst)
        self.other_rule = self._authorized_rule(self.other_src, self.other_dst)
        self.env = mock.patch.dict(os.environ, {'CLUSTRIVA_TEST_MODE': '1'})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        for worker in list(self.engine.workers.values()):  # background apply/preview threads hold the database
            worker.join(timeout=60)
        self.tmp.cleanup()

    def _authorized_rule(self, source, destination):
        job = self.engine.scan_sync(source, destination, {})
        self.engine.authorize(job['id'], 'AUTHORIZE ' + job['id'])
        return self.engine.save_rule(job['id'], 'SAVE RULE ' + job['id'])['id']

    def _open_preview(self, rule):
        pid = self.engine.start_preview(rule)['preview']['id']
        self.engine.wait_for_preview(pid, timeout=60)
        view = self.engine.get_preview(pid)['preview']
        self.assertEqual(view['status'], 'open', view)
        return pid, view

    def _count_applied(self):
        with contextlib.closing(sqlite3.connect(self.engine.database)) as db:
            return db.execute("SELECT count(*) FROM jobs WHERE status IN ('applying','applied')").fetchone()[0]

    def test_wrong_confirmation_is_refused_and_nothing_runs(self):
        pid, view = self._open_preview(self.rule)
        before = self._count_applied()
        for wrong in ('RUN', 'run ' + self.rule + ' 12', f'RUN {self.rule} 11', ''):
            with self.assertRaises(ValidationError):
                self.engine.run_rule(self.rule, pid, wrong)
        self.assertEqual(self._count_applied(), before)
        self.assertEqual(self.engine.get_preview(pid)['preview']['status'], 'open')

    def test_preview_substitution_from_another_rule_is_refused(self):
        pid, view = self._open_preview(self.other_rule)
        with self.assertRaises(ValidationError):
            self.engine.run_rule(self.rule, pid, f'RUN {self.rule} {view["operation_count"]}')

    def test_a_consumed_preview_cannot_run_twice(self):
        pid, view = self._open_preview(self.rule)
        self.engine.run_rule(self.rule, pid, view['confirmation'])
        with self.assertRaises(ValidationError):
            self.engine.run_rule(self.rule, pid, view['confirmation'])
        self.assertEqual(self.engine.get_preview(pid)['preview']['status'], 'consumed')

    def test_expired_preview_is_refused_and_marked_expired(self):
        pid, view = self._open_preview(self.rule)
        with contextlib.closing(sqlite3.connect(self.engine.database)) as db:
            db.execute('UPDATE rule_previews SET expires=? WHERE preview_id=?', (time.time() - 5, pid))
            db.commit()
        with self.assertRaisesRegex(ValidationError, 'expired'):
            self.engine.run_rule(self.rule, pid, view['confirmation'])
        self.assertEqual(self.engine.get_preview(pid)['preview']['status'], 'expired')

    def test_changed_rule_configuration_invalidates_the_preview(self):
        pid, view = self._open_preview(self.rule)
        with contextlib.closing(sqlite3.connect(self.engine.database)) as db:
            options = json.loads(db.execute('SELECT options FROM rules WHERE id=?', (self.rule,)).fetchone()[0])
            options['changed_for_test'] = True
            db.execute('UPDATE rules SET options=? WHERE id=?', (json.dumps(options), self.rule))
            db.commit()
        with self.assertRaisesRegex(ValidationError, 'changed'):
            self.engine.run_rule(self.rule, pid, view['confirmation'])
        self.assertEqual(self.engine.get_preview(pid)['preview']['status'], 'invalidated')

    def test_revocation_during_building_invalidates_and_no_plan_becomes_open(self):
        os.environ['CLUSTRIVA_TEST_PREVIEW_DELAY'] = '2'
        try:
            pid = self.engine.start_preview(self.rule)['preview']['id']
            self.engine.revoke_rule(self.rule)
            self.engine.wait_for_preview(pid, timeout=60)
            self.assertEqual(self.engine.get_preview(pid)['preview']['status'], 'invalidated')
        finally:
            os.environ.pop('CLUSTRIVA_TEST_PREVIEW_DELAY', None)

    def test_cancel_while_building_is_final(self):
        os.environ['CLUSTRIVA_TEST_PREVIEW_DELAY'] = '5'
        try:
            pid = self.engine.start_preview(self.rule)['preview']['id']
            self.engine.cancel_preview(pid)
            self.engine.wait_for_preview(pid, timeout=60)
            self.assertEqual(self.engine.get_preview(pid)['preview']['status'], 'cancelled')
            with self.assertRaises(ValidationError):
                self.engine.run_rule(self.rule, pid, f'RUN {self.rule} 12')
        finally:
            os.environ.pop('CLUSTRIVA_TEST_PREVIEW_DELAY', None)

    def test_a_building_preview_cannot_be_run(self):
        os.environ['CLUSTRIVA_TEST_PREVIEW_DELAY'] = '5'
        try:
            pid = self.engine.start_preview(self.rule)['preview']['id']
            with self.assertRaises(ValidationError):
                self.engine.run_rule(self.rule, pid, f'RUN {self.rule} 12')
            self.engine.cancel_preview(pid)
            self.engine.wait_for_preview(pid, timeout=60)
        finally:
            os.environ.pop('CLUSTRIVA_TEST_PREVIEW_DELAY', None)

    def test_get_preview_is_read_only(self):
        pid, view = self._open_preview(self.rule)
        with contextlib.closing(sqlite3.connect(self.engine.database)) as db:
            before = db.execute('SELECT preview_id,status,expires FROM rule_previews ORDER BY preview_id').fetchall()
        for page in (1, 2):
            self.engine.get_preview(pid, page=page, limit=5)
        with contextlib.closing(sqlite3.connect(self.engine.database)) as db:
            after = db.execute('SELECT preview_id,status,expires FROM rule_previews ORDER BY preview_id').fetchall()
        self.assertEqual(before, after)
        self.assertEqual(sum(1 for _ in self.src.iterdir()), 12, 'source files must not move on read')


if __name__ == '__main__':
    unittest.main()
