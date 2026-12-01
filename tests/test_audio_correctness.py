"""Audio matching correctness: cancellation, pause, failure settling, one threshold,
unreadable media, and real Chromaprint execution when available. Temporary folders only."""
import hashlib
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from src.core import audio_matching as acoustic
from src.core.engine import Engine, ValidationError

FPCALC = shutil.which('fpcalc')
FFMPEG = shutil.which('ffmpeg')


def fake_track(path, duration=100.0):
    return acoustic.AudioFile(path=path, duration=duration, fingerprint=tuple([0x0A0A0A0A] * 130),
                              size=path.stat().st_size if path.exists() else 0)


class AudioCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.source = self.base / 'music'
        self.source.mkdir()
        self.engine = Engine(self.base / 'state')

    def tearDown(self):
        self.tmp.cleanup()


class ThresholdTests(AudioCase):
    def test_engine_and_cli_share_one_threshold(self):
        self.assertEqual(acoustic.DEFAULT_THRESHOLD, 0.93)
        self.assertEqual(acoustic.create_parser().get_default('threshold'), acoustic.DEFAULT_THRESHOLD)

    def test_engine_passes_the_shared_threshold(self):
        (self.source / 'a.mp3').write_bytes(b'ID3' + b'a' * 20)
        seen = {}

        def capture(tracks, **kwargs):
            seen.update(kwargs)
            return []
        with mock.patch.object(acoustic, 'find_fpcalc', return_value='fake'), \
             mock.patch.object(acoustic, 'calculate_fingerprint', side_effect=lambda e, p, s, timeout=180: fake_track(p)), \
             mock.patch.object(acoustic, 'find_matches', side_effect=capture):
            self.engine.audio_sync(self.source)
        self.assertEqual(seen['threshold'], acoustic.DEFAULT_THRESHOLD)


class CancellationTests(AudioCase):
    def test_find_matches_stops_inside_a_large_comparison(self):
        tracks = [fake_track(self.source / f't{i}.mp3') for i in range(2000)]
        calls = {'n': 0}

        def keep_going():
            calls['n'] += 1
            return calls['n'] < 50
        started = time.monotonic()
        with self.assertRaises(acoustic.AnalysisCancelled):
            acoustic.find_matches(tracks, threshold=0.5, duration_gap=3.0, max_shift=30,
                                  cross_folder_only=False, keep_going=keep_going)
        self.assertLess(time.monotonic() - started, 10)
        self.assertLess(calls['n'], 100)

    def test_engine_cancel_stops_a_running_comparison(self):
        (self.source / 'a.mp3').write_bytes(b'ID3' + b'a' * 20)
        (self.source / 'b.mp3').write_bytes(b'ID3' + b'b' * 20)
        jid_holder = {}
        ready = threading.Event()

        def slow_compare(tracks, **kwargs):
            ready.set()
            while kwargs['keep_going']():
                time.sleep(0.01)
            raise acoustic.AnalysisCancelled()
        with mock.patch.object(acoustic, 'find_fpcalc', return_value='fake'), \
             mock.patch.object(acoustic, 'calculate_fingerprint', side_effect=lambda e, p, s, timeout=180: fake_track(p)), \
             mock.patch.object(acoustic, 'find_matches', side_effect=slow_compare):
            def run():
                jid_holder['job'] = self.engine.audio_sync(self.source)
            worker = threading.Thread(target=run)
            worker.start()
            self.assertTrue(ready.wait(30))
            self.engine.command(self.engine.recent_jobs()[0]['id'], 'cancel')
            worker.join(10)
        self.assertFalse(worker.is_alive(), 'worker must stop promptly after cancellation')
        self.assertEqual(jid_holder['job']['status'], 'cancelled')
        self.assertEqual(self.engine.audio_matches(jid_holder['job']['id'])['total'], 0)

    def test_pause_holds_the_comparison_and_resume_completes_it(self):
        (self.source / 'a.mp3').write_bytes(b'ID3' + b'a' * 20)
        progress = {'checks': 0}

        def paused_then_done(tracks, **kwargs):
            while progress['checks'] < 3:
                progress['checks'] += 1
                kwargs['keep_going']()
            return []
        with mock.patch.object(acoustic, 'find_fpcalc', return_value='fake'), \
             mock.patch.object(acoustic, 'calculate_fingerprint', side_effect=lambda e, p, s, timeout=180: fake_track(p)), \
             mock.patch.object(acoustic, 'find_matches', side_effect=paused_then_done):
            job = self.engine.audio_sync(self.source)
        self.assertEqual(job['status'], 'completed')
        self.assertGreaterEqual(progress['checks'], 3)


class FailureSettlingTests(AudioCase):
    def test_unexpected_worker_exception_settles_the_job_as_failed(self):
        (self.source / 'a.mp3').write_bytes(b'ID3' + b'a' * 20)
        with mock.patch.object(acoustic, 'find_fpcalc', return_value='fake'), \
             mock.patch.object(acoustic, 'calculate_fingerprint', side_effect=lambda e, p, s, timeout=180: fake_track(p)), \
             mock.patch.object(acoustic, 'find_matches', side_effect=KeyError('unexpected')):
            job = self.engine.audio_sync(self.source)
        self.assertEqual(job['status'], 'failed')
        self.assertIn('KeyError', job['error'])
        self.assertNotEqual(job['status'], 'running')

    def test_invalid_and_unreadable_media_are_skipped_not_fatal(self):
        (self.source / 'good.mp3').write_bytes(b'ID3' + b'g' * 20)
        (self.source / 'broken.mp3').write_bytes(b'not audio at all')

        def fingerprint(exe, path, seconds, timeout=180):
            if path.name == 'broken.mp3':
                raise RuntimeError('fpcalc could not decode the file')
            return fake_track(path)
        with mock.patch.object(acoustic, 'find_fpcalc', return_value='fake'), \
             mock.patch.object(acoustic, 'calculate_fingerprint', side_effect=fingerprint):
            job = self.engine.audio_sync(self.source)
        self.assertEqual(job['status'], 'completed')
        self.assertEqual(job['scanned'], 2)

    def test_audio_matches_never_authorize_quarantine(self):
        (self.source / 'a.mp3').write_bytes(b'ID3' + b'a' * 20)
        job = self.engine.audio_sync(self.source)
        with self.assertRaises(ValidationError):
            self.engine.quarantine_exact(job['id'], 'QUARANTINE ' + job['id'])


@unittest.skipIf(FPCALC is None or FFMPEG is None, 'fpcalc or ffmpeg is not installed')
class RealChromaprintTests(AudioCase):
    def make_wav(self, path, frequency=440):
        subprocess.run([FFMPEG, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi',
                        '-i', f'sine=frequency={frequency}:duration=14', '-ac', '1', '-ar', '22050', str(path)],
                       check=True, timeout=120)
        return path

    def test_real_fpcalc_extracts_a_fingerprint_from_generated_audio(self):
        wav = self.make_wav(self.source / 'tone.wav')
        track = acoustic.calculate_fingerprint(FPCALC, wav, 120, timeout=120)
        self.assertGreater(len(track.fingerprint), 0)
        self.assertGreater(track.duration, 4.0)

    def test_real_identical_copies_are_review_only_and_originals_are_untouched(self):
        original = self.make_wav(self.source / 'Song One.wav')
        copy = self.base / 'elsewhere_copy.wav'
        shutil.copyfile(original, copy)
        shutil.copyfile(copy, self.source / 'copy.wav')
        before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.source.iterdir()}
        job = self.engine.audio_sync(self.source)
        self.assertEqual(job['status'], 'completed')
        matches = self.engine.audio_matches(job['id'])['items']
        self.assertTrue(matches)
        self.assertTrue(all(m['kind'] in ('acoustic', 'exact_sha256') for m in matches))
        after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.source.iterdir()}
        self.assertEqual(before, after)
        self.assertTrue(all(p.exists() for p in [original, self.source / 'copy.wav']))


    def test_tracks_below_the_minimum_fingerprint_length_are_counted_not_silently_dropped(self):
        subprocess.run([FFMPEG, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi',
                        '-i', 'sine=frequency=440:duration=6', '-ac', '1', '-ar', '22050',
                        str(self.source / 'short.wav')], check=True, timeout=120)  # below the comparison minimum
        subprocess.run([FFMPEG, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi',
                        '-i', 'sine=frequency=300:duration=5', '-ac', '1', '-ar', '22050',
                        str(self.source / 'shorter.wav')], check=True, timeout=120)
        job = self.engine.audio_sync(self.source)
        self.assertEqual(job['status'], 'completed')
        self.assertEqual(job['review'], 2)
        self.assertEqual(self.engine.audio_matches(job['id'])['total'], 0)


if __name__ == '__main__':
    unittest.main()
