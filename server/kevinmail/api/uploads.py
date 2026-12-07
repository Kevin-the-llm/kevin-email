"""uploads.py -- files a person attached to a message they are writing.

Kept in memory only, for 24 hours, so an attachment never sits unencrypted
on disk: a restart loses unsent uploads, and the app uploads again. Capped
in total so a runaway client can't take the pod's memory.

Mailbox reads them by id when it sends: main.py hands it this object.
Ids are scoped to their owner like everything else.
"""
from __future__ import annotations

import mimetypes
import secrets
import threading
import time

MAX_FILE = 25 * 1024 * 1024        # Gmail's limit
MAX_TOTAL = 200 * 1024 * 1024
KEEP_S = 24 * 3600


class TooLarge(Exception):
    pass


class Uploads:
    def __init__(self, clock=time.time, max_file=MAX_FILE, max_total=MAX_TOTAL):
        self._clock = clock
        self.max_file = max_file
        self.max_total = max_total
        self._lock = threading.Lock()
        self._files: dict[str, tuple[str, str, str, bytes, float]] = {}

    def put(self, owner_id: str, filename: str, data: bytes) -> dict:
        if len(data) > self.max_file:
            raise TooLarge()
        name = safe_filename(filename)
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        uid = "up_" + secrets.token_urlsafe(18)
        with self._lock:
            self._expire()
            if sum(len(f[3]) for f in self._files.values()) + len(data) > self.max_total:
                raise TooLarge()
            self._files[uid] = (owner_id, name, ctype, data, self._clock())
        return {"id": uid, "filename": name, "size": len(data)}

    def get(self, owner_id: str, upload_id: str) -> tuple[str, str, bytes] | None:
        """(filename, content_type, bytes), or None if not this owner's."""
        with self._lock:
            self._expire()
            f = self._files.get(upload_id)
        if not f or f[0] != owner_id:
            return None
        return f[1], f[2], f[3]

    def drop(self, owner_id: str, upload_id: str) -> None:
        with self._lock:
            f = self._files.get(upload_id)
            if f and f[0] == owner_id:
                del self._files[upload_id]

    def _expire(self) -> None:
        cutoff = self._clock() - KEEP_S
        for k in [k for k, f in self._files.items() if f[4] < cutoff]:
            del self._files[k]


def safe_filename(name: str) -> str:
    """No folders, no control characters, not empty, not too long."""
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(c for c in name if c.isprintable() and c not in '"<>|:*?')
    name = name.strip(" .")[:200]
    return name or "attachment"
