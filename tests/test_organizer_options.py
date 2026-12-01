"""Organizer options contract.

Locks the backend behaviour the live Organizer relies on: defaults, validation, the inclusive 60-second Short
threshold, configurable thresholds, video and picture nesting, and filesystem-date fallback that is OFF by default
and visibly review-only when the date is unknown. Disposable folders only.
"""
import os
import tempfile
import time
import unittest
from pathlib import Path

from src.core.engine import Config, Engine, ValidationError, plan_destination

DEST = Path('D:/Organized')


class ConfigurationTests(unittest.TestCase):
    def test_defaults_are_short_60_inclusive_and_fallback_off(self):
        cfg = Config({})
        self.assertEqual(cfg['orgShortSeconds'], 60)
        self.assertEqual(cfg['orgAcceptFsDates'], 'off')
        self.assertEqual(cfg['orgVideoLength'], 'off')
        self.assertEqual(cfg['orgPictureCategory'], 'off')

    def test_invalid_threshold_and_fallback_values_are_refused(self):
        for bad in ({'orgShortSeconds': 0}, {'orgShortSeconds': 86401}, {'orgShortSeconds': '60'}):
            with self.assertRaises(ValidationError, msg=str(bad)):
                Config(bad)
        with self.assertRaises(ValidationError):
            Config({'orgAcceptFsDates': 'maybe'})
        with self.assertRaises(ValidationError):
            Config({'unknown': 1})


class VideoPlacementTests(unittest.TestCase):
    def _video(self, duration, values):
        return plan_destination('clip.mp4', {'orgVideoLength': 'on', **values},
                                {'duration': duration, 'year': 2021, 'month': '05'}, DEST)

    def test_sixty_seconds_is_short_and_sixty_point_one_is_long(self):
        self.assertEqual(self._video(60.0, {}).parts[-2], 'Short')
        self.assertEqual(self._video(60.1, {}).parts[-2], 'Long')

    def test_configured_threshold_changes_the_boundary(self):
        self.assertEqual(self._video(4.0, {'orgShortSeconds': 3}).parts[-2], 'Long')
        self.assertEqual(self._video(2.0, {'orgShortSeconds': 3}).parts[-2], 'Short')

    def test_length_then_date_and_date_then_length_nest_as_configured(self):
        length_first = self._video(10.0, {'orgVideoDate': 'month', 'orgVideoOrder': 'length'})
        date_first = self._video(10.0, {'orgVideoDate': 'month', 'orgVideoOrder': 'date'})
        self.assertEqual(length_first.parts[-4:], ('Short', '2021', '05', 'clip.mp4'))
        self.assertEqual(date_first.parts[-4:], ('2021', '05', 'Short', 'clip.mp4'))

    def test_unknown_duration_is_reviewed_not_guessed(self):
        target = plan_destination('clip.mp4', {'orgVideoLength': 'on'}, {'duration': None}, DEST)
        self.assertIn('Unknown duration', target.parts)


class DocumentAndPictureTests(unittest.TestCase):
    def test_documents_are_flat_by_default_and_grouped_by_subtype_when_chosen(self):
        flat = plan_destination('report.pdf', {}, {}, DEST)
        self.assertEqual(flat.parts[-2], 'Documents')
        by_type = plan_destination('report.pdf', {'orgDocs': 'bytype'}, {}, DEST)
        self.assertEqual(by_type.parts[-3:-1], ('Documents', 'PDF'))

    def test_picture_year_month_uses_the_date_and_unknown_dates_are_visible(self):
        dated = plan_destination('shot.jpg', {'orgPictureDate': 'month'}, {'year': 2021, 'month': '05'}, DEST)
        self.assertEqual(dated.parts[-3:], ('2021', '05', 'shot.jpg'))
        undated = plan_destination('shot.jpg', {'orgPictureDate': 'month'}, {}, DEST)
        self.assertIn('Unknown date', undated.parts)


class FilesystemDateFallbackScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='clustriva-orgdate-')
        base = Path(self.tmp.name)
        self.src, self.dst = base / 'in', base / 'out'
        self.src.mkdir()
        self.dst.mkdir()
        self.picture = self.src / 'shot.jpg'
        self.picture.write_bytes(b'not really a jpeg, no embedded date')
        stamp = time.mktime((2021, 5, 7, 12, 0, 0, 0, 0, -1))
        os.utime(self.picture, (stamp, stamp))
        self.engine = Engine(base / 'state')

    def tearDown(self):
        self.tmp.cleanup()

    def test_fallback_is_off_by_default_and_the_file_is_review_only(self):
        job = self.engine.scan_sync(self.src, self.dst, {'orgPictureDate': 'month'})
        row = self.engine.list_plan(job['id'], 1, 10)['items'][0]
        self.assertEqual(row['status'], 'review')
        self.assertIn('Unknown date', row['destination'])
        self.assertNotEqual(row['metadata'].get('date_source'), 'filesystem_mtime')

    def test_fallback_on_uses_the_modified_date_and_is_labelled_as_such(self):
        job = self.engine.scan_sync(self.src, self.dst, {'orgPictureDate': 'month', 'orgAcceptFsDates': 'on'})
        row = self.engine.list_plan(job['id'], 1, 10)['items'][0]
        self.assertEqual(row['metadata'].get('date_source'), 'filesystem_mtime')
        self.assertIn(os.sep.join(['2021', '05']), row['destination'].replace('/', os.sep))


if __name__ == '__main__':
    unittest.main()
