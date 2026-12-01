"""Single-owner lock for a Clustriva state directory.

The lock is an operating-system file lock on ``<state>/clustriva.lock``:

* Windows: ``msvcrt.locking`` on the first byte, non-blocking.
* POSIX: ``fcntl.flock`` exclusive, non-blocking.

Ownership is the lock itself, never the file's existence: a stale lock file left by a crashed
process does not block anyone, because the operating system releases the lock when the process
ends, however it ends. The lock file is never deleted, which avoids races between deleters.

There is deliberately no force-unlock API. Two different state folders are independent locks.
This lock prevents two Clustriva processes from owning the same state folder. It does not stop
two instances that use different state folders from changing the same external source files.
"""
from __future__ import annotations

import os
from pathlib import Path

LOCK_NAME = 'clustriva.lock'

if os.name == 'nt':
    import msvcrt

    def _try_lock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # raises OSError if another process holds it

    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _try_lock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


class StateLockError(RuntimeError):
    """Another live process owns this state folder."""


class StateLock:
    """Holds the state-folder lock for the lifetime of the process once acquired."""

    def __init__(self, state_dir: Path):
        self.state_dir = Path(state_dir).expanduser().resolve()
        self.path = self.state_dir / LOCK_NAME
        self._fd: int | None = None

    @property
    def held(self) -> bool:
        return self._fd is not None

    def acquire(self) -> None:
        if self._fd is not None:
            return
        self.state_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            _try_lock(fd)
        except OSError as exc:
            os.close(fd)
            raise StateLockError(
                f'The state folder {self.state_dir} is in use by another running Clustriva instance. '
                'Close that instance first, or choose a different --state folder.') from exc
        self._fd = fd

    def release(self) -> None:
        if self._fd is None:
            return
        fd, self._fd = self._fd, None
        try:
            _unlock(fd)
        finally:
            os.close(fd)

    def __enter__(self) -> 'StateLock':
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()
