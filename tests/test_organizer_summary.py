from pathlib import Path
import tempfile
import unittest

from src.core.engine import Engine, ValidationError


class OrganizerDestinationTests(unittest.TestCase):
    def test_preview_does_not_create_the_separate_destination(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            source = base / 'incoming'
            source.mkdir()
            (source / 'report.pdf').write_bytes(b'report')
            destination = base / 'Organized' / source.name
            engine = Engine(base / 'state')
            job = engine.scan_sync(source, destination, {})
            self.assertEqual(job['ready'], 1)
            self.assertFalse(destination.exists())

            with self.assertRaises(ValidationError):
                engine.scan_sync(source, source / 'Organized', {})

    def test_apply_refuses_changed_destination_scope(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            source = base / 'incoming'
            source.mkdir()
            sample = source / 'report.pdf'
            sample.write_bytes(b'private fixture')
            parent = base / 'destination'
            parent.mkdir()
            destination = parent / 'Organized'
            alternate = base / 'alternate'
            alternate.mkdir()
            engine = Engine(base / 'state')
            job = engine.scan_sync(source, destination, {})
            engine.authorize(job['id'], 'AUTHORIZE ' + job['id'])
            parent.rmdir()
            try:
                parent.symlink_to(alternate, target_is_directory=True)
            except OSError as error:
                self.skipTest(f'symlinks unavailable: {error}')
            with self.assertRaises(ValidationError):
                engine.apply_plan(job['id'], 'APPLY ' + job['id'])
            self.assertTrue(sample.exists())
            self.assertFalse((alternate / 'Organized').exists())

    def test_latest_undo_uses_apply_order_not_scan_order(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            engine = Engine(base / 'state')
            jobs = []
            for name in ('first', 'second'):
                source = base / name
                source.mkdir()
                (source / 'report.pdf').write_bytes(name.encode())
                jobs.append(engine.scan_sync(source, base / 'Organized' / name, {}))
            for job in reversed(jobs):
                job_id = job['id']
                engine.authorize(job_id, 'AUTHORIZE ' + job_id)
                engine.apply_plan(job_id, 'APPLY ' + job_id)
            self.assertEqual(engine.latest_reversible_job()['id'], jobs[0]['id'])


class OrganizerSummaryTests(unittest.TestCase):
    def test_summary_aggregates_categories_folders_reasons_and_bounded_samples(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            source = base / 'incoming'
            source.mkdir()
            destination = base / 'out'
            engine = Engine(base / 'state')
            (source / 'one.pdf').write_bytes(b'1')
            (source / 'two.pdf').write_bytes(b'22')
            (source / 'three.docx').write_bytes(b'333')
            (source / 'ambiguous.ts').write_bytes(b'4444')

            job = engine.scan_sync(source, destination, {'orgDocs': 'bytype'})
            summary = engine.organizer_summary(job['id'], sample_limit=1)

            self.assertEqual(summary['ready']['count'], 3)
            self.assertEqual(summary['ready']['bytes'], 6)
            documents = summary['ready']['categories'][0]
            self.assertEqual(documents['category'], 'Documents')
            self.assertEqual(documents['count'], 3)
            self.assertEqual({item['folder'] for item in documents['folders']},
                             {'Documents/PDF', 'Documents/Word'})
            self.assertTrue(all(len(item['samples']) == 1 for item in documents['folders']))
            self.assertEqual(summary['review']['count'], 1)
            self.assertEqual(summary['review']['bytes'], 4)
            self.assertIn('Ambiguous extension', summary['review']['reasons'][0]['reason'])
            self.assertEqual(summary['review']['reasons'][0]['samples'], ['ambiguous.ts'])


if __name__ == '__main__':
    unittest.main()
