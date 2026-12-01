"""Unreadable audio count.

An audio file that looks like audio but cannot be fingerprinted is counted in the job's `unreadable` field, so it is
never silently hidden. The field is added by an additive migration; existing rows read as 0.
Disposable generated audio only. Skipped when FFmpeg or fpcalc is unavailable.
"""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from src.core import audio_matching as acoustic
from src.core.engine import Engine


def _fpcalc_available():
    try:
        acoustic.find_fpcalc('fpcalc')
        return True
    except Exception:
        return False


@unittest.skipIf(shutil.which('ffmpeg') is None, 'ffmpeg not installed')
@unittest.skipIf(not _fpcalc_available(), 'fpcalc (Chromaprint) not installed')
class UnreadableAudioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='clustriva-unreadable-')
        self.base = Path(self.tmp.name)
        self.src = self.base / 'music'
        self.src.mkdir()
        subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=12',
                        '-y', str(self.src / 'tone.wav')], check=True, timeout=120)
        shutil.copy(self.src / 'tone.wav', self.src / 'tone_copy.wav')
        (self.src / 'broken.mp3').write_bytes(b'this is not an mp3 stream at all' * 40)
        self.state = self.base / 'state'

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_corrupt_audio_file_is_counted_as_unreadable(self):
        engine = Engine(self.state)
        job = engine.audio_sync(self.src)
        self.assertEqual(job['status'], 'completed')
        self.assertEqual(job['unreadable'], 1)
        self.assertEqual(job['ready'], 1, 'the two readable copies still match each other')

    def test_readable_only_folders_report_zero_unreadable(self):
        (self.src / 'broken.mp3').unlink()
        job = Engine(self.state).audio_sync(self.src)
        self.assertEqual(job['unreadable'], 0)

    def test_every_audio_extension_file_that_cannot_be_analyzed_is_counted(self):
        # A file named like audio but not readable as audio is an unprocessed track: it must be counted, not hidden.
        (self.src / 'notes.mp3').write_text('plain text, not audio at all', encoding='utf-8')
        job = Engine(self.state).audio_sync(self.src)
        self.assertEqual(job['unreadable'], 2)

    def test_non_audio_extensions_are_not_candidates_and_not_counted(self):
        (self.src / 'readme.txt').write_text('not audio', encoding='utf-8')
        job = Engine(self.state).audio_sync(self.src)
        self.assertEqual(job['unreadable'], 1, 'only broken.mp3 has an audio extension')

    def test_older_databases_gain_the_column_and_keep_zero(self):
        engine = Engine(self.state)
        job = engine.audio_sync(self.src)
        with engine._db() as db:
            db.execute('ALTER TABLE jobs DROP COLUMN unreadable')
        reopened = Engine(self.state)
        with reopened._db() as db:
            columns = {r[1] for r in db.execute('PRAGMA table_info(jobs)')}
        self.assertIn('unreadable', columns)
        self.assertEqual(reopened.get_job(job['id'])['unreadable'], 0)


if __name__ == '__main__':
    unittest.main()
