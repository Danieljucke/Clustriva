"""Finding a dropped folder from the name browsers give us."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.core import locate


def make(base, *parts, files=()):
    folder = Path(base).joinpath(*parts)
    folder.mkdir(parents=True, exist_ok=True)
    for name in files:
        (folder / name).write_text('x')
    return folder


class LocateFolderTests(unittest.TestCase):
    def test_finds_the_one_folder_with_that_name_and_content(self):
        with tempfile.TemporaryDirectory() as home:
            target = make(home, 'Downloads', 'Holiday', files=['a.jpg', 'b.jpg'])
            make(home, 'Documents', 'Holiday', files=['other.txt'])
            self.assertEqual(locate.locate_folder('Holiday', ['a.jpg', 'b.jpg'], Path(home)), str(target))

    def test_two_identical_matches_are_refused_rather_than_guessed(self):
        with tempfile.TemporaryDirectory() as home:
            make(home, 'Downloads', 'Same', files=['a.txt'])
            make(home, 'Documents', 'Same', files=['a.txt'])
            self.assertIsNone(locate.locate_folder('Same', ['a.txt'], Path(home)))

    def test_unknown_folder_gives_nothing(self):
        with tempfile.TemporaryDirectory() as home:
            self.assertIsNone(locate.locate_folder('Nope', [], Path(home)))

    def test_a_file_name_or_a_path_is_not_a_folder_name(self):
        with tempfile.TemporaryDirectory() as home:
            make(home, 'Downloads', files=['a.txt'])
            self.assertIsNone(locate.locate_folder('a.txt', [], Path(home)))
            self.assertIsNone(locate.locate_folder('../Downloads', [], Path(home)))
            self.assertIsNone(locate.locate_folder('', [], Path(home)))

    def test_unique_empty_folder_is_found_by_name(self):
        with tempfile.TemporaryDirectory() as home:
            target = make(home, 'Desktop', 'Empty')
            self.assertEqual(locate.locate_folder('Empty', [], Path(home)), str(target))

    def test_named_search_root_itself_can_be_found(self):
        with tempfile.TemporaryDirectory() as home:
            target = make(home, 'Downloads', files=['dropped.txt'])
            self.assertEqual(locate.locate_folder('Downloads', ['dropped.txt'], Path(home)), str(target))

    def test_timeout_refuses_match_when_search_is_incomplete(self):
        with tempfile.TemporaryDirectory() as home:
            make(home, 'Desktop', 'Same', files=['a.txt'])
            make(home, 'Downloads', 'Same', files=['a.txt'])
            with patch.object(
                locate.time,
                'monotonic',
                side_effect=[0.0, 0.0, 0.0, 0.0, 0.0, locate.MAX_SECONDS + 1],
            ):
                self.assertIsNone(locate.locate_folder('Same', ['a.txt'], Path(home)))

    def test_timeout_during_final_root_listing_refuses_earlier_root_match(self):
        with tempfile.TemporaryDirectory() as home:
            make(home, 'Downloads', files=['dropped.txt'])
            with patch.object(
                locate.time,
                'monotonic',
                side_effect=[0.0, 0.0, 0.0, 0.0, locate.MAX_SECONDS + 1],
            ):
                self.assertIsNone(locate.locate_folder('Downloads', ['dropped.txt'], Path(home)))


if __name__ == '__main__':
    unittest.main()
