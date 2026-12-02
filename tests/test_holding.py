"""Free the space from inside the app: see what the holding folder keeps, and empty it on purpose."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.core import holding, trash
from src.core.engine import Engine, ValidationError


class HoldingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name).resolve()
        self.source = base / 'in'
        self.source.mkdir()
        for name in ('keep.bin', 'keep - Copy.bin', 'other.bin', 'other - Copy.bin'):
            (self.source / name).write_bytes((b'a' if 'keep' in name else b'b') * 100)
        self.engine = Engine(base / 'state')
        job = self.engine.duplicates_sync(self.source)
        self.jid = job['id']
        self.engine.quarantine_exact(self.jid, 'QUARANTINE ' + self.jid)

    def tearDown(self):
        self.temp.cleanup()

    def held(self):
        return [p for p in (self.engine.state_dir / 'quarantine').rglob('*') if p.is_file()]

    def test_summary_counts_what_is_really_there(self):
        summary = holding.summary(self.engine)
        self.assertEqual((summary['files'], summary['bytes']), (2, 200))
        self.assertEqual(summary['jobs'][0]['id'], self.jid)
        self.assertEqual(summary['jobs'][0]['source'], str(self.source))

    def test_emptying_frees_the_space_and_ends_undo(self):
        result = holding.purge(self.engine, [self.jid], 'permanent', 'DELETE FOREVER 2')
        self.assertEqual((result['files'], result['bytes'], result['failed']), (2, 200, 0))
        self.assertEqual(self.held(), [])
        self.assertEqual(self.engine.get_job(self.jid)['status'], 'purged')
        self.assertIsNone(self.engine.latest_reversible_job())
        with self.assertRaises(ValidationError):
            self.engine.restore_duplicates(self.jid, 'RESTORE ' + self.jid)
        self.assertEqual(sorted(p.name for p in self.source.iterdir()), ['keep.bin', 'other.bin'])
        self.assertEqual(holding.summary(self.engine)['files'], 0)

    def test_recycle_mode_sends_files_to_the_recycle_bin(self):
        with mock.patch.object(trash, 'move_to_trash', side_effect=lambda p: Path(p).unlink()) as bin_:
            result = holding.purge(self.engine, [self.jid], 'recycle', 'RECYCLE 2')
        self.assertEqual((result['files'], bin_.call_count), (2, 2))

    def test_nothing_is_removed_without_the_exact_confirmation(self):
        for mode, phrase in (('permanent', 'RECYCLE 2'), ('permanent', 'DELETE FOREVER 1'), ('recycle', ''), ('x', 'X 2')):
            with self.subTest(phrase=phrase), self.assertRaises(ValidationError):
                holding.purge(self.engine, [self.jid], mode, phrase)
        self.assertEqual(len(self.held()), 2)

    def test_only_finished_set_aside_jobs_can_be_emptied(self):
        with self.assertRaises(ValidationError):
            holding.purge(self.engine, ['unknown'], 'permanent', 'DELETE FOREVER 0')
        with self.assertRaises(ValidationError):
            holding.purge(self.engine, [], 'permanent', 'DELETE FOREVER 0')
        self.engine._set(self.jid, status='needs_recovery')
        with self.assertRaises(ValidationError):
            holding.purge(self.engine, [self.jid], 'permanent', 'DELETE FOREVER 2')
        self.assertEqual(len(self.held()), 2)

    def test_a_tampered_record_cannot_delete_outside_the_holding_folder(self):
        victim = self.source / 'keep.bin'
        with self.engine._db() as db:
            db.execute('UPDATE operations SET destination=? WHERE job_id=?', (str(victim), self.jid))
        result = holding.purge(self.engine, [self.jid], 'permanent', 'DELETE FOREVER 0')
        self.assertEqual(result['files'], 0)
        self.assertTrue(victim.exists())


if __name__ == '__main__':
    unittest.main()
