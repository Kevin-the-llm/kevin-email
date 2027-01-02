"""owner_move.py -- hand mail kept under an old owner id to its new one.

Before 0.2.0 a person's owner id was u_<the part of their address before
the @>. It is now u_<the whole address>, so sam@old.example and
sam@new.example never share a mailbox. Every sealed value and blind token
names its owner id, so a move is a copy into a fresh file, like a re-key
(rekey.py) with the same key.

The service runs this once at start, before it opens the store. The old
file is kept beside the new one as <name>.before-owner-move; delete it once
the service is healthy.
"""
from __future__ import annotations

import os

from .crypto import Keyring
from .rekey import rekey
from .sqlite_store import SqliteStore

OWNER_TABLES = ("accounts", "contacts", "image_senders", "settings", "memory_queue",
                "calendar_queue", "follow_ups", "outbox", "snoozes", "mutes",
                "blocked_senders", "unsubscribed")
KEPT_SUFFIX = ".before-owner-move"
NEW_SUFFIX = ".owner-move"


def old_ids_in_use(store: SqliteStore, owner_moves: dict) -> list[str]:
    """The old owner ids of owner_moves that still have rows in the store."""
    in_use = []
    for old_owner_id in sorted(owner_moves):
        for table in OWNER_TABLES:
            row = store._row("SELECT 1 FROM %s WHERE owner_id=? LIMIT 1" % table,
                             (old_owner_id,))
            if row is not None:
                in_use.append(old_owner_id)
                break
    return in_use


def move_owners(path: str, keys: Keyring, owner_moves: dict) -> dict | None:
    """Move the store at path to the new owner ids. Returns the copy's counts,
    or None when there was nothing to move (a new store, or one moved before)."""
    if not owner_moves or not os.path.exists(path):
        return None
    new_path = path + NEW_SUFFIX
    kept_path = path + KEPT_SUFFIX
    old = SqliteStore(path, keys)
    try:
        if not old_ids_in_use(old, owner_moves):
            return None
        if os.path.exists(kept_path):
            raise FileExistsError(kept_path)
        # A copy left by a start that died half way is not complete.
        if os.path.exists(new_path):
            os.remove(new_path)
        counts = rekey(old, new_path, keys, owner_moves)
    finally:
        old.close()
    os.replace(path, kept_path)
    os.replace(new_path, path)
    return counts
