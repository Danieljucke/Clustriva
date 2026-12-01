import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from PIL import Image

from src.core.engine import ValidationError
from src.core.preview_media import AUDIO_INPUT_MAX, preview_media


class FakeEngine:
    def __init__(self, kind, source, items):
        self.job = {'id': 'job1', 'kind': kind, 'status': 'completed', 'source': str(source.resolve())}
        self.items = items
        self.call = None

    def get_job(self, job_id):
        if job_id != 'job1':
            raise ValidationError('Unknown job')
        return self.job

    def image_groups(self, job_id, page, limit):
        self.call = ('images', page, limit)
        return {'items': self.items}

    def audio_matches(self, job_id, page, limit):
        self.call = ('audio', page, limit)
        return {'items': self.items}


class MediaPreviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / 'source'
        self.root.mkdir()
        self.root = self.root.resolve()

    def tearDown(self):
        self.temp.cleanup()

    def image_engine(self, path):
        size = path.stat().st_size if path.exists() and path.is_file() else 0
        return FakeEngine('images', self.root, [{'files': [{'path': str(path), 'size_bytes': size}]}])

    def test_image_is_exif_safe_bounded_jpeg_and_uses_requested_page(self):
        path = self.root / 'photo.png'
        Image.new('RGBA', (2400, 1200), (20, 40, 60, 120)).save(path)
        engine = self.image_engine(path)
        data, mime = preview_media(engine, 'job1', '2', '0', '0', limit='12')
        self.assertEqual(mime, 'image/jpeg')
        self.assertEqual(engine.call, ('images', 2, 12))
        with Image.open(__import__('io').BytesIO(data)) as image:
            self.assertLessEqual(max(image.size), 1600)
            self.assertEqual(image.mode, 'RGB')

    def test_audio_returns_allowlisted_whole_file(self):
        first = self.root / 'first.mp3'; first.write_bytes(b'ID3first')
        second = self.root / 'second.ogg'; second.write_bytes(b'OggSsecond')
        engine = FakeEngine('audio', self.root, [{'file_a': str(first), 'file_b': str(second)}])
        self.assertEqual(preview_media(engine, 'job1', 1, 0, 1), (b'OggSsecond', 'audio/ogg'))

    def test_audio_preview_does_not_import_optional_pillow(self):
        path = self.root / 'track.mp3'; path.write_bytes(b'ID3audio')
        engine = FakeEngine('audio', self.root, [{'file_a': str(path), 'file_b': str(path)}])
        real_import = __import__

        def without_pillow(name, *args, **kwargs):
            if name == 'PIL' or name.startswith('PIL.'):
                raise AssertionError('audio preview imported Pillow')
            return real_import(name, *args, **kwargs)

        with mock.patch('builtins.__import__', side_effect=without_pillow):
            self.assertEqual(preview_media(engine, 'job1', 1, 0, 0), (b'ID3audio', 'audio/mpeg'))

    def test_cannot_supply_a_path_or_select_outside_stored_results(self):
        path = self.root / 'photo.png'; Image.new('RGB', (2, 2)).save(path)
        engine = self.image_engine(path)
        for args in ((1, str(path), 0), (1, 1, 0), (1, 0, 1), (0, 0, 0), (1, -1, 0)):
            with self.subTest(args=args), self.assertRaises(ValidationError):
                preview_media(engine, 'job1', *args)

    def test_wrong_job_kind_and_malformed_stored_result_are_rejected(self):
        with self.assertRaises(ValidationError):
            preview_media(FakeEngine('duplicates', self.root, []), 'job1', 1, 0, 0)
        with self.assertRaises(ValidationError):
            preview_media(FakeEngine('images', self.root, [{'files': [{'path': 4}]}]), 'job1', 1, 0, 0)

    def test_live_result_page_is_not_addressable_by_index(self):
        path = self.root / 'photo.jpg'; Image.new('RGB', (2, 2)).save(path)
        engine = self.image_engine(path); engine.job['status'] = 'running'
        with self.assertRaises(ValidationError):
            preview_media(engine, 'job1', 1, 0, 0)

    def test_path_must_be_absolute_and_beneath_source(self):
        outside = Path(self.temp.name) / 'outside.mp3'; outside.write_bytes(b'outside')
        for stored in ('relative.mp3', str(outside)):
            engine = FakeEngine('audio', self.root, [{'file_a': stored, 'file_b': stored}])
            with self.subTest(stored=stored), self.assertRaises(ValidationError):
                preview_media(engine, 'job1', 1, 0, 0)

    @unittest.skipUnless(hasattr(os, 'symlink'), 'symlinks unavailable')
    def test_leaf_and_ancestor_symlinks_are_rejected(self):
        real = self.root / 'real.mp3'; real.write_bytes(b'audio')
        leaf = self.root / 'leaf.mp3'; self.link_or_skip(leaf, real)
        directory = self.root / 'real-dir'; directory.mkdir()
        nested = directory / 'nested.mp3'; nested.write_bytes(b'audio')
        linked_dir = self.root / 'linked-dir'; linked_dir.symlink_to(directory, target_is_directory=True)
        for path in (leaf, linked_dir / 'nested.mp3'):
            engine = FakeEngine('audio', self.root, [{'file_a': str(path), 'file_b': str(path)}])
            with self.subTest(path=path), self.assertRaises(ValidationError):
                preview_media(engine, 'job1', 1, 0, 0)

    @unittest.skipUnless(hasattr(os, 'symlink'), 'symlinks unavailable')
    def test_replaced_source_root_is_rejected(self):
        path = self.root / 'track.mp3'; path.write_bytes(b'audio')
        engine = FakeEngine('audio', self.root, [{'file_a': str(path), 'file_b': str(path)}])
        original = self.root.with_name('original-source')
        self.root.rename(original)
        self.link_or_skip(self.root, original, target_is_directory=True)
        with self.assertRaisesRegex(ValidationError, 'source|link|replaced'):
            preview_media(engine, 'job1', 1, 0, 0)

    def link_or_skip(self, link, target, **kwargs):
        # Windows only allows symlinks with Developer Mode or elevation.
        try:
            link.symlink_to(target, **kwargs)
        except OSError as exc:
            self.skipTest(f'symlinks unavailable: {exc}')

    @unittest.skipIf(os.name == 'nt', 'Windows refuses to rename a file that is open, so the swap cannot happen')
    def test_component_identity_change_during_open_is_rejected(self):
        path = self.root / 'track.mp3'; path.write_bytes(b'audio')
        engine = FakeEngine('audio', self.root, [{'file_a': str(path), 'file_b': str(path)}])
        real_fstat = os.fstat

        def replace_after_open(fd):
            result = real_fstat(fd)
            path.rename(self.root / 'old-track.mp3')
            path.write_bytes(b'replacement')
            return result

        with mock.patch('src.core.preview_media.os.fstat', side_effect=replace_after_open):
            with self.assertRaisesRegex(ValidationError, 'changed'):
                preview_media(engine, 'job1', 1, 0, 0)

    def test_non_regular_unsupported_oversize_and_malformed_media_are_rejected(self):
        folder = self.root / 'folder.mp3'; folder.mkdir()
        unsupported = self.root / 'track.exe'; unsupported.write_bytes(b'audio')
        malformed = self.root / 'bad.jpg'; malformed.write_bytes(b'not an image')
        huge = self.root / 'huge.mp3'
        with huge.open('wb') as stream:
            stream.truncate(AUDIO_INPUT_MAX + 1)
        cases = [
            FakeEngine('audio', self.root, [{'file_a': str(folder), 'file_b': str(folder)}]),
            FakeEngine('audio', self.root, [{'file_a': str(unsupported), 'file_b': str(unsupported)}]),
            self.image_engine(malformed),
            FakeEngine('audio', self.root, [{'file_a': str(huge), 'file_b': str(huge)}]),
        ]
        for engine in cases:
            with self.subTest(path=engine.items), self.assertRaises(ValidationError):
                preview_media(engine, 'job1', 1, 0, 0)

    def test_paging_and_indices_reject_noncanonical_or_out_of_range_values(self):
        path = self.root / 'photo.jpg'; Image.new('RGB', (2, 2)).save(path)
        engine = self.image_engine(path)
        for values in (('01', 0, 0, 30), ('x', 0, 0, 30), (1, 0.5, 0, 30), (1, 0, True, 30), (1, 0, 0, 101)):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                preview_media(engine, 'job1', values[0], values[1], values[2], limit=values[3])


if __name__ == '__main__':
    unittest.main()
