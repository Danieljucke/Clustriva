"""Persistent cache of raw media probe outputs.

What is cached: raw outputs of FFprobe (duration, container creation time) and of the Pillow EXIF
reader (capture date text and its provenance). What is NEVER cached: organization decisions,
filesystem-time fallbacks, or any authorization. The date policy runs after every read.

Identity: an entry is valid only for the same path, size and modification time AND the same
parser version. Any mismatch, unreadable JSON or wrong type is treated as a miss and re-probed.
Probes that failed because a tool was missing are not stored at all, so installing the tool later
cannot be masked by a cached empty result.

Storage: the existing state database (table ``media_cache``), inside the configured state folder.
"""
from __future__ import annotations

import json


class MediaCache:
    def __init__(self, db, parser_version: int):
        self.db = db
        self.parser_version = parser_version

    def get(self, path, st, kind: str):
        row = self.db.execute(
            'SELECT size,mtime_ns,data FROM media_cache WHERE path=? AND kind=? AND parser=?',
            (str(path), kind, self.parser_version)).fetchone()
        if row is None or row[0] != st.st_size or row[1] != st.st_mtime_ns:
            return None
        try:
            data = json.loads(row[2])
        except (TypeError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def put(self, path, st, kind: str, data: dict) -> None:
        self.db.execute(
            'INSERT OR REPLACE INTO media_cache(path,kind,parser,size,mtime_ns,data) VALUES(?,?,?,?,?,?)',
            (str(path), kind, self.parser_version, st.st_size, st.st_mtime_ns, json.dumps(data, sort_keys=True)))
