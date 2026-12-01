"""No-clobber, verified file transfer and read-only reconciliation classification.

Rules enforced here, regardless of the caller:

* A destination name is only ever created with a no-clobber operation (hard link or
  exclusive-create temp file followed by a link). An existing destination is never replaced.
* A source is only removed after the destination has been verified and the source still
  matches the identity recorded in the journal before the move.
* Cross-volume (or link-unsupported) moves write a temporary file that is verified by reading
  it back before it is published under the final name. Partial output is never published.
* Classification never touches the filesystem except to read metadata and hash content.
"""
from __future__ import annotations

import errno
import hashlib
import os
import shutil
import stat
from pathlib import Path

from . import journal

COPY_BLOCK = 1 << 20
# errno values meaning "this volume or filesystem cannot create hard links": fall back to a copy.
LINK_UNSUPPORTED = {errno.EXDEV, errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL}


class TransferError(RuntimeError):
    """The operation was not completed. Destination state is described by the journal phase."""


class DestinationExists(TransferError):
    pass


class SourceChanged(TransferError):
    pass


class SourceRemovalFailed(TransferError):
    pass


class _LinkUnsupported(Exception):
    pass


def forced_copy_requested() -> bool:
    """Test seam: exercise the cross-volume copy path on a single volume (fault injection only)."""
    return os.environ.get(journal.FAULT_GATE) == '1' and os.environ.get('CLUSTRIVA_FORCE_COPY_PATH') == '1'


def sha256_file(path) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(COPY_BLOCK), b''):
            digest.update(block)
    return digest.hexdigest()


def identity_from_stat(st) -> str:
    return f'{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}'


def identity_of(path) -> str:
    return identity_from_stat(os.stat(path, follow_symlinks=False))


def _stat_or_none(path):
    try:
        return os.stat(path, follow_symlinks=False)
    except (FileNotFoundError, NotADirectoryError):
        return None


def _is_regular(st) -> bool:
    return st is not None and stat.S_ISREG(st.st_mode)


def _write_block(handle, block: bytes) -> None:
    """Single write seam so tests can simulate disk-full and mid-copy mutation."""
    handle.write(block)


def _result(category, action, reason):
    return {'category': category, 'action': action, 'reason': reason}


def _join(*parts):
    return '; '.join(p for p in parts if p)


def _flush_data(path: Path) -> None:
    """Flush a file's data to stable storage before its name is removed.

    Needs write access on Windows (FlushFileBuffers). PermissionError means the file is read-only;
    the caller decides. Other OSError values are real I/O failures and must keep both copies.
    """
    flags = os.O_RDWR | getattr(os, 'O_BINARY', 0)
    fd = os.open(path, flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


if os.name == 'nt':
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    _kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                      wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _kernel32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
    _kernel32.FlushFileBuffers.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _INVALID_HANDLE = ctypes.c_void_p(-1).value

    def flush_directory(path) -> bool:
        """Best-effort FlushFileBuffers on a directory handle. Returns False if unsupported or failed.

        Whether NTFS makes a directory entry durable across power loss through this call is NOT verified
        by this project. Recovery therefore never depends on it: a missing entry is classified as retryable.
        """
        handle = _kernel32.CreateFileW(str(path), 0x40000000, 0x7, None, 3, 0x02000000, None)
        if handle in (None, _INVALID_HANDLE):
            return False
        try:
            return bool(_kernel32.FlushFileBuffers(handle))
        finally:
            _kernel32.CloseHandle(handle)
else:
    def flush_directory(path) -> bool:
        """Best-effort directory fsync (POSIX). Returns False if unsupported or failed."""
        try:
            fd = os.open(path, os.O_RDONLY)
        except OSError:
            return False
        try:
            os.fsync(fd)
            return True
        except OSError:
            return False
        finally:
            os.close(fd)


def _same_volume(src: Path, dst_dir: Path) -> bool:
    return os.stat(src).st_dev == os.stat(dst_dir).st_dev


def _remove_own_partial(temp: Path) -> str:
    """Remove a partial file this operation created. Returns '' or a note if removal failed."""
    try:
        if temp.exists():
            os.unlink(temp)
        return ''
    except OSError as exc:
        return f'partial copy could not be removed: {exc}'


def _require_source(op) -> None:
    src = Path(op['source'])
    st = _stat_or_none(src)
    if not _is_regular(st) or identity_from_stat(st) != op['src_identity']:
        raise SourceChanged('source is missing or no longer matches its journal identity')


def execute_move(op, record, checkpoint=journal.checkpoint, force_copy=False):
    """Move ``op['source']`` to ``op['destination']`` with journaled, verified, no-clobber steps.

    ``op`` keys: op_id, source, destination, size, digest, src_identity, attempt.
    ``record(phase, detail=None, temp=None)`` persists each phase before the next step.
    The caller must already have persisted the 'prepared' row.
    """
    src, dst = Path(op['source']), Path(op['destination'])
    try:
        _require_source(op)
    except SourceChanged:
        record('failed_safe', detail='source changed before publication; nothing changed')
        raise
    if _stat_or_none(dst) is not None:
        record('failed_safe', detail='destination already exists; nothing changed')
        raise DestinationExists(f'destination already exists: {dst}')
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        use_copy = force_copy or not _same_volume(src, dst.parent)
    except OSError as exc:
        record('failed_safe', detail=f'destination folder unavailable: {exc}')
        raise TransferError(str(exc)) from exc
    if not use_copy:
        try:
            _publish_by_link(op, record, checkpoint)
            return
        except _LinkUnsupported:
            pass
    _publish_by_copy(op, record, checkpoint)


def _publish_by_link(op, record, checkpoint):
    src, dst = Path(op['source']), Path(op['destination'])
    record('linking')
    checkpoint('before_link')
    try:
        os.link(src, dst)
    except FileExistsError as exc:
        record('failed_safe', detail='destination appeared before publication; nothing changed')
        raise DestinationExists(f'destination appeared: {dst}') from exc
    except OSError as exc:
        if exc.errno in LINK_UNSUPPORTED:
            raise _LinkUnsupported() from exc
        record('failed_safe', detail=f'hard link failed: {exc}')
        raise TransferError(f'hard link failed: {exc}') from exc
    flush_directory(dst.parent)  # best effort; see DURABILITY_NOTES
    checkpoint('after_link')
    if identity_of(dst) != op['src_identity']:
        # Same inode expected. Leave both names and the phase as-is for reconciliation.
        raise TransferError('published destination does not match source identity; both kept')
    record('dst_published')
    checkpoint('after_publish')
    _finish(op, record, checkpoint)


def _copy_and_verify(op, temp: Path, checkpoint=journal.checkpoint) -> None:
    src = Path(op['source'])
    digest = hashlib.sha256()
    size = 0
    with open(src, 'rb') as fin, open(temp, 'xb') as fout:
        while True:
            block = fin.read(COPY_BLOCK)
            if not block:
                break
            _write_block(fout, block)
            digest.update(block)
            size += len(block)
        fout.flush()
        checkpoint('before_flush')
        os.fsync(fout.fileno())
        checkpoint('after_flush')
    shutil.copystat(src, temp)  # keep timestamps as the v0.6 copy path did
    if size != op['size'] or digest.hexdigest() != op['digest'] or identity_of(src) != op['src_identity']:
        raise SourceChanged('source changed during copy')
    if sha256_file(temp) != op['digest']:
        raise TransferError('partial copy failed read-back verification')


def _publish_by_copy(op, record, checkpoint):
    dst = Path(op['destination'])
    temp = dst.parent / f".clustriva-{op['op_id']}-{op.get('attempt', 1)}.partial"
    record('copying', temp=str(temp))
    checkpoint('before_copy')
    try:
        _copy_and_verify(op, temp, checkpoint)
    except SourceChanged:
        note = _remove_own_partial(temp)
        record('failed_safe', detail=_join('source changed during copy; nothing published', note))
        raise
    except OSError as exc:
        note = _remove_own_partial(temp)
        record('failed_safe', detail=_join(f'copy failed: {exc}', note))
        raise TransferError(f'copy failed: {exc}') from exc
    checkpoint('after_copy')
    try:
        os.link(temp, dst)
    except FileExistsError as exc:
        note = _remove_own_partial(temp)
        record('failed_safe', detail=_join('destination appeared before publication', note))
        raise DestinationExists(f'destination appeared: {dst}') from exc
    except OSError as exc:
        note = _remove_own_partial(temp)
        record('failed_safe', detail=_join(f'publication failed: {exc}', note))
        raise TransferError(f'publication failed: {exc}') from exc
    flush_directory(dst.parent)  # best effort; see DURABILITY_NOTES
    record('dst_published')
    checkpoint('after_publish')
    note = _remove_own_partial(temp)
    if note:
        record('dst_published', detail=note)
    if sha256_file(dst) != op['digest'] or os.stat(dst).st_size != op['size']:
        raise TransferError('published destination failed verification; both kept')
    _finish(op, record, checkpoint)


def _finish(op, record, checkpoint):
    record('dst_verified')
    checkpoint('after_verify')
    remove_source(op, record, checkpoint)


def remove_source(op, record, checkpoint=journal.checkpoint):
    """Remove the source only if it still matches the identity AND content recorded before the move.

    The content check matters: a rewrite that restores the modification time keeps size and
    identity unchanged, so the digest is re-read immediately before removal.
    """
    src = Path(op['source'])
    st = _stat_or_none(src)
    if not _is_regular(st) or identity_from_stat(st) != op['src_identity']:
        raise SourceChanged('source no longer matches its journal identity; not removed')
    if sha256_file(src) != op['digest']:
        raise SourceChanged('source content changed since the move was prepared; not removed')
    try:
        _flush_data(src)
    except PermissionError:
        pass  # read-only source: removal proceeds as in earlier rounds; see DURABILITY_NOTES
    except OSError as exc:
        record('dst_verified', detail=f'source data could not be flushed; both copies kept: {exc}')
        raise SourceRemovalFailed(str(exc)) from exc
    try:
        os.unlink(src)
    except OSError as exc:
        record('dst_verified', detail=f'source removal failed; both copies kept: {exc}')
        raise SourceRemovalFailed(str(exc)) from exc
    checkpoint('after_source_removed')
    record('completed')


def complete_pending(op, record, checkpoint=journal.checkpoint):
    """Finish an operation whose destination is verified and whose source is still present."""
    dst = Path(op['destination'])
    st = _stat_or_none(dst)
    if not _is_regular(st) or st.st_size != op['size'] or sha256_file(dst) != op['digest']:  # st checked first
        raise TransferError('destination no longer verifies; source kept')
    record('dst_verified')
    remove_source(op, record, checkpoint)


def classify(op) -> dict:
    """Read-only reconciliation of one unfinished journal row against the filesystem.

    Returns {'category', 'action', 'reason'}. ``action`` is one of:
      'reconcile' - safe database-only completion (destination verified, source already gone)
      'retry'     - source intact and destination absent: the move may be repeated
      'complete'  - destination verified, source still present: removal needs explicit RECOVER
      None        - manual investigation required; nothing will be changed automatically
    """
    src, dst = Path(op['source']), Path(op['destination'])
    temp = op.get('temp')
    temp_note = f'partial copy present at {temp}' if temp and os.path.lexists(temp) else ''
    src_st = _stat_or_none(src)
    dst_st = _stat_or_none(dst)
    src_ok = _is_regular(src_st) and identity_from_stat(src_st) == op['src_identity']

    if dst_st is None:
        if src_st is None:
            return _result('critical_missing', None,
                           'neither source nor destination exists; the file location is unknown')
        if src_ok and sha256_file(src) == op['digest']:
            return _result('retryable', 'retry', _join('source intact and destination absent', temp_note))
        return _result('source_changed', None,
                       'source differs from its journal identity; renewed verification required')

    if not _is_regular(dst_st) or dst_st.st_size != op['size'] or sha256_file(dst) != op['digest']:
        return _result('conflict_destination', None,
                       'destination content differs from the journal; kept for investigation')
    if src_st is None:
        return _result('recognized_completed', 'reconcile',
                       'destination verified and source already removed')
    if src_ok:
        return _result('pending_source_removal', 'complete',
                       'destination verified; source present with unchanged identity')
    return _result('source_changed', None, 'both paths exist and the source changed; both kept')
