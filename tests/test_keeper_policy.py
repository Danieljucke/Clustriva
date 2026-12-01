"""Neutral keeper policy for exact-duplicate groups.

Before the change, a copy inside a 'Music' folder ranked first for every file type. These tests first record
that behaviour (RED), then pin the neutral policy 'neutral-v1' (see src/core/keeper.py and API_CONTRACTS.md).

Safety properties also tested here: a job scanned under an older policy cannot be quarantined without a new
review, and quarantine never leaves a group without a verified surviving copy.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from src.core import keeper
from src.core.engine import Engine, ValidationError


class NeutralOrderingTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.gettempdir()) / 'clustriva-keeper-policy'

    def test_music_folder_does_not_win_for_unrelated_file_types(self):
        # A video copied into a Music folder under a numeric name must not beat a descriptive video elsewhere.
        in_music = self.base / 'Music' / '0001.mp4'
        descriptive = self.base / 'Videos' / 'Holiday beach trip.mp4'
        self.assertEqual(keeper.recommend([in_music, descriptive]), descriptive)

    def test_descriptive_names_beat_generic_names_in_any_folder(self):
        generic = self.base / 'archive' / '00001.pdf'
        descriptive = self.base / 'archive' / 'Annual budget review.pdf'
        self.assertEqual(keeper.recommend([generic, descriptive]), descriptive)

    def test_copy_markers_lose_to_the_original_name(self):
        original = self.base / 'docs' / 'report.pdf'
        marked = self.base / 'docs' / 'report (1).pdf'
        copied = self.base / 'docs' / 'report - Copy.pdf'
        self.assertEqual(keeper.recommend([marked, copied, original]), original)

    def test_copy_marker_outweighs_a_more_descriptive_name(self):
        original = self.base / 'docs' / 'CV.pdf'
        marked = self.base / 'docs' / 'Curriculum vitae - Copy.pdf'
        self.assertEqual(keeper.recommend([marked, original]), original)

    def test_localized_and_separator_copy_markers_are_recognized(self):
        original = self.base / 'docs' / 'notes.txt'
        variants = [self.base / 'docs' / name for name in
                    ('notes_copy.txt', 'notes-copy.txt', 'notes (copy 2).txt', 'notes Copie.txt')]
        for variant in variants:
            with self.subTest(variant=variant.name):
                self.assertEqual(keeper.recommend([variant, original]), original)

    def test_older_file_wins_after_name_rules_tie(self):
        with tempfile.TemporaryDirectory(prefix='clustriva-keeper-age-') as tmp:
            older = Path(tmp) / 'b' / 'same-name.txt'
            newer = Path(tmp) / 'a' / 'same-name.txt'
            older.parent.mkdir(); newer.parent.mkdir()
            older.write_text('same'); newer.write_text('same')
            os.utime(older, ns=(1_000_000_000, 1_000_000_000))
            os.utime(newer, ns=(2_000_000_000, 2_000_000_000))
            self.assertEqual(keeper.recommend([newer, older]), older)

    def test_explicit_preferred_root_is_honoured_after_copy_status(self):
        preferred = self.base / 'preferred'
        elsewhere = self.base / 'elsewhere'
        in_root = preferred / 'brief.txt'
        outside = elsewhere / 'A much more descriptive title.txt'
        self.assertEqual(keeper.recommend([outside, in_root], preferred_root=preferred), in_root)
        marked = preferred / 'brief_copy.txt'
        self.assertEqual(keeper.recommend([outside, marked], preferred_root=preferred), outside)

    def test_ordering_is_deterministic_regardless_of_input_order(self):
        paths = [self.base / 'b' / 'Same name.jpg', self.base / 'a' / 'Same name.jpg', self.base / 'c' / 'Same name.jpg']
        first = keeper.rank(paths)
        self.assertEqual(keeper.rank(list(reversed(paths))), first)
        self.assertEqual(keeper.rank(paths[1:] + paths[:1]), first)

    def test_no_candidate_gives_no_keeper(self):
        self.assertIsNone(keeper.recommend([]))

    def test_policy_version_is_named(self):
        self.assertEqual(keeper.POLICY_VERSION, 'neutral-v2')


class PolicyBindingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='clustriva-policy-')
        base = Path(self.tmp.name)
        self.src, self.state = base / 'in', base / 'state'
        self.src.mkdir()
        self.engine = Engine(self.state)

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, rel, data):
        path = self.src / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_new_duplicate_scans_record_the_policy_they_used(self):
        self._write('a/one.bin', b'same')
        self._write('b/one.bin', b'same')
        job = self.engine.duplicates_sync(self.src)
        self.assertEqual(job['options'].get('keeper_policy'), keeper.POLICY_VERSION)
        page = self.engine.duplicate_groups(job['id'], 1, 30)
        self.assertEqual(page['summary']['keeper_policy'], keeper.POLICY_VERSION)
        self.assertTrue(page['summary']['keeper_policy_current'])

    def test_quarantine_refuses_a_job_scanned_under_an_older_policy_and_moves_nothing(self):
        a = self._write('a/one.bin', b'same')
        b = self._write('b/one.bin', b'same')
        job = self.engine.duplicates_sync(self.src)
        with self.engine._db() as db:
            db.execute("UPDATE jobs SET options=? WHERE id=?", (json.dumps({}), job['id']))
        with self.assertRaises(ValidationError) as caught:
            self.engine.quarantine_exact(job['id'], 'QUARANTINE ' + job['id'])
        self.assertIn('keeper policy', str(caught.exception).lower())
        self.assertTrue(a.exists() and b.exists())
        page = self.engine.duplicate_groups(job['id'], 1, 30)
        self.assertFalse(page['summary']['keeper_policy_current'])

    def test_quarantine_never_leaves_a_group_without_a_verified_survivor(self):
        keep_first = self._write('a/Original file.bin', b'same')
        middle = self._write('b/Original file (1).bin', b'same')
        last = self._write('c/Original file - Copy.bin', b'same')
        job = self.engine.duplicates_sync(self.src)
        # The top-ranked copy changes after the scan: it is no longer verified and must not be moved or trusted.
        keep_first.write_bytes(b'changed after scan')
        self.engine.quarantine_exact(job['id'], 'QUARANTINE ' + job['id'])
        survivors = [p for p in (keep_first, middle, last) if p.exists()]
        self.assertGreaterEqual(len(survivors), 1)
        self.assertTrue(keep_first.exists(), 'a changed file must never be quarantined')
        self.assertEqual(len([p for p in (middle, last) if p.exists()]), 1,
                         'exactly one of the two verified copies is kept')

    def test_quarantine_with_only_one_verified_copy_moves_nothing(self):
        first = self._write('a/Only one.bin', b'same')
        second = self._write('b/Only one.bin', b'same')
        job = self.engine.duplicates_sync(self.src)
        second.write_bytes(b'changed after scan')
        self.engine.quarantine_exact(job['id'], 'QUARANTINE ' + job['id'])
        self.assertTrue(first.exists())
        self.assertTrue(second.exists())


if __name__ == '__main__':
    unittest.main()
