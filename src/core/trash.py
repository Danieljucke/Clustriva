"""Removing files on purpose: to the Recycle Bin or Trash, or permanently.

Both ways refuse to follow links: a link or junction is removed as a link, never traversed.
"""
from __future__ import annotations

import ctypes
import os
import shutil
import stat
import sys
import threading
import time
import urllib.parse
from pathlib import Path


def is_link(path) -> bool:
    """True for symlinks and Windows junctions, without following them."""
    try:
        if os.path.islink(path):
            return True
        junction = getattr(os.path, 'isjunction', None)
        if junction:
            return junction(path)
        return bool(getattr(os.lstat(path), 'st_file_attributes', 0) & 0x400)  # reparse point
    except OSError:
        return False


# ---------------------------------------------------------------- permanent

def delete_permanently(path, on_file=None) -> None:
    """Remove a file or folder for good. ``on_file`` is called once for each file or link removed."""
    path = os.fspath(path)
    if is_link(path):
        os.rmdir(path) if os.path.isdir(path) and os.name == 'nt' else os.unlink(path)
        if on_file:
            on_file()
        return
    if not os.path.isdir(path):
        _unlink(path)
        if on_file:
            on_file()
        return
    with os.scandir(path) as entries:
        children = [entry.path for entry in entries]
    for child in children:
        delete_permanently(child, on_file)
    os.rmdir(path)


def _unlink(path: str) -> None:
    try:
        os.unlink(path)
    except PermissionError:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)  # read-only files (git objects, package caches)
        os.unlink(path)


# ---------------------------------------------------------------- recycle bin / trash

FO_DELETE = 3
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOERRORUI = 0x0400
# Windows asks the user before destroying something that cannot go to the Recycle Bin.
FOF_WANTNUKEWARNING = 0x4000


if sys.platform == 'win32':
    from ctypes import wintypes

    class _FileOperation(ctypes.Structure):
        _fields_ = [('hwnd', wintypes.HWND), ('wFunc', wintypes.UINT), ('pFrom', wintypes.LPCWSTR),
                    ('pTo', wintypes.LPCWSTR), ('fFlags', wintypes.WORD), ('fAnyOperationsAborted', wintypes.BOOL),
                    ('hNameMappings', ctypes.c_void_p), ('lpszProgressTitle', wintypes.LPCWSTR)]

    def _shell_file_operation(operation) -> int:
        return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))


MAX_BIN_PATH = 259          # the Recycle Bin refuses longer paths, and asks the user instead of failing quietly


def _too_long(path: str) -> bool:
    """True if this item, or anything inside it, has a path the Recycle Bin cannot take."""
    if len(path) > MAX_BIN_PATH:
        return True
    if not os.path.isdir(path) or is_link(path):
        return False
    prefix = chr(92) * 2 + '?' + chr(92)          # the \\?\ form lifts Windows' 260 character limit
    stack = [prefix + path]
    while stack:
        try:
            with os.scandir(stack.pop()) as entries:
                for entry in entries:
                    if len(entry.path) - len(prefix) > MAX_BIN_PATH:
                        return True
                    if entry.is_dir(follow_symlinks=False) and not is_link(entry.path):
                        stack.append(entry.path)
        except OSError:
            continue
    return False


def _close_prompts() -> int:
    """Answer "No" to any Windows prompt our own process is showing. Returns how many were closed.

    The shell may ask "delete permanently?" from a hidden window. Nobody can click it, so the removal would wait
    for ever. Saying No keeps the item where it is.
    """
    if sys.platform != 'win32':
        return 0
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    own = kernel32.GetCurrentProcessId()
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        name = ctypes.create_unicode_buffer(32)
        user32.GetClassNameW(hwnd, name, 32)
        if pid.value == own and name.value == '#32770':          # the standard dialog class
            found.append(hwnd)
        return True

    user32.EnumWindows(visit, 0)
    for hwnd in found:
        user32.PostMessageW(hwnd, 0x0111, 7, 0)                  # WM_COMMAND, IDNO
        user32.PostMessageW(hwnd, 0x0010, 0, 0)                  # WM_CLOSE, for dialogs with only OK or Cancel
    return len(found)


def move_to_trash(path) -> None:
    """Send a file or folder to the Recycle Bin (Windows) or Trash. Raises OSError if it did not move."""
    path = os.path.abspath(os.fspath(path))
    if sys.platform != 'win32':
        _posix_trash(path)
        return
    if _too_long(path):
        raise OSError('Too long for the Recycle Bin. Choose "Delete permanently" for this one.')
    flags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI | FOF_WANTNUKEWARNING
    # pFrom is a list of names that ends with two null characters; ctypes adds the second one.
    operation = _FileOperation(None, FO_DELETE, path + '\0', None, flags, False, None, None)
    outcome = {}

    def work():
        outcome['code'] = _shell_file_operation(operation)

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    waited = 0.0
    while worker.is_alive():
        worker.join(0.25)
        waited += 0.25
        if waited >= 1.5 and worker.is_alive():
            _close_prompts()                      # a prompt nobody can see would block for ever
    code = outcome.get('code', -1)
    if code or operation.fAnyOperationsAborted or os.path.lexists(path):
        raise OSError(f'Windows could not move this to the Recycle Bin (code {code}). Choose "Delete permanently" for this one.')


def _posix_trash(path: str) -> None:
    home = Path.home()
    if sys.platform == 'darwin':
        files, info = home / '.Trash', None
    else:
        base = Path(os.environ.get('XDG_DATA_HOME') or home / '.local' / 'share') / 'Trash'
        files, info = base / 'files', base / 'info'
        info.mkdir(parents=True, exist_ok=True)
    files.mkdir(parents=True, exist_ok=True)
    if os.lstat(path).st_dev != os.stat(files).st_dev:
        raise OSError('This item is on another drive and cannot be moved to the Trash')
    name, target, number = os.path.basename(path), None, 0
    while target is None or os.path.lexists(target):
        target = files / (name if not number else f'{name} {number}')
        number += 1
    if info is not None:
        (info / (target.name + '.trashinfo')).write_text(
            f'[Trash Info]\nPath={urllib.parse.quote(path)}\nDeletionDate={time.strftime("%Y-%m-%dT%H:%M:%S")}\n', 'utf-8')
    shutil.move(path, target)
