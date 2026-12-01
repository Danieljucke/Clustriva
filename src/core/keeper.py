"""Keeper recommendation for verified exact-duplicate groups.

Policy 'neutral-v2'. Quarantine and the read API both use exactly this
ordering, so the recommendation shown to the user is the copy quarantine keeps.

Ordering, applied to each full-SHA-256-verified copy (a lower key sorts first):

1. Original name first: a stem without a copy marker such as "(1)", "_copy", "-copy", "(copy 2)", or "Copie".
2. An explicitly supplied preferred root first. Folder names themselves are never inferred as preferences.
3. Descriptive name first: a stem that is not purely numeric, is longer than five characters and does not start
   with a generic prefix (track, audio, file, img_, dsc_).
4. Older file first when metadata is available.
5. Full path as a deterministic tie-break (case-folded). This does not express a preference for any folder; it
   only makes the order stable when the two rules above do not separate the copies.

Folder names are never a quality signal. A 'Music' folder gives no advantage to any file type. Music-folder
preference, if ever wanted, must be a separate, explicit policy and must not replace this default.

A recommendation is not authorization. Quarantine still re-verifies every copy by size and full SHA-256, keeps
the first verified copy, and moves nothing when fewer than two verified copies remain.
"""
import re
from pathlib import Path

POLICY_VERSION = 'neutral-v2'

_GENERIC_PREFIXES = ('track', 'audio', 'file', 'img_', 'dsc_')
_COPY_MARKER = re.compile(
    r'(?:\s*\(\d+\)$)|(?:\(\s*(?:copy|copie)\s*\d*\s*\)$)|'
    r'(?:(?<![\w])(?:copy|copie)(?![\w]))|(?:[_-](?:copy|copie)(?![\w]))',
    re.IGNORECASE,
)


def _is_descriptive(stem):
    return not stem.isdigit() and len(stem) > 5 and not stem.casefold().startswith(_GENERIC_PREFIXES)


def _inside(path, root):
    if root is None:
        return False
    try:
        path.resolve().relative_to(Path(root).resolve())
        return True
    except (OSError, ValueError):
        return False


def _mtime(path):
    try:
        return path.stat(follow_symlinks=False).st_mtime_ns
    except OSError:
        return float('inf')


def keeper_key(path, preferred_root=None):
    """Sort key for neutral-v2: lower sorts first. The result is total and deterministic."""
    p = Path(path)
    stem = p.stem
    return (bool(_COPY_MARKER.search(stem)), not _inside(p, preferred_root),
            not _is_descriptive(stem), _mtime(p), str(p).casefold())


def rank(paths, preferred_root=None):
    """Paths ordered from the recommended keeper to the least preferred copy."""
    return sorted((Path(p) for p in paths), key=lambda p: keeper_key(p, preferred_root))


def recommend(paths, preferred_root=None):
    """The single recommended keeper, or None when there are no candidates."""
    ranked = rank(paths, preferred_root)
    return ranked[0] if ranked else None
