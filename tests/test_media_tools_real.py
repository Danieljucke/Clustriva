"""Real FFmpeg, ffprobe and fpcalc on disposable media (RC4 multimedia verification).

These tests run the tools themselves, not just their detection badges: they generate short clips, fingerprint audio,
read durations and merge video parts. They are skipped when a tool is absent (the absent case is covered by
test_missing_media_tools). Sources must be byte-identical after every operation.
"""
import hashlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.core import media  # noqa: E402
from src.core.engine import Engine  # noqa: E402

HAVE_FFMPEG = bool(shutil.which('ffmpeg') and shutil.which('ffprobe'))
HAVE_FPCALC = bool(shutil.which('fpcalc'))
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def _run(*argv):
    return subprocess.run(list(argv), capture_output=True, timeout=120, creationflags=NO_WINDOW)


def _digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _duration(path):
    out = _run('ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(path)).stdout
    return float(out.decode().strip())


@unittest.skipUnless(HAVE_FFMPEG, 'ffmpeg and ffprobe are not installed')
class RealVideoTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='clustriva-real-video-')
        self.base = Path(self._tmp.name)
        self.src = self.base / 'in'
        self.src.mkdir()

    def tearDown(self):
        Engine.invalidate_dependencies()
        self._tmp.cleanup()

    def _clip(self, name, seconds):
        result = _run('ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', f'testsrc=duration={seconds}:size=160x120:rate=10',
                      '-pix_fmt', 'yuv420p', '-c:v', 'libx264', '-an', str(self.src / name))
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', 'replace'))
        return self.src / name

    def test_detection_reports_working_tools(self):
        deps = Engine.dependencies()
        self.assertTrue(deps['ffmpeg'] and deps['ffprobe'])
        self.assertEqual(_run('ffmpeg', '-version').returncode, 0)
        self.assertEqual(_run('ffprobe', '-version').returncode, 0)

    def test_three_parts_are_detected_and_merged_without_touching_the_sources(self):
        parts = [self._clip(f'show_part0{i}.mp4', 2) for i in (1, 2, 3)]
        before = [_digest(p) for p in parts]
        groups = media.detect_video_parts(str(self.src))
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]['parts']), 3)
        output = self.src / 'show_COMPLET.mp4'
        result = media.merge_videos([str(p) for p in parts], str(output), 'MERGE show_COMPLET.mp4')
        self.assertTrue(output.exists())
        self.assertEqual(Path(result['output']).name, 'show_COMPLET.mp4')
        self.assertAlmostEqual(_duration(output), 6.0, delta=0.6)
        self.assertEqual(before, [_digest(p) for p in parts], 'a source part changed')
        self.assertEqual([p.name for p in self.src.iterdir() if p.name.startswith('.clustriva-')], [], 'temporary file left behind')

    def test_an_existing_output_is_never_overwritten(self):
        parts = [self._clip(f'show_part0{i}.mp4', 1) for i in (1, 2)]
        output = self.src / 'show_COMPLET.mp4'
        output.write_bytes(b'precious')
        with self.assertRaises(Exception):
            media.merge_videos([str(p) for p in parts], str(output), 'MERGE show_COMPLET.mp4')
        self.assertEqual(output.read_bytes(), b'precious')

    def test_organizer_uses_real_durations_for_short_and_long(self):
        self._clip('clip_short.mp4', 2)
        self._clip('clip_long.mp4', 5)
        engine = Engine(self.base / 'state')
        dst = self.base / 'out'
        dst.mkdir()
        job = engine.scan_sync(self.src, dst, {'orgVideoLength': 'on', 'orgShortSeconds': 3})
        plan = {Path(i['source']).name: i['destination'].replace('\\', '/') for i in engine.list_plan(job['id'], page=1, limit=50)['items']}
        self.assertIn('/Short/', plan['clip_short.mp4'])
        self.assertIn('/Long/', plan['clip_long.mp4'])
        self.assertNotIn('Unknown duration', plan['clip_short.mp4'] + plan['clip_long.mp4'])


@unittest.skipUnless(HAVE_FFMPEG and HAVE_FPCALC, 'ffmpeg, ffprobe and fpcalc are required')
class RealAudioTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='clustriva-real-audio-')
        self.base = Path(self._tmp.name)
        self.src = self.base / 'music'
        self.src.mkdir()

    def tearDown(self):
        Engine.invalidate_dependencies()
        self._tmp.cleanup()

    def _tone(self, name, seed, extra=()):
        result = _run('ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', f'anoisesrc=d=15:c=pink:r=22050:seed={seed}', *extra, str(self.src / name))
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', 'replace'))

    def test_fpcalc_produces_a_fingerprint_for_generated_audio(self):
        self._tone('a.wav', 1)
        result = _run('fpcalc', '-length', '15', str(self.src / 'a.wav'))
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', 'replace'))
        self.assertIn(b'FINGERPRINT=', result.stdout)

    def test_the_same_recording_in_two_formats_matches_and_a_different_one_does_not(self):
        self._tone('song_a.wav', 1)
        self._tone('song_a_copy.flac', 1)
        self._tone('song_b.wav', 7)
        before = {p.name: _digest(p) for p in self.src.iterdir()}
        engine = Engine(self.base / 'state')
        job = engine.start_audio(self.src)
        deadline = time.time() + 120
        status = job['status']
        while status in ('queued', 'running') and time.time() < deadline:
            time.sleep(0.3)
            status = engine.get_job(job['id'])['status']
        self.assertEqual(status, 'completed', engine.get_job(job['id']).get('error'))
        items = engine.audio_matches(job['id'])['items']
        pairs = {frozenset((Path(i['file_a']).name, Path(i['file_b']).name)) for i in items}
        self.assertIn(frozenset(('song_a.wav', 'song_a_copy.flac')), pairs)
        self.assertFalse(any('song_b.wav' in pair for pair in pairs), 'a different recording was matched')
        self.assertEqual(before, {p.name: _digest(p) for p in self.src.iterdir()}, 'the scan changed a file')


if __name__ == '__main__':
    unittest.main()
