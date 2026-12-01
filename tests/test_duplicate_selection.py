"""Exact-duplicate quarantine selection and explicit keeper safety contracts."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.core.engine import Engine


class DuplicateSelectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='clustriva-duplicate-selection-')
        base = Path(self.tmp.name)
        self.source = base / 'source'
        self.source.mkdir()
        self.engine = Engine(base / 'state')

    def tearDown(self):
        self.tmp.cleanup()

    def _group(self, name, content):
        paths = []
        for folder_name in ('a', 'b'):
            folder = self.source / folder_name
            folder.mkdir(exist_ok=True)
            path = folder / name
            path.write_bytes(content)
            paths.append(path)
        return paths

    def _scan(self):
        job = self.engine.duplicates_sync(self.source)
        page = self.engine.duplicate_groups(job['id'], 1, 100)
        return job, {Path(item['files'][0]).name: item for item in page['items']}

    def test_all_groups_minus_exclusions_preserves_the_complement(self):
        groups = {
            'one.bin': self._group('one.bin', b'one'),
            'two.bin': self._group('two.bin', b'two'),
            'three.bin': self._group('three.bin', b'three'),
        }
        job, items = self._scan()

        result = self.engine.quarantine_exact(
            job['id'], 'QUARANTINE ' + job['id'],
            excluded_digests=[items['two.bin']['digest']],
        )

        self.assertEqual(result['quarantined'], 2)
        self.assertEqual(sum(path.exists() for path in groups['two.bin']), 2)
        self.assertEqual(sum(path.exists() for path in groups['one.bin']), 1)
        self.assertEqual(sum(path.exists() for path in groups['three.bin']), 1)

    def test_explicit_keeper_override_is_kept_after_full_reverification(self):
        paths = self._group('notes.txt', b'same')
        job, items = self._scan()
        item = items['notes.txt']
        chosen = paths[1]

        result = self.engine.quarantine_exact(
            job['id'], 'QUARANTINE ' + job['id'], digests=[item['digest']],
            keepers={item['digest']: str(chosen.resolve())},
        )

        self.assertEqual(result['quarantined'], 1)
        self.assertTrue(chosen.exists())
        self.assertFalse(paths[0].exists())

    def test_invalid_or_changed_explicit_keeper_skips_the_group_without_fallback(self):
        paths = self._group('records.bin', b'same')
        job, items = self._scan()
        item = items['records.bin']
        chosen = paths[1]
        chosen.write_bytes(b'changed')

        result = self.engine.quarantine_exact(
            job['id'], 'QUARANTINE ' + job['id'], digests=[item['digest']],
            keepers={item['digest']: str(chosen.resolve())},
        )

        self.assertEqual(result['quarantined'], 0)
        self.assertGreaterEqual(result['failed'], 1)
        self.assertTrue(all(path.exists() for path in paths))

    def test_partial_group_can_be_retried_without_target_name_collision(self):
        first, second = self._group('same.bin', b'same')
        third = self.source / 'c' / 'same.bin'
        third.parent.mkdir()
        third.write_bytes(b'same')
        job, items = self._scan()
        digest = items['same.bin']['digest']
        apply = self.engine._execute_journaled

        def block_third(job_id, kind, source, destination, info, **kwargs):
            if source == third.resolve():
                raise PermissionError('temporarily busy')
            return apply(job_id, kind, source, destination, info, **kwargs)

        arguments = (job['id'], 'QUARANTINE ' + job['id'])
        kwargs = {'keepers': {digest: str(first.resolve())}}
        with patch.object(self.engine, '_execute_journaled', side_effect=block_third):
            partial = self.engine.quarantine_exact(*arguments, **kwargs)
        self.assertEqual((partial['quarantined'], partial['failed']), (1, 1))
        retried = self.engine.quarantine_exact(*arguments, **kwargs)
        self.assertEqual(retried['quarantined'], 1)
        self.assertTrue(first.exists())
        self.assertFalse(second.exists())
        self.assertFalse(third.exists())

    def test_chosen_member_replaced_by_link_is_not_silently_replaced(self):
        first, second = self._group('same.bin', b'same')
        third = self.source / 'c' / 'same.bin'
        third.parent.mkdir()
        third.write_bytes(b'same')
        job, items = self._scan()
        digest = items['same.bin']['digest']
        selected = str(first.resolve())
        first.unlink()
        try:
            first.symlink_to(second)
        except OSError as error:
            self.skipTest(f'symlinks unavailable: {error}')
        result = self.engine.quarantine_exact(job['id'], 'QUARANTINE ' + job['id'], keepers={digest: selected})
        self.assertEqual((result['quarantined'], result['failed']), (0, 1))
        self.assertTrue(second.exists())
        self.assertTrue(third.exists())

    def test_keeper_ancestor_redirect_cannot_move_the_only_remaining_copy(self):
        first, second = self._group('same.bin', b'same')
        job, items = self._scan()
        digest = items['same.bin']['digest']
        selected = str(first.resolve())
        first.unlink()
        first.parent.rmdir()
        try:
            first.parent.symlink_to(second.parent, target_is_directory=True)
        except OSError as error:
            self.skipTest(f'symlinks unavailable: {error}')
        refreshed = self.engine.duplicate_groups(job['id'])['items'][0]
        self.assertNotIn(selected, refreshed['eligible_files'])
        result = self.engine.quarantine_exact(job['id'], 'QUARANTINE ' + job['id'], keepers={digest: selected})
        self.assertEqual((result['quarantined'], result['failed']), (0, 1))
        self.assertEqual(second.read_bytes(), b'same')

    def test_changed_original_is_not_recommended_or_actionable(self):
        paths = self._group('notes.txt', b'same')
        job, items = self._scan()
        original = Path(items['notes.txt']['keeper'])
        original.write_bytes(b'changed size')
        item = self.engine.duplicate_groups(job['id'])['items'][0]
        self.assertNotEqual(Path(item['keeper']), original)
        self.assertEqual(item['actionable_extra_copies'], 0)
        self.assertEqual(item['changed'], 1)
        self.assertTrue(all(path.exists() for path in paths))

    def test_extra_changed_after_group_verification_is_not_moved(self):
        from src.core import transfer
        paths = self._group('notes.txt', b'same')
        job, items = self._scan()
        keep = Path(items['notes.txt']['keeper'])
        extra = next(path.resolve() for path in paths if path.resolve() != keep)
        original_hash = transfer.sha256_file

        def change_on_preparation(path):
            if Path(path) == extra:
                extra.write_bytes(b'edit')
            return original_hash(path)

        with patch.object(transfer, 'sha256_file', side_effect=change_on_preparation):
            result = self.engine.quarantine_exact(job['id'], 'QUARANTINE ' + job['id'])
        self.assertEqual(result['quarantined'], 0)
        self.assertEqual(extra.read_bytes(), b'edit')
        self.assertEqual(keep.read_bytes(), b'same')


if __name__ == '__main__':
    unittest.main()
