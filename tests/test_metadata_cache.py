"""Persistent media metadata cache. Generated fixtures in temporary folders only.

The cache stores raw probe outputs keyed by file identity (path, size, mtime) and parser version.
It never stores decisions: the Round 4 date policy is applied after the cache is read.
"""
import contextlib
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from src.core import engine as engine_module
from src.core.engine import Engine

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None
FFMPEG = shutil.which('ffmpeg')
EPOCH_2019 = datetime(2019, 3, 4, tzinfo=timezone.utc).timestamp()


def make_video(path, creation_time=None):
    cmd = [FFMPEG, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc=duration=1:size=64x48:rate=5',
           '-c:v', 'mpeg4']
    if creation_time:
        cmd += ['-metadata', f'creation_time={creation_time}']
    subprocess.run(cmd + [str(path)], check=True, timeout=120, capture_output=True)


class CacheCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.src = self.base / 'in'
        self.dst = self.base / 'out'
        self.src.mkdir()
        self.dst.mkdir()
        self.engine = Engine(self.base / 'state')
        self.calls = {'ffprobe': 0, 'pillow': 0}
        self.real_probe = engine_module._media_probe
        self.real_capture = engine_module._photo_capture_time

    def tearDown(self):
        self.tmp.cleanup()

    def counting(self):
        def probe(path):
            self.calls['ffprobe'] += 1
            return self.real_probe(path)

        def capture(path):
            self.calls['pillow'] += 1
            return self.real_capture(path)
        return [mock.patch.object(engine_module, '_media_probe', side_effect=probe),
                mock.patch.object(engine_module, '_photo_capture_time', side_effect=capture)]

    def scan(self, options):
        patches = self.counting()
        for p in patches:
            p.start()
        try:
            job = self.engine.scan_sync(self.src, self.dst, options)
        finally:
            for p in patches:
                p.stop()
        return {Path(r['source']).name: r for r in self.engine.list_plan(job['id'], 1, 200)['items']}


@unittest.skipIf(FFMPEG is None, 'ffmpeg not installed')
class VideoCacheTests(CacheCase):
    def test_first_scan_probes_and_unchanged_second_scan_reuses_the_cache(self):
        make_video(self.src / 'a.mp4', creation_time='2017-08-09T10:00:00Z')
        make_video(self.src / 'b.mp4')
        self.scan({'orgVideoDate': 'year', 'orgVideoLength': 'on'})
        self.assertEqual(self.calls['ffprobe'], 2)
        rows = self.scan({'orgVideoDate': 'year', 'orgVideoLength': 'on'})
        self.assertEqual(self.calls['ffprobe'], 2, 'unchanged files must not be probed again')
        self.assertEqual(rows['a.mp4']['metadata']['date_source'], 'video_container')

    def test_modified_file_is_probed_again(self):
        make_video(self.src / 'a.mp4', creation_time='2017-08-09T10:00:00Z')
        self.scan({'orgVideoDate': 'year'})
        make_video(self.src / 'a.mp4', creation_time='2020-01-02T10:00:00Z')  # new content, new mtime/size
        rows = self.scan({'orgVideoDate': 'year'})
        self.assertEqual(self.calls['ffprobe'], 2)
        self.assertEqual(rows['a.mp4']['metadata']['year'], '2020')

    def test_invalid_media_is_not_treated_as_valid_metadata(self):
        (self.src / 'broken.mp4').write_bytes(b'not a video at all')
        rows = self.scan({'orgVideoDate': 'year'})
        self.assertEqual(rows['broken.mp4']['status'], 'review')
        self.assertNotIn('2017', str(rows['broken.mp4']['metadata']))

    def test_different_options_use_the_same_probe_but_organize_correctly(self):
        make_video(self.src / 'short.mp4', creation_time='2017-08-09T10:00:00Z')
        short = self.scan({'orgVideoLength': 'on', 'orgShortSeconds': 60})['short.mp4']
        self.assertIn('Short', Path(short['destination']).parts)
        plain = self.scan({'orgVideoLength': 'off'})['short.mp4']
        self.assertNotIn('Short', Path(plain['destination']).parts)
        self.assertEqual(self.calls['ffprobe'], 1, 'configuration changes must reuse the cached probe')

    def test_corrupted_cache_entry_is_ignored_and_never_moves_a_file_by_mtime(self):
        make_video(self.src / 'a.mp4', creation_time='2017-08-09T10:00:00Z')
        self.scan({'orgVideoDate': 'year'})
        with contextlib.closing(sqlite3.connect(self.engine.database)) as db:
            db.execute("UPDATE media_cache SET data='{truncated'")
            db.commit()
        rows = self.scan({'orgVideoDate': 'year'})
        self.assertEqual(rows['a.mp4']['metadata']['year'], '2017')
        self.assertEqual(rows['a.mp4']['metadata']['date_source'], 'video_container')

    def test_parser_version_change_invalidates_entries(self):
        make_video(self.src / 'a.mp4', creation_time='2017-08-09T10:00:00Z')
        self.scan({'orgVideoDate': 'year'})
        with mock.patch.object(engine_module, 'MEDIA_PARSER_VERSION', engine_module.MEDIA_PARSER_VERSION + 1):
            self.scan({'orgVideoDate': 'year'})
        self.assertEqual(self.calls['ffprobe'], 2)


@unittest.skipIf(Image is None, 'Pillow not installed')
class PictureCacheTests(CacheCase):
    def test_exif_provenance_survives_the_cache(self):
        image = Image.new('RGB', (16, 16), (1, 2, 3))
        exif = Image.Exif()
        exif.get_ifd(0x8769)[36867] = '2015:06:01 10:00:00'
        image.save(self.src / 'trip.jpg', 'JPEG', exif=exif)
        os.utime(self.src / 'trip.jpg', (EPOCH_2019, EPOCH_2019))
        first = self.scan({'orgPictureDate': 'year'})['trip.jpg']
        second = self.scan({'orgPictureDate': 'year'})['trip.jpg']
        self.assertEqual(first['metadata'], second['metadata'])
        self.assertEqual(second['metadata']['date_source'], 'exif_capture')
        self.assertEqual(second['metadata']['year'], '2015')
        self.assertEqual(self.calls['pillow'], 1)

    def test_mtime_fallback_is_never_cached_as_a_capture_date(self):
        image = Image.new('RGB', (16, 16), (9, 9, 9))
        image.save(self.src / 'plain.jpg', 'JPEG')
        os.utime(self.src / 'plain.jpg', (EPOCH_2019, EPOCH_2019))
        row = self.scan({'orgPictureDate': 'year'})['plain.jpg']
        self.assertEqual(row['status'], 'review')
        self.assertEqual(row['metadata'].get('date_source'), 'unknown')


class CacheSchemaTests(CacheCase):
    def test_cache_table_exists_in_the_state_database(self):
        with contextlib.closing(sqlite3.connect(self.engine.database)) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn('media_cache', tables)


if __name__ == '__main__':
    unittest.main()
