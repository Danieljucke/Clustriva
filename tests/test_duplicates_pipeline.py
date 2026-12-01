"""Progressive exact-duplicate pipeline. Disposable temporary folders only.

Pipeline: size bucket -> partial fingerprint (rejection filter only) -> full SHA-256 for the
survivors -> group by full digest. Only full-content equality creates a duplicate group.
"""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from src.core import engine as engine_module
from src.core.engine import Engine

CHUNK = 64 * 1024


class DuplicatePipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.src = self.base / 'library'
        self.src.mkdir()
        self.engine = Engine(self.base / 'state')

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, data):
        path = self.src / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def groups(self, job):
        return self.engine.duplicate_groups(job['id'], 1, 100)

    def test_same_size_different_content_is_never_grouped(self):
        for i in range(10):
            self.write(f'same{i}.bin', bytes([i]) * 4096)
        job = self.engine.duplicates_sync(self.src)
        self.assertEqual(self.groups(job)['total'], 0)

    def test_same_head_and_tail_different_middle_is_not_grouped(self):
        size = 3 * 1024 * 1024
        a = bytearray(b'H' * CHUNK + b'M' * (size - 2 * CHUNK) + b'T' * CHUNK)
        b = bytearray(a)
        b[size // 2] ^= 0xFF  # one byte changed in the middle: the partial filter cannot see it
        self.write('a.bin', bytes(a))
        self.write('b.bin', bytes(b))
        job = self.engine.duplicates_sync(self.src)
        self.assertEqual(self.groups(job)['total'], 0)

    def test_identical_content_under_different_names_is_grouped(self):
        self.write('one/x.mp3', b'same bits' * 500)
        self.write('two/y.mp3', b'same bits' * 500)
        job = self.engine.duplicates_sync(self.src)
        result = self.groups(job)
        self.assertEqual(result['total'], 1)
        self.assertEqual(len(result['items'][0]['files']), 2)

    def test_partial_filter_avoids_full_hashing_of_clearly_different_files(self):
        size = 1024 * 1024
        for i in range(20):
            # Same size, different first chunk: the partial fingerprint separates them all.
            self.write(f'c{i:02d}.bin', bytes([i]) * size)
        real_sha = engine_module._sha
        calls = {'full': 0}

        def counting(path):
            calls['full'] += 1
            return real_sha(path)
        with mock.patch.object(engine_module, '_sha', side_effect=counting):
            job = self.engine.duplicates_sync(self.src)
        self.assertEqual(self.groups(job)['total'], 0)
        self.assertEqual(calls['full'], 0, 'files already separated by the partial fingerprint must not be fully hashed')

    def test_partial_fingerprint_never_creates_a_group_on_its_own(self):
        size = 1024 * 1024
        same_edges = [bytearray(b'E' * size) for _ in range(3)]
        same_edges[1][size // 2] = 1
        same_edges[2][size // 2] = 2
        for i, data in enumerate(same_edges):
            self.write(f'm{i}.bin', bytes(data))
        job = self.engine.duplicates_sync(self.src)
        self.assertEqual(self.groups(job)['total'], 0)

    def test_thousands_of_duplicate_groups_are_found_in_streamed_pages(self):
        groups = 300
        for g in range(groups):
            payload = (f'group-{g:05d}-' * 40).encode()
            self.write(f'g{g:05d}/a.txt', payload)
            self.write(f'g{g:05d}/b.txt', payload)
        job = self.engine.duplicates_sync(self.src)
        self.assertEqual(job['status'], 'completed')
        self.assertEqual(self.groups(job)['total'], groups)
        self.assertEqual(len(self.engine.duplicate_groups(job['id'], 3, 100)['items']), 100)

    def test_modified_file_between_detection_and_quarantine_is_not_quarantined(self):
        a = self.write('keep/a.mp3', b'twin' * 300)
        b = self.write('other/b.mp3', b'twin' * 300)
        job = self.engine.duplicates_sync(self.src)
        b.write_bytes(b'changed!' * 150)
        summary = self.engine.quarantine_exact(job['id'], 'QUARANTINE ' + job['id'])
        self.assertEqual(summary['quarantined'], 0)
        self.assertTrue(a.exists() and b.exists())

    def test_cancellation_during_hashing_stops_the_job(self):
        for i in range(40):
            self.write(f'h{i:02d}/x.bin', b'Q' * (512 * 1024))
        started = threading.Event()
        real_sha = engine_module._sha

        def slow(path):
            started.set()
            time.sleep(0.02)
            return real_sha(path)
        result = {}
        with mock.patch.object(engine_module, '_sha', side_effect=slow):
            worker = threading.Thread(target=lambda: result.update(job=self.engine.duplicates_sync(self.src)))
            worker.start()
            self.assertTrue(started.wait(30))
            self.engine.command(self.engine.recent_jobs()[0]['id'], 'cancel')
            worker.join(60)
        self.assertFalse(worker.is_alive())
        self.assertEqual(result['job']['status'], 'cancelled')

    def test_repeated_scans_give_the_same_groups(self):
        self.write('a.txt', b'repeat' * 100)
        self.write('b.txt', b'repeat' * 100)
        first = self.groups(self.engine.duplicates_sync(self.src))
        second = self.groups(self.engine.duplicates_sync(self.src))
        self.assertEqual(first['items'][0]['digest'], second['items'][0]['digest'])
        self.assertEqual(first['total'], second['total'])


if __name__ == '__main__':
    unittest.main()
