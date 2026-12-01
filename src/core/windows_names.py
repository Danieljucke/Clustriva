"""Destination-name safety for Windows and cross-platform collisions.

These checks never rename anything. A name that is unsafe or ambiguous is reported, and the
operation is routed to review by the caller. Nothing is guessed.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

RESERVED = {'CON', 'PRN', 'AUX', 'NUL'} | {f'COM{i}' for i in range(1, 10)} | {f'LPT{i}' for i in range(1, 10)}
INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
MAX_COMPONENT = 255
# Conservative limit: stays below MAX_PATH (260) with room for a final name and a short
# extension, unless the system long-path setting is known to be enabled.
MAX_PATH = 240


def name_problem(name: str):
    """Return a human-readable problem for one file or folder name, or None when it is safe."""
    if not name or name in ('.', '..'):
        return 'empty or relative name'
    if INVALID_CHARS.search(name):
        return 'contains a character Windows does not allow'
    if name != name.rstrip(' .'):
        return 'ends with a space or period, which Windows silently strips'
    stem = name.split('.', 1)[0].rstrip(' ').upper()
    if stem in RESERVED:
        return f'uses the reserved Windows device name {stem}'
    if len(name) > MAX_COMPONENT:
        return f'name is longer than {MAX_COMPONENT} characters'
    return None


def path_problem(path: Path):
    """Return a problem when the full destination path is too long for safe handling, else None."""
    text = str(path)
    if len(text) > MAX_PATH:
        return f'full path is {len(text)} characters, above the safe limit of {MAX_PATH}'
    return None


def target_problem(target: Path):
    """Problem for a planned destination path (its file name and total length), or None."""
    return name_problem(target.name) or path_problem(target)


def collision_key(path: Path) -> str:
    """Key under which two planned destinations are the same file on Windows.

    NTFS compares names case-insensitively, and other systems compare Unicode-normalized forms.
    Folding both means 'Café' written in NFC and NFD collide and are reviewed together.
    """
    return unicodedata.normalize('NFC', str(path)).casefold()
