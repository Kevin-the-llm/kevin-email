"""snapshot.py -- a consistent copy of the store for the nightly restic backup.

Uses SQLite's online backup, so the service keeps running while it copies.
The copy is written next to its final name, checked, synced to disk and then
renamed into place, so the backup job never picks up half a file. Mail in
the copy is still sealed: the backup needs no key, and the key (a sealed
secret) is never in it.

  python3 -m kevinmail.store.snapshot /data/kevinmail.db /data/backup/kevinmail.db
"""
from __future__ import annotations

import os
import sqlite3
import sys


def snapshot_connection(source: sqlite3.Connection, out_path: str) -> str:
    out_path = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    tmp = out_path + ".tmp"
    for leftover in (tmp, tmp + "-journal"):
        if os.path.exists(leftover):
            os.remove(leftover)
    os.close(os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600))
    dest = sqlite3.connect(tmp)
    try:
        source.backup(dest)
        dest.execute("PRAGMA journal_mode=DELETE")
        ok = dest.execute("PRAGMA quick_check").fetchone()[0]
        if ok != "ok":
            raise RuntimeError("snapshot failed its check")
    finally:
        dest.close()
    with open(tmp, "rb") as f:
        os.fsync(f.fileno())
    os.replace(tmp, out_path)
    dirfd = os.open(os.path.dirname(out_path), os.O_RDONLY)
    try:
        os.fsync(dirfd)
    finally:
        os.close(dirfd)
    return out_path


def snapshot_file(db_path: str, out_path: str) -> str:
    """From another process (the backup job's pre-hook). Read-only open."""
    src = sqlite3.connect("file:%s?mode=ro" % os.path.abspath(db_path), uri=True)
    try:
        return snapshot_connection(src, out_path)
    finally:
        src.close()


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        sys.stderr.write("usage: python3 -m kevinmail.store.snapshot STORE.db OUT.db\n")
        return 2
    snapshot_file(argv[0], argv[1])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
