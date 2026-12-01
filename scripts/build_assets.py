"""Rebuild the logo and splash images from one description of the Clustriva 'layers' mark.

Usage (from the repository root, needs Pillow):
    python scripts/build_assets.py

Writes Assets/Clustriva-logo-1024.png, Assets/splash.png, packaging/Clustriva.ico and packaging/Clustriva.icns.
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
AMBER = (229, 160, 74, 255)
INK = (42, 26, 5, 255)
PAPER = (246, 246, 244, 255)
TEXT = (27, 27, 25, 255)
MUTED = (107, 107, 100, 255)

# 64 x 64 design grid
FULL = dict(radius=16, diamond=[(32, 13), (51, 23), (32, 33), (13, 23)],
            lines=(((13, 32.5), (32, 42.5), (51, 32.5)), ((13, 42), (32, 52), (51, 42))), stroke=4.0)
# 16 to 24 px: two thicker layers so they stay separate on screen
SMALL = dict(radius=12, diamond=[(32, 10), (55, 22.5), (32, 35), (9, 22.5)],
             lines=(((10, 38), (32, 50), (54, 38)),), stroke=7.5)


def logo(size: int) -> Image.Image:
    grid = SMALL if size <= 24 else FULL
    scale = 8 if size < 128 else 4
    big = size * scale
    k = big / 64
    image = Image.new('RGBA', (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, big - 1, big - 1), radius=grid['radius'] * k, fill=AMBER)
    draw.polygon([(x * k, y * k) for x, y in grid['diamond']], fill=INK)
    width = grid['stroke'] * k
    for line in grid['lines']:
        points = [(x * k, y * k) for x, y in line]
        draw.line(points, fill=INK, width=round(width), joint='curve')
        for x, y in (points[0], points[-1]):
            draw.ellipse((x - width / 2, y - width / 2, x + width / 2, y + width / 2), fill=INK)
    return image.resize((size, size), Image.Resampling.LANCZOS)


def _font(size: int, bold: bool = False):
    for name in (('segoeuib.ttf', 'Arial Bold.ttf') if bold else ('segoeui.ttf', 'Arial.ttf')):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def splash(width: int = 440, height: int = 300) -> Image.Image:
    image = Image.new('RGBA', (width, height), PAPER)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, width - 1, height - 1), outline=(207, 207, 200, 255))
    mark = logo(96)
    image.alpha_composite(mark, ((width - 96) // 2, 66))
    draw.text((width / 2, 196), 'Clustriva', font=_font(30, bold=True), fill=TEXT, anchor='mm')
    draw.text((width / 2, height - 24), 'by Mélo Technology', font=_font(14), fill=MUTED, anchor='mm')
    return image


def main() -> None:
    logo(1024).save(ROOT / 'Assets' / 'Clustriva-logo-1024.png')
    splash().save(ROOT / 'Assets' / 'splash.png')
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    images = {size: logo(size) for size in sizes + [512, 1024]}
    images[256].save(ROOT / 'packaging' / 'Clustriva.ico', format='ICO', sizes=[(s, s) for s in sizes],
                     append_images=[images[s] for s in sizes if s != 256])
    images[1024].save(ROOT / 'packaging' / 'Clustriva.icns', format='ICNS',
                      append_images=[images[s] for s in (16, 32, 64, 128, 256, 512)])
    print('assets written')


if __name__ == '__main__':
    main()
