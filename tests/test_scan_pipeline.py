"""Bounded-memory organizer scan pipeline. Disposable temporary folders only."""
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from src.core import engine as engine_module
from src.core.engine import Engine


class ScanPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.src = self.base / 'in'
        self.dst = self.base / 'out'
        self.src.mkdir()
        self.dst.mkdir()
        self.engine = Engine(self.base / 'state')

    def tearDown(self):
        self.tmp.cleanup()

    def make_files(self, count):
        for i in range(count):
            folder = self.src / f'd{i % 7}'
            folder.mkdir(exist_ok=True)
            (folder / f'f{i:05d}.pdf').write_bytes(b'x' * (i % 13 + 1))

    def test_destination_collisions_use_an_indexed_database_column(self):
        with closing(sqlite3.connect(self.engine.database)) as db:
            columns = {row[1] for row in db.execute('PRAGMA table_info(plan)')}
            indexes = {row[1] for row in db.execute('PRAGMA index_list(plan)')}
        self.assertIn('dest_key', columns)
        self.assertIn('plan_dest', indexes)

    def test_scan_does_not_resolve_every_file_path(self):
        self.make_files(300)
        real_resolve = Path.resolve
        calls = {'n': 0}

        def counting_resolve(self, *args, **kwargs):
            calls['n'] += 1
            return real_resolve(self, *args, **kwargs)
        with mock.patch.object(Path, 'resolve', counting_resolve):
            job = self.engine.scan_sync(self.src, self.dst, {})
        self.assertEqual(job['status'], 'completed')
        self.assertLess(calls['n'], 60, f'path.resolve called {calls["n"]} times for 300 files')

    def test_job_records_pipeline_stage_and_completes(self):
        self.make_files(20)
        job = self.engine.scan_sync(self.src, self.dst, {})
        self.assertEqual(job['stage'], 'completed')

    def test_cancelled_scan_stops_early_and_is_recorded(self):
        self.make_files(400)
        real_meta = engine_module._metadata
        seen = {'n': 0}
        started = threading.Event()

        def slow_meta(*args, **kwargs):
            seen['n'] += 1
            started.set()
            time.sleep(0.01)
            return real_meta(*args, **kwargs)
        job_holder = {}
        with mock.patch.object(engine_module, '_metadata', side_effect=slow_meta):
            worker = threading.Thread(target=lambda: job_holder.update(j=self.engine.scan_sync(self.src, self.dst, {})))
            worker.start()
            self.assertTrue(started.wait(30))
            self.engine.command(self.engine.recent_jobs()[0]['id'], 'cancel')
            worker.join(60)
        self.assertEqual(job_holder['j']['status'], 'cancelled')
        self.assertLess(self.engine.list_plan(job_holder['j']['id'], 1, 1)['total'], 400)


if __name__ == '__main__':
    unittest.main()
