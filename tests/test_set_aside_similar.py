"""Setting aside similar pictures and songs: only on an explicit choice, reversible, never destructive."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from src.core.engine import Engine, ValidationError


class SetAsideSimilarTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name).resolve()
        self.source = base / 'photos'
        self.source.mkdir()
        self.engine = Engine(base / 'state')
        self.files = []
        for name, data in (('a.jpg', b'aaaa'), ('b.jpg', b'bbbbbb'), ('c.jpg', b'cc')):
            path = self.source / name
            path.write_bytes(data)
            self.files.append(path)

    def tearDown(self):
        self.temp.cleanup()

    def image_job(self, *groups, record_mtime=True):
        jid = self.engine._new_job('images', self.source, None, {})
        with self.engine._db() as db:
            for group in groups:
                members = []
                for path in group:
                    st = path.stat()
                    member = {'path': str(path), 'width': 10, 'height': 10, 'size_bytes': st.st_size}
                    if record_mtime:
                        member['mtime_ns'] = st.st_mtime_ns
                    members.append(member)
                db.execute('INSERT INTO image_groups(job_id,files) VALUES(?,?)', (jid, json.dumps(members)))
        self.engine._set(jid, status='completed')
        ids = [str(item['id']) for item in self.engine.image_groups(jid)['items']]
        return jid, ids

    def run_set_aside(self, jid, choices):
        return self.engine.set_aside_similar(jid, 'SET ASIDE ' + jid, choices)

    def present(self):
        return sorted(p.name for p in self.source.iterdir())

    def test_keeps_the_chosen_file_and_undo_restores_the_rest(self):
        jid, (group,) = self.image_job(self.files)
        result = self.run_set_aside(jid, {group: 1})
        self.assertEqual((result['quarantined'], result['failed']), (2, 0))
        self.assertEqual(self.present(), ['b.jpg'])
        self.assertEqual(self.engine.get_job(jid)['status'], 'quarantined')
        restored = self.engine.restore_duplicates(jid, 'RESTORE ' + jid)
        self.assertEqual((restored['restored'], restored['failed']), (2, 0))
        self.assertEqual(self.present(), ['a.jpg', 'b.jpg', 'c.jpg'])

    def test_a_file_kept_in_any_chosen_group_is_never_moved(self):
        a, b, c = self.files
        jid, (first, second) = self.image_job([a, b], [b, c])
        self.run_set_aside(jid, {first: 0, second: 0})  # keep a, keep b
        self.assertEqual(self.present(), ['a.jpg', 'b.jpg'])

    def test_unchosen_groups_are_left_alone(self):
        a, b, c = self.files
        jid, (first, _second) = self.image_job([a, b], [c, a])
        self.run_set_aside(jid, {first: 0})
        self.assertEqual(self.present(), ['a.jpg', 'c.jpg'])

    def test_changed_files_are_not_moved(self):
        jid, (group,) = self.image_job(self.files)
        self.files[0].write_bytes(b'edited after the scan')
        result = self.run_set_aside(jid, {group: 1})
        self.assertEqual((result['quarantined'], result['failed']), (1, 1))
        self.assertEqual(self.present(), ['a.jpg', 'b.jpg'])

    def test_group_is_skipped_when_the_kept_file_is_gone(self):
        jid, (group,) = self.image_job(self.files)
        self.files[1].unlink()
        result = self.run_set_aside(jid, {group: 1})
        self.assertEqual(result['quarantined'], 0)
        self.assertEqual(self.present(), ['a.jpg', 'c.jpg'])
        self.assertEqual(self.engine.get_job(jid)['status'], 'completed')

    def test_rejects_bad_confirmation_choices_and_old_scans(self):
        jid, (group,) = self.image_job(self.files)
        with self.assertRaises(ValidationError):
            self.engine.set_aside_similar(jid, 'yes', {group: 0})
        for choices in ({}, {group: 9}, {group: -1}, {group: True}, {group: str(self.files[0])}, {'99999': 0}, None):
            with self.subTest(choices=choices), self.assertRaises(ValidationError):
                self.run_set_aside(jid, choices)
        old, (old_group,) = self.image_job(self.files, record_mtime=False)
        with self.assertRaises(ValidationError):
            self.run_set_aside(old, {old_group: 0})
        self.assertEqual(self.present(), ['a.jpg', 'b.jpg', 'c.jpg'])

    def test_audio_pairs_record_what_the_scan_saw(self):
        a, b, _ = self.files
        jid = self.engine._new_job('audio', self.source, None, {})
        with self.engine._db() as db:
            db.execute('INSERT INTO audio_matches(job_id,file_a,file_b,kind,similarity,duration_a,duration_b,size_a,mtime_a,size_b,mtime_b) '
                       'VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                       (jid, str(a), str(b), 'acoustic', 0.98, 1, 1, a.stat().st_size, a.stat().st_mtime_ns,
                        b.stat().st_size, b.stat().st_mtime_ns))
        self.engine._set(jid, status='completed')
        item = self.engine.audio_matches(jid)['items'][0]
        self.assertTrue(item['present_a'] and item['present_b'])
        self.run_set_aside(jid, {str(item['id']): 1})
        self.assertEqual(self.present(), ['b.jpg', 'c.jpg'])
        self.assertFalse(self.engine.audio_matches(jid)['items'][0]['present_a'])


class UndoRemovesCreatedFoldersTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name).resolve()
        self.source = self.base / 'in'
        self.source.mkdir()
        (self.source / 'one.pdf').write_bytes(b'1')
        (self.source / 'two.jpg').write_bytes(b'22')
        self.engine = Engine(self.base / 'state')

    def tearDown(self):
        self.temp.cleanup()

    def organize(self, destination):
        job = self.engine.scan_sync(self.source, destination, {})
        self.engine.authorize(job['id'], 'AUTHORIZE ' + job['id'])
        self.engine.apply_plan(job['id'], 'APPLY ' + job['id'])
        return job['id']

    def test_undo_removes_only_the_folders_the_move_created(self):
        destination = self.base / 'Organized' / 'in'
        jid = self.organize(destination)
        self.engine.restore(jid, 'RESTORE ' + jid)
        self.assertFalse((self.base / 'Organized').exists())
        self.assertEqual(sorted(os.listdir(self.source)), ['one.pdf', 'two.jpg'])

    def test_undo_keeps_folders_that_existed_before_or_now_hold_something(self):
        destination = self.base / 'out'
        (destination / 'Documents').mkdir(parents=True)
        jid = self.organize(destination)
        pictures = next(p for p in destination.iterdir() if p.name != 'Documents')
        (pictures / 'added by the user.txt').write_bytes(b'mine')
        self.engine.restore(jid, 'RESTORE ' + jid)
        self.assertTrue((destination / 'Documents').is_dir())
        self.assertTrue((pictures / 'added by the user.txt').is_file())


if __name__ == '__main__':
    unittest.main()
