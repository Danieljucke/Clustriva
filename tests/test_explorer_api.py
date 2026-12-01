"""Explorer and Gallery backend contract.

RED first. Explorer uses the organizer plan listing with two additive, read-only parameters: `q` (case-insensitive
substring of the source path, with LIKE wildcards matched literally) and `sort` (order, size_desc, path). Gallery
uses the similar-image groups, whose members already carry real dimensions, formats, sizes, distances and tiers.
Everything runs on disposable folders and a temporary state directory.
"""
import contextlib
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from src.core.engine import Engine, ValidationError
from src.core.server import create_server


class ExplorerContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='clustriva-explorer-')
        base = Path(self.tmp.name)
        self.src, self.dst, self.state = base / 'in', base / 'out', base / 'state'
        self.src.mkdir()
        self.dst.mkdir()
        sizes = {'alpha': 300, 'beta_100%': 100, 'gamma': 200, 'Holiday_photo': 50}
        for name, size in sizes.items():
            (self.src / f'{name}.txt').write_bytes(b'x' * size)
        for index in range(30):
            (self.src / f'bulk{index:02d}.txt').write_bytes(b'y' * (index + 1))
        self.engine = Engine(self.state)
        self.job = self.engine.scan_sync(self.src, self.dst, {})['id']

    def tearDown(self):
        self.tmp.cleanup()

    def test_search_is_case_insensitive_and_matches_the_source_path(self):
        page = self.engine.list_plan(self.job, 1, 200, q='holiday')
        names = [Path(item['source']).name for item in page['items']]
        self.assertEqual(names, ['Holiday_photo.txt'])
        self.assertEqual(page['total'], 1)

    def test_wildcards_in_the_search_are_literal(self):
        page = self.engine.list_plan(self.job, 1, 200, q='%')
        self.assertEqual([Path(i['source']).name for i in page['items']], ['beta_100%.txt'])
        underscore = self.engine.list_plan(self.job, 1, 200, q='_')
        self.assertGreaterEqual(underscore['total'], 2)
        # The search covers the whole source path, so the literal '_' must appear in the path, not necessarily the name.
        self.assertTrue(all('_' in i['source'] for i in underscore['items']))

    def test_total_and_pages_describe_the_filtered_result(self):
        first = self.engine.list_plan(self.job, 1, 10, q='bulk')
        second = self.engine.list_plan(self.job, 2, 10, q='bulk')
        third = self.engine.list_plan(self.job, 3, 10, q='bulk')
        self.assertEqual(first['total'], 30)
        names = [Path(i['source']).name for p in (first, second, third) for i in p['items']]
        self.assertEqual(len(names), 30)
        self.assertEqual(len(set(names)), 30)
        self.assertTrue(all('bulk' in n for n in names))

    def test_size_sort_is_descending_with_a_stable_tie_break(self):
        page = self.engine.list_plan(self.job, 1, 200, sort='size_desc')
        sizes = [item['size'] for item in page['items']]
        self.assertEqual(sizes, sorted(sizes, reverse=True))
        ids_for_equal = [item['id'] for item in page['items'] if item['size'] == sizes[0]]
        self.assertEqual(ids_for_equal, sorted(ids_for_equal))

    def test_path_sort_is_alphabetical_by_source(self):
        page = self.engine.list_plan(self.job, 1, 200, sort='path')
        sources = [item['source'] for item in page['items']]
        self.assertEqual(sources, sorted(sources, key=str.casefold))

    def test_unknown_sort_and_overlong_search_are_refused(self):
        with self.assertRaises(ValidationError):
            self.engine.list_plan(self.job, 1, 10, sort='name; DROP TABLE plan')
        with self.assertRaises(ValidationError):
            self.engine.list_plan(self.job, 1, 10, q='x' * 300)

    def test_default_order_is_unchanged(self):
        page = self.engine.list_plan(self.job, 1, 200)
        ids = [item['id'] for item in page['items']]
        self.assertEqual(ids, sorted(ids))

    def test_listing_is_read_only(self):
        before = [p.read_bytes() for p in sorted(self.src.iterdir())]
        status = self.engine.get_job(self.job)['status']
        self.engine.list_plan(self.job, 1, 200, q='a', sort='size_desc')
        self.assertEqual([p.read_bytes() for p in sorted(self.src.iterdir())], before)
        self.assertEqual(self.engine.get_job(self.job)['status'], status)

    def test_plan_endpoint_requires_the_session_token(self):
        server = create_server(self.engine, port=0)
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True)
        thread.start()
        try:
            url = f'http://127.0.0.1:{server.server_port}/api/plan?job={self.job}&q=bulk&sort=size_desc'
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(url, timeout=10)
            self.assertEqual(caught.exception.code, 403)
            request = urllib.request.Request(url, headers={'X-Clustriva-Token': server.session_token})
            with urllib.request.urlopen(request, timeout=10) as response:
                body = json.loads(response.read())
            self.assertEqual(body['total'], 30)
        finally:
            server.shutdown()
            server.server_close()


class GalleryContractTests(unittest.TestCase):
    def test_similar_image_members_carry_real_dimensions_and_tiers(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest('Pillow not installed')
        with tempfile.TemporaryDirectory(prefix='clustriva-gallery-') as tmp:
            base = Path(tmp)
            src = base / 'pics'
            src.mkdir()
            from PIL import ImageDraw

            def textured(seed_step, size):
                # Uniform images are low-information and are never grouped; use a varied pattern instead.
                canvas = Image.new('RGB', size, (0, 0, 0))
                draw = ImageDraw.Draw(canvas)
                for x in range(0, size[0], seed_step):
                    draw.rectangle([x, 0, x + seed_step // 2, size[1]], fill=((x * 37) % 256, (x * 91) % 256, (x * 53) % 256))
                draw.ellipse([size[0] // 4, size[1] // 4, size[0] // 2, size[1] // 2], fill=(240, 30, 30))
                return canvas

            beach = textured(4, (64, 48))
            beach.save(src / 'Beach sunset.png')
            beach.resize((32, 24)).save(src / 'Beach sunset small.png')
            other = Image.new('RGB', (40, 40), (0, 0, 0))
            ImageDraw.Draw(other).polygon([(0, 40), (20, 0), (40, 40)], fill=(10, 200, 240))
            other.save(src / 'Forest.png')
            engine = Engine(base / 'state')
            job = engine.images_sync(src)
            page = engine.image_groups(job['id'], 1, 30)
            self.assertGreaterEqual(page['total'], 1)
            members = page['items'][0]['files']
            for member in members:
                self.assertTrue(member['path'])
                self.assertIsInstance(member['width'], int)
                self.assertIsInstance(member['height'], int)
                self.assertIn(member['tier'], ('near_identical', 'likely_variant', 'possible_variant'))
                self.assertIn(member['role'], ('anchor', 'variant'))
                self.assertIn('distance', member)
            self.assertTrue(page['items'][0]['review_required'])


if __name__ == '__main__':
    unittest.main()
