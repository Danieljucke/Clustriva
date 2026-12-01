"""Engine-level behaviour when a source file cannot be removed after its verified copy is published.

On Windows an open handle without FILE_SHARE_DELETE makes os.unlink fail (WinError 32). The engine must keep
both copies, mark only that plan row failed, leave the job for recovery, and move the other files normally.
This test uses a real handle, not a mock. It is skipped on other platforms, where open files can be unlinked.
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.core.engine import Engine  # noqa: E402


@unittest.skipUnless(sys.platform == 'win32', 'Windows sharing semantics are required for a real locked source')
class LockedSourceApplyTests(unittest.TestCase):
    def test_locked_source_keeps_both_copies_and_other_files_still_move(self):
        with tempfile.TemporaryDirectory(prefix='clustriva-locked-apply-') as tmp:
            base = Path(tmp)
            src, dst, state = base / 'in', base / 'out', base / 'state'
            src.mkdir()
            dst.mkdir()
            (src / 'report.pdf').write_bytes(b'%PDF-1.4 disposable locked')
            (src / 'notes.txt').write_text('notes', encoding='utf-8')
            engine = Engine(state)
            job = engine.scan_sync(src, dst, {'orgDocs': 'bytype'})
            engine.authorize(job['id'], 'AUTHORIZE ' + job['id'])
            with open(src / 'report.pdf', 'rb'):
                result = engine.apply_plan(job['id'], 'APPLY ' + job['id'])

            self.assertEqual((result['moved'], result['failed']), (1, 1))
            self.assertEqual(engine.get_job(job['id'])['status'], 'needs_recovery')
            rows = {Path(i['source']).name: i for i in engine.list_plan(job['id'], page=1, limit=50)['items']}
            self.assertEqual(rows['notes.txt']['status'], 'moved')
            self.assertEqual(rows['report.pdf']['status'], 'failed')
            # Both copies of the locked file exist; the other file's source is gone.
            self.assertTrue((src / 'report.pdf').exists())
            self.assertTrue(Path(rows['report.pdf']['destination']).exists())
            self.assertFalse((src / 'notes.txt').exists())
            with engine._db() as db:
                phases = [r[0] for r in db.execute('SELECT phase FROM journal WHERE job_id=? AND source LIKE ?',
                                                   (job['id'], '%report.pdf'))]
            self.assertEqual(phases, ['dst_verified'])


if __name__ == '__main__':
    unittest.main()
