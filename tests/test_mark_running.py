"""A worker's start must not overwrite a pause or cancel requested while the job was still queued (closure regression).

Before the fix, a pause sent to a queued job was recorded as 'paused' and then overwritten to 'running' when the
worker began, while the pause flag still blocked the scan. Temporary state only.
"""
import tempfile
import unittest
from pathlib import Path

from src.core.engine import Engine


class MarkRunningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='clustriva-markrun-')
        self.src = Path(self.tmp.name) / 'in'
        self.src.mkdir()
        self.engine = Engine(Path(self.tmp.name) / 'state')

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_pause_requested_while_queued_is_kept_when_the_worker_starts(self):
        jid = self.engine._new_job('audio', self.src, None, {})
        self.engine.command(jid, 'pause')
        self.engine._mark_running(jid)
        self.assertEqual(self.engine.get_job(jid)['status'], 'paused')

    def test_a_cancel_requested_while_queued_is_kept_when_the_worker_starts(self):
        jid = self.engine._new_job('audio', self.src, None, {})
        self.engine.command(jid, 'cancel')
        self.engine._mark_running(jid, stage='scanning')
        self.assertEqual(self.engine.get_job(jid)['status'], 'cancelled')

    def test_an_ordinary_start_is_running(self):
        jid = self.engine._new_job('audio', self.src, None, {})
        self.engine._mark_running(jid, stage='scanning')
        job = self.engine.get_job(jid)
        self.assertEqual((job['status'], job['stage']), ('running', 'scanning'))


if __name__ == '__main__':
    unittest.main()
