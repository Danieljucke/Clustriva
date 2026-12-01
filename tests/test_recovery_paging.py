"""Recovery status is paginated and verifies only the rows it returns."""
import contextlib
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from src.core import transfer
from src.core.engine import Engine


class RecoveryPagingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.engine = Engine(self.base / 'state')
        self.job = 'bigjob'
        self._seed_job(rows=400)

    def tearDown(self):
        self.tmp.cleanup()

    def _seed_job(self, rows):
        # Synthetic journal rows with real (absent) paths: the cost under test is classification.
        now = time.time()
        with contextlib.closing(sqlite3.connect(self.engine.database)) as db:
            db.execute("INSERT INTO jobs(id,kind,status,source,destination,options,authorized,created) VALUES(?, 'organize','needs_recovery',?,?,'{}',1,?)",
                       (self.job, str(self.base / 'in'), str(self.base / 'out'), now))
            for i in range(rows):
                db.execute("INSERT INTO journal(op_id,job_id,kind,phase,source,destination,size,digest,src_identity,attempt,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                           (f'op{i:05d}', self.job, 'organize', 'prepared', str(self.base / 'in' / f'f{i}.pdf'),
                            str(self.base / 'out' / f'f{i}.pdf'), 10, 'a' * 64, '1:2:10:3', 1, now, now))
            db.commit()

    def test_a_single_page_classifies_only_its_own_rows(self):
        real = transfer.classify
        with mock.patch.object(transfer, 'classify', side_effect=real) as spy:
            status = self.engine.recovery_status(self.job, page=1, limit=5)
        self.assertEqual(spy.call_count, 5)
        self.assertEqual(len(status['items']), 5)

    def test_summary_counts_are_unverified_phase_counts_and_cover_the_whole_job(self):
        status = self.engine.recovery_status(self.job, page=1, limit=5)
        self.assertEqual(status['unresolved'], 400)
        self.assertEqual(status['counts_by_phase'], {'prepared': 400})
        self.assertFalse(status['counts_verified'])
        self.assertTrue(all(item['verified'] for item in status['items']))

    def test_later_pages_are_reachable_and_disjoint(self):
        first = self.engine.recovery_status(self.job, page=1, limit=50)['items']
        second = self.engine.recovery_status(self.job, page=2, limit=50)['items']
        self.assertEqual(len({i['op_id'] for i in first} & {i['op_id'] for i in second}), 0)

    def test_status_request_never_changes_files(self):
        self.engine.recovery_status(self.job, page=1, limit=50)
        with contextlib.closing(sqlite3.connect(self.engine.database)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM journal WHERE job_id=? AND phase='prepared'", (self.job,)).fetchone()[0], 400)


if __name__ == '__main__':
    unittest.main()
