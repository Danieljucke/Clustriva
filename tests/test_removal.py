"""Removal that never hangs, reports its progress, can be stopped, and says what happened to each item."""
import ctypes
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from src.core import cleanup, holding, trash
from src.core.engine import Engine, ValidationError


def write(path: Path, size: int = 10) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'x' * size)
    return path


class Base(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        base = Path(self.temp_dir.name).resolve()
        self.home, self.temp, self.state = base / 'home', base / 'temp', base / 'home' / '.clustriva'
        for folder in (self.home, self.temp, self.state):
            folder.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.temp_dir.cleanup()

    def projects(self, count=3, files=2):
        """`count` build folders with `files` files each, found by a real scan."""
        for number in range(count):
            project = self.home / 'code' / f'p{number}'
            write(project / 'package.json')
            for index in range(files):
                write(project / 'node_modules' / f'f{index}.js', 100)
        report = cleanup.scan(self.home, home=self.home, temp=self.temp, state=self.state)
        self.assertEqual(len(report['items']), count)
        return report


class ProgressTests(Base):
    def test_permanent_delete_reports_every_file(self):
        folder = self.home / 'junk'
        for index in range(5):
            write(folder / 'sub' / f'{index}.bin')
        seen = []
        trash.delete_permanently(folder, on_file=lambda: seen.append(1))
        self.assertEqual(len(seen), 5)
        self.assertFalse(folder.exists())

    def test_delete_reports_progress_item_by_item(self):
        report = self.projects()
        ids = [item['id'] for item in report['items']]
        steps = []
        result = cleanup.delete(report, ids, 'permanent', 'DELETE FOREVER 3', home=self.home, state=self.state,
                                progress=lambda **step: steps.append(step))
        self.assertEqual(result['deleted'], 3)
        self.assertEqual(steps[-1]['done_files'], steps[-1]['total_files'])
        self.assertEqual(steps[-1]['total_files'], 6)
        self.assertEqual([s['done_files'] for s in steps], sorted(s['done_files'] for s in steps))
        self.assertTrue(all(s['current'] for s in steps))

    def test_stopping_leaves_the_rest_untouched(self):
        report = self.projects()
        ids = [item['id'] for item in report['items']]
        calls = []

        def keep_going():
            calls.append(1)
            return len(calls) <= 1                      # allow the first item only

        result = cleanup.delete(report, ids, 'permanent', 'DELETE FOREVER 3', home=self.home, state=self.state,
                                keep_going=keep_going)
        self.assertEqual((result['deleted'], result['stopped']), (1, True))
        self.assertEqual(sum((self.home / 'code' / f'p{n}' / 'node_modules').exists() for n in range(3)), 2)

    def test_every_failure_says_why(self):
        report = self.projects(count=1)
        item = report['items'][0]
        with mock.patch.object(trash, 'delete_permanently', side_effect=OSError('Windows said no')):
            result = cleanup.delete(report, [item['id']], 'permanent', 'DELETE FOREVER 1', home=self.home, state=self.state)
        self.assertEqual((result['deleted'], result['failed']), (0, 1))
        self.assertEqual(result['errors'][0]['path'], item['path'])
        self.assertIn('Windows said no', result['errors'][0]['error'])

    def test_emptying_the_holding_folder_reports_progress(self):
        source = self.home / 'in'
        source.mkdir()
        for name in ('a.bin', 'a - Copy.bin', 'b.bin', 'b - Copy.bin'):
            write(source / name, 50 if name.startswith('a') else 60)
        engine = Engine(self.home.parent / 'engine-state')
        job = engine.duplicates_sync(source)
        engine.quarantine_exact(job['id'], 'QUARANTINE ' + job['id'])
        steps = []
        result = holding.purge(engine, [job['id']], 'permanent', 'DELETE FOREVER 2', progress=lambda **s: steps.append(s))
        self.assertEqual(result['files'], 2)
        self.assertEqual((steps[-1]['done_files'], steps[-1]['total_files']), (2, 2))


class BackgroundRemovalTests(Base):
    def setUp(self):
        super().setUp()
        self.service = cleanup.ScanService()
        self.report = self.projects()
        self.service.state = {'status': 'done', 'seen': 0, 'report': self.report, 'error': None}
        self.ids = [item['id'] for item in self.report['items']]

    def wait(self, wanted, timeout=15):
        end = time.time() + timeout
        while time.time() < end:
            if self.service.removal_status()['status'] in wanted:
                return self.service.removal_status()
            time.sleep(0.02)
        self.fail(f"removal never reached {wanted}: {self.service.removal_status()}")

    def start(self, mode='permanent', ids=None):
        ids = self.ids if ids is None else ids
        phrase = ('DELETE FOREVER %d' if mode == 'permanent' else 'RECYCLE %d') % len(ids)
        return self.service.start_delete(ids, mode, phrase, home=self.home, state=self.state)

    def test_starts_at_once_and_ends_with_a_summary(self):
        self.assertEqual(self.service.removal_status()['status'], 'idle')
        self.start()
        done = self.wait({'done'})
        self.assertEqual((done['result']['deleted'], done['result']['failed']), (3, 0))
        self.assertEqual(done['mode'], 'permanent')
        self.assertEqual(done['done_files'], done['total_files'])
        self.assertEqual(self.service.status()['report']['items'], [])       # the list no longer offers them

    def test_the_maps_no_longer_show_what_was_removed(self):
        self.start()
        self.wait({'done'})
        report = self.service.status()['report']
        for key in ('biggest_folders', 'biggest_files', 'top_level'):
            for entry in report[key]:
                self.assertTrue(os.path.lexists(entry['path']), (key, entry['path']))
        self.assertFalse(any(e['path'].endswith('node_modules') for e in report['biggest_folders']))

    def test_confirmation_is_checked_before_anything_starts(self):
        with self.assertRaises(ValidationError):
            self.service.start_delete(self.ids, 'permanent', 'nope', home=self.home, state=self.state)
        self.assertEqual(self.service.removal_status()['status'], 'idle')

    def test_a_second_removal_cannot_start_while_one_runs_and_it_can_be_stopped(self):
        release = threading.Event()
        real = trash.delete_permanently

        def slow(path, on_file=None):
            release.wait(10)
            return real(path, on_file=on_file)

        with mock.patch.object(trash, 'delete_permanently', side_effect=slow):
            self.start()
            running = self.wait({'running'})
            self.assertEqual(running['total_items'], 3)
            with self.assertRaises(ValidationError):
                self.start(ids=self.ids[:1])
            self.service.cancel_removal()
            release.set()
            done = self.wait({'done', 'stopped'})
        self.assertTrue(done['result']['stopped'])
        self.assertLess(done['result']['deleted'], 3)

    def test_the_running_flag_blocks_exit(self):
        self.assertFalse(self.service.removal_running())
        release = threading.Event()
        real = trash.delete_permanently
        with mock.patch.object(trash, 'delete_permanently', side_effect=lambda p, on_file=None: (release.wait(10), real(p, on_file=on_file))):
            self.start()
            self.wait({'running'})
            self.assertTrue(self.service.removal_running())
            release.set()
            self.wait({'done'})
        self.assertFalse(self.service.removal_running())


@unittest.skipUnless(sys.platform == 'win32', 'Windows Recycle Bin behaviour')
class RecycleBinGuardTests(Base):
    def long_folder(self):
        root = self.home / 'node_modules'
        deep = root
        for index in range(7):
            deep = deep / ('package_with_a_fairly_long_name_%d' % index)
        extended = chr(92) * 2 + '?' + chr(92)
        os.makedirs(extended + str(deep))
        Path(extended + str(deep / 'index.js')).write_text('x')
        return root

    def run_with_limit(self, work, seconds=20):
        outcome = {}

        def target():
            try:
                work()
                outcome['ok'] = True
            except Exception as exc:  # noqa: BLE001 - the test inspects it
                outcome['error'] = exc

        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        thread.join(seconds)
        self.assertFalse(thread.is_alive(), 'the Recycle Bin call is stuck (probably waiting for a Windows prompt)')
        return outcome

    def test_a_path_the_bin_cannot_take_is_refused_at_once_without_a_prompt(self):
        root = self.long_folder()
        outcome = self.run_with_limit(lambda: trash.move_to_trash(root))
        self.assertIn('error', outcome)
        self.assertIn('permanently', str(outcome['error']).casefold())
        self.assertTrue(root.exists())

    def test_a_windows_prompt_can_never_block_the_removal(self):
        released = threading.Event()

        def prompt():
            ctypes.windll.user32.MessageBoxW(None, 'Delete permanently?', 'Delete Folder', 0x4)
            released.set()

        threading.Thread(target=prompt, daemon=True).start()
        time.sleep(0.5)
        self.assertGreaterEqual(trash._close_prompts(), 1)
        self.assertTrue(released.wait(5), 'the prompt was not closed')

    def test_a_normal_folder_still_goes_to_the_recycle_bin(self):
        folder = self.home / 'ordinary'
        write(folder / 'a.txt')
        write(folder / 'sub' / 'b.txt')
        outcome = self.run_with_limit(lambda: trash.move_to_trash(folder))
        self.assertEqual(outcome, {'ok': True})
        self.assertFalse(folder.exists())


if __name__ == '__main__':
    unittest.main()
