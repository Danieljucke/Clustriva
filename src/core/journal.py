"""Durable operation journal for filesystem-changing operations.

Every file move (organize, quarantine, restore, authorized rule run) gets one journal row.
The row is committed *before* the first filesystem change and advanced after each verified
step, so a process that dies at any point leaves enough evidence for reconciliation.

This is not an atomic transaction across SQLite and the filesystem. Recovery works by
comparing the last journal phase with the real filesystem state (see transfer.classify).

Phases
------
prepared        row committed, no filesystem change yet
linking         same-volume hard link about to be created
copying         cross-volume (or fallback) temporary copy in progress
dst_published   destination name created (no-clobber) and verified against the source identity
dst_verified    destination content verified; source removal is next
completed       source removed and recorded (terminal)
failed_safe     operation aborted with no published destination (terminal)

``needs_reconciliation`` is not stored: it is what an unfinished row becomes after a restart.
"""
from __future__ import annotations

import os

SCHEMA_VERSION = 1

PHASES = ('prepared', 'linking', 'copying', 'dst_published', 'dst_verified', 'completed', 'failed_safe')
UNFINISHED = ('prepared', 'linking', 'copying', 'dst_published', 'dst_verified')

SCHEMA_V1 = '''
CREATE TABLE IF NOT EXISTS journal(
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  op_id TEXT NOT NULL UNIQUE,
  job_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  phase TEXT NOT NULL,
  source TEXT NOT NULL,
  destination TEXT NOT NULL,
  size INTEGER NOT NULL,
  digest TEXT NOT NULL,
  src_identity TEXT NOT NULL,
  temp TEXT,
  attempt INTEGER NOT NULL DEFAULT 1,
  rule_id TEXT,
  detail TEXT,
  created REAL NOT NULL,
  updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS journal_job_phase ON journal(job_id, phase, seq);
'''

FAULT_GATE = 'CLUSTRIVA_FAULT_INJECTION'
FAULT_POINT = 'CLUSTRIVA_FAULT_POINT'
FAULT_MODE = 'CLUSTRIVA_FAULT_MODE'
FAULT_SKIP = 'CLUSTRIVA_FAULT_SKIP'
FAULT_EXIT_CODE = 86


class InjectedFault(RuntimeError):
    """Raised by checkpoint() in 'raise' mode. Used only by tests."""


_fault_hits: dict[str, int] = {}


def checkpoint(name: str) -> None:
    """Named boundary for crash-injection tests.

    Inert unless CLUSTRIVA_FAULT_INJECTION=1 and CLUSTRIVA_FAULT_POINT equals ``name``.
    Mode 'exit' terminates the process abruptly (os._exit); mode 'raise' raises InjectedFault.
    CLUSTRIVA_FAULT_SKIP lets the first N hits pass.
    """
    if os.environ.get(FAULT_GATE) != '1' or os.environ.get(FAULT_POINT) != name:
        return
    hits = _fault_hits.get(name, 0)
    _fault_hits[name] = hits + 1
    if hits < int(os.environ.get(FAULT_SKIP, '0') or 0):
        return
    if os.environ.get(FAULT_MODE, 'raise') == 'exit':
        os._exit(FAULT_EXIT_CODE)
    raise InjectedFault(name)


def migrate(db) -> None:
    """Bring a state database to SCHEMA_VERSION. Idempotent and never touches existing tables."""
    version = db.execute('PRAGMA user_version').fetchone()[0]
    if version < 1:
        db.executescript(SCHEMA_V1)
        db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
