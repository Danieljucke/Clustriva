"""Photo categories from file details and pixels only: no model, no network, and honest when unsure."""
import random
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from src.core import photo_categories as cats
from src.core.engine import Engine


def noise_photo(path, size=(1600, 1200), exif=None):
    random.seed(path.name)
    small = Image.new('RGB', (80, 60))
    small.putdata([(random.randrange(40, 200), random.randrange(40, 200), random.randrange(40, 200)) for _ in range(4800)])
    image = small.resize(size, Image.Resampling.BICUBIC)
    image.save(path, quality=92, **({'exif': exif} if exif else {}))
    return path


def camera_exif():
    exif = Image.Exif()
    exif[0x010F] = 'Canon'
    exif[0x0110] = 'EOS 90D'
    return exif.tobytes()


def screenshot(path, size=(1920, 1080)):
    image = Image.new('RGB', size, (32, 34, 40))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, size[0], 48), fill=(60, 64, 72))
    for row in range(12):
        draw.rectangle((40, 90 + row * 60, 700, 120 + row * 60), fill=(220, 220, 224))
    image.save(path)
    return path


def scanned_page(path):
    image = Image.new('RGB', (1240, 1754), (251, 251, 249))
    draw = ImageDraw.Draw(image)
    for row in range(40):
        draw.rectangle((140, 180 + row * 34, 140 + 700 + (row * 37) % 260, 192 + row * 34), fill=(30, 30, 30))
    image.save(path, quality=90)
    return path


def logo(path):
    image = Image.new('RGB', (800, 800), (229, 160, 74))
    draw = ImageDraw.Draw(image)
    draw.ellipse((150, 150, 650, 650), fill=(42, 26, 5))
    image.save(path)
    return path


class CategoryRuleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def category(self, path):
        return cats.classify(path)['category']

    def test_each_kind_is_recognised(self):
        self.assertEqual(self.category(noise_photo(self.dir / 'IMG_0001.jpg', exif=camera_exif())), 'Camera photos')
        self.assertEqual(self.category(screenshot(self.dir / 'capture.png')), 'Screenshots')
        self.assertEqual(self.category(scanned_page(self.dir / 'scan0001.jpg')), 'Documents')
        self.assertEqual(self.category(logo(self.dir / 'mark.png')), 'Graphics')

    def test_a_screenshot_name_is_enough_for_a_screen_sized_picture(self):
        self.assertEqual(self.category(noise_photo(self.dir / 'Screenshot 2026-01-02.png', (1280, 720))), 'Screenshots')

    def test_unsure_pictures_get_no_category(self):
        result = cats.classify(noise_photo(self.dir / 'something.jpg', (1500, 1000)))
        self.assertIsNone(result['category'])

    def test_every_answer_says_why_and_how_sure(self):
        result = cats.classify(logo(self.dir / 'mark.png'))
        self.assertTrue(result['reason'])
        self.assertTrue(50 <= result['confidence'] <= 100)

    def test_unreadable_files_are_not_categorised(self):
        bad = self.dir / 'bad.jpg'
        bad.write_bytes(b'nonsense')
        self.assertIsNone(cats.classify(bad)['category'])


class OrganizerIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name).resolve()
        self.source, self.dest = base / 'in', base / 'out'
        self.source.mkdir()
        screenshot(self.source / 'capture.png')
        scanned_page(self.source / 'scan.jpg')
        noise_photo(self.source / 'unclear.jpg', (1500, 1000))
        self.engine = Engine(base / 'state')

    def tearDown(self):
        self.temp.cleanup()

    def destinations(self, options):
        job = self.engine.scan_sync(self.source, self.dest, options)
        rows = self.engine.list_plan(job['id'])['items']
        return {Path(r['source']).name: (str(Path(r['destination']).relative_to(self.dest).as_posix()), r['status']) for r in rows}

    def test_categories_become_folders_when_switched_on(self):
        result = self.destinations({'orgPictureCategory': 'on'})
        self.assertEqual(result['capture.png'], ('Pictures/Screenshots/capture.png', 'ready'))
        self.assertEqual(result['scan.jpg'], ('Pictures/Documents/scan.jpg', 'ready'))
        # an unsure picture is still organized, into a plainly named folder, not held back for review
        self.assertEqual(result['unclear.jpg'], ('Pictures/Other pictures/unclear.jpg', 'ready'))

    def test_a_higher_confidence_setting_is_more_careful(self):
        result = self.destinations({'orgPictureCategory': 'on', 'orgClassifyConfidence': 100})
        self.assertEqual(result['capture.png'][0], 'Pictures/Other pictures/capture.png')

    def test_switched_off_changes_nothing(self):
        self.assertEqual(self.destinations({})['capture.png'][0], 'Pictures/capture.png')


if __name__ == '__main__':
    unittest.main()
