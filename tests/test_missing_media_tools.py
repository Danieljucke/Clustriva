"""Media workflows with FFmpeg, ffprobe and fpcalc deliberately absent from PATH.

Nothing here may report success for work that was not done: detection must be accurate, merges must refuse,
the music scan must fail, and the organizer must label unknown durations instead of guessing them.
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.core import media  # noqa: E402
from src.core.engine import Engine, ValidationError  # noqa: E402


class MissingMediaToolsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='clustriva-no-media-')
        base = Path(self._tmp.name)
        self.src, self.dst, self.state = base / 'in', base / 'out', base / 'state'
        self.src.mkdir()
        self.dst.mkdir()
        (self.src / 'clip.mp4').write_bytes(b'\x00\x00\x00\x18ftypmp42 disposable not a real video')
        (self.src / 'part01.mp4').write_bytes(b'disposable part one')
        (self.src / 'part02.mp4').write_bytes(b'disposable part two')
        self.engine = Engine(self.state)
        # Empty PATH: shutil.which finds no ffmpeg, ffprobe or fpcalc, even when they are installed elsewhere.
        self._env = mock.patch.dict(os.environ, {'PATH': ''})
        self._env.start()
        Engine.invalidate_dependencies()

    def tearDown(self):
        self._env.stop()
        Engine.invalidate_dependencies()
        self._tmp.cleanup()

    def test_detection_reports_every_tool_missing(self):
        deps = Engine.dependencies()
        self.assertFalse(deps['ffmpeg'])
        self.assertFalse(deps['ffprobe'])
        self.assertFalse(deps['chromaprint_fpcalc'])

    def test_video_merge_refuses_without_ffmpeg_and_touches_nothing(self):
        target = self.dst / 'merged.mp4'
        with self.assertRaises(ValidationError) as ctx:
            media.merge_videos([str(self.src / 'part01.mp4'), str(self.src / 'part02.mp4')], str(target), 'MERGE merged.mp4')
        self.assertIn('FFmpeg and ffprobe are required', str(ctx.exception))
        self.assertFalse(target.exists())
        self.assertEqual(sorted(p.name for p in self.src.iterdir()), ['clip.mp4', 'part01.mp4', 'part02.mp4'])

    def test_music_scan_fails_instead_of_reporting_a_clean_result(self):
        job = self.engine.start_audio(self.src)
        deadline = time.time() + 60
        status = job['status']
        while status in ('queued', 'running') and time.time() < deadline:
            time.sleep(0.2)
            status = self.engine.get_job(job['id'])['status']
        self.assertEqual(status, 'failed')

    def test_organizer_labels_unknown_duration_rather_than_guessing(self):
        job = self.engine.scan_sync(self.src, self.dst, {'orgVideoLength': 'on'})
        plan = self.engine.list_plan(job['id'], page=1, limit=50)['items']
        clip = next(i for i in plan if Path(i['source']).name == 'clip.mp4')
        self.assertIn('Unknown duration', clip['destination'])
        self.assertNotIn('/Short/', clip['destination'].replace(os.sep, '/'))
        self.assertNotIn('/Long/', clip['destination'].replace(os.sep, '/'))


if __name__ == '__main__':
    unittest.main()
