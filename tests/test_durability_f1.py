"""Storage durability regression tests.

These tests check ordering and helper behaviour only. They do NOT test physical power loss or operating
system crashes, which are not performed and must not be claimed. Every file lives in a temporary folder.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.core import transfer


def make_op(src: Path, dst: Path) -> dict:
    data = src.read_bytes()
    return {'op_id': 'op-f1', 'source': str(src), 'destination': str(dst), 'size': len(data),
            'digest': transfer.sha256_file(src), 'src_identity': transfer.identity_of(src), 'attempt': 1}


class LinkPathOrderingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='clustriva-f1-')
        self.base = Path(self.tmp.name)
        self.src = self.base / 'in' / 'report.pdf'
        self.dst = self.base / 'out' / 'Documents' / 'report.pdf'
        self.src.parent.mkdir()
        self.src.write_bytes(os.urandom(64 * 1024))

    def tearDown(self):
        self.tmp.cleanup()

    def test_source_data_is_flushed_before_the_source_name_is_removed(self):
        events = []
        real_unlink = os.unlink

        def flushing(path):
            events.append('flush')

        def unlinking(path, *a, **k):
            events.append('unlink')
            return real_unlink(path, *a, **k)

        op = make_op(self.src, self.dst)
        with mock.patch.object(transfer, '_flush_data', side_effect=flushing, create=True), \
                mock.patch.object(transfer.os, 'unlink', side_effect=unlinking):
            transfer.execute_move(op, lambda phase, detail=None, temp=None: None, force_copy=False)
        self.assertEqual(events, ['flush', 'unlink'])
        self.assertFalse(self.src.exists())
        self.assertEqual(transfer.sha256_file(self.dst), op['digest'])

    def test_flush_failure_for_read_only_source_falls_back_without_losing_data(self):
        op = make_op(self.src, self.dst)
        with mock.patch.object(transfer, '_flush_data', side_effect=PermissionError('read-only'), create=True):
            transfer.execute_move(op, lambda phase, detail=None, temp=None: None, force_copy=False)
        self.assertFalse(self.src.exists())
        self.assertEqual(transfer.sha256_file(self.dst), op['digest'])


class DirectoryFlushTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='clustriva-f1-dir-')
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_flush_directory_reports_success_on_this_volume(self):
        self.assertTrue(transfer.flush_directory(self.base))

    def test_flush_directory_on_a_missing_folder_reports_failure_without_raising(self):
        self.assertFalse(transfer.flush_directory(self.base / 'missing'))

    def test_directory_is_flushed_after_hard_link_publication(self):
        src = self.base / 'a.txt'
        src.write_bytes(b'x' * 1000)
        dst = self.base / 'out' / 'a.txt'
        op = make_op(src, dst)
        calls = []
        with mock.patch.object(transfer, 'flush_directory', side_effect=lambda p: calls.append(Path(p)) or True):
            transfer.execute_move(op, lambda phase, detail=None, temp=None: None, force_copy=False)
        self.assertIn(dst.parent, calls)


if __name__ == '__main__':
    unittest.main()
