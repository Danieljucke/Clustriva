"""Image similarity correctness.

Pure grouping tests use synthetic 64-bit perceptual hashes so the chain scenario is exact.
Integration tests use real generated images in temporary folders. Nothing is ever deleted.
"""
import random
import tempfile
import time
import unittest
from pathlib import Path

from src.core import image_similarity as sim
from src.core.engine import Engine

try:
    from PIL import Image
except ImportError:  # pragma: no cover - optional dependency
    Image = None


def bits(*positions):
    value = 0
    for p in positions:
        value |= 1 << p
    return value


class AnchoredGroupingTests(unittest.TestCase):
    """The criterion: a file joins a group only if it is within the threshold of the group's ANCHOR."""

    def test_transitive_chain_is_not_merged_into_one_family(self):
        # A-B distance 6 (joins), B-C distance 1 but A-C distance 7 (must not join through B).
        a = bits()
        b = bits(0, 1, 2, 3, 4, 5)
        c = bits(0, 1, 2, 3, 4, 5, 6)
        self.assertEqual(sim.hamming(a, b), 6)
        self.assertEqual(sim.hamming(b, c), 1)
        self.assertEqual(sim.hamming(a, c), 7)
        result = sim.group_by_anchor([(a, 1.0), (b, 1.0), (c, 1.0)], threshold=sim.VARIANT_THRESHOLD)
        self.assertEqual([sorted(g.members) for g in result.groups], [[0, 1]])
        self.assertEqual(result.unassigned, [2])

    def test_same_hash_with_different_aspect_ratio_is_not_grouped(self):
        result = sim.group_by_anchor([(12345, 1.0), (12345, 1.5)], threshold=sim.VARIANT_THRESHOLD)
        self.assertEqual(result.groups, [])

    def test_identical_hashes_join_directly_as_near_identical(self):
        result = sim.group_by_anchor([(777, 1.0)] * 5, threshold=sim.VARIANT_THRESHOLD)
        self.assertEqual(len(result.groups), 1)
        self.assertEqual(len(result.groups[0].members), 5)
        self.assertTrue(all(d == 0 for _, d in result.groups[0].distances.items()))

    def test_tiers_distinguish_identical_likely_and_possible_variants(self):
        self.assertEqual(sim.tier_for(0), 'near_identical')
        self.assertEqual(sim.tier_for(3), 'likely_variant')
        self.assertEqual(sim.tier_for(6), 'possible_variant')
        self.assertIsNone(sim.tier_for(7))

    def test_nearby_but_unrelated_hashes_outside_threshold_stay_apart(self):
        rnd = random.Random(4)
        base = rnd.getrandbits(64)
        far = base ^ bits(*range(7))  # exactly 7 bits away
        result = sim.group_by_anchor([(base, 1.0), (far, 1.0)], threshold=sim.VARIANT_THRESHOLD)
        self.assertEqual(result.groups, [])

    def test_degenerate_hash_buckets_are_bounded(self):
        rnd = random.Random(9)
        hashes = [(rnd.getrandbits(8) << 56) | rnd.getrandbits(8) for _ in range(4000)]
        items = [(h, 1.0) for h in hashes]
        started = time.monotonic()
        result = sim.group_by_anchor(items, threshold=sim.VARIANT_THRESHOLD)
        self.assertLess(time.monotonic() - started, 20)
        self.assertLessEqual(result.comparisons, len(items) * 8 * sim.MAX_BAND_ANCHORS)

    def test_low_information_images_are_detected(self):
        self.assertTrue(sim.is_low_information([100] * 72))
        self.assertFalse(sim.is_low_information([0, 255] * 36))


@unittest.skipIf(Image is None, 'Pillow is not installed')
class PerceptualHashTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def scene(self, size=(320, 240)):
        image = Image.new('RGB', size, 'white')
        for x in range(20, size[0] - 20):
            for y in range(30, size[1] // 2):
                image.putpixel((x, y), (min(255, x), min(255, y * 2), 10))
        return image

    def test_same_scene_at_different_resolution_has_small_distance(self):
        big = self.scene((320, 240))
        small = big.resize((160, 120))
        d = sim.hamming(sim.dhash(big)[0], sim.dhash(small)[0])
        self.assertLessEqual(d, sim.VARIANT_THRESHOLD)

    def test_recompressed_jpeg_stays_within_threshold(self):
        image = self.scene()
        high = self.base / 'high.jpg'
        low = self.base / 'low.jpg'
        image.save(high, 'JPEG', quality=95)
        image.save(low, 'JPEG', quality=20)
        d = sim.hamming(sim.dhash(Image.open(high))[0], sim.dhash(Image.open(low))[0])
        self.assertLessEqual(d, sim.VARIANT_THRESHOLD)

    def test_uniform_image_is_flagged_as_low_information(self):
        blank = Image.new('RGB', (64, 64), (30, 30, 30))
        _, grey = sim.dhash(blank)
        self.assertTrue(sim.is_low_information(grey))


@unittest.skipIf(Image is None, 'Pillow is not installed')
class ImageJobTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.src = self.base / 'photos'
        self.src.mkdir()
        self.engine = Engine(self.base / 'state')

    def tearDown(self):
        self.tmp.cleanup()

    def scene(self, size=(320, 240)):
        image = Image.new('RGB', size, 'white')
        for x in range(20, size[0] - 20):
            for y in range(30, size[1] // 2):
                image.putpixel((x, y), (min(255, x), min(255, y * 2), 10))
        return image

    def test_same_photo_at_two_resolutions_is_one_review_group_with_metadata(self):
        big = self.scene((320, 240))
        big.save(self.src / 'photo.png')
        big.resize((160, 120)).save(self.src / 'photo_small.png')
        job = self.engine.images_sync(self.src)
        self.assertEqual(job['status'], 'completed')
        group = self.engine.image_groups(job['id'])['items'][0]
        self.assertTrue(group['review_required'])
        by_name = {Path(f['path']).name: f for f in group['files']}
        self.assertEqual((by_name['photo.png']['width'], by_name['photo.png']['height']), (320, 240))
        self.assertEqual((by_name['photo_small.png']['width'], by_name['photo_small.png']['height']), (160, 120))
        self.assertIn('distance', by_name['photo_small.png'])
        self.assertIn('tier', by_name['photo_small.png'])

    def test_identical_blank_images_are_not_grouped_and_never_touched(self):
        for i in range(30):
            Image.new('RGB', (32, 32), (10, 90, 200)).save(self.src / f'blank{i}.png')
        before = sorted(p.read_bytes() for p in self.src.iterdir())
        job = self.engine.images_sync(self.src)
        self.assertEqual(job['status'], 'completed')
        self.assertEqual(self.engine.image_groups(job['id'])['total'], 0)
        self.assertEqual(sorted(p.read_bytes() for p in self.src.iterdir()), before)

    def test_corrupt_and_unsupported_files_are_counted_not_fatal(self):
        self.scene().save(self.src / 'ok.png')
        (self.src / 'broken.jpg').write_bytes(b'\xff\xd8 not really a jpeg')
        (self.src / 'notes.txt').write_text('ignored', encoding='utf-8')
        job = self.engine.images_sync(self.src)
        self.assertEqual(job['status'], 'completed')
        self.assertEqual(job['review'], 1)

    def test_thousands_of_repetitive_images_finish_in_bounded_time(self):
        for i in range(1500):
            Image.new('RGB', (8, 8), (i % 3 * 80, 60, 60)).save(self.src / f'tile{i:05d}.png')
        started = time.monotonic()
        job = self.engine.images_sync(self.src)
        self.assertEqual(job['status'], 'completed')
        self.assertLess(time.monotonic() - started, 240)
        self.assertEqual(self.engine.image_groups(job['id'])['total'], 0)


if __name__ == '__main__':
    unittest.main()
