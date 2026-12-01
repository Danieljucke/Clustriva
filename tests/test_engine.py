import hashlib
from pathlib import Path
import sqlite3
import tempfile
import unittest

from src.core.engine import Engine, Config, classify, plan_destination, ValidationError


class OrganizerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.src = self.base / 'incoming'
        self.dst = self.base / 'out'
        self.src.mkdir(); self.dst.mkdir()
        self.engine = Engine(self.base / 'state')

    def tearDown(self):
        self.tmp.cleanup()

    def file(self, name, contents=b'a'):
        p = self.src / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(contents)
        return p

    def test_432_extensions_and_ambiguous_review(self):
        self.assertEqual(classify('note.docx')[0:2], ('Documents', 'Word'))
        self.assertEqual(classify('slide.pptx')[0:2], ('Documents', 'Presentations'))
        self.assertEqual(classify('foo.blob')[0], 'Other')
        self.assertTrue(classify('video.ts')[2])
        self.assertTrue(classify('song.mod')[2])
        self.assertTrue(classify('foo.sav')[2])

    def test_default_paths_group_by_type(self):
        self.assertEqual(plan_destination('a.pdf', {}, {}, self.dst).relative_to(self.dst).as_posix(), 'Documents/a.pdf')
        self.assertEqual(plan_destination('b.pptx', {}, {}, self.dst).relative_to(self.dst).as_posix(), 'Documents/b.pptx')

    def test_document_subfolders(self):
        self.assertEqual(plan_destination('a.docx', {'orgDocs':'bytype'}, {}, self.dst).relative_to(self.dst).as_posix(), 'Documents/Word/a.docx')

    def test_video_duration_and_date_combinations(self):
        o={'orgVideoLength':'on','orgVideoDate':'month','orgVideoOrder':'length','orgShortSeconds':60}
        m={'duration':60,'year':'2023','month':'09'}
        self.assertEqual(plan_destination('a.mp4',o,m,self.dst).relative_to(self.dst).as_posix(), 'Videos/Short/2023/09/a.mp4')
        o['orgVideoOrder']='date';m['duration']=60.1
        self.assertEqual(plan_destination('a.mp4',o,m,self.dst).relative_to(self.dst).as_posix(), 'Videos/2023/09/Long/a.mp4')

    def test_picture_date_and_category(self):
        o={'orgPictureDate':'month','orgPictureCategory':'on','orgPictureOrder':'date'}
        m={'year':'2021','month':'04','category':'Flowers'}
        self.assertEqual(plan_destination('rose.jpg',o,m,self.dst).relative_to(self.dst).as_posix(), 'Pictures/2021/04/Flowers/rose.jpg')

    def test_cannot_nest_source_and_destination(self):
        with self.assertRaises(ValidationError):
            self.engine.start_scan(self.src,self.src / 'sub',{})
        with self.assertRaises(ValidationError):
            self.engine.start_scan(self.src,self.src,{})

    def test_scan_review_conflict_and_preview_pagination(self):
        self.file('x.docx');self.file('clip.ts');self.file('y.docx')
        (self.dst/'Documents').mkdir()
        (self.dst/'Documents'/'x.docx').write_bytes(b'old')
        job=self.engine.scan_sync(self.src,self.dst,{})
        self.assertEqual(job['status'],'completed')
        page=self.engine.list_plan(job['id'],page=1,limit=2)
        self.assertEqual(page['total'],3)
        self.assertEqual(len(page['items']),2)
        statuses={Path(r['source']).name:r['status'] for r in self.engine.list_plan(job['id'],page=1,limit=50)['items']}
        self.assertEqual(statuses['x.docx'],'review')
        self.assertEqual(statuses['clip.ts'],'review')
        self.assertEqual(statuses['y.docx'],'ready')

    def test_apply_requires_authorization_then_restore(self):
        p=self.file('report.pdf', b'final contents')
        job=self.engine.scan_sync(self.src,self.dst,{})
        with self.assertRaises(ValidationError):
            self.engine.apply_plan(job['id'],'INVALID')
        self.engine.authorize(job['id'], 'AUTHORIZE '+job['id'])
        summary=self.engine.apply_plan(job['id'],'APPLY '+job['id'])
        self.assertEqual(summary['moved'],1)
        self.assertFalse(p.exists());self.assertTrue((self.dst/'Documents'/'report.pdf').exists())
        restored=self.engine.restore(job['id'],'RESTORE '+job['id'])
        self.assertEqual(restored['restored'],1)
        self.assertTrue(p.exists());self.assertFalse((self.dst/'Documents'/'report.pdf').exists())

    def test_apply_stale_source_never_moves(self):
        p=self.file('report.pdf',b'one')
        job=self.engine.scan_sync(self.src,self.dst,{})
        p.write_bytes(b'two')
        self.engine.authorize(job['id'],'AUTHORIZE '+job['id'])
        result=self.engine.apply_plan(job['id'],'APPLY '+job['id'])
        self.assertEqual(result['moved'],0)
        self.assertTrue(p.exists())

    def test_restore_never_overwrites_existing_original(self):
        p=self.file('report.pdf',b'one')
        job=self.engine.scan_sync(self.src,self.dst,{})
        self.engine.authorize(job['id'],'AUTHORIZE '+job['id'])
        self.engine.apply_plan(job['id'],'APPLY '+job['id'])
        p.write_bytes(b'new')
        result=self.engine.restore(job['id'],'RESTORE '+job['id'])
        self.assertEqual(result['restored'],0)
        self.assertEqual(p.read_bytes(),b'new')

    def test_exact_duplicate_grouping_only_hash_matched(self):
        self.file('song1.mp3',b'abc');self.file('song2.mp3',b'abc');self.file('song3.mp3',b'abd')
        job=self.engine.duplicates_sync(self.src)
        groups=self.engine.duplicate_groups(job['id'])
        self.assertEqual(groups['total'],1)
        self.assertEqual(len(groups['items'][0]['files']),2)

    def test_quarantine_keeps_one_exact_copy_and_restores(self):
        a=self.file('Music/Great Song.mp3',b'exact bits')
        b=self.file('archive/00001.mp3',b'exact bits')
        job=self.engine.duplicates_sync(self.src)
        with self.assertRaises(ValidationError):
            self.engine.quarantine_exact(job['id'],'WRONG')
        summary=self.engine.quarantine_exact(job['id'],'QUARANTINE '+job['id'])
        self.assertEqual(summary['quarantined'],1)
        self.assertTrue(a.exists())
        self.assertFalse(b.exists())
        self.assertEqual(self.engine.restore_duplicates(job['id'],'RESTORE '+job['id'])['restored'],1)
        self.assertTrue(b.exists())

    def test_no_quarantine_if_duplicate_modified(self):
        a=self.file('a.mp3',b'foo')
        b=self.file('b.mp3',b'foo')
        job=self.engine.duplicates_sync(self.src)
        b.write_bytes(b'bar')
        summary=self.engine.quarantine_exact(job['id'],'QUARANTINE '+job['id'])
        self.assertEqual(summary['quarantined'],0)
        self.assertTrue(a.exists() and b.exists())

    def test_same_image_different_dimensions_matches_for_review_only(self):
        try:from PIL import Image
        except ImportError:self.skipTest('Pillow is optional')
        p=self.src/'photo1.png';q=self.src/'photo2.png'
        im=Image.new('RGB',(320,240),'white')
        for x in range(20,300):
            for y in range(30,120):im.putpixel((x,y),(min(255,x),min(255,y*2),10))
        im.save(p);im.resize((160,120)).save(q)
        job=self.engine.images_sync(self.src)
        result=self.engine.image_groups(job['id'])
        self.assertEqual(result['total'],1)
        self.assertEqual(len(result['items'][0]['files']),2)
        self.assertEqual(job['kind'],'images')
        self.assertEqual(job['status'],'completed')

    def test_authorized_rule_can_be_run_with_explicit_scope_and_revoked(self):
        self.file('first.pdf')
        job=self.engine.scan_sync(self.src,self.dst,{'orgDocs':'bytype'})
        self.engine.authorize(job['id'],'AUTHORIZE '+job['id'])
        rule=self.engine.save_rule(job['id'],'SAVE RULE '+job['id'])
        self.assertEqual(rule['status'],'authorized')
        preview=self.engine.preview_rule(rule['id'])['preview']
        with self.assertRaises(ValidationError):
            self.engine.run_rule_sync(rule['id'],preview['id'],'WRONG')
        # First file is moved by the reviewed plan using the approved layout.
        run=self.engine.run_rule_sync(rule['id'],preview['id'],'RUN '+rule['id']+' '+str(preview['operation_count']))
        self.assertEqual(run['status'],'applied')
        self.assertTrue((self.dst/'Documents'/'PDF'/'first.pdf').exists())
        self.file('second.pdf')
        self.engine.revoke_rule(rule['id'])
        with self.assertRaises(ValidationError):
            self.engine.run_rule_sync(rule['id'],preview['id'],'RUN '+rule['id']+' '+str(preview['operation_count']))
        self.assertTrue((self.src/'second.pdf').exists())

    def test_images_are_never_mutated_by_similarity_scan(self):
        try:from PIL import Image
        except ImportError:self.skipTest('Pillow is optional')
        p=self.src/'photo1.png';Image.new('RGB',(32,32),'blue').save(p)
        contents=p.read_bytes()
        job=self.engine.images_sync(self.src)
        self.assertEqual(job['status'],'completed')
        self.assertEqual(p.read_bytes(),contents)

    def test_symlink_source_skipped(self):
        original=self.file('a.txt')
        try:
            (self.src/'shortcut.txt').symlink_to(original)
        except (NotImplementedError,OSError): self.skipTest('symlinks unavailable')
        job=self.engine.scan_sync(self.src,self.dst,{})
        self.assertEqual(self.engine.list_plan(job['id'])['total'],1)

    def test_plan_snapshot_immutable_after_settings_changes(self):
        self.file('x.pdf')
        opts={'orgDocs':'flat'}
        job=self.engine.scan_sync(self.src,self.dst,opts)
        opts['orgDocs']='bytype'
        self.assertEqual(Path(self.engine.list_plan(job['id'])['items'][0]['destination']).parts[-2:],('Documents','x.pdf'))


if __name__=='__main__':unittest.main()
