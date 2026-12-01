"""Date provenance and the filesystem-date fallback policy.

Real metadata fixtures are generated in temporary folders (PIL EXIF, real FFmpeg container
metadata). Tests that need an optional tool are skipped when it is unavailable.
"""
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

from src.core.engine import Engine, Config, ValidationError, plan_destination

try:
    from PIL import Image
except ImportError:  # pragma: no cover - optional dependency
    Image = None

FFMPEG = shutil.which('ffmpeg')
EPOCH_2019 = datetime(2019, 3, 4, 12, 0, tzinfo=timezone.utc).timestamp()
EPOCH_NOW_ISH = time.time()


def make_jpeg(path: Path, exif_datetime=None):
    image = Image.new('RGB', (16, 16), (120, 40, 200))
    if exif_datetime is None:
        image.save(path, 'JPEG')
        return
    exif = Image.Exif()
    sub = exif.get_ifd(0x8769)  # Exif sub-IFD holds DateTimeOriginal (0x9003 = 36867)
    sub[36867] = exif_datetime
    exif[306] = exif_datetime
    image.save(path, 'JPEG', exif=exif)


def make_video(path: Path, creation_time=None, seconds=1):
    cmd = [FFMPEG, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi',
           '-i', f'testsrc=duration={seconds}:size=64x48:rate=5', '-c:v', 'mpeg4']
    if creation_time:
        cmd += ['-metadata', f'creation_time={creation_time}']
    cmd.append(str(path))
    subprocess.run(cmd, check=True, timeout=120, capture_output=True)


class DateCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        # macOS exposes the same temporary directory through both /var and
        # /private/var. The engine deliberately persists canonical paths, so
        # make the fixture canonical before comparing destination ancestry.
        self.base = Path(self.tmp.name).resolve()
        self.src = self.base / 'in'
        self.dst = self.base / 'out'
        self.src.mkdir()
        self.dst.mkdir()
        self.engine = Engine(self.base / 'state')

    def tearDown(self):
        self.tmp.cleanup()

    def set_mtime(self, path: Path, epoch: float):
        os.utime(path, (epoch, epoch))

    def plan_for(self, options):
        job = self.engine.scan_sync(self.src, self.dst, options)
        rows = self.engine.list_plan(job['id'], 1, 200)['items']
        return {Path(r['source']).name: r for r in rows}

    def destination_parts(self, row):
        return Path(row['destination']).relative_to(self.dst).parts


@unittest.skipIf(Image is None, 'Pillow is not installed')
class PictureDateTests(DateCase):
    def test_exif_capture_date_is_used_and_marked_as_embedded(self):
        make_jpeg(self.src / 'trip.jpg', exif_datetime='2015:06:01 10:00:00')
        self.set_mtime(self.src / 'trip.jpg', EPOCH_NOW_ISH)  # copied file: mtime is meaningless
        row = self.plan_for({'orgPictureDate': 'month'})['trip.jpg']
        self.assertEqual(row['status'], 'ready')
        self.assertEqual(row['metadata']['date_source'], 'exif_capture')
        self.assertEqual(self.destination_parts(row)[-3:-1], ('2015', '06'))

    def test_copied_picture_with_changed_mtime_keeps_exif_date(self):
        make_jpeg(self.src / 'copy.jpg', exif_datetime='2011:01:09 08:30:00')
        self.set_mtime(self.src / 'copy.jpg', EPOCH_2019)
        row = self.plan_for({'orgPictureDate': 'year'})['copy.jpg']
        self.assertEqual(row['metadata']['year'], '2011')
        self.assertEqual(row['metadata']['date_source'], 'exif_capture')

    def test_missing_exif_is_review_by_default_and_never_placed_by_mtime(self):
        make_jpeg(self.src / 'plain.jpg')
        self.set_mtime(self.src / 'plain.jpg', EPOCH_2019)
        row = self.plan_for({'orgPictureDate': 'year'})['plain.jpg']
        self.assertEqual(row['status'], 'review')
        self.assertEqual(row['metadata'].get('date_source'), 'unknown')
        self.assertNotIn('2019', self.destination_parts(row))
        self.assertIn('Unknown date', self.destination_parts(row))
        self.assertIn('modification time', row['reason'])

    def test_user_opt_in_accepts_filesystem_mtime_fallback(self):
        make_jpeg(self.src / 'plain.jpg')
        self.set_mtime(self.src / 'plain.jpg', EPOCH_2019)
        row = self.plan_for({'orgPictureDate': 'year', 'orgAcceptFsDates': 'on'})['plain.jpg']
        self.assertEqual(row['status'], 'ready')
        self.assertEqual(row['metadata']['date_source'], 'filesystem_mtime')
        self.assertEqual(self.destination_parts(row)[-2], '2019')

    def test_garbage_exif_value_is_never_invented_into_a_date(self):
        make_jpeg(self.src / 'junk.jpg', exif_datetime='0000:00:00 00:00:00')
        self.set_mtime(self.src / 'junk.jpg', EPOCH_2019)
        row = self.plan_for({'orgPictureDate': 'year'})['junk.jpg']
        self.assertNotEqual(row['metadata'].get('date_source'), 'exif_capture')
        self.assertEqual(row['status'], 'review')


@unittest.skipIf(FFMPEG is None, 'ffmpeg is not installed')
class VideoDateTests(DateCase):
    def test_container_creation_time_is_used(self):
        make_video(self.src / 'clip.mp4', creation_time='2017-08-09T10:00:00Z')
        self.set_mtime(self.src / 'clip.mp4', EPOCH_NOW_ISH)
        row = self.plan_for({'orgVideoDate': 'year'})['clip.mp4']
        self.assertEqual(row['status'], 'ready')
        self.assertEqual(row['metadata']['date_source'], 'video_container')
        self.assertEqual(row['metadata']['year'], '2017')

    def test_video_without_container_date_is_review(self):
        make_video(self.src / 'nodate.mp4')
        self.set_mtime(self.src / 'nodate.mp4', EPOCH_2019)
        row = self.plan_for({'orgVideoDate': 'year'})['nodate.mp4']
        self.assertEqual(row['status'], 'review')
        self.assertIn('Unknown date', self.destination_parts(row))

    def test_short_long_threshold_is_inclusive_and_keeps_date_layout(self):
        make_video(self.src / 'short.mp4', creation_time='2017-08-09T10:00:00Z', seconds=1)
        row = self.plan_for({'orgVideoLength': 'on', 'orgVideoDate': 'month', 'orgVideoOrder': 'length'})['short.mp4']
        self.assertEqual(self.destination_parts(row)[1:], ('Short', '2017', '08', 'short.mp4'))


class DatePolicyUnitTests(unittest.TestCase):
    def test_default_configuration_does_not_accept_filesystem_dates(self):
        self.assertEqual(Config()['orgAcceptFsDates'], 'off')

    def test_invalid_fallback_setting_is_rejected(self):
        with self.assertRaises(ValidationError):
            Config({'orgAcceptFsDates': 'maybe'})

    def test_short_threshold_default_is_sixty_seconds_inclusive(self):
        self.assertEqual(Config()['orgShortSeconds'], 60)
        dest = Path('/out')
        opts = {'orgVideoLength': 'on'}
        self.assertIn('Short', plan_destination('a.mp4', opts, {'duration': 60.0}, dest).parts)
        self.assertIn('Long', plan_destination('a.mp4', opts, {'duration': 60.5}, dest).parts)

    def test_unknown_date_folder_is_used_when_no_date_is_known(self):
        dest = Path('/out')
        parts = plan_destination('a.jpg', {'orgPictureDate': 'year'}, {}, dest).parts
        self.assertIn('Unknown date', parts)

    def test_ordinary_extension_organization_is_unchanged(self):
        dest = Path('/out')
        self.assertEqual(plan_destination('note.docx', {}, {}, dest).parts[-2:], ('Documents', 'note.docx'))


if __name__ == '__main__':
    unittest.main()
