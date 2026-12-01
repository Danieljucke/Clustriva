"""Windows filename safety and FFmpeg concatenation correctness.

Real FFmpeg fixtures are generated in temporary folders and skipped when FFmpeg is absent.
Unsafe names are reported for review, never silently renamed.
"""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from src.core import windows_names as wn
from src.core import media
from src.core.engine import Engine, ValidationError

FFMPEG = shutil.which('ffmpeg')
FFPROBE = shutil.which('ffprobe')


class NameRuleTests(unittest.TestCase):
    def test_reserved_device_names_are_rejected_with_or_without_extension(self):
        for name in ['CON', 'con.txt', 'NUL.tar.gz', 'COM1.pdf', 'lpt9', 'PRN', 'AUX.mp3', 'COM0']:
            if name == 'COM0':
                self.assertIsNone(wn.name_problem(name))  # COM0 is not reserved
                continue
            with self.subTest(name=name):
                self.assertIsNotNone(wn.name_problem(name))

    def test_trailing_dot_or_space_is_rejected(self):
        self.assertIsNotNone(wn.name_problem('report.'))
        self.assertIsNotNone(wn.name_problem('report '))

    def test_invalid_characters_and_control_characters_are_rejected(self):
        for name in ['bad<name.pdf', 'bad>name', 'bad:name', 'bad"name', 'bad|name', 'bad?name', 'bad*name', 'bad\x01name']:
            with self.subTest(name=name):
                self.assertIsNotNone(wn.name_problem(name))

    def test_ordinary_names_pass(self):
        for name in ['report.pdf', "Clip's 1.mp4", 'Été café 2.mp4', 'Ampersand & Co.mp3', 'COM10.txt']:
            with self.subTest(name=name):
                self.assertIsNone(wn.name_problem(name))

    def test_overlong_component_is_rejected(self):
        self.assertIsNotNone(wn.name_problem('a' * 256 + '.pdf'))

    def test_overlong_path_is_rejected_for_review(self):
        long_root = Path('C:/') / ('segment' * 20) / ('deeper' * 20)
        self.assertIsNotNone(wn.path_problem(long_root / 'file.pdf'))
        self.assertIsNone(wn.path_problem(Path('C:/short/file.pdf')))

    def test_collision_key_folds_case_and_unicode_normalization(self):
        self.assertEqual(wn.collision_key(Path('C:/x/Cafe\u0301.pdf')), wn.collision_key(Path('C:/x/Café.pdf')))
        self.assertEqual(wn.collision_key(Path('C:/x/A.PDF')), wn.collision_key(Path('C:/x/a.pdf')))
        self.assertNotEqual(wn.collision_key(Path('C:/x/a.pdf')), wn.collision_key(Path('C:/x/b.pdf')))


class ScanSafetyTests(unittest.TestCase):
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

    def test_normalization_variants_in_one_destination_are_flagged_for_review(self):
        (self.src / 'Cafe\u0301.pdf').write_bytes(b'nfd')
        (self.src / 'Café.pdf').write_bytes(b'nfc')
        if len(list(self.src.iterdir())) != 2:
            self.skipTest('host filesystem normalizes canonically equivalent filenames')
        job = self.engine.scan_sync(self.src, self.dst, {})
        rows = self.engine.list_plan(job['id'], 1, 50)['items']
        statuses = sorted(r['status'] for r in rows)
        self.assertEqual(statuses, ['ready', 'review'])
        review = [r for r in rows if r['status'] == 'review'][0]
        self.assertIn('collision', review['reason'].lower())

    def test_overlong_destination_path_goes_to_review_not_rename(self):
        base_length = len(str(self.base.resolve() / 'Documents' / 'report.pdf'))
        padding = max(10, wn.MAX_PATH - base_length + 1)
        long_dst = self.base / ('d' * (padding // 2)) / ('e' * (padding - padding // 2))
        long_dst.mkdir(parents=True)
        (self.src / 'report.pdf').write_bytes(b'x')
        job = self.engine.scan_sync(self.src, long_dst, {})
        row = self.engine.list_plan(job['id'], 1, 10)['items'][0]
        self.assertEqual(row['status'], 'review')
        self.assertIn('path', row['reason'].lower())
        self.assertEqual(Path(row['destination']).name, 'report.pdf')  # never silently renamed


@unittest.skipIf(FFMPEG is None or FFPROBE is None, 'ffmpeg/ffprobe not installed')
class ConcatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def clip(self, name, size='64x48', seconds=1):
        path = self.base / name
        subprocess.run([FFMPEG, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi',
                        '-i', f'testsrc=duration={seconds}:size={size}:rate=5', '-c:v', 'mpeg4', str(path)],
                       check=True, timeout=120)
        return path

    def duration(self, path):
        out = subprocess.run([FFPROBE, '-v', 'error', '-show_entries', 'format=duration', '-of', 'json', str(path)],
                             capture_output=True, text=True, timeout=60).stdout
        return float(json.loads(out)['format']['duration'])

    def test_apostrophes_spaces_and_unicode_in_part_names_join_correctly(self):
        names = ["Clip's 1.mp4", 'Été café 2.mp4', 'Plain 3.mp4', 'Ampersand & Co 4.mp4']
        parts = [self.clip(n) for n in names]
        result = media.merge_videos([str(p) for p in parts], str(self.base / 'joined.mp4'), 'MERGE joined.mp4')
        self.assertEqual(result['part_count'], 4)
        self.assertAlmostEqual(self.duration(self.base / 'joined.mp4'), 4.0, delta=0.3)
        self.assertTrue(all(p.exists() for p in parts))

    def test_incompatible_parts_name_the_actual_difference(self):
        first = self.clip('one.mp4', size='64x48')
        second = self.clip('two.mp4', size='32x24')
        with self.assertRaises(ValidationError) as ctx:
            media.merge_videos([str(first), str(second)], str(self.base / 'out.mp4'), 'MERGE out.mp4')
        message = str(ctx.exception)
        self.assertIn('two.mp4', message)
        self.assertTrue('width' in message or 'height' in message)
        self.assertFalse((self.base / 'out.mp4').exists())

    def test_unsafe_output_name_is_refused_before_ffmpeg_runs(self):
        first = self.clip('a1.mp4')
        second = self.clip('a2.mp4')
        for bad in ['CON.mp4', 'trailing.mp4.']:
            with self.subTest(output=bad), self.assertRaises(ValidationError):
                media.merge_videos([str(first), str(second)], str(self.base / bad), f'MERGE {bad}')
        self.assertTrue(first.exists() and second.exists())


class MergeGuardTests(unittest.TestCase):
    def test_output_with_reserved_name_is_rejected_without_ffmpeg(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            first = base / 'a1.mp4'
            second = base / 'a2.mp4'
            first.write_bytes(b'x')
            second.write_bytes(b'y')
            from unittest import mock
            with mock.patch.object(media.shutil, 'which', return_value='ffmpeg'), \
                 self.assertRaises(ValidationError):
                media.merge_videos([str(first), str(second)], str(base / 'NUL.mp4'), 'MERGE NUL.mp4')


if __name__ == '__main__':
    unittest.main()
