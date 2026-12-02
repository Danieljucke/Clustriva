"""An interrupted video comparison can be resumed like the other read-only scans."""
import tempfile
import unittest
from pathlib import Path

from src.core.engine import Engine


class ResumeVideoScanTests(unittest.TestCase):
    def test_interrupted_video_scan_is_listed_and_resumes_under_the_same_job(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            (base / 'videos').mkdir()
            engine = Engine(base / 'state')
            jid = engine._new_job('videos', base / 'videos', None, {})
            engine._set(jid, status='interrupted')
            self.assertIn(jid, [job['id'] for job in engine.interrupted_scans()])
            resumed = engine.resume_interrupted_scan(jid)
            self.assertEqual(resumed['id'], jid)
            engine.workers[jid].join(30)
            self.assertIn(engine.get_job(jid)['status'], ('completed', 'failed'))
