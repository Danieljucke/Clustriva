"""Free space on disk: find what can go, say how risky it is, and delete only what was listed and confirmed."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from src.core import cleanup, trash
from src.core.engine import ValidationError

DAY = 86400


def write(path: Path, size: int = 10, age_days: float = 0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'x' * size)
    if age_days:
        stamp = time.time() - age_days * DAY
        os.utime(path, (stamp, stamp))
    return path


def age_tree(folder: Path, days: float) -> None:
    stamp = time.time() - days * DAY
    for path in [*folder.rglob('*'), folder]:
        os.utime(path, (stamp, stamp))


class Base(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        base = Path(self.temp_dir.name).resolve()
        self.home = base / 'home'
        self.temp = base / 'temp'
        self.state = self.home / '.clustriva'
        for folder in (self.home, self.temp, self.state):
            folder.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.temp_dir.cleanup()

    def scan(self, root=None, **kwargs):
        return cleanup.scan(root or self.home, home=self.home, temp=self.temp, state=self.state, **kwargs)

    def by_path(self, report):
        return {Path(item['path']): item for item in report['items']}


class FindBuildFoldersTests(Base):
    def test_build_folders_need_their_project_file_beside_them(self):
        project = self.home / 'code' / 'web'
        write(project / 'package.json')
        write(project / 'node_modules' / 'lib' / 'index.js', 500)
        write(project / 'dist' / 'app.js', 200)
        write(self.home / 'Documents' / 'dist' / 'my distance notes.txt', 50)   # not a build folder
        write(self.home / 'Documents' / 'build' / 'garden shed.pdf', 50)        # not a build folder
        items = self.by_path(self.scan())
        self.assertEqual(items[project / 'node_modules']['category'], 'build')
        self.assertEqual(items[project / 'node_modules']['size'], 500)
        self.assertIn(project / 'dist', items)
        self.assertNotIn(self.home / 'Documents' / 'dist', items)
        self.assertNotIn(self.home / 'Documents' / 'build', items)

    def test_more_ecosystems_and_cache_folders(self):
        write(self.home / 'rust' / 'Cargo.toml')
        write(self.home / 'rust' / 'target' / 'a.bin', 10)
        write(self.home / 'app' / 'pubspec.yaml')
        write(self.home / 'app' / '.dart_tool' / 'a', 10)
        write(self.home / 'net' / 'x.csproj')
        write(self.home / 'net' / 'obj' / 'a', 10)
        write(self.home / 'py' / 'pkg' / '__pycache__' / 'a.pyc', 10)
        write(self.home / 'py' / '.venv' / 'pyvenv.cfg')
        found = set(self.by_path(self.scan()))
        for expected in ('rust/target', 'app/.dart_tool', 'net/obj', 'py/pkg/__pycache__', 'py/.venv'):
            self.assertIn(self.home / expected, found)

    def test_found_folders_are_not_listed_again_from_the_inside(self):
        write(self.home / 'p' / 'package.json')
        write(self.home / 'p' / 'node_modules' / 'a' / 'package.json')
        write(self.home / 'p' / 'node_modules' / 'a' / 'node_modules' / 'x.js')
        build = [i for i in self.scan()['items'] if i['category'] == 'build']
        self.assertEqual([Path(i['path']) for i in build], [self.home / 'p' / 'node_modules'])


class FindJunkTests(Base):
    def test_old_temporary_files_are_junk_but_fresh_ones_are_left_alone(self):
        old = write(self.temp / 'old.tmp', 100, age_days=5)
        fresh = write(self.temp / 'fresh.tmp', 100)
        items = self.by_path(self.scan())
        self.assertEqual(items[old]['category'], 'junk')
        self.assertEqual(items[old]['risk'], 'low')
        self.assertNotIn(fresh, items)

    def test_system_litter_and_abandoned_downloads(self):
        thumbs = write(self.home / 'Pictures' / 'Thumbs.db')
        store = write(self.home / 'Pictures' / '.DS_Store')
        partial = write(self.home / 'Downloads' / 'movie.crdownload', age_days=30)
        running = write(self.home / 'Downloads' / 'now.crdownload')
        items = self.by_path(self.scan())
        for path in (thumbs, store, partial):
            self.assertIn(path, items)
        self.assertNotIn(running, items)


class FindAiToolLeftoversTests(Base):
    def test_only_known_leftovers_never_settings_or_credentials(self):
        claude, codex = self.home / '.claude', self.home / '.codex'
        write(claude / 'debug' / 'a.log', 10, age_days=3)
        write(claude / 'shell-snapshots' / 's', 10, age_days=3)
        write(claude / 'projects' / 'p' / 'chat.jsonl', 10, age_days=3)
        write(claude / 'settings.json')
        write(claude / '.credentials.json')
        write(codex / 'sessions' / 's.jsonl', 10, age_days=3)
        write(codex / 'auth.json')
        write(codex / 'config.toml')
        for folder in (claude / 'debug', claude / 'shell-snapshots', claude / 'projects', codex / 'sessions'):
            age_tree(folder, 3)
        items = self.by_path(self.scan())
        self.assertEqual(items[claude / 'debug']['category'], 'ai')
        self.assertEqual(items[claude / 'debug']['risk'], 'low')
        self.assertEqual(items[claude / 'projects']['risk'], 'high')     # conversation history and memory
        self.assertEqual(items[codex / 'sessions']['risk'], 'high')
        listed = {p.name for p in items}
        for protected in ('settings.json', '.credentials.json', 'auth.json', 'config.toml', '.claude', '.codex'):
            self.assertNotIn(protected, listed)

    def test_leftovers_in_use_right_now_are_marked(self):
        write(self.home / '.claude' / 'debug' / 'now.log')
        item = self.by_path(self.scan())[self.home / '.claude' / 'debug']
        self.assertTrue(item['in_use'])
        self.assertEqual(item['risk'], 'high')

    def test_old_ai_scratch_folders_in_temp(self):
        write(self.temp / 'claude' / 'session' / 'file', 10)
        age_tree(self.temp / 'claude', 10)
        item = self.by_path(self.scan())[self.temp / 'claude']
        self.assertEqual(item['category'], 'ai')


class BiggestAndRiskTests(Base):
    def test_biggest_files_and_folders_carry_a_risk(self):
        write(self.home / 'Videos' / 'huge.mp4', 5000)
        write(self.home / 'Documents' / 'small.txt', 10)
        write(self.home / 'code' / 'package.json')
        write(self.home / 'code' / 'node_modules' / 'big', 3000)
        report = self.scan()
        self.assertEqual(Path(report['biggest_files'][0]['path']), self.home / 'Videos' / 'huge.mp4')
        self.assertEqual(report['biggest_files'][0]['risk'], 'high')            # the user's own videos
        folders = {Path(f['path']): f for f in report['biggest_folders']}
        self.assertEqual(folders[self.home / 'code' / 'node_modules']['risk'], 'medium')
        self.assertGreaterEqual(report['disk']['total'], report['disk']['free'])
        self.assertEqual(report['scanned_bytes'], 5000 + 10 + 3000 + 10)

    def test_risk_rules(self):
        classify = lambda p: cleanup.classify_risk(p, self.home)
        self.assertEqual(classify(self.home), 'blocked')
        self.assertEqual(classify(self.home / 'Documents'), 'blocked')           # the folder itself
        self.assertEqual(classify(self.home / 'Documents' / 'a.txt'), 'high')
        self.assertEqual(classify(Path(self.home.anchor)), 'blocked')
        if os.name == 'nt':
            self.assertEqual(classify(Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'notepad.exe'), 'blocked')
            self.assertEqual(classify(Path(r'C:\Program Files\x\y.dll')), 'blocked')

    def test_links_are_never_followed(self):
        outside = self.home.parent / 'outside'
        write(outside / 'precious.bin', 100)
        link = self.home / 'link'
        if os.name == 'nt':
            subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(outside)], check=True, capture_output=True)
        else:
            link.symlink_to(outside, target_is_directory=True)
        report = self.scan()
        self.assertEqual(report['scanned_bytes'], 0)
        self.assertFalse([i for i in report['items'] if 'precious' in i['path']])

    def test_scan_can_be_cancelled_and_never_changes_anything(self):
        write(self.home / 'a' / 'Thumbs.db')
        with self.assertRaises(cleanup.Cancelled):
            self.scan(keep_going=lambda: False)
        self.assertTrue((self.home / 'a' / 'Thumbs.db').exists())


class DeleteTests(Base):
    def setUp(self):
        super().setUp()
        write(self.home / 'p' / 'package.json')
        write(self.home / 'p' / 'node_modules' / 'x', 100)
        write(self.home / 'Pictures' / 'Thumbs.db', 7)
        write(self.home / 'Pictures' / 'keep.jpg', 7)
        self.report = self.scan()
        self.ids = [i['id'] for i in self.report['items']]

    def delete(self, ids=None, mode='permanent', phrase=None):
        ids = self.ids if ids is None else ids
        if phrase is None:
            phrase = ('DELETE FOREVER %d' if mode == 'permanent' else 'RECYCLE %d') % len(ids)
        return cleanup.delete(self.report, ids, mode, phrase, home=self.home, state=self.state)

    def test_deletes_only_the_listed_choices(self):
        result = self.delete()
        self.assertEqual((result['deleted'], result['failed']), (2, 0))
        self.assertEqual(result['bytes'], 107)
        self.assertFalse((self.home / 'p' / 'node_modules').exists())
        self.assertTrue((self.home / 'Pictures' / 'keep.jpg').exists())
        self.assertTrue((self.home / 'p' / 'package.json').exists())

    def test_the_confirmation_must_match_the_mode_and_count(self):
        for phrase in ('', 'RECYCLE 2', 'DELETE FOREVER 1', 'yes'):
            with self.subTest(phrase=phrase), self.assertRaises(ValidationError):
                self.delete(phrase=phrase)
        self.assertTrue((self.home / 'p' / 'node_modules').exists())

    def test_unknown_choices_and_modes_are_refused(self):
        with self.assertRaises(ValidationError):
            self.delete(ids=['nope'])
        with self.assertRaises(ValidationError):
            self.delete(mode='shred', phrase='SHRED 2')
        with self.assertRaises(ValidationError):
            self.delete(ids=[])

    def test_a_path_that_became_a_link_or_vanished_is_not_deleted(self):
        target = self.home / 'p' / 'node_modules'
        moved = self.home / 'moved'
        target.rename(moved)
        result = self.delete(ids=[i['id'] for i in self.report['items'] if Path(i['path']) == target])
        self.assertEqual((result['deleted'], result['failed']), (0, 1))
        self.assertTrue((moved / 'x').exists())

    def test_protected_paths_are_refused_even_if_the_report_is_forged(self):
        forged = {'items': [{'id': '1', 'path': str(self.home / 'Pictures'), 'size': 1}]}
        result = cleanup.delete(forged, ['1'], 'permanent', 'DELETE FOREVER 1', home=self.home, state=self.state)
        self.assertEqual(result['deleted'], 0)
        self.assertTrue((self.home / 'Pictures' / 'keep.jpg').exists())

    def test_recycle_mode_uses_the_recycle_bin_not_a_permanent_delete(self):
        with mock.patch.object(trash, 'move_to_trash') as bin_, mock.patch.object(trash, 'delete_permanently') as forever:
            result = self.delete(mode='recycle')
        self.assertEqual(result['deleted'], 2)
        self.assertEqual(bin_.call_count, 2)
        forever.assert_not_called()


class TrashTests(Base):
    def test_permanent_delete_removes_links_without_touching_their_target(self):
        outside = self.home.parent / 'outside'
        write(outside / 'precious.bin')
        folder = self.home / 'junk'
        write(folder / 'a')
        link = folder / 'link'
        if os.name == 'nt':
            subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(outside)], check=True, capture_output=True)
        else:
            link.symlink_to(outside, target_is_directory=True)
        trash.delete_permanently(folder)
        self.assertFalse(folder.exists())
        self.assertTrue((outside / 'precious.bin').exists())

    def test_permanent_delete_handles_read_only_files(self):
        path = write(self.home / 'junk' / 'ro')
        path.chmod(0o400)
        trash.delete_permanently(self.home / 'junk')
        self.assertFalse((self.home / 'junk').exists())

    @unittest.skipUnless(sys.platform == 'win32', 'Windows Recycle Bin call')
    def test_windows_recycle_asks_for_undo_and_warns_before_destroying(self):
        path = write(self.home / 'a.tmp')
        seen = {}

        def fake_operation(op):
            seen['flags'] = op.fFlags
            Path(op.pFrom).unlink()
            return 0

        with mock.patch.object(trash, '_shell_file_operation', side_effect=fake_operation):
            trash.move_to_trash(path)
        self.assertTrue(seen['flags'] & 0x0040, 'FOF_ALLOWUNDO')
        self.assertTrue(seen['flags'] & 0x4000, 'FOF_WANTNUKEWARNING')

    def test_a_failed_recycle_is_reported(self):
        path = write(self.home / 'a.tmp')
        target = '_shell_file_operation' if sys.platform == 'win32' else '_posix_trash'
        with mock.patch.object(trash, target, side_effect=OSError('no') if sys.platform != 'win32' else None,
                               return_value=1):
            with self.assertRaises(OSError):
                trash.move_to_trash(path)
        self.assertTrue(path.exists())


if __name__ == '__main__':
    unittest.main()


class TopLevelTests(Base):
    def test_the_picture_of_the_disk_splits_the_chosen_folder_without_overlap(self):
        write(self.home / 'Videos' / 'a' / 'big.mp4', 4000)
        write(self.home / 'Documents' / 'b.txt', 100)
        write(self.home / 'loose.bin', 50)
        report = self.scan()
        parts = {Path(p['path']).name: p for p in report['top_level']}
        self.assertEqual({n: p['size'] for n, p in parts.items()}, {'Videos': 4000, 'Documents': 100, 'loose.bin': 50})
        self.assertEqual(sum(p['size'] for p in report['top_level']), report['scanned_bytes'])
        self.assertEqual(parts['Videos']['risk'], 'blocked')
        self.assertTrue(parts['Videos']['is_dir'])
        self.assertFalse(parts['loose.bin']['is_dir'])
