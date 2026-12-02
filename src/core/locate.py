"""Find a dropped folder on this computer.

A browser tells a page only the folder's name and what is inside it, never where it is. This looks for that name in
the places people keep their files and answers only when exactly one folder fits. Read-only, bounded in depth and time.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

ROOT_NAMES = ('Desktop', 'Downloads', 'Documents', 'Pictures', 'Videos', 'Movies', 'Music')
SKIP = {'node_modules', '.git', 'appdata', '$recycle.bin', 'system volume information', '__pycache__', '.venv'}
MAX_DEPTH = 4
MAX_SECONDS = 3.0


def _roots(home: Path):
    seen = []
    for name in ROOT_NAMES:
        for base in (home, *home.glob('OneDrive*')):
            path = base / name
            if path.is_dir() and path not in seen:
                seen.append(path)
    return seen or [home]


def _children(folder: str):
    try:
        return {entry.name for entry in os.scandir(folder)}
    except OSError:
        return None


def _matches(folder: str, lowered: str, wanted: set[str]):
    if Path(folder).name.lower() != lowered:
        return False
    inside = _children(folder)
    return inside is not None and (len(wanted) >= 200 and wanted <= inside or inside == wanted)


def locate_folder(name, children, home: Path):
    """The absolute path of the single folder called `name` holding `children`, else None."""
    if not isinstance(name, str) or not name or any(sep in name for sep in ('/', chr(92))) or name in ('.', '..'):
        return None
    wanted = {child for child in (children or []) if isinstance(child, str)}
    lowered = name.lower()
    deadline = time.monotonic() + MAX_SECONDS
    found = []
    roots = _roots(Path(home))
    for root in roots:
        if time.monotonic() >= deadline:
            return None
        if _matches(str(root), lowered, wanted):
            found.append(str(root))
    stack = [(str(root), 0) for root in roots]
    while stack and time.monotonic() < deadline:
        folder, depth = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            if time.monotonic() >= deadline:
                return None
            try:
                if not entry.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            if _matches(entry.path, lowered, wanted):
                found.append(entry.path)
            if depth + 1 < MAX_DEPTH and entry.name.lower() not in SKIP:
                stack.append((entry.path, depth + 1))
    if stack:
        return None
    if time.monotonic() >= deadline:
        return None
    return found[0] if len(found) == 1 else None
