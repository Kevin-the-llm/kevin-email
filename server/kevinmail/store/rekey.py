"""rekey.py -- copy the store under a new KEVINMAIL_STORE_KEY.

Every value is sealed and every blind token is keyed, so a new key means a
new store: this reads each thing with the old key and writes it into a fresh
file with the new one, through the same code the service uses.

Runbook, with the service stopped (scaled to 0):
  1. Make a key:      python3 -m kevinmail.store.crypto
  2. Copy:            KEVINMAIL_STORE_KEY=<old> KEVINMAIL_STORE_NEW_KEY=<new> \\
                        python3 -m kevinmail.store.rekey /data/kevinmail.db /data/kevinmail.new.db
  3. Move kevinmail.db aside, rename kevinmail.new.db to kevinmail.db.
  4. Reseal kevinmail-store-key with the new key, start the service.
  5. Once it's healthy, delete the old file and old snapshots on the next
     backup rotation (they still open only with the old key).

Sync positions are kept for folders the store knows; anything else is
fetched again, which is safe (upserts are idempotent).
"""
from __future__ import annotations

import base64
import dataclasses
import datetime as dt
import os
import sys
import zlib

from ..models import RawMessage, SyncState
from .crypto import Keyring, StoreKeyError
from .sqlite_store import SqliteStore

NEW_ENV = "KEVINMAIL_STORE_NEW_KEY"


def rekey(old: SqliteStore, new_path: str, new_keys: Keyring,
          owner_moves: dict | None = None) -> dict:
    """Copy everything in old into a new store at new_path, sealed with new_keys.

    owner_moves, {old owner id: new owner id}, hands each listed person's
    things to their new id on the way (owner_move.py)."""
    if os.path.exists(new_path):
        raise FileExistsError(new_path)
    if owner_moves is None:
        owner_moves = {}
    new = SqliteStore(new_path, new_keys)
    try:
        counts = _copy_accounts(old, new, owner_moves)
        counts["messages"] = _copy_messages(old, new)
        _copy_marks_and_triage(old, new)
        _copy_contacts_and_settings(old, new, owner_moves)
        _copy_memory_queue(old, new, owner_moves)
        _copy_follow_ups(old, new, owner_moves)
        _copy_calendar_queue(old, new, owner_moves)
        _copy_outbox(old, new, owner_moves)
        _copy_snoozes(old, new, owner_moves)
        _copy_mutes(old, new, owner_moves)
        _copy_unwanted_senders(old, new, owner_moves)
    except BaseException:
        new.close()
        os.remove(new_path)
        raise
    new.close()
    return counts


def _copy_accounts(old: SqliteStore, new: SqliteStore, owner_moves: dict) -> dict:
    """Accounts, passwords, folders and the sync positions we can map back."""
    counts = {"accounts": 0, "sync_states_dropped": 0}
    for account in old.all_accounts():
        new_owner_id = owner_moves.get(account.owner_id, account.owner_id)
        moved_account = dataclasses.replace(account, owner_id=new_owner_id)
        new.add_account(moved_account, old.password(account.id))
        folders = old.folders(account.owner_id, account.id)
        new.save_folders(account.id, folders)
        folder_ids = {}
        for folder in folders:
            folder_ids[old._folder_key(account.id, folder.id)] = folder.id
        states = old._rows("SELECT * FROM sync_state WHERE account_id=?", (account.id,))
        for state in states:
            if state["fkey"] not in folder_ids:
                counts["sync_states_dropped"] += 1
                continue
            new.save_sync_state(SyncState(account.id, folder_ids[state["fkey"]],
                                          state["uidvalidity"], state["last_uid"]))
        counts["accounts"] += 1
    return counts


def _copy_messages(old: SqliteStore, new: SqliteStore) -> int:
    """Every message, re-upserted from its raw bytes and stored copy."""
    copied = 0
    for row in old._rows("SELECT * FROM messages ORDER BY rowid"):
        owner_id, message_id = row["owner_id"], row["id"]
        message = old._message_from_row(row)
        folder_id = old.keys.open(row["folder"],
                                  old._message_where(owner_id, message_id, "folder")).decode()
        raw_bytes = zlib.decompress(old.keys.open(
            row["raw"], old._message_where(owner_id, message_id, "raw")))
        thread_suffix = row["thread_id"].rsplit("_", 1)[-1]
        gmail_thread_id = thread_suffix if thread_suffix.isdigit() else None
        raw = RawMessage(row["account_id"], folder_id, row["uid"], raw_bytes,
                         gmail_thread_id=gmail_thread_id)
        new.upsert_message(raw, message)
        copied += 1
    return copied


def _copy_marks_and_triage(old: SqliteStore, new: SqliteStore) -> None:
    """Kevin's verdicts and triage."""
    for row in old._rows("SELECT message_id FROM marks"):
        new.set_mark(row["message_id"], old.mark(row["message_id"]))
    for row in old._rows("SELECT thread_id FROM triage"):
        triage = old._triage(row["thread_id"])
        if triage is not None:
            new.set_triage(row["thread_id"], triage)


def _copy_contacts_and_settings(old: SqliteStore, new: SqliteStore, owner_moves: dict) -> None:
    """Known senders, senders whose pictures always show, and settings."""
    with new._transaction() as db:
        for row in old._rows("SELECT * FROM contacts"):
            where = "contacts:%s:%s" % (row["owner_id"], row["ckey"])
            address = old.keys.open(row["addr"], where).decode()
            new_owner_id = owner_moves.get(row["owner_id"], row["owner_id"])
            new._add_contact(db, new_owner_id, address, bool(row["trusted"]))
        for row in old._rows("SELECT * FROM image_senders"):
            where = "image_senders:%s:%s" % (row["owner_id"], row["ckey"])
            address = old.keys.open(row["addr"], where).decode()
            new_owner_id = owner_moves.get(row["owner_id"], row["owner_id"])
            new._add_image_sender(db, new_owner_id, address)
        for row in old._rows("SELECT * FROM settings"):
            new_owner_id = owner_moves.get(row["owner_id"], row["owner_id"])
            db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)",
                       (new_owner_id, row["data"]))


def _copy_memory_queue(old: SqliteStore, new: SqliteStore, owner_moves: dict) -> None:
    """What still has to go to Kevin's inbox, in the same order."""
    for owner_id, message_id, change in old.memory_queue():
        new.queue_for_memory(owner_moves.get(owner_id, owner_id), message_id, change)


def _copy_follow_ups(old: SqliteStore, new: SqliteStore, owner_moves: dict) -> None:
    """What Kevin said about unanswered mail, and what the person dismissed."""
    for row in old._rows("SELECT owner_id, message_id FROM follow_ups"):
        owner_id, message_id = row["owner_id"], row["message_id"]
        follow_up = old.follow_up(owner_id, message_id)
        new.save_follow_up(owner_moves.get(owner_id, owner_id), message_id, follow_up)


def _copy_calendar_queue(old: SqliteStore, new: SqliteStore, owner_moves: dict) -> None:
    """What Kevin Calendar still has to see, in the same order."""
    for owner_id, message_id in old.calendar_queue():
        new.queue_for_calendar(owner_moves.get(owner_id, owner_id), message_id)


def _copy_outbox(old: SqliteStore, new: SqliteStore, owner_moves: dict) -> None:
    """Mail that still has to go out. What went out already stays behind."""
    for row in old._rows("SELECT DISTINCT owner_id FROM outbox"):
        owner_id = row["owner_id"]
        for mail in old.outbox(owner_id):
            moved_mail = dataclasses.replace(mail, owner_id=owner_moves.get(owner_id, owner_id))
            new.add_to_outbox(moved_mail, old.outbox_content(owner_id, mail.id))


def _copy_snoozes(old: SqliteStore, new: SqliteStore, owner_moves: dict) -> None:
    """Threads that are away, and those that came back."""
    for row in old._rows("SELECT * FROM snoozes"):
        owner_id, thread_id = owner_moves.get(row["owner_id"], row["owner_id"]), row["thread_id"]
        new.snooze_thread(owner_id, thread_id, _moment(row["until"]))
        if row["woke_at"] is not None:
            new.wake_thread(owner_id, thread_id, _moment(row["woke_at"]))


def _copy_mutes(old: SqliteStore, new: SqliteStore, owner_moves: dict) -> None:
    for row in old._rows("SELECT * FROM mutes"):
        new.mute_thread(owner_moves.get(row["owner_id"], row["owner_id"]), row["thread_id"])


def _copy_unwanted_senders(old: SqliteStore, new: SqliteStore, owner_moves: dict) -> None:
    """Blocked senders, and the lists that the person left."""
    for row in old._rows("SELECT DISTINCT owner_id FROM blocked_senders"):
        owner_id = row["owner_id"]
        for blocked in old.blocked_senders(owner_id):
            new.block_sender(owner_moves.get(owner_id, owner_id), blocked.address,
                             blocked.blocked_at)
    for row in old._rows("SELECT * FROM unsubscribed"):
        owner_id, account_id = row["owner_id"], row["account_id"]
        where = old._unsubscribed_where(owner_id, account_id, row["ckey"])
        address = old.keys.open(row["addr"], where).decode()
        new.set_unsubscribed(owner_moves.get(owner_id, owner_id), account_id, address,
                             _moment(row["unsubscribed_at"]))


def _moment(seconds: int) -> dt.datetime:
    return dt.datetime.fromtimestamp(seconds, dt.timezone.utc)


def main(argv: list[str]) -> int:
    """python3 -m kevinmail.store.rekey OLD.db NEW.db"""
    if len(argv) != 2:
        sys.stderr.write("usage: python3 -m kevinmail.store.rekey OLD.db NEW.db\n")
        return 2
    new_key = os.environ.get(NEW_ENV, "")
    if not new_key:
        raise StoreKeyError("%s is not set." % NEW_ENV)
    old = SqliteStore(argv[0], Keyring.from_env())
    try:
        counts = rekey(old, argv[1], Keyring(base64.b64decode(new_key, validate=True)))
    finally:
        old.close()
    print(counts)   # counts only: no mail words
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
