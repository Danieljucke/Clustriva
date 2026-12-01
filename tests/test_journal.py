"""Journal, transfer and reconciliation unit tests.

Every filesystem mutation here happens inside a fresh temporary directory.
"""
import contextlib
import errno
import hashlib
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.core import journal, transfer
from src.core.engine import Engine, ValidationError

# Schema of the v0.6 state database (copied from the Round 2 engine). Used to build a
# realistic legacy database that the new engine must open without data loss.
V06_SCHEMA = '''
  CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,kind TEXT NOT NULL,status TEXT NOT NULL,source TEXT NOT NULL,destination TEXT,options TEXT,scanned INTEGER DEFAULT 0,ready INTEGER DEFAULT 0,review INTEGER DEFAULT 0,error TEXT,authorized INTEGER DEFAULT 0,created REAL NOT NULL);
  CREATE TABLE IF NOT EXISTS plan(id INTEGER PRIMARY KEY AUTOINCREMENT,job_id TEXT NOT NULL,source TEXT NOT NULL,destination TEXT NOT NULL,size INTEGER NOT NULL,mtime_ns INTEGER NOT NULL,status TEXT NOT NULL,reason TEXT,metadata TEXT,UNIQUE(job_id,source));
  CREATE INDEX IF NOT EXISTS plan_job ON plan(job_id,id);
  CREATE TABLE IF NOT EXISTS operations(id INTEGER PRIMARY KEY AUTOINCREMENT,job_id TEXT NOT NULL,source TEXT NOT NULL,destination TEXT NOT NULL,size INTEGER NOT NULL,mtime_ns INTEGER NOT NULL,status TEXT NOT NULL,reason TEXT,UNIQUE(job_id,source));
  CREATE TABLE IF NOT EXISTS dup_files(job_id TEXT NOT NULL,source TEXT NOT NULL,size INTEGER NOT NULL,mtime_ns INTEGER NOT NULL,digest TEXT);
  CREATE INDEX IF NOT EXISTS dup_size ON dup_files(job_id,size);
  CREATE TABLE IF NOT EXISTS dup_groups(job_id TEXT NOT NULL,digest TEXT NOT NULL,size INTEGER NOT NULL,files TEXT NOT NULL);
  CREATE TABLE IF NOT EXISTS image_groups(job_id TEXT NOT NULL,files TEXT NOT NULL);
  CREATE TABLE IF NOT EXISTS audio_matches(job_id TEXT NOT NULL,file_a TEXT NOT NULL,file_b TEXT NOT NULL,kind TEXT NOT NULL,similarity REAL NOT NULL,duration_a REAL,duration_b REAL);
  CREATE INDEX IF NOT EXISTS dup_job ON dup_groups(job_id);
  CREATE INDEX IF NOT EXISTS img_job ON image_groups(job_id);
  CREATE INDEX IF NOT EXISTS audio_job ON audio_matches(job_id);
  CREATE TABLE IF NOT EXISTS rules(id TEXT PRIMARY KEY,source TEXT NOT NULL,destination TEXT NOT NULL,options TEXT NOT NULL,status TEXT NOT NULL,created REAL NOT NULL,last_run TEXT);
'''


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class TempCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.src_dir = self.base / 'src'
        self.dst_dir = self.base / 'dst'
        self.src_dir.mkdir()
        self.dst_dir.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def make_file(self, path: Path, data: bytes) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def op_for(self, src: Path, dst: Path, op_id='op1', data=None):
        st = src.stat()
        digest = sha(src.read_bytes()) if data is None else sha(data)
        return {'op_id': op_id, 'source': str(src), 'destination': str(dst),
                'size': st.st_size, 'digest': digest,
                'src_identity': transfer.identity_of(src), 'attempt': 1}

    def recorder(self):
        calls = []

        def record(phase, **fields):
            calls.append((phase, fields))
        return record, calls


class JournalSchemaTests(TempCase):
    def test_schema_version_recorded_and_journal_table_created(self):
        engine = Engine(self.base / 'state')
        with contextlib.closing(sqlite3.connect(engine.database)) as db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertEqual(version, journal.SCHEMA_VERSION)
        self.assertIn('journal', tables)

    def test_v06_database_opened_without_data_loss(self):
        state = self.base / 'state'
        state.mkdir()
        db_path = state / 'clustriva.sqlite3'
        src = self.make_file(self.src_dir / 'Documents' / 'x.pdf', b'legacy bytes')
        with contextlib.closing(sqlite3.connect(db_path)) as db:
            db.executescript(V06_SCHEMA)
            db.execute("INSERT INTO jobs(id,kind,status,source,destination,options,scanned,ready,review,authorized,created)"
                       " VALUES('legacy1','organize','completed',?,?,'{}',1,1,0,1,0)",
                       (str(self.src_dir), str(self.dst_dir)))
            st = src.stat()
            db.execute("INSERT INTO plan(job_id,source,destination,size,mtime_ns,status,reason,metadata)"
                       " VALUES('legacy1',?,?,?,?,'moved','','{}')",
                       (str(src), str(self.dst_dir / 'Documents' / 'x.pdf'), st.st_size, st.st_mtime_ns))
            db.commit()
        engine = Engine(state)
        job = engine.get_job('legacy1')
        self.assertEqual(job['status'], 'completed')
        self.assertEqual(engine.list_plan('legacy1')['total'], 1)
        with contextlib.closing(sqlite3.connect(db_path)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], journal.SCHEMA_VERSION)

    def test_running_apply_job_is_needs_recovery_not_interrupted(self):
        state = self.base / 'state'
        state.mkdir()
        db_path = state / 'clustriva.sqlite3'
        with contextlib.closing(sqlite3.connect(db_path)) as db:
            db.executescript(V06_SCHEMA)
            db.execute("INSERT INTO jobs(id,kind,status,source,destination,options,authorized,created)"
                       " VALUES('crash1','organize','applying',?,?,'{}',1,0)",
                       (str(self.src_dir), str(self.dst_dir)))
            db.commit()
        engine = Engine(state)
        self.assertEqual(engine.get_job('crash1')['status'], 'needs_recovery')


class ClassificationTests(TempCase):
    """Case A-G style reconciliation driven only by journal fields and filesystem facts."""

    def test_case_a_source_intact_destination_absent_is_retryable(self):
        src = self.make_file(self.src_dir / 'a.txt', b'alpha')
        dst = self.dst_dir / 'a.txt'
        op = self.op_for(src, dst)
        self.assertEqual(transfer.classify(op)['category'], 'retryable')
        self.assertEqual(transfer.classify(op)['action'], 'retry')

    def test_case_b_source_absent_verified_destination_is_recognized_completed(self):
        src = self.make_file(self.src_dir / 'b.txt', b'bravo')
        op = self.op_for(src, self.dst_dir / 'b.txt')
        src.unlink()
        self.make_file(self.dst_dir / 'b.txt', b'bravo')
        result = transfer.classify(op)
        self.assertEqual(result['category'], 'recognized_completed')
        self.assertEqual(result['action'], 'reconcile')

    def test_case_c_both_present_verified_is_pending_source_removal(self):
        src = self.make_file(self.src_dir / 'c.txt', b'charlie')
        dst = self.make_file(self.dst_dir / 'c.txt', b'charlie')
        op = self.op_for(src, dst)
        result = transfer.classify(op)
        self.assertEqual(result['category'], 'pending_source_removal')
        self.assertEqual(result['action'], 'complete')

    def test_case_d_neither_path_exists_is_critical(self):
        src = self.make_file(self.src_dir / 'd.txt', b'delta')
        op = self.op_for(src, self.dst_dir / 'd.txt')
        src.unlink()
        result = transfer.classify(op)
        self.assertEqual(result['category'], 'critical_missing')
        self.assertIsNone(result['action'])

    def test_case_e_destination_with_different_content_is_conflict(self):
        src = self.make_file(self.src_dir / 'e.txt', b'echo')
        dst = self.make_file(self.dst_dir / 'e.txt', b'other content')
        op = self.op_for(src, dst)
        result = transfer.classify(op)
        self.assertEqual(result['category'], 'conflict_destination')
        self.assertIsNone(result['action'])
        self.assertEqual(dst.read_bytes(), b'other content')

    def test_case_f_source_changed_is_not_trusted(self):
        src = self.make_file(self.src_dir / 'f.txt', b'foxtrot')
        op = self.op_for(src, self.dst_dir / 'f.txt')
        src.write_bytes(b'FOXTROT')
        result = transfer.classify(op)
        self.assertEqual(result['category'], 'source_changed')
        self.assertIsNone(result['action'])

    def test_leftover_partial_copy_is_reported_not_treated_as_destination(self):
        src = self.make_file(self.src_dir / 'g.txt', b'golf')
        op = self.op_for(src, self.dst_dir / 'g.txt')
        op['temp'] = str(self.dst_dir / '.clustriva-op1-1.partial')
        self.make_file(Path(op['temp']), b'gol')
        result = transfer.classify(op)
        self.assertEqual(result['category'], 'retryable')
        self.assertIn('partial', result['reason'])
        self.assertTrue(Path(op['temp']).exists())


class TransferTests(TempCase):
    def test_no_clobber_existing_destination_is_never_overwritten(self):
        src = self.make_file(self.src_dir / 'n.txt', b'new')
        dst = self.make_file(self.dst_dir / 'n.txt', b'occupant')
        record, _ = self.recorder()
        with self.assertRaises(transfer.DestinationExists):
            transfer.execute_move(self.op_for(src, dst), record)
        self.assertEqual(src.read_bytes(), b'new')
        self.assertEqual(dst.read_bytes(), b'occupant')

    def test_same_volume_move_records_phases_and_removes_source_after_verification(self):
        src = self.make_file(self.src_dir / 'm.txt', b'move me')
        dst = self.dst_dir / 'm.txt'
        record, calls = self.recorder()
        transfer.execute_move(self.op_for(src, dst), record)
        self.assertFalse(src.exists())
        self.assertEqual(dst.read_bytes(), b'move me')
        phases = [p for p, _ in calls]
        self.assertEqual(phases[-1], 'completed')
        self.assertLess(phases.index('dst_published'), phases.index('dst_verified'))

    def test_partial_copy_is_never_published_under_final_name(self):
        src = self.make_file(self.src_dir / 'p.bin', b'0123456789' * 1000)
        dst = self.dst_dir / 'p.bin'
        record, _ = self.recorder()
        with mock.patch.object(transfer, '_write_block', side_effect=OSError(errno.ENOSPC, 'disk full')):
            with self.assertRaises(transfer.TransferError):
                transfer.execute_move(self.op_for(src, dst), record, force_copy=True)
        self.assertFalse(dst.exists())
        self.assertEqual(src.read_bytes(), b'0123456789' * 1000)
        leftovers = list(self.dst_dir.glob('.clustriva-*'))
        self.assertEqual(leftovers, [])  # our own failed partial is removed

    def test_source_changed_during_copy_aborts_without_publishing(self):
        # Three blocks at 1 MiB: the rewrite happens after the first block, so later reads see new bytes.
        size = 3 << 20
        src = self.make_file(self.src_dir / 's.bin', b'A' * size)
        dst = self.dst_dir / 's.bin'
        original_mtime = src.stat().st_mtime_ns
        op = self.op_for(src, dst)
        real_write = transfer._write_block
        mutated = []

        def write_then_mutate(handle, block):
            real_write(handle, block)
            if not mutated:
                mutated.append(True)
                src.write_bytes(b'B' * size)
                os.utime(src, ns=(original_mtime, original_mtime))
        record, _ = self.recorder()
        with mock.patch.object(transfer, '_write_block', side_effect=write_then_mutate):
            with self.assertRaises(transfer.SourceChanged):
                transfer.execute_move(op, record, force_copy=True)
        self.assertFalse(dst.exists())
        self.assertEqual(src.read_bytes(), b'B' * size)

    def test_same_size_rewrite_with_restored_mtime_is_caught_before_removal(self):
        # Identity (size + mtime + inode) is unchanged by this rewrite; only the content re-check sees it.
        src = self.make_file(self.src_dir / 'w.txt', b'original!')
        dst = self.dst_dir / 'w.txt'
        original_mtime = src.stat().st_mtime_ns
        op = self.op_for(src, dst)

        def rewrite_same_inode(name):
            if name == 'after_publish':
                src.write_bytes(b'tampered')
                os.utime(src, ns=(original_mtime, original_mtime))
        record, _ = self.recorder()
        with self.assertRaises(transfer.SourceChanged):
            transfer.execute_move(op, record, checkpoint=rewrite_same_inode)
        self.assertEqual(src.read_bytes(), b'tampered')
        self.assertEqual(dst.read_bytes(), b'tampered')  # same inode on this volume: nothing was discarded

    def test_source_replaced_before_removal_is_preserved(self):
        src = self.make_file(self.src_dir / 'r.txt', b'original')
        dst = self.dst_dir / 'r.txt'
        op = self.op_for(src, dst)

        def replace_source(name):
            if name == 'after_publish':
                src.unlink()
                src.write_bytes(b'replacement by someone else')
        record, _ = self.recorder()
        with self.assertRaises(transfer.SourceChanged):
            transfer.execute_move(op, record, checkpoint=replace_source)
        self.assertEqual(src.read_bytes(), b'replacement by someone else')
        self.assertEqual(dst.read_bytes(), b'original')

    def test_source_removal_permission_denied_keeps_both_copies_and_is_reconcilable(self):
        src = self.make_file(self.src_dir / 'k.txt', b'keep both')
        dst = self.dst_dir / 'k.txt'
        op = self.op_for(src, dst)
        real_unlink = os.unlink

        def deny_source(path, *a, **kw):
            if Path(path) == src:
                raise PermissionError(errno.EACCES, 'locked')
            return real_unlink(path, *a, **kw)
        record, calls = self.recorder()
        with mock.patch('src.core.transfer.os.unlink', side_effect=deny_source):
            with self.assertRaises(transfer.SourceRemovalFailed):
                transfer.execute_move(op, record)
        self.assertEqual(src.read_bytes(), b'keep both')
        self.assertEqual(dst.read_bytes(), b'keep both')
        self.assertEqual(transfer.classify(op)['category'], 'pending_source_removal')
        self.assertNotIn('completed', [p for p, _ in calls])

    def test_destination_hardlink_permission_denied_fails_safe(self):
        src = self.make_file(self.src_dir / 'h.txt', b'hard')
        dst = self.dst_dir / 'h.txt'
        record, calls = self.recorder()
        with mock.patch('src.core.transfer.os.link', side_effect=PermissionError(errno.EACCES, 'denied')):
            with self.assertRaises(transfer.TransferError):
                transfer.execute_move(self.op_for(src, dst), record, force_copy=False)
        self.assertTrue(src.exists())
        self.assertFalse(dst.exists())
        self.assertEqual(calls[-1][0], 'failed_safe')

    def test_precondition_failure_after_prepare_is_recorded_as_failed_safe(self):
        # A journal row that stays 'prepared' would look like an interrupted move after restart.
        src = self.make_file(self.src_dir / 'pf.txt', b'precondition')
        dst = self.dst_dir / 'pf.txt'
        op = self.op_for(src, dst)
        src.write_bytes(b'changed after planning')
        record, calls = self.recorder()
        with self.assertRaises(transfer.SourceChanged):
            transfer.execute_move(op, record)
        self.assertEqual(calls[-1][0], 'failed_safe')
        self.assertFalse(dst.exists())

    def test_copy_path_keeps_source_modification_time(self):
        src = self.make_file(self.src_dir / 'time.bin', b'timestamps' * 100)
        os.utime(src, ns=(1_600_000_000_000_000_000, 1_600_000_000_000_000_000))
        dst = self.dst_dir / 'time.bin'
        record, _ = self.recorder()
        transfer.execute_move(self.op_for(src, dst), record, force_copy=True)
        self.assertEqual(dst.stat().st_mtime_ns, 1_600_000_000_000_000_000)

    def test_repeating_a_completed_reconciliation_is_a_no_op(self):
        src = self.make_file(self.src_dir / 'i.txt', b'idem')
        dst = self.dst_dir / 'i.txt'
        op = self.op_for(src, dst)
        record, _ = self.recorder()
        transfer.execute_move(op, record)
        self.assertEqual(transfer.classify(op)['category'], 'recognized_completed')
        self.assertEqual(transfer.classify(op)['category'], 'recognized_completed')
        self.assertEqual(dst.read_bytes(), b'idem')


def _other_volume_root():
    """A writable folder on a different volume from the system temp folder, or None."""
    override = os.environ.get('CLUSTRIVA_TEST_OTHER_VOLUME')
    candidates = [override] if override else [drive + os.sep for drive in ('D:', 'E:', 'F:', 'G:')]
    local = os.path.realpath(tempfile.gettempdir())
    for root in candidates:
        if not root or not os.path.isdir(root):
            continue
        if os.stat(root).st_dev == os.stat(local).st_dev:
            continue
        try:
            probe = tempfile.mkdtemp(prefix='clustriva-xvol-', dir=root)
        except OSError:
            continue
        os.rmdir(probe)
        return root
    return None


class CrossVolumeTests(unittest.TestCase):
    """Real cross-volume moves. Skipped when no second writable volume is available."""

    def setUp(self):
        root = _other_volume_root()
        if root is None:
            self.skipTest('no second writable volume available (set CLUSTRIVA_TEST_OTHER_VOLUME)')
        self.local = tempfile.TemporaryDirectory()
        self.remote = tempfile.TemporaryDirectory(prefix='clustriva-xvol-', dir=root)
        self.src = Path(self.local.name) / 'in.bin'
        self.dst = Path(self.remote.name) / 'out' / 'in.bin'
        self.data = os.urandom(3 << 20)
        self.src.write_bytes(self.data)

    def tearDown(self):
        self.local.cleanup()
        self.remote.cleanup()

    def op(self):
        st = self.src.stat()
        return {'op_id': 'xvol1', 'source': str(self.src), 'destination': str(self.dst),
                'size': st.st_size, 'digest': sha(self.data),
                'src_identity': transfer.identity_from_stat(st), 'attempt': 1}

    def test_real_cross_volume_move_uses_verified_copy(self):
        phases = []
        transfer.execute_move(self.op(), lambda phase, **f: phases.append(phase))
        self.assertEqual(self.dst.read_bytes(), self.data)
        self.assertFalse(self.src.exists())
        self.assertIn('copying', phases)
        self.assertNotIn('linking', phases)
        self.assertEqual(phases[-1], 'completed')

    def test_injected_fault_after_real_cross_volume_copy_publishes_nothing(self):
        def boom(name):
            if name == 'after_copy':
                raise journal.InjectedFault(name)
        with self.assertRaises(journal.InjectedFault):
            transfer.execute_move(self.op(), lambda phase, **f: None, checkpoint=boom)
        self.assertFalse(self.dst.exists())
        self.assertEqual(self.src.read_bytes(), self.data)


class CheckpointHookTests(unittest.TestCase):
    def test_fault_disabled_by_default(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            journal.checkpoint('after_link')  # must not raise

    def test_fault_fires_only_at_selected_point(self):
        env = {'CLUSTRIVA_FAULT_INJECTION': '1', 'CLUSTRIVA_FAULT_POINT': 'after_copy',
               'CLUSTRIVA_FAULT_MODE': 'raise'}
        with mock.patch.dict(os.environ, env, clear=True):
            journal.checkpoint('after_link')
            with self.assertRaises(journal.InjectedFault):
                journal.checkpoint('after_copy')


if __name__ == '__main__':
    unittest.main()
