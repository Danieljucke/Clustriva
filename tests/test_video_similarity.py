"""Similar videos: same footage at another size or quality, found from sampled frames and SHA-256."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from src.core import video_similarity as sim
from src.core.engine import Engine, ValidationError


def frame(pattern):
    """A 9x8 grey frame as raw bytes."""
    return bytes(pattern(x, y) % 256 for y in range(8) for x in range(9))


RAMP = frame(lambda x, y: x * 25 + y)
CHECK = frame(lambda x, y: 255 if (x + y) % 2 else 0)
FLAT = frame(lambda x, y: 128)


def video(name, frames, duration=10.0, sha=None, size=100, width=640, height=480):
    return {'path': name, 'hashes': [sim.frame_hash(f) for f in frames], 'duration': duration,
            'sha256': sha or name, 'size_bytes': size, 'width': width, 'height': height}


class PureLogicTests(unittest.TestCase):
    def test_frame_hash_ignores_small_noise_and_rejects_wrong_input(self):
        noisy = bytes(min(255, b + 2) for b in RAMP)
        self.assertEqual(sim.frame_hash(RAMP), sim.frame_hash(noisy))
        self.assertNotEqual(sim.frame_hash(RAMP), sim.frame_hash(CHECK))
        with self.assertRaises(ValueError):
            sim.frame_hash(b'short')

    def test_blank_frames_carry_no_evidence(self):
        self.assertIsNone(sim.frame_hash(FLAT))

    def test_identical_bytes_are_exact_and_same_frames_are_near(self):
        a = video('a', [RAMP, CHECK, RAMP, CHECK], sha='same')
        b = video('b', [RAMP, CHECK, RAMP, CHECK], sha='same')
        c = video('c', [RAMP, CHECK, RAMP, CHECK], width=320, height=240)
        groups = sim.group([a, b, c])
        self.assertEqual(len(groups), 1)
        tiers = {m['path']: m['tier'] for m in groups[0]}
        self.assertEqual((tiers['b'], tiers['c']), ('exact', 'near_identical'))

    def test_the_original_name_is_offered_first_not_the_copy(self):
        frames = [RAMP, CHECK, RAMP, CHECK]
        groups = sim.group([video('v/Party - Copy.mp4', frames, sha='same'), video('v/Party.mp4', frames, sha='same')])
        self.assertEqual([m['path'] for m in groups[0]], ['v/Party.mp4', 'v/Party - Copy.mp4'])
        self.assertEqual(groups[0][0]['tier'], 'best')

    def test_different_length_or_pictures_are_not_grouped(self):
        base = video('a', [RAMP, CHECK, RAMP, CHECK])
        longer = video('b', [RAMP, CHECK, RAMP, CHECK], duration=25.0)
        other = video('c', [CHECK, RAMP, CHECK, RAMP])
        self.assertEqual(sim.group([base, longer, other]), [])

    def test_too_few_informative_frames_never_matches(self):
        a = video('a', [FLAT, FLAT, FLAT, RAMP])
        b = video('b', [FLAT, FLAT, FLAT, RAMP])
        self.assertEqual(sim.group([a, b]), [])


@unittest.skipIf(shutil.which('ffmpeg') is None or shutil.which('ffprobe') is None, 'ffmpeg not installed')
class RealVideoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.base = Path(cls.temp.name).resolve()
        cls.source = cls.base / 'videos'
        cls.source.mkdir()
        run = lambda *a: subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', *a], check=True, timeout=120)
        run('-f', 'lavfi', '-i', 'testsrc2=size=640x480:rate=25:duration=8', '-c:v', 'mpeg4', '-q:v', '3', str(cls.source / 'party.mp4'))
        run('-i', str(cls.source / 'party.mp4'), '-vf', 'scale=320:240', '-q:v', '8', str(cls.source / 'party small.mp4'))
        shutil.copy(cls.source / 'party.mp4', cls.source / 'party - Copy.mp4')
        run('-f', 'lavfi', '-i', 'mandelbrot=size=640x480:rate=25', '-t', '8', '-c:v', 'mpeg4', str(cls.source / 'other.mp4'))
        (cls.source / 'broken.mp4').write_bytes(b'not a video')

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def scan(self):
        engine = Engine(self.base / ('state-' + self.id().split('.')[-1]))
        job = engine.videos_sync(self.source)
        return engine, job

    def test_finds_the_resized_and_copied_video_only(self):
        engine, job = self.scan()
        self.assertEqual(job['status'], 'completed')
        self.assertEqual(job['review'], 1)                     # the broken file is counted, not hidden
        result = engine.video_groups(job['id'])
        self.assertEqual(result['total'], 1)
        names = sorted(Path(f['path']).name for f in result['items'][0]['files'])
        self.assertEqual(names, ['party - Copy.mp4', 'party small.mp4', 'party.mp4'])

    def test_set_aside_keeps_the_chosen_video_and_undo_restores(self):
        engine, job = self.scan()
        item = engine.video_groups(job['id'])['items'][0]
        keep = next(i for i, f in enumerate(item['files']) if Path(f['path']).name == 'party.mp4')
        result = engine.set_aside_similar(job['id'], 'SET ASIDE ' + job['id'], {str(item['id']): keep})
        self.assertEqual(result['quarantined'], 2)
        self.assertEqual(sorted(p.name for p in self.source.iterdir()), ['broken.mp4', 'other.mp4', 'party.mp4'])
        restored = engine.restore_duplicates(job['id'], 'RESTORE ' + job['id'])
        self.assertEqual(restored['restored'], 2)

    def test_scanning_changes_nothing(self):
        before = {p.name: p.stat().st_mtime_ns for p in self.source.iterdir()}
        self.scan()
        self.assertEqual(before, {p.name: p.stat().st_mtime_ns for p in self.source.iterdir()})


if __name__ == '__main__':
    unittest.main()
