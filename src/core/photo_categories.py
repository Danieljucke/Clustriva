"""Photo categories from file details and pixels only. No model, no network.

Each answer carries a confidence and a reason. When nothing fits well the category is None: Clustriva
does not guess what is in a picture.
"""
from __future__ import annotations

from pathlib import Path

OTHER = 'Other pictures'
SCREEN_NAMES = ('screenshot', 'screen shot', 'screen_shot', 'capture d', 'captura de pantalla', '屏幕截图', 'screencapture')
SCREEN_SIZES = {(1280, 720), (1280, 800), (1366, 768), (1440, 900), (1536, 864), (1600, 900), (1680, 1050), (1920, 1080),
                (1920, 1200), (2048, 1152), (2560, 1080), (2560, 1440), (2560, 1600), (2880, 1800), (3440, 1440),
                (3840, 2160), (3024, 1964), (2880, 1864),
                # phones
                (750, 1334), (828, 1792), (1080, 1920), (1080, 2340), (1080, 2400), (1125, 2436), (1170, 2532),
                (1179, 2556), (1242, 2688), (1284, 2778), (1290, 2796), (1440, 3200)}
EXIF_MAKE, EXIF_MODEL = 0x010F, 0x0110


def _answer(category, confidence, reason):
    return {'category': category, 'confidence': confidence, 'reason': reason}


def available() -> bool:
    """False when Pillow is missing, so that such an answer is never cached."""
    import importlib.util
    return importlib.util.find_spec('PIL') is not None


def classify(path) -> dict:
    path = Path(path)
    try:
        from PIL import Image
    except ImportError:
        return _answer(None, 0, 'Pillow is not installed')
    try:
        with Image.open(path) as image:
            width, height = image.size
            fmt = image.format
            exif = image.getexif()
            camera = bool(exif.get(EXIF_MAKE) or exif.get(EXIF_MODEL))
            image.draft('RGB', (400, 400))
            sample = image.convert('RGB')
            sample.thumbnail((200, 200), Image.Resampling.NEAREST)
            pixels = list(sample.get_flattened_data() if hasattr(sample, 'get_flattened_data') else sample.getdata())
    except Exception:
        return _answer(None, 0, 'The picture could not be read')
    if camera:
        return _answer('Camera photos', 95, 'Taken by a camera (camera details are inside the file)')
    screen = (width, height) in SCREEN_SIZES or (height, width) in SCREEN_SIZES
    if any(word in path.stem.casefold() for word in SCREEN_NAMES):
        return _answer('Screenshots', 95, 'Named like a screenshot')
    if screen and fmt == 'PNG':
        return _answer('Screenshots', 90, 'Exactly the size of a screen and saved as PNG')

    total = len(pixels) or 1
    paper = sum(1 for r, g, b in pixels if min(r, g, b) > 215 and max(r, g, b) - min(r, g, b) < 18) / total
    ink = sum(1 for r, g, b in pixels if max(r, g, b) < 110) / total
    grey = sum(1 for r, g, b in pixels if max(r, g, b) - min(r, g, b) < 24) / total
    if paper > 0.55 and 0.02 < ink < 0.40 and grey > 0.90:
        return _answer('Documents', 85, 'Mostly white paper with dark text')
    shades = len({(r >> 4, g >> 4, b >> 4) for r, g, b in pixels})
    if shades <= 24:
        return _answer('Graphics', 80, 'Flat colours, like a logo or drawing')
    return _answer(None, 0, 'Nothing clear enough to choose a category')
