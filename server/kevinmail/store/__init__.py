"""Store. SQLite with FTS5 on a PersistentVolume. Message bodies,
attachments and passwords encrypted with AES-256-GCM, key from the
KEVINMAIL_STORE_KEY secret. Implements Store in interfaces.py. Every query
is scoped to an owner.

  store = SqliteStore.from_env("/data/kevinmail.db")
  page = store.search(owner_id, "invoice", {"from": "example.com"})
  text, bold = snippet(page.items[0].body_text, "invoice")

Make a key for the Secret: python3 -m kevinmail.store.crypto
"""
from .crypto import Keyring, StoreKeyError
from .snapshot import snapshot_file
from .sqlite_store import VIEWS, BadCursor, SqliteStore
from .textindex import snippet

__all__ = ["BadCursor", "Keyring", "SqliteStore", "StoreKeyError", "VIEWS",
           "snapshot_file", "snippet"]
