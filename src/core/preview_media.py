"""Bounded, read-only previews for files already present in stored media results."""
from __future__ import annotations

from io import BytesIO
import os
from pathlib import Path
import stat
import unicodedata

from .engine import ValidationError


PAGE_LIMIT_MAX = 100
IMAGE_INPUT_MAX = 25 * 1024 * 1024
AUDIO_INPUT_MAX = 20 * 1024 * 1024
IMAGE_PIXELS_MAX = 40_000_000
THUMBNAIL_SIZE = (1600, 1600)
AUDIO_MIMES = {
    '.aac': 'audio/aac',
    '.flac': 'audio/flac',
    '.m4a': 'audio/mp4',
    '.mp3': 'audio/mpeg',
    '.oga': 'audio/ogg',
    '.ogg': 'audio/ogg',
    '.opus': 'audio/ogg',
    '.wav': 'audio/wav',
    '.webm': 'audio/webm',
}


def preview_media(engine, job_id, page, item_index, member_index, *, limit=30) -> tuple[bytes, str]:
    """Return preview bytes and MIME for one member of an existing paged media result.

    The caller supplies indices, never a path. The path is recovered from the stored
    result and must still be an ordinary non-symlink file below the job's scan root.
    """
    page = _integer(page, 'page')
    limit = _integer(limit, 'limit')
    item_index = _integer(item_index, 'item index')
    member_index = _integer(member_index, 'member index')
    if page < 1 or not 1 <= limit <= PAGE_LIMIT_MAX or item_index < 0 or member_index < 0:
        raise ValidationError('Invalid media preview selection')

    job = engine.get_job(job_id)
    # Result ordering is immutable only after the producer has settled. Refusing
    # live pages prevents a delayed request from selecting a newly inserted row.
    if job.get('status') not in ('completed', 'quarantined', 'restored'):
        raise ValidationError('Media preview requires a completed scan')
    if job['kind'] == 'images':
        result = engine.image_groups(job_id, page, limit)
        item = _selected(result, item_index)
        members = item.get('files')
        if not isinstance(members, list) or member_index >= len(members):
            raise ValidationError('Invalid media preview selection')
        member = members[member_index]
        if not isinstance(member, dict) or not isinstance(member.get('path'), str):
            raise ValidationError('Malformed stored media result')
        path = member['path']
        expected_size = member.get('size_bytes')
        mode = 'image'
    elif job['kind'] == 'audio':
        result = engine.audio_matches(job_id, page, limit)
        item = _selected(result, item_index)
        if member_index not in (0, 1):
            raise ValidationError('Invalid media preview selection')
        key = 'file_a' if member_index == 0 else 'file_b'
        path = item.get(key)
        if not isinstance(path, str):
            raise ValidationError('Malformed stored media result')
        mode = 'audio'
        expected_size = None
    else:
        raise ValidationError('Media preview requires an image or audio scan')

    opened, size = _open_scanned_file(job.get('source'), path)
    with opened:
        if mode == 'image':
            if type(expected_size) is not int or size != expected_size:
                raise ValidationError('Image changed after the scan')
            if size > IMAGE_INPUT_MAX:
                raise ValidationError('Image is too large to preview')
            return _image_thumbnail(opened), 'image/jpeg'
        mime = AUDIO_MIMES.get(Path(path).suffix.casefold())
        if mime is None:
            raise ValidationError('Audio format is not browser-playable')
        if size > AUDIO_INPUT_MAX:
            raise ValidationError('Audio file is too large to preview')
        data = opened.read(AUDIO_INPUT_MAX + 1)
        if len(data) != size or len(data) > AUDIO_INPUT_MAX:
            raise ValidationError('Audio file changed while reading')
        return data, mime


def _integer(value, label: str) -> int:
    if isinstance(value, bool):
        raise ValidationError(f'Invalid {label}')
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValidationError(f'Invalid {label}') from exc
    if isinstance(value, float) and not value.is_integer():
        raise ValidationError(f'Invalid {label}')
    if isinstance(value, str) and value.strip() != str(parsed):
        raise ValidationError(f'Invalid {label}')
    return parsed


def _selected(result, item_index: int) -> dict:
    items = result.get('items') if isinstance(result, dict) else None
    if not isinstance(items, list) or item_index >= len(items):
        raise ValidationError('Invalid media preview selection')
    item = items[item_index]
    if not isinstance(item, dict):
        raise ValidationError('Malformed stored media result')
    return item


def _open_scanned_file(source, stored_path: str):
    root = Path(source) if isinstance(source, str) else None
    path = Path(stored_path)
    if root is None or not root.is_absolute() or not path.is_absolute():
        raise ValidationError('Malformed stored media path')
    try:
        root_stat = root.stat(follow_symlinks=False)
        if not stat.S_ISDIR(root_stat.st_mode) or _is_link_like(root):
            raise ValidationError('Scanned source is no longer an ordinary folder')
        resolved_root = root.resolve(strict=True)
        # Engine scan jobs persist the canonical root. A different resolution
        # means an ancestor was rebound (symlink/junction/mount alias) later.
        if _canonical_text(root) != _canonical_text(resolved_root):
            raise ValidationError('Scanned source path was replaced after the scan')
        relative = path.relative_to(root)
        if not relative.parts:
            raise ValidationError('Stored media path is not a file')
        current = root
        checked = [(root, root_stat.st_dev, root_stat.st_ino)]
        for part in relative.parts:
            current = current / part
            entry = current.stat(follow_symlinks=False)
            if stat.S_ISLNK(entry.st_mode) or _is_link_like(current):
                raise ValidationError('Links and junctions cannot be previewed')
            checked.append((current, entry.st_dev, entry.st_ino))
        if not stat.S_ISREG(entry.st_mode):
            raise ValidationError('Stored media is not an ordinary file')
        resolved_path = path.resolve(strict=True)
        resolved_path.relative_to(resolved_root)
    except ValidationError:
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValidationError('Stored media is unavailable or outside the scanned source') from exc

    flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    fd = None
    try:
        fd = os.open(path, flags)
        opened_stat = os.fstat(fd)
        if not stat.S_ISREG(opened_stat.st_mode) or (opened_stat.st_dev, opened_stat.st_ino) != (entry.st_dev, entry.st_ino):
            raise ValidationError('Stored media changed while opening')
        # Recheck every traversed component after opening. O_NOFOLLOW protects the leaf where supported.
        for checked_path, device, inode in checked:
            after = checked_path.stat(follow_symlinks=False)
            if _is_link_like(checked_path) or (after.st_dev, after.st_ino) != (device, inode):
                raise ValidationError('Stored media path changed while opening')
        stream = os.fdopen(fd, 'rb')
        fd = None  # the stream now owns the descriptor
        return stream, opened_stat.st_size
    except OSError as exc:
        raise ValidationError('Stored media could not be opened safely') from exc
    finally:
        if fd is not None:
            os.close(fd)


def _image_thumbnail(opened) -> bytes:
    try:
        from PIL import Image, ImageOps, UnidentifiedImageError
    except ImportError as exc:
        raise ValidationError('Image previews require Pillow') from exc
    try:
        with Image.open(opened) as original:
            width, height = original.size
            if width < 1 or height < 1 or width * height > IMAGE_PIXELS_MAX:
                raise ValidationError('Image dimensions are unsafe to preview')
            image = ImageOps.exif_transpose(original)
            image.thumbnail(THUMBNAIL_SIZE, Image.Resampling.LANCZOS)
            if image.mode not in ('RGB', 'L'):
                rgba = image.convert('RGBA')
                background = Image.new('RGB', rgba.size, 'white')
                background.paste(rgba, mask=rgba.getchannel('A'))
                image = background
            elif image.mode == 'L':
                image = image.convert('RGB')
            output = BytesIO()
            image.save(output, 'JPEG', quality=85, optimize=True)
            return output.getvalue()
    except ValidationError:
        raise
    except (OSError, SyntaxError, ValueError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise ValidationError('Image cannot be previewed') from exc


def _is_link_like(path: Path) -> bool:
    """True for symlinks and Windows junctions without following the target."""
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, 'is_junction', None)
        return bool(is_junction and is_junction())
    except OSError:
        return True


def _canonical_text(path: Path) -> str:
    """Comparable path text, tolerating equivalent macOS Unicode forms only."""
    return unicodedata.normalize('NFC', os.path.normcase(os.path.abspath(path)))
