"""sqlite_store.py -- SqliteStore, the real Store (interfaces.Store).

One SQLite file in WAL mode on the PersistentVolume, one connection behind
a lock (the API's threads and the sync loops share it). Mail is sealed with
AES-256-GCM field by field (crypto.py), so the file, its WAL and every
backup snapshot are safe to copy without the key.

Owner scoping: every call that takes an owner_id checks it in SQL. An id
that belongs to someone else raises NotFound, exactly like a missing one.
Calls without an owner_id (sync bookkeeping, marks, triage) are for the
service's own loops and are never reached from a request directly.

Message and thread ids: thread ids made here are "t_<account>_<...>", so
two people's mail can never share a thread. Message ids come from the sync's
parser and must be unique per account; upserting an id that belongs to a
different account is refused. Re-upserting a message with a new
folder/uid is how a move is recorded.
"""
from __future__ import annotations

import base64
import contextlib
import dataclasses as dc
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import sqlite3
import threading
import time
import zlib
from email import message_from_bytes
from email import parser as email_parser
from email import policy as email_policy

from cryptography.exceptions import InvalidTag

from ..interfaces import NotFound
from ..models import (
    Account, Address, BlockedSender, Folder, FollowUp, KevinMark, Message, OutboxMail, OutboxState,
    Page, Priority, QuickAction, RawMessage, Settings, Subscription, SyncState, Thread, ThreadSummary, Triage, Verdict,
)
from ..quick_actions import is_list_mail, may_have_button, quick_action_for
from . import codec, schema, textindex
from .crypto import Keyring, StoreKeyError

SECONDS_SENDS_KEPT = 30 * 24 * 60 * 60
# Mail that left the outbox. Its row stays a while, so a repeated call is known.
_OUT_OF_OUTBOX = (OutboxState.SENT, OutboxState.CANCELLED)
# A draft or a deleted reply answers nobody.
_NOT_IN_CONVERSATION = schema.DEAD | schema.DRAFTS

VIEWS = ("for_you", "inbox", "archived", "all", "unread", "starred", "sent", "drafts",
         "kevin_spam", "trash", "snoozed", "folder")
MIN_SQLITE = (3, 43, 0)      # FTS5 contentless_delete

_SEVERITY = {Verdict.PHISHING: 2, Verdict.SPAM: 1}
_HOSTILE = (Verdict.SPAM.value, Verdict.PHISHING.value)
# SQL, on threads t. One that came back keeps its row, with the time it did.
_IS_SNOOZED = ("EXISTS (SELECT 1 FROM snoozes s WHERE s.thread_id=t.id AND s.woke_at IS NULL)")
_PRIORITY_RANK = {Priority.NEEDS_YOU.value: 0, Priority.CAN_WAIT.value: 1}
# The views of the person's own mail: a row there is about who it goes to.
_OWN_MAIL_VIEWS = {"sent": schema.SENT, "drafts": schema.DRAFTS}
_UNTRIAGED_RANK = 1      # untriaged sorts with can_wait: "needs you" first, the rest by date
_CANARY = b"kevinmail store key check"
_MESSAGE_ID = re.compile(r"<([^<>]+)>")

_INSERT_MESSAGE = (
    "INSERT INTO messages (id, account_id, owner_id, thread_id, fkey, uid, date, "
    "seen, starred, has_att, roles, msgid_key, content_key, folder, head, body, raw, "
    "labels, is_list_mail) VALUES (:id, :account_id, :owner_id, :thread_id, :fkey, :uid, :date, "
    ":seen, :starred, :has_att, :roles, :msgid_key, :content_key, :folder, :head, "
    ":body, :raw, :labels, :is_list_mail)")
_UPDATE_MESSAGE = (
    "UPDATE messages SET id = :id, account_id = :account_id, owner_id = :owner_id, "
    "thread_id = :thread_id, fkey = :fkey, uid = :uid, date = :date, seen = :seen, "
    "starred = :starred, has_att = :has_att, roles = :roles, msgid_key = :msgid_key, "
    "content_key = :content_key, folder = :folder, head = :head, body = :body, raw = "
    ":raw, labels = :labels, is_list_mail = :is_list_mail WHERE rowid = :rowid")


class BadCursor(ValueError):
    """A cursor that this store did not make, or made for another view."""


class SqliteStore:
    """The encrypted, owner-scoped mail store. See the module docstring."""

    def __init__(self, path: str, keys: Keyring):
        if sqlite3.sqlite_version_info < MIN_SQLITE:
            wanted = ".".join(str(part) for part in MIN_SQLITE)
            raise RuntimeError("SQLite %s is too old; the store needs %s or later "
                               "(FTS5 contentless_delete)." % (sqlite3.sqlite_version, wanted))
        self.path = path
        self.keys = keys
        self._lock = threading.RLock()
        if path != ":memory:" and not os.path.exists(path):
            # Owner read/write only. SQLite gives the WAL the same mode.
            os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        for pragma in ("PRAGMA journal_mode=WAL", "PRAGMA synchronous=NORMAL",
                       "PRAGMA secure_delete=ON", "PRAGMA busy_timeout=5000",
                       "PRAGMA foreign_keys=OFF"):
            self.db.execute(pragma)
        try:
            self._migrate()
            self._check_key()
        except BaseException:
            self.db.close()
            raise

    @classmethod
    def from_env(cls, path: str) -> "SqliteStore":
        """Open the store with the key from KEVINMAIL_STORE_KEY."""
        return cls(path, Keyring.from_env())

    def close(self) -> None:
        """Close the database connection."""
        with self._lock:
            self.db.close()

    @contextlib.contextmanager
    def _transaction(self):
        """One write transaction, holding the lock; rolled back on any error."""
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield self.db
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
            self.db.execute("COMMIT")

    def _rows(self, sql, args=()):
        """All rows of a read-only query."""
        with self._lock:
            return self.db.execute(sql, args).fetchall()

    def _row(self, sql, args=()):
        """The first row of a read-only query, or None."""
        with self._lock:
            return self.db.execute(sql, args).fetchone()

    def _migrate(self):
        """Bring the schema up to schema.VERSION; refuse a newer store."""
        with self._lock:
            have = self.db.execute("PRAGMA user_version").fetchone()[0]
            if have > schema.VERSION:
                raise RuntimeError("The store is schema %d; this code knows %d." %
                                   (have, schema.VERSION))
            for step in range(have, schema.VERSION):
                # executescript commits first, so wrap the step ourselves.
                self.db.executescript("BEGIN IMMEDIATE;\n%s\nPRAGMA user_version=%d;\nCOMMIT;"
                                      % (schema.MIGRATIONS[step], step + 1))

    def _check_key(self):
        """Refuse to run with a key other than the one the store was made with."""
        row = self._row("SELECT v FROM meta WHERE k='canary'")
        if row is None:
            with self._transaction() as db:
                db.execute("INSERT INTO meta VALUES ('canary', ?)",
                           (self.keys.seal(_CANARY, "meta:canary"),))
            return
        try:
            matches = self.keys.open(row["v"], "meta:canary") == _CANARY
        except (InvalidTag, StoreKeyError):
            matches = False
        if not matches:
            raise StoreKeyError("KEVINMAIL_STORE_KEY is not the key this store was made with.")

    def _seal(self, value, where: str) -> bytes:
        """Encrypt bytes, or a model or JSON-able value, bound to where."""
        if not isinstance(value, bytes):
            value = codec.dumps(value)
        return self.keys.seal(value, where)

    def _open(self, blob: bytes, where: str):
        """Decrypt a sealed JSON value."""
        return codec.loads(self.keys.open(blob, where))

    def _folder_key(self, account_id: str, folder_id: str) -> str:
        return self.keys.blind("folder:" + account_id, folder_id)

    def _label_key(self, owner_id: str, label: str) -> str:
        return self.keys.blind("label:" + owner_id, label.casefold())

    def _msgid_key(self, account_id: str, message_id_header: str | None) -> str | None:
        """Key for ONE Message-ID, as _message_ids() returns them."""
        if not message_id_header:
            return None
        return self.keys.blind("msgid:" + account_id, message_id_header)

    def _msgid_keys(self, account_id: str, headers: list) -> list[str]:
        """Keys for every Message-ID found in a list of header values."""
        found = []
        for header in headers:
            for message_id in _message_ids(header):
                found.append(self._msgid_key(account_id, message_id))
        return found

    def _contact_key(self, owner_id: str, address: str) -> str:
        return self.keys.blind("contact:" + owner_id, address.strip().lower())

    def _image_sender_key(self, owner_id: str, address: str) -> str:
        return self.keys.blind("image_sender:" + owner_id, address.strip().lower())

    def _blocked_key(self, owner_id: str, address: str) -> str:
        return self.keys.blind("blocked:" + owner_id, address.strip().lower())

    def _unsubscribed_key(self, owner_id: str, address: str) -> str:
        return self.keys.blind("unsubscribed:" + owner_id, address.strip().lower())

    def _content_key(self, account_id: str, rfc822: bytes) -> str:
        """Blind hash of the raw bytes: tells a move (same bytes) from new mail."""
        return self.keys.blind("raw:" + account_id, hashlib.sha256(rfc822).hexdigest())

    def _owner_of(self, account_id: str) -> str:
        row = self._row("SELECT owner_id FROM accounts WHERE id=?", (account_id,))
        if row is None:
            raise NotFound(account_id)
        return row["owner_id"]

    def _account_where(self, owner_id, account_id, column):
        return "accounts:%s:%s:%s" % (owner_id, account_id, column)

    def _message_where(self, owner_id, message_id, column):
        return "messages:%s:%s:%s" % (owner_id, message_id, column)

    def _account_from_row(self, row) -> Account:
        where = self._account_where(row["owner_id"], row["id"], "data")
        return codec.account(self._open(row["data"], where))

    def add_account(self, account: Account, password: str) -> None:
        """Store a new account and its password, both sealed."""
        data_where = self._account_where(account.owner_id, account.id, "data")
        password_where = self._account_where(account.owner_id, account.id, "password")
        with self._transaction() as db:
            if db.execute("SELECT 1 FROM accounts WHERE id=?", (account.id,)).fetchone():
                raise ValueError("account id already exists")
            db.execute("INSERT INTO accounts VALUES (?,?,?,?)", (
                account.id, account.owner_id, self._seal(account, data_where),
                self._seal(password.encode(), password_where)))

    def accounts(self, owner_id: str) -> list[Account]:
        """One person's accounts."""
        rows = self._rows("SELECT * FROM accounts WHERE owner_id=? ORDER BY rowid", (owner_id,))
        return [self._account_from_row(row) for row in rows]

    def all_accounts(self) -> list[Account]:
        """Every account, for the sync loop."""
        rows = self._rows("SELECT * FROM accounts ORDER BY rowid")
        return [self._account_from_row(row) for row in rows]

    def account(self, owner_id: str, account_id: str) -> Account:
        """One account of this person, or NotFound."""
        row = self._row("SELECT * FROM accounts WHERE id=? AND owner_id=?",
                        (account_id, owner_id))
        if row is None:
            raise NotFound(account_id)
        return self._account_from_row(row)

    def password(self, account_id: str) -> str:
        """The account's password, for the sync loop only."""
        row = self._row("SELECT * FROM accounts WHERE id=?", (account_id,))
        if row is None:
            raise NotFound(account_id)
        where = self._account_where(row["owner_id"], account_id, "password")
        return self.keys.open(row["password"], where).decode()

    def update_account(self, account: Account) -> None:
        """Save changed account details. The owner can't change."""
        with self._transaction() as db:
            row = db.execute("SELECT owner_id FROM accounts WHERE id=?", (account.id,)).fetchone()
            if row is None:
                raise NotFound(account.id)
            if row["owner_id"] != account.owner_id:
                raise ValueError("an account can't change owner")
            where = self._account_where(account.owner_id, account.id, "data")
            db.execute("UPDATE accounts SET data=? WHERE id=?",
                       (self._seal(account, where), account.id))

    def set_password(self, owner_id: str, account_id: str, password: str) -> None:
        """Replace the account's secret, sealed. Its mail stays."""
        where = self._account_where(owner_id, account_id, "password")
        with self._transaction() as db:
            changed = db.execute("UPDATE accounts SET password=? WHERE id=? AND owner_id=?", (
                self._seal(password.encode(), where), account_id, owner_id)).rowcount
            if not changed:
                raise NotFound(account_id)

    def remove_account(self, owner_id: str, account_id: str) -> None:
        """Delete an account and everything stored for it."""
        with self._transaction() as db:
            if not db.execute("SELECT 1 FROM accounts WHERE id=? AND owner_id=?",
                              (account_id, owner_id)).fetchone():
                raise NotFound(account_id)
            db.execute("DELETE FROM fts WHERE rowid IN "
                       "(SELECT rowid FROM messages WHERE account_id=?)", (account_id,))
            db.execute("DELETE FROM msg_labels WHERE mrow IN "
                       "(SELECT rowid FROM messages WHERE account_id=?)", (account_id,))
            db.execute("DELETE FROM msg_refs WHERE mrow IN "
                       "(SELECT rowid FROM messages WHERE account_id=?)", (account_id,))
            db.execute("DELETE FROM marks WHERE message_id IN "
                       "(SELECT id FROM messages WHERE account_id=?)", (account_id,))
            db.execute("DELETE FROM follow_ups WHERE message_id IN "
                       "(SELECT id FROM messages WHERE account_id=?)", (account_id,))
            db.execute("DELETE FROM triage WHERE thread_id IN "
                       "(SELECT id FROM threads WHERE account_id=?)", (account_id,))
            db.execute("DELETE FROM messages WHERE account_id=?", (account_id,))
            db.execute("DELETE FROM threads WHERE account_id=?", (account_id,))
            db.execute("DELETE FROM folders WHERE account_id=?", (account_id,))
            db.execute("DELETE FROM sync_state WHERE account_id=?", (account_id,))
            db.execute("DELETE FROM outbox WHERE account_id=?", (account_id,))
            db.execute("DELETE FROM snoozes WHERE account_id=?", (account_id,))
            db.execute("DELETE FROM mutes WHERE account_id=?", (account_id,))
            db.execute("DELETE FROM unsubscribed WHERE account_id=?", (account_id,))
            db.execute("DELETE FROM accounts WHERE id=?", (account_id,))

    def sync_state(self, account_id: str, folder_id: str) -> SyncState | None:
        """Where sync left off in one folder, or None."""
        row = self._row("SELECT * FROM sync_state WHERE account_id=? AND fkey=?",
                        (account_id, self._folder_key(account_id, folder_id)))
        if row is None:
            return None
        return SyncState(account_id, folder_id, row["uidvalidity"], row["last_uid"])

    def save_sync_state(self, state: SyncState) -> None:
        """Record where sync left off in one folder."""
        with self._transaction() as db:
            db.execute("INSERT OR REPLACE INTO sync_state VALUES (?,?,?,?)", (
                state.account_id, self._folder_key(state.account_id, state.folder_id),
                state.uidvalidity, state.last_uid))

    def save_folders(self, account_id: str, folders: list[Folder]) -> None:
        """Replace the account's folder list; re-file messages if roles changed."""
        owner_id = self._owner_of(account_id)
        with self._transaction() as db:
            if not db.execute("SELECT 1 FROM accounts WHERE id=?", (account_id,)).fetchone():
                raise NotFound(account_id)
            roles_before = self._folder_roles(db, account_id)
            db.execute("DELETE FROM folders WHERE account_id=?", (account_id,))
            for position, folder in enumerate(folders):
                folder_key = self._folder_key(account_id, folder.id)
                sealed = self._seal({"id": folder.id, "name": folder.name, "unread": folder.unread},
                                    "folders:%s:%s" % (account_id, folder_key))
                db.execute("INSERT INTO folders VALUES (?,?,?,?,?)",
                           (account_id, folder_key, position, folder.role, sealed))
            roles_after = self._folder_roles(db, account_id)
            if _with_meaning(roles_after) != _with_meaning(roles_before):
                self._recompute_roles(db, owner_id, account_id, roles_after)

    def folders(self, owner_id: str, account_id: str) -> list[Folder]:
        """The account's folders, in the order the provider listed them."""
        self.account(owner_id, account_id)
        folders = []
        rows = self._rows("SELECT * FROM folders WHERE account_id=? ORDER BY pos", (account_id,))
        for row in rows:
            data = self._open(row["data"], "folders:%s:%s" % (account_id, row["fkey"]))
            folders.append(Folder(data["id"], account_id, data["name"], row["role"],
                                  data["unread"]))
        return folders

    def _folder_roles(self, db, account_id) -> dict[str, str]:
        """{folder key: role} for one account."""
        roles = {}
        for row in db.execute("SELECT fkey, role FROM folders WHERE account_id=?", (account_id,)):
            roles[row["fkey"]] = row["role"]
        return roles

    def _roles_for(self, account_id, folder_key, labels, folder_roles) -> int:
        """Role bits for a message, from its folder and its labels."""
        bits = schema.ROLE_BITS.get(folder_roles.get(folder_key, ""), 0)
        for label in labels:
            bits |= schema.LABEL_BITS.get(label.casefold(), 0)
            label_as_folder = folder_roles.get(self._folder_key(account_id, label), "")
            bits |= schema.ROLE_BITS.get(label_as_folder, 0)
        return bits

    def _recompute_roles(self, db, owner_id, account_id, folder_roles):
        """Re-file an account's messages after its folder roles changed."""
        touched_threads = set()
        rows = db.execute("SELECT rowid, id, fkey, labels, roles, thread_id FROM messages "
                          "WHERE account_id=?", (account_id,)).fetchall()
        for row in rows:
            labels = self._open(row["labels"], self._message_where(owner_id, row["id"], "labels"))
            bits = self._roles_for(account_id, row["fkey"], labels, folder_roles)
            if bits != row["roles"]:
                db.execute("UPDATE messages SET roles=? WHERE rowid=?", (bits, row["rowid"]))
                touched_threads.add(row["thread_id"])
        for thread_id in touched_threads:
            self._refresh_thread(db, thread_id)

    def thread_id_for(self, account_id: str, raw: RawMessage,
                      in_reply_to: str | None, references: list[str]) -> str:
        """Pick the thread: X-GM-THRID when present, else a stored copy of
        this message, else References, else a new thread."""
        if raw.gmail_thread_id:
            return "t_%s_%s" % (account_id, raw.gmail_thread_id)
        existing = self._existing_thread(account_id, raw)
        if existing:
            return existing
        parent_headers = [in_reply_to, *reversed(references or [])]
        for parent_key in self._msgid_keys(account_id, parent_headers):
            row = self._row("SELECT thread_id FROM messages WHERE msgid_key=? "
                            "AND account_id=? LIMIT 1", (parent_key, account_id))
            if row:
                return row["thread_id"]
        own_ids = _message_ids(_header(raw.rfc822, "Message-ID"))
        if own_ids:
            own_key = self._msgid_key(account_id, own_ids[0])
            # A reply that arrived before this message.
            row = self._row("SELECT m.thread_id FROM msg_refs r JOIN messages m "
                            "ON m.rowid=r.mrow WHERE r.rkey=? AND m.account_id=? LIMIT 1",
                            (own_key, account_id))
            if row:
                return row["thread_id"]
            return "t_%s_r%s" % (account_id, own_key[:16])
        location = "%s/%d" % (raw.folder_id, raw.uid)
        return "t_%s_n%s" % (account_id,
                             self.keys.blind("nomsgid:" + account_id, location, 8))

    def _existing_thread(self, account_id: str, raw: RawMessage) -> str | None:
        """The thread of a stored copy of this message, so a move or a
        re-fetch keeps its thread (and triage), even after a re-key."""
        row = self._row("SELECT thread_id FROM messages WHERE content_key=? AND account_id=? "
                        "LIMIT 1", (self._content_key(account_id, raw.rfc822), account_id))
        if row:
            return row["thread_id"]
        own_ids = _message_ids(_header(raw.rfc822, "Message-ID"))
        if not own_ids:
            return None
        row = self._row("SELECT thread_id FROM messages WHERE msgid_key=? AND account_id=? "
                        "LIMIT 1", (self._msgid_key(account_id, own_ids[0]), account_id))
        return row["thread_id"] if row else None

    def upsert_message(self, raw: RawMessage, message: Message) -> bool:
        """Store a message sealed and index it. True if it is new mail: a new
        id, or a known id whose bytes changed (Kevin must screen it again)."""
        account_id = message.account_id
        if raw.account_id != account_id:
            raise ValueError("raw and message are for different accounts")
        if not message.thread_id.startswith("t_%s_" % account_id):
            # Only ids from thread_id_for: a thread can never span two accounts.
            raise ValueError("thread id is not from this account")
        owner_id = self._owner_of(account_id)
        with self._transaction() as db:
            if not db.execute("SELECT 1 FROM accounts WHERE id=? AND owner_id=?",
                              (account_id, owner_id)).fetchone():
                raise NotFound(account_id)      # removed while sync was running
            old = db.execute("SELECT rowid, account_id, thread_id, content_key FROM messages "
                             "WHERE id=?", (message.id,)).fetchone()
            if old and old["account_id"] != account_id:
                raise ValueError("message id belongs to another account")
            values, stored = self._message_values(db, owner_id, raw, message)
            changed = bool(old) and old["content_key"] != values["content_key"]
            if changed:
                # Same id, different bytes: never inherit the old copy's clean mark.
                db.execute("DELETE FROM marks WHERE message_id=?", (message.id,))
            rowid = self._write_message_row(db, old, values)
            self._write_message_links(db, owner_id, rowid, stored, values["roles"])
            if not raw.gmail_thread_id:
                self._merge_linked(db, account_id, rowid, values["msgid_key"], message.thread_id)
            self._refresh_thread(db, message.thread_id)
            if old and old["thread_id"] != message.thread_id:
                self._refresh_thread(db, old["thread_id"])
        return old is None or changed

    def _message_values(self, db, owner_id, raw: RawMessage, message: Message):
        """The messages row for an upsert, and the message as stored."""
        account_id = message.account_id
        sender = message.from_ or Address("", "")          # drafts, broken mail
        # No Date: header (drafts, some robots): use when we first saw it.
        date = codec.utc(message.date or dt.datetime.now(dt.timezone.utc))
        labels = list(dict.fromkeys([*message.labels, *raw.gmail_labels]))
        stored = dc.replace(message, labels=labels, seen=False, starred=False, date=date,
                            from_=sender)
        body = dc.replace(stored, labels=[])
        own_ids = _message_ids(message.message_id_header)
        folder_key = self._folder_key(account_id, raw.folder_id)
        head = {"from": dc.asdict(sender), "subject": message.subject or "",
                "snippet": " ".join((message.body_text or "").split())[:140]}
        quick_action = quick_action_for(message)
        if quick_action is not None:
            head["quick_action"] = dc.asdict(quick_action)

        def sealed(value, column):
            return self._seal(value, self._message_where(owner_id, message.id, column))

        values = {
            "id": message.id, "account_id": account_id, "owner_id": owner_id,
            "thread_id": message.thread_id, "fkey": folder_key, "uid": raw.uid,
            "date": int(date.timestamp()),
            "seen": int(message.seen or "\\Seen" in raw.flags),
            "starred": int(message.starred or "\\Flagged" in raw.flags),
            "has_att": int(bool(message.attachments)),
            "roles": self._roles_for(account_id, folder_key, labels,
                                     self._folder_roles(db, account_id)),
            "msgid_key": self._msgid_key(account_id, own_ids[0]) if own_ids else None,
            "content_key": self._content_key(account_id, raw.rfc822),
            "folder": sealed(raw.folder_id.encode(), "folder"),
            "head": sealed(head, "head"),
            "body": sealed(body, "body"),
            "raw": sealed(zlib.compress(raw.rfc822, 6), "raw"),
            "labels": sealed(labels, "labels"),
            "is_list_mail": int(is_list_mail(message)),
        }
        return values, stored

    def _write_message_row(self, db, old, values) -> int:
        """Insert or update the messages row; returns its rowid."""
        if old is None:
            return db.execute(_INSERT_MESSAGE, values).lastrowid
        rowid = old["rowid"]
        db.execute(_UPDATE_MESSAGE, {**values, "rowid": rowid})
        db.execute("DELETE FROM msg_labels WHERE mrow=?", (rowid,))
        db.execute("DELETE FROM msg_refs WHERE mrow=?", (rowid,))
        return rowid

    def _write_message_links(self, db, owner_id, rowid, message: Message, roles: int):
        """Search tokens, labels, references, contacts and the default mark."""
        mark = db.execute("SELECT verdict FROM marks WHERE message_id=?",
                          (message.id,)).fetchone()
        verdict = mark["verdict"] if mark else Verdict.CHECKING.value
        self._index(db, owner_id, rowid, message, verdict)
        self._write_labels(db, owner_id, rowid, message.labels)
        reference_headers = [message.in_reply_to, *message.references]
        for reference_key in set(self._msgid_keys(message.account_id, reference_headers)):
            db.execute("INSERT INTO msg_refs VALUES (?,?)", (rowid, reference_key))
        if roles & schema.SENT:
            self._add_recipients(db, owner_id, message)
        db.execute("INSERT OR IGNORE INTO marks VALUES (?,?,?)", (
            message.id, Verdict.CHECKING.value,
            self._seal({}, "marks:%s:%s" % (owner_id, message.id))))

    def _merge_linked(self, db, account_id, rowid, own_key, thread_id):
        """Pull every thread this message links to into its own thread: its
        parents (it may have been given only one of them) and replies that
        arrived before it. Gmail threads are left as Gmail made them."""
        linked = set()
        parents = db.execute(
            "SELECT m.thread_id FROM msg_refs r JOIN messages m ON m.msgid_key=r.rkey "
            "WHERE r.mrow=? AND m.account_id=?", (rowid, account_id))
        for row in parents:
            linked.add(row["thread_id"])
        if own_key:
            replies = db.execute(
                "SELECT m.thread_id FROM msg_refs r JOIN messages m ON m.rowid=r.mrow "
                "WHERE r.rkey=? AND m.account_id=?", (own_key, account_id))
            for row in replies:
                linked.add(row["thread_id"])
        linked.discard(thread_id)
        for other_thread in linked:
            if other_thread.rsplit("_", 1)[-1].isdigit():
                continue    # X-GM-THRID threads (digits) stay as Gmail grouped them
            db.execute("UPDATE messages SET thread_id=? WHERE thread_id=? AND account_id=?",
                       (thread_id, other_thread, account_id))
            db.execute("DELETE FROM threads WHERE id=?", (other_thread,))
            db.execute("DELETE FROM triage WHERE thread_id=?", (other_thread,))
            # Still to come back, now as part of this thread.
            db.execute("UPDATE OR REPLACE snoozes SET thread_id=? WHERE thread_id=?",
                       (thread_id, other_thread))
            db.execute("UPDATE OR REPLACE mutes SET thread_id=? WHERE thread_id=?",
                       (thread_id, other_thread))

    def _index(self, db, owner_id, rowid, message: Message, verdict: str) -> None:
        """(Re)write one message's search tokens: a SET of blind tokens, no
        order or positions (schema.py says why). Spam and phishing stay out."""
        db.execute("DELETE FROM fts WHERE rowid=?", (rowid,))
        if verdict in _HOSTILE:
            db.execute("UPDATE messages SET indexed=0 WHERE rowid=?", (rowid,))
            return
        words = _index_words(message)
        sender = message.from_ or Address("", "")
        tokens = set()
        for word in words:
            tokens.add(self.keys.blind("w:" + owner_id, word, 8))
        for prefix in textindex.prefixes(words):
            tokens.add(self.keys.blind("p:" + owner_id, prefix, 8))
        for address_token in textindex.address_tokens(sender.email, sender.name):
            tokens.add(self.keys.blind("f:" + owner_id, address_token, 8))
        db.execute("INSERT INTO fts (rowid, t) VALUES (?,?)", (rowid, " ".join(sorted(tokens))))
        db.execute("UPDATE messages SET indexed=1 WHERE rowid=?", (rowid,))

    def _write_labels(self, db, owner_id, rowid, labels):
        """Blind label keys for the label filter and folder view."""
        for label in labels:
            db.execute("INSERT OR IGNORE INTO msg_labels VALUES (?,?)",
                       (rowid, self._label_key(owner_id, label)))

    def set_flags(self, account_id: str, message_id: str, seen: bool | None = None,
                  starred: bool | None = None, labels: list[str] | None = None) -> None:
        """Change read, star or labels; None leaves that one as it is."""
        with self._transaction() as db:
            row = db.execute("SELECT * FROM messages WHERE id=? AND account_id=?",
                             (message_id, account_id)).fetchone()
            if row is None:
                raise NotFound(message_id)
            rowid = row["rowid"]
            if seen is not None:
                db.execute("UPDATE messages SET seen=? WHERE rowid=?", (int(seen), rowid))
            if starred is not None:
                db.execute("UPDATE messages SET starred=? WHERE rowid=?", (int(starred), rowid))
            if labels is not None:
                self._replace_labels(db, row, list(dict.fromkeys(labels)))
            self._refresh_thread(db, row["thread_id"])

    def _replace_labels(self, db, row, labels):
        """New labels for one message, and the role bits that follow from them."""
        owner_id, account_id = row["owner_id"], row["account_id"]
        roles = self._roles_for(account_id, row["fkey"], labels,
                                self._folder_roles(db, account_id))
        sealed = self._seal(labels, self._message_where(owner_id, row["id"], "labels"))
        db.execute("UPDATE messages SET labels=?, roles=? WHERE rowid=?",
                   (sealed, roles, row["rowid"]))
        db.execute("DELETE FROM msg_labels WHERE mrow=?", (row["rowid"],))
        self._write_labels(db, owner_id, row["rowid"], labels)

    def messages_at(self, account_id: str, folder_id: str) -> dict[int, str]:
        """{uid: message id} for every message stored at this folder."""
        found = {}
        for row in self._rows("SELECT uid, id FROM messages WHERE account_id=? AND fkey=?",
                              (account_id, self._folder_key(account_id, folder_id))):
            found[row["uid"]] = row["id"]
        return found

    def remove_message(self, account_id: str, message_id: str) -> None:
        """For a message expunged at the provider (the sync loop only)."""
        with self._transaction() as db:
            row = db.execute("SELECT rowid, thread_id FROM messages WHERE id=? AND account_id=?",
                             (message_id, account_id)).fetchone()
            if row is None:
                raise NotFound(message_id)
            db.execute("DELETE FROM fts WHERE rowid=?", (row["rowid"],))
            db.execute("DELETE FROM msg_labels WHERE mrow=?", (row["rowid"],))
            db.execute("DELETE FROM msg_refs WHERE mrow=?", (row["rowid"],))
            db.execute("DELETE FROM messages WHERE rowid=?", (row["rowid"],))
            db.execute("DELETE FROM marks WHERE message_id=?", (message_id,))
            db.execute("DELETE FROM follow_ups WHERE message_id=?", (message_id,))
            self._refresh_thread(db, row["thread_id"])

    def _refresh_thread(self, db, thread_id: str) -> None:
        """Recompute a thread's row (counts, flags, roles, sealed summary). Trash and
        spam only show in it when nothing else is left."""
        rows = db.execute("SELECT * FROM messages WHERE thread_id=? ORDER BY date, rowid",
                          (thread_id,)).fetchall()
        if not rows:
            db.execute("DELETE FROM threads WHERE id=?", (thread_id,))
            db.execute("DELETE FROM triage WHERE thread_id=?", (thread_id,))
            db.execute("DELETE FROM snoozes WHERE thread_id=?", (thread_id,))
            db.execute("DELETE FROM mutes WHERE thread_id=?", (thread_id,))
            return
        alive = []
        for row in rows:
            if not row["roles"] & schema.DEAD:
                alive.append(row)
        shown = alive or [row for row in rows if not row["roles"] & schema.TRASH] or rows
        last = shown[-1]
        owner_id = last["owner_id"]
        triage = db.execute("SELECT priority FROM triage WHERE thread_id=?",
                            (thread_id,)).fetchone()
        rank = _UNTRIAGED_RANK
        if triage:
            rank = _PRIORITY_RANK.get(triage["priority"], _UNTRIAGED_RANK)
        last_date = last["date"]
        snooze = db.execute("SELECT woke_at FROM snoozes WHERE thread_id=?",
                            (thread_id,)).fetchone()
        if snooze and snooze["woke_at"] is not None:
            last_date = max(last_date, snooze["woke_at"])
        summary = self._thread_summary_data(shown)
        sealed_summary = self._seal(summary, "threads:%s:%s:summary" % (owner_id, thread_id))
        db.execute("INSERT OR REPLACE INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            thread_id, owner_id, last["account_id"], last_date, len(shown), len(alive),
            _all_roles(rows), _all_roles(alive),
            _any_unread(shown), _any_starred(shown), _any_attachment(shown),
            _any_unread(alive), _any_starred(alive),
            rank, sealed_summary))

    def _thread_summary_data(self, rows) -> dict:
        """Subject, snippet, participants and labels for a thread's summary."""
        participants, labels = {}, {}
        for row in rows:
            head = self._open(row["head"], self._message_where(row["owner_id"], row["id"], "head"))
            sender = head["from"]
            if sender.get("email"):
                participants.setdefault(sender["email"].lower(), sender)
            row_labels = self._open(row["labels"],
                                    self._message_where(row["owner_id"], row["id"], "labels"))
            for label in row_labels:
                labels.setdefault(label, None)
        last = rows[-1]
        last_head = self._open(last["head"],
                               self._message_where(last["owner_id"], last["id"], "head"))
        return {"subject": last_head["subject"], "snippet": last_head["snippet"],
                "participants": list(participants.values()), "labels": sorted(labels),
                "last_message": last["id"], "quick_action": last_head.get("quick_action")}

    def _message_from_row(self, row) -> Message:
        """Decrypt a messages row, with its current flags and labels."""
        owner_id, message_id = row["owner_id"], row["id"]
        message = codec.message(self._open(row["body"],
                                           self._message_where(owner_id, message_id, "body")))
        message.seen = bool(row["seen"])
        message.starred = bool(row["starred"])
        message.labels = self._open(row["labels"],
                                    self._message_where(owner_id, message_id, "labels"))
        message.thread_id = row["thread_id"]
        return message

    def _owned_row(self, owner_id, message_id):
        """The messages row, if this person owns it; otherwise NotFound."""
        row = self._row("SELECT * FROM messages WHERE id=? AND owner_id=?",
                        (message_id, owner_id))
        if row is None:
            raise NotFound(message_id)
        return row

    def locate(self, owner_id: str, message_id: str) -> tuple[Account, str, int]:
        """(account, folder_id, uid) for acting on a message at the provider."""
        row = self._owned_row(owner_id, message_id)
        where = self._message_where(owner_id, message_id, "folder")
        folder_id = self.keys.open(row["folder"], where).decode()
        return self.account(owner_id, row["account_id"]), folder_id, row["uid"]

    def message(self, owner_id: str, message_id: str) -> Message:
        """One message of this person."""
        return self._message_from_row(self._owned_row(owner_id, message_id))

    def thread(self, owner_id: str, thread_id: str) -> Thread:
        """A whole thread, oldest message first."""
        return self._thread_without(owner_id, thread_id, left_out_roles=0)

    def conversation(self, owner_id: str, thread_id: str) -> Thread:
        """The thread without its drafts, trash and spam."""
        return self._thread_without(owner_id, thread_id, _NOT_IN_CONVERSATION)

    def _thread_without(self, owner_id: str, thread_id: str, left_out_roles: int) -> Thread:
        rows = self._rows("SELECT * FROM messages WHERE thread_id=? AND owner_id=? "
                          "AND roles & ? = 0 ORDER BY date, rowid",
                          (thread_id, owner_id, left_out_roles))
        if not rows:
            raise NotFound(thread_id)
        messages = [self._message_from_row(row) for row in rows]
        labels = set()
        for message in messages:
            labels.update(message.labels)
        last = messages[-1]
        return Thread(thread_id, last.account_id, last.subject, sorted(labels), messages)

    def attachment(self, owner_id: str, message_id: str,
                   attachment_id: str) -> tuple[str, str, bytes]:
        """(filename, content_type, bytes) of one attachment."""
        row = self._owned_row(owner_id, message_id)
        message = self._message_from_row(row)
        position = None
        for index, attachment in enumerate(message.attachments):
            if attachment.id == attachment_id:
                position = index
                break
        if position is None:
            raise NotFound(attachment_id)
        meta = message.attachments[position]
        same_name_before = 0
        for earlier in message.attachments[:position]:
            if earlier.filename == meta.filename:
                same_name_before += 1
        part = _find_part(self._open_raw(owner_id, row), attachment_id, meta.filename,
                          same_name_before)
        if part is None:
            raise NotFound(attachment_id)
        return meta.filename, meta.content_type, _part_bytes(part)

    def raw_message(self, owner_id: str, message_id: str) -> bytes:
        """The message as it came, before parsing."""
        return self._open_raw(owner_id, self._owned_row(owner_id, message_id))

    def _open_raw(self, owner_id: str, row) -> bytes:
        where = self._message_where(owner_id, row["id"], "raw")
        return zlib.decompress(self.keys.open(row["raw"], where))

    def threads(self, owner_id: str, view: str, account_id: str | None = None,
                folder_id: str | None = None, cursor: str | None = None,
                limit: int = 50) -> Page:
        """One page of threads in a view, newest first ("for_you": needs_you first)."""
        if view not in VIEWS:
            raise ValueError("unknown view")
        limit = max(1, min(int(limit), 100))
        where, args = ["t.owner_id=?"], [owner_id]
        if account_id is not None:
            where.append("t.account_id=?")
            args.append(account_id)
        view_condition, view_args = self._view_condition(owner_id, view, account_id, folder_id)
        where.append(view_condition)
        args += view_args

        ranked = view == "for_you" and self.settings(owner_id).background_reading
        tag = "v:%s:%d:%s:%s" % (view, ranked, account_id or "",
                                 self.keys.blind("cur", folder_id or "", 4))
        if cursor:
            keys = self._decode_cursor(cursor, tag)
            if ranked:
                where.append("(t.prank > ? OR (t.prank = ? AND (t.last_date < ? OR "
                             "(t.last_date = ? AND t.id < ?))))")
                args += [keys[0], keys[0], keys[1], keys[1], keys[2]]
            else:
                where.append("(t.last_date < ? OR (t.last_date = ? AND t.id < ?))")
                args += [keys[0], keys[0], keys[1]]
        order = "t.last_date DESC, t.id DESC"
        if ranked:
            order = "t.prank ASC, t.last_date DESC, t.id DESC"
        sql = "SELECT * FROM threads t WHERE (%s) ORDER BY %s LIMIT ?" % (
            ") AND (".join(where), order)
        rows = self._rows(sql, [*args, limit + 1])
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            last = rows[-1]
            keys = [last["last_date"], last["id"]]
            if ranked:
                keys = [last["prank"], last["last_date"], last["id"]]
            next_cursor = self._encode_cursor(tag, keys)
        summaries = []
        for row in rows:
            summary = self._summary(row)
            if view in _OWN_MAIL_VIEWS:
                recipients = self._recipients(owner_id, row["id"], _OWN_MAIL_VIEWS[view])
                # Sent mail with only hidden recipients (Bcc) keeps its sender:
                # the app shows an empty list as "No recipient yet".
                if recipients or view == "drafts":
                    summary.recipients = recipients
            summaries.append(summary)
        return Page(summaries, next_cursor)

    def _recipients(self, owner_id: str, thread_id: str, role: int) -> list[Address]:
        """Who the newest message with this role (sent or draft) goes to."""
        row = self._row("SELECT * FROM messages WHERE owner_id=? AND thread_id=? "
                        "AND roles & ? AND roles & ? = 0 ORDER BY date DESC, rowid DESC LIMIT 1",
                        (owner_id, thread_id, role, schema.DEAD))
        if row is None:
            return []
        message = self._message_from_row(row)
        return [*message.to, *message.cc]

    def _view_condition(self, owner_id, view, account_id, folder_id):
        """SQL condition (on threads t) and its args for one view."""
        if view in ("for_you", "inbox"):
            return "t.roles_alive & %d" % schema.INBOX, []
        if view == "archived":
            return self._archived_condition()
        if view == "all":
            return "t.alive > 0", []
        if view == "unread":
            return "t.alive_unread = 1", []
        if view == "starred":
            return "t.alive_starred = 1", []
        if view == "sent":
            return "t.roles_alive & %d" % schema.SENT, []
        if view == "drafts":
            return "t.roles_alive & %d" % schema.DRAFTS, []
        if view == "kevin_spam":
            return "t.roles & %d" % schema.KEVIN_SPAM, []
        if view == "trash":
            return self._trash_condition()
        if view == "snoozed":
            return ("t.alive > 0 AND NOT (t.roles_alive & %d) AND %s"
                    % (schema.INBOX, _IS_SNOOZED)), []
        if not folder_id:
            raise ValueError("view=folder needs a folder")
        account_ids = [account_id]
        if not account_id:
            account_ids = [account.id for account in self.accounts(owner_id)]
        folder_keys = [self._folder_key(each, folder_id) for each in account_ids] or [""]
        placeholders = ",".join("?" * len(folder_keys))
        condition = ("EXISTS (SELECT 1 FROM messages m WHERE m.thread_id=t.id AND "
                     "(m.fkey IN (%s) OR (m.roles & %d = 0 AND m.rowid IN "
                     "(SELECT mrow FROM msg_labels WHERE lkey=?))))"
                     % (placeholders, schema.TRASH | schema.SPAM))
        return condition, [*folder_keys, self._label_key(owner_id, folder_id)]

    @staticmethod
    def _trash_condition():
        """Every saved change of a draft leaves its old version in Trash.
        Those are not mail that the person deleted."""
        condition = ("t.roles & %d AND EXISTS (SELECT 1 FROM messages m WHERE m.thread_id=t.id "
                     "AND m.roles & %d AND m.roles & %d = 0)"
                     % (schema.TRASH, schema.TRASH, schema.DRAFTS))
        return condition, []

    @staticmethod
    def _archived_condition():
        """Out of the inbox, with at least one live message someone sent you.
        Gmail's archive is "not labelled Inbox"; the sent check keeps threads
        that are only your own mail (Gmail files those in All Mail) out.
        Snoozed threads have a view of their own."""
        own_mail = schema.SENT | schema.DRAFTS
        condition = ("NOT (t.roles_alive & %d) AND EXISTS (SELECT 1 FROM messages m "
                     "WHERE m.thread_id=t.id AND m.roles & %d = 0) AND NOT %s"
                     % (schema.INBOX, own_mail | schema.DEAD, _IS_SNOOZED))
        return condition, []

    def _summary(self, row) -> ThreadSummary:
        """A threads row as the ThreadSummary the API lists."""
        owner_id, thread_id = row["owner_id"], row["id"]
        summary = self._open(row["summary"], "threads:%s:%s:summary" % (owner_id, thread_id))
        participants = []
        for person in summary["participants"]:
            participants.append(Address(person["email"], person.get("name", "")))
        mark = self._thread_mark(thread_id, summary["last_message"], is_alive=row["alive"] > 0)
        quick_action = None
        # Mail that may be a trick gets no button. Neither does mail from
        # before the buttons existed, which has none stored.
        if may_have_button(mark) and summary.get("quick_action"):
            quick_action = QuickAction(**summary["quick_action"])
        return ThreadSummary(
            id=thread_id, account_id=row["account_id"], subject=summary["subject"],
            participants=participants, snippet=summary["snippet"],
            last_date=dt.datetime.fromtimestamp(row["last_date"], dt.timezone.utc),
            unread=bool(row["unread"]), starred=bool(row["starred"]),
            has_attachment=bool(row["has_att"]), message_count=row["count"],
            labels=summary["labels"],
            kevin=mark, triage=self._triage(thread_id), quick_action=quick_action,
            snoozed_until=self.snoozed_until(owner_id, thread_id),
            muted=self.is_muted(owner_id, thread_id))

    def _thread_mark(self, thread_id, last_message_id, is_alive: bool) -> KevinMark:
        """The most serious open verdict in the thread, else the newest message's.
        One spam message that was put away does not make a living thread spam."""
        worst = None
        rows = self._rows("SELECT k.message_id, m.roles FROM marks k JOIN messages m "
                          "ON m.id=k.message_id WHERE m.thread_id=? AND k.verdict IN (?,?)",
                          (thread_id, Verdict.PHISHING.value, Verdict.SPAM.value))
        for row in rows:
            mark = self.mark(row["message_id"])
            is_put_away = bool(row["roles"] & schema.KEVIN_SPAM)
            if is_alive and is_put_away and mark.verdict == Verdict.SPAM:
                continue
            if worst is None or _SEVERITY[mark.verdict] > _SEVERITY[worst.verdict]:
                worst = mark
        return worst or self.mark(last_message_id)

    def _triage(self, thread_id) -> Triage | None:
        """Kevin's triage for a thread, or None."""
        row = self._row("SELECT r.*, t.owner_id FROM triage r JOIN threads t "
                        "ON t.id=r.thread_id WHERE r.thread_id=?", (thread_id,))
        if row is None:
            return None
        data = self._open(row["data"], "triage:%s:%s" % (row["owner_id"], thread_id))
        return Triage(Priority(row["priority"]), data.get("why", ""), data.get("todo"))

    def _encode_cursor(self, tag: str, keys: list) -> str:
        """An opaque, signed cursor for the page after keys."""
        body = json.dumps([tag, keys], separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(self.keys.tag(body) + body).decode().rstrip("=")

    def _decode_cursor(self, cursor: str, tag: str) -> list:
        """The keys in a cursor made by _encode_cursor for this same tag."""
        try:
            padded = cursor + "=" * (-len(cursor) % 4)
            raw = base64.urlsafe_b64decode(padded)
            signature, body = raw[:12], raw[12:]
            if len(signature) != 12 or not hmac.compare_digest(signature, self.keys.tag(body)):
                raise BadCursor("cursor")
            cursor_tag, keys = json.loads(body)
        except (ValueError, TypeError) as error:
            raise BadCursor("cursor") from error
        if cursor_tag != tag:
            raise BadCursor("cursor is for another view")
        return keys

    def search(self, owner_id: str, query: str, filters: dict,
               cursor: str | None = None, limit: int = 50) -> Page:
        """Messages that match, newest first, as Message objects. Use
        textindex.snippet(message.body_text, query) for the snippet and the
        ranges to bold. Spam, Kevin/Spam and trash are left out unless a
        label filter asks for them.

        filters: account, from, after, before (date or "YYYY-MM-DD"; after is
        inclusive, before is not, both UTC), has_attachment, label.
        """
        used_filters = {}
        for name, value in (filters or {}).items():
            if value not in (None, ""):
                used_filters[name] = value
        limit = max(1, min(int(limit), 100))
        match = self._match_expression(owner_id, query, used_filters.get("from"))
        if match == "" or (match is None and not used_filters):
            return Page([], None)
        where, args = self._search_conditions(owner_id, match, used_filters)
        tag = "s:" + self.keys.blind("search:" + owner_id, json.dumps(
            [query, sorted((name, str(value)) for name, value in used_filters.items())]), 8)
        if cursor:
            keys = self._decode_cursor(cursor, tag)
            where.append("(m.date < ? OR (m.date = ? AND m.rowid < ?))")
            args += [keys[0], keys[0], keys[1]]
        phrases = [term for term in textindex.query_terms(query) if len(term) > 1]
        found = self._search_rows(where, args, phrases, limit)
        next_cursor = None
        if len(found) > limit:
            found = found[:limit]
            last_row = found[-1][0]
            next_cursor = self._encode_cursor(tag, [last_row["date"], last_row["rowid"]])
        return Page([message for _, message in found], next_cursor)

    def _search_conditions(self, owner_id, match, filters):
        """WHERE parts (on messages m) and args for a search."""
        where, args = ["m.owner_id=?"], [owner_id]
        if match is not None:
            where.append("m.rowid IN (SELECT rowid FROM fts WHERE fts MATCH ?)")
            args.append(match)
        if "account" in filters:
            where.append("m.account_id=?")
            args.append(filters["account"])
        if "after" in filters:
            where.append("m.date >= ?")
            args.append(_day(filters["after"]))
        if "before" in filters:
            where.append("m.date < ?")
            args.append(_day(filters["before"]))
        if "has_attachment" in filters:
            where.append("m.has_att = ?")
            args.append(int(_truthy(filters["has_attachment"])))
        if "label" in filters:
            where.append("m.rowid IN (SELECT mrow FROM msg_labels WHERE lkey=?)")
            args.append(self._label_key(owner_id, filters["label"]))
        else:
            where.append("(m.roles & %d) = 0" % schema.DEAD)
        return where, args

    def _search_rows(self, where, args, phrases, limit):
        """Up to limit+1 (row, message) matches, newest first. The index has
        no word order, so phrases are checked here on decrypted messages."""
        sql = ("SELECT * FROM messages m WHERE %s AND (m.date < ? OR (m.date = ? AND "
               "m.rowid < ?)) ORDER BY m.date DESC, m.rowid DESC LIMIT ?" % " AND ".join(where))
        batch = limit + 1
        if phrases:
            batch = max(4 * limit, 100)
        after = [2 ** 62, 2 ** 62, 2 ** 62]
        found = []
        while len(found) <= limit:
            rows = self._rows(sql, [*args, *after, batch])
            for row in rows:
                message = self._message_from_row(row)
                if _has_phrases(message, phrases):
                    found.append((row, message))
                    if len(found) > limit:
                        break
            if len(rows) < batch:
                break
            after = [rows[-1]["date"], rows[-1]["date"], rows[-1]["rowid"]]
        return found

    def _match_expression(self, owner_id, query, from_filter) -> str | None:
        """FTS5 expression over blind tokens. None: no words at all.
        "": there were words, but none can match."""
        parts = []
        terms = textindex.query_terms(query)
        for term in terms:
            if len(term) > 1:
                for word in dict.fromkeys(term):     # all the words; order is checked later
                    parts.append(self._query_token("w:", owner_id, word))
                continue
            word = term[0]
            whole_word = self._query_token("w:", owner_id, word)
            if textindex.PREFIX_MIN <= len(word) <= textindex.PREFIX_MAX:
                prefix = self._query_token("p:", owner_id, word)
                parts.append("(%s OR %s)" % (whole_word, prefix))
            else:
                parts.append(whole_word)
        if from_filter:
            sender_tokens = _sender_filter_tokens(from_filter)
            if not sender_tokens:
                return ""
            for sender_token in sender_tokens:
                parts.append(self._query_token("f:", owner_id, sender_token))
        if parts:
            return " AND ".join(parts)
        if (query or "").strip() and not terms:
            return ""
        return None

    def _query_token(self, scope, owner_id, word) -> str:
        """One quoted blind token for an FTS5 query."""
        return '"%s"' % self.keys.blind(scope + owner_id, word, 8)

    def set_mark(self, message_id: str, mark: KevinMark) -> None:
        """Save Kevin's verdict. Spam and phishing leave the search index."""
        verdict = Verdict(mark.verdict).value
        with self._transaction() as db:
            row = db.execute("SELECT rowid, owner_id, indexed, body FROM messages WHERE id=?",
                             (message_id,)).fetchone()
            if row is None:
                raise NotFound(message_id)
            owner_id = row["owner_id"]
            sealed = self._seal({"reason": mark.reason, "signals": mark.signals},
                                "marks:%s:%s" % (owner_id, message_id))
            db.execute("INSERT OR REPLACE INTO marks VALUES (?,?,?)",
                       (message_id, verdict, sealed))
            hostile = verdict in _HOSTILE
            # Indexed but now hostile, or out of the index but no longer hostile.
            if hostile == bool(row["indexed"]):
                body = codec.message(self._open(
                    row["body"], self._message_where(owner_id, message_id, "body")))
                self._index(db, owner_id, row["rowid"], body, verdict)

    def mark(self, message_id: str) -> KevinMark:
        """Kevin's verdict for a message (checking if there is none yet)."""
        row = self._row("SELECT k.*, m.owner_id FROM marks k JOIN messages m "
                        "ON m.id=k.message_id WHERE k.message_id=?", (message_id,))
        if row is None:
            return KevinMark()
        data = self._open(row["data"], "marks:%s:%s" % (row["owner_id"], message_id))
        return codec.mark(row["verdict"], data)

    def set_triage(self, thread_id: str, triage: Triage) -> None:
        """Save Kevin's triage; it decides the thread's place in "for you"."""
        with self._transaction() as db:
            thread = db.execute("SELECT owner_id FROM threads WHERE id=?",
                                (thread_id,)).fetchone()
            if thread is None:
                raise NotFound(thread_id)
            priority = Priority(triage.priority).value
            sealed = self._seal({"why": triage.why, "todo": triage.todo},
                                "triage:%s:%s" % (thread["owner_id"], thread_id))
            db.execute("INSERT OR REPLACE INTO triage VALUES (?,?,?)",
                       (thread_id, priority, sealed))
            db.execute("UPDATE threads SET prank=? WHERE id=?",
                       (_PRIORITY_RANK.get(priority, _UNTRIAGED_RANK), thread_id))

    def trust_sender(self, owner_id: str, email: str) -> None:
        """The person said this sender is safe."""
        with self._transaction() as db:
            self._add_contact(db, owner_id, email, trusted=True)

    def _add_contact(self, db, owner_id, address, trusted: bool):
        """Record a known address (blind key, plus the address sealed to read back)."""
        contact_key = self._contact_key(owner_id, address)
        sealed = self._seal(address.strip().lower().encode(),
                            "contacts:%s:%s" % (owner_id, contact_key))
        db.execute("INSERT INTO contacts (owner_id, ckey, trusted, addr) VALUES (?,?,?,?) "
                   "ON CONFLICT (owner_id, ckey) "
                   "DO UPDATE SET trusted=max(trusted, excluded.trusted)",
                   (owner_id, contact_key, int(trusted), sealed))

    def _add_recipients(self, db, owner_id, message: Message):
        """Record everyone a sent message went to, with the name it gave them."""
        sent_at = int(codec.utc(message.date).timestamp())
        for recipient in [*message.to, *message.cc]:
            if not recipient.email.strip():
                continue
            self._add_contact(db, owner_id, recipient.email, trusted=False)
            contact_key = self._contact_key(owner_id, recipient.email)
            if recipient.name.strip():
                self._name_contact(db, owner_id, contact_key, recipient.name.strip(), sent_at)
            db.execute("UPDATE contacts SET last_sent=max(last_sent, ?) "
                       "WHERE owner_id=? AND ckey=?", (sent_at, owner_id, contact_key))

    def _name_contact(self, db, owner_id, contact_key, name: str, sent_at: int):
        """Keep a contact's name, unless newer mail already gave them one.
        Older mail is often synced after newer mail."""
        sealed = self._seal(name.encode(), "contact_names:%s:%s" % (owner_id, contact_key))
        db.execute("UPDATE contacts SET name=? WHERE owner_id=? AND ckey=? "
                   "AND (name IS NULL OR last_sent<=?)",
                   (sealed, owner_id, contact_key, sent_at))

    def contacts(self, owner_id: str, limit: int) -> list[Address]:
        """The people the owner has written to, the most recent first."""
        rows = self._rows("SELECT ckey, addr, name FROM contacts WHERE owner_id=? "
                          "AND last_sent>0 ORDER BY last_sent DESC, ckey LIMIT ?",
                          (owner_id, limit))
        found = []
        for row in rows:
            place = "%s:%s" % (owner_id, row["ckey"])
            email = self.keys.open(row["addr"], "contacts:" + place).decode()
            name = ""
            if row["name"] is not None:
                name = self.keys.open(row["name"], "contact_names:" + place).decode()
            found.append(Address(email, name))
        return found

    def collect_contacts(self) -> int:
        """Record the recipients of mail sent before contacts had names and
        dates. Runs once per store. Returns how many messages it read."""
        if self._row("SELECT 1 FROM meta WHERE k='contacts_collected'"):
            return 0
        rows = self._rows("SELECT rowid FROM messages WHERE roles & ? ORDER BY rowid",
                          (schema.SENT,))
        for row in rows:
            self._collect_from(row["rowid"])
        with self._transaction() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('contacts_collected', ?)", (b"1",))
        return len(rows)

    def _collect_from(self, rowid: int) -> None:
        """Record one sent message's recipients. One short transaction each,
        so sync can write between them."""
        with self._transaction() as db:
            row = db.execute("SELECT owner_id, id, body FROM messages WHERE rowid=?",
                             (rowid,)).fetchone()
            if row is None:
                return                          # deleted meanwhile
            where = self._message_where(row["owner_id"], row["id"], "body")
            message = codec.message(self._open(row["body"], where))
            self._add_recipients(db, row["owner_id"], message)

    def is_known_sender(self, owner_id: str, email: str) -> bool:
        """Trusted, or someone the owner has written to."""
        row = self._row("SELECT 1 FROM contacts WHERE owner_id=? AND ckey=?",
                        (owner_id, self._contact_key(owner_id, email)))
        return row is not None

    def set_sender_images(self, owner_id: str, email: str, always: bool) -> None:
        """Whether this sender's remote pictures load without asking."""
        with self._transaction() as db:
            if always:
                self._add_image_sender(db, owner_id, email)
            else:
                db.execute("DELETE FROM image_senders WHERE owner_id=? AND ckey=?",
                           (owner_id, self._image_sender_key(owner_id, email)))

    def _add_image_sender(self, db, owner_id, address):
        """Record the address (blind key, plus the address sealed for re-keys)."""
        sender_key = self._image_sender_key(owner_id, address)
        sealed = self._seal(address.strip().lower().encode(),
                            "image_senders:%s:%s" % (owner_id, sender_key))
        db.execute("INSERT OR REPLACE INTO image_senders VALUES (?,?,?)",
                   (owner_id, sender_key, sealed))

    def sender_images_allowed(self, owner_id: str, email: str) -> bool:
        """True when the person chose to always see this sender's pictures."""
        row = self._row("SELECT 1 FROM image_senders WHERE owner_id=? AND ckey=?",
                        (owner_id, self._image_sender_key(owner_id, email)))
        return row is not None

    def has_mail_from(self, owner_id: str, email: str, other_than: str) -> bool:
        """The owner already has mail from this address, besides message
        other_than. Only mail already screened as fine counts: a burst from
        a new sender is all still "checking", and must not vouch for itself."""
        email = (email or "").strip().lower()
        if not email:
            return False
        sender_token = self._query_token("f:", owner_id, "@" + email)
        row = self._row(
            "SELECT 1 FROM messages m JOIN marks k ON k.message_id=m.id "
            "WHERE m.owner_id=? AND m.id!=? AND k.verdict IN (?,?) "
            "AND m.rowid IN (SELECT rowid FROM fts WHERE fts MATCH ?) LIMIT 1",
            (owner_id, other_than, Verdict.OK.value, Verdict.SAFE.value, sender_token))
        return row is not None

    def block_sender(self, owner_id: str, email: str, at: dt.datetime) -> None:
        """New mail from this address goes to Kevin/Spam."""
        sender_key = self._blocked_key(owner_id, email)
        sealed = self._seal(email.strip().lower().encode(),
                            "blocked_senders:%s:%s" % (owner_id, sender_key))
        with self._transaction() as db:
            db.execute("INSERT OR REPLACE INTO blocked_senders VALUES (?,?,?,?)",
                       (owner_id, sender_key, sealed, int(at.timestamp())))

    def unblock_sender(self, owner_id: str, email: str) -> None:
        """New mail from this address comes in as before."""
        with self._transaction() as db:
            db.execute("DELETE FROM blocked_senders WHERE owner_id=? AND ckey=?",
                       (owner_id, self._blocked_key(owner_id, email)))

    def is_blocked(self, owner_id: str, email: str) -> bool:
        """True while the person blocks this address."""
        row = self._row("SELECT 1 FROM blocked_senders WHERE owner_id=? AND ckey=?",
                        (owner_id, self._blocked_key(owner_id, email)))
        return row is not None

    def blocked_senders(self, owner_id: str) -> list[BlockedSender]:
        """Everyone the person blocks, the last one blocked first."""
        found = []
        for row in self._rows("SELECT * FROM blocked_senders WHERE owner_id=? "
                              "ORDER BY blocked_at DESC, rowid DESC", (owner_id,)):
            where = "blocked_senders:%s:%s" % (owner_id, row["ckey"])
            blocked_at = dt.datetime.fromtimestamp(row["blocked_at"], dt.timezone.utc)
            found.append(BlockedSender(self.keys.open(row["addr"], where).decode(), blocked_at))
        return found

    def set_unsubscribed(self, owner_id: str, account_id: str, email: str,
                         at: dt.datetime) -> None:
        """The person left this sender's list."""
        sender_key = self._unsubscribed_key(owner_id, email)
        sealed = self._seal(email.strip().lower().encode(),
                            self._unsubscribed_where(owner_id, account_id, sender_key))
        with self._transaction() as db:
            db.execute("INSERT OR REPLACE INTO unsubscribed VALUES (?,?,?,?,?)",
                       (owner_id, account_id, sender_key, sealed, int(at.timestamp())))

    def end_unsubscribed(self, owner_id: str, account_id: str, email: str) -> None:
        """The person wants this sender's list mail again."""
        with self._transaction() as db:
            db.execute("DELETE FROM unsubscribed WHERE owner_id=? AND account_id=? AND ckey=?",
                       (owner_id, account_id, self._unsubscribed_key(owner_id, email)))

    def is_unsubscribed(self, owner_id: str, account_id: str, email: str) -> bool:
        """True when the person left this sender's list."""
        return self._unsubscribed_at(owner_id, account_id, email) is not None

    def _unsubscribed_at(self, owner_id, account_id, email) -> dt.datetime | None:
        row = self._row("SELECT unsubscribed_at FROM unsubscribed "
                        "WHERE owner_id=? AND account_id=? AND ckey=?",
                        (owner_id, account_id, self._unsubscribed_key(owner_id, email)))
        if row is None:
            return None
        return dt.datetime.fromtimestamp(row["unsubscribed_at"], dt.timezone.utc)

    @staticmethod
    def _unsubscribed_where(owner_id: str, account_id: str, sender_key: str) -> str:
        return "unsubscribed:%s:%s:%s" % (owner_id, account_id, sender_key)

    def subscriptions(self, owner_id: str, since: dt.datetime) -> list[Subscription]:
        """Who sent list mail since then, the most frequent first. Deleted mail
        counts: people delete most of their newsletters unread."""
        by_sender = {}
        for row in self._list_mail_rows(owner_id, int(since.timestamp())):
            sender = self._sender_in(row)
            by_sender.setdefault((row["account_id"], sender.email.lower()), []).append(row)
        found = []
        for (account_id, address), rows in by_sender.items():
            if self._newest_honest(rows) is None:
                continue
            newest = rows[0]
            found.append(Subscription(
                account_id, self._sender_in(newest), len(rows),
                dt.datetime.fromtimestamp(newest["date"], dt.timezone.utc),
                self._unsubscribed_at(owner_id, account_id, address)))
        found.sort(key=lambda subscription: (-subscription.recent_count,
                                             subscription.sender.email.lower()))
        return found

    def newest_list_mail(self, owner_id: str, account_id: str, email: str) -> Message:
        """The newest message from this sender that says how to unsubscribe."""
        wanted = email.strip().lower()
        rows = []
        sender_token = self._query_token("f:", owner_id, "@" + wanted)
        for row in self._list_mail_rows(owner_id, since=0, sender_token=sender_token):
            if row["account_id"] == account_id and self._sender_in(row).email.lower() == wanted:
                rows.append(row)
        message_id = self._newest_honest(rows)
        if message_id is None:
            raise NotFound(email)
        return self.message(owner_id, message_id)

    def _list_mail_rows(self, owner_id, since: int, sender_token: str | None = None):
        """List mail that is not spam or phishing, the newest first. With a
        token from the search index, only from that sender."""
        not_wanted = schema.SPAM | schema.KEVIN_SPAM | schema.SENT | schema.DRAFTS
        where = ("m.owner_id=? AND m.date>=? AND m.is_list_mail=1 AND m.roles & ? = 0 "
                 "AND k.verdict NOT IN (?,?)")
        args = [owner_id, since, not_wanted, *_HOSTILE]
        if sender_token is not None:
            where += " AND m.rowid IN (SELECT rowid FROM fts WHERE fts MATCH ?)"
            args.append(sender_token)
        return self._rows("SELECT m.id, m.owner_id, m.account_id, m.date, m.head "
                          "FROM messages m JOIN marks k ON k.message_id=m.id "
                          "WHERE " + where + " ORDER BY m.date DESC, m.rowid DESC", args)

    def _sender_in(self, row) -> Address:
        """Who sent the message, from its row."""
        where = self._message_where(row["owner_id"], row["id"], "head")
        return codec.address(self._open(row["head"], where)["from"])

    def _newest_honest(self, rows) -> str | None:
        """The id of the first message whose unsubscribe address can be trusted."""
        for row in rows:
            if may_have_button(self.mark(row["id"])):
                return row["id"]
        return None

    def note_list_mail(self, since: dt.datetime) -> int:
        """Look which messages since then, stored before the store kept that,
        are list mail. Returns how many it read."""
        rows = self._rows("SELECT rowid FROM messages WHERE is_list_mail IS NULL AND date>=?",
                          (int(since.timestamp()),))
        for row in rows:
            self._note_one_list_mail(row["rowid"])
        return len(rows)

    def _note_one_list_mail(self, rowid: int) -> None:
        """One short transaction each, so sync can write between them."""
        with self._transaction() as db:
            row = db.execute("SELECT owner_id, id, body FROM messages WHERE rowid=?",
                             (rowid,)).fetchone()
            if row is None:
                return                          # deleted meanwhile
            where = self._message_where(row["owner_id"], row["id"], "body")
            message = codec.message(self._open(row["body"], where))
            db.execute("UPDATE messages SET is_list_mail=? WHERE rowid=?",
                       (int(is_list_mail(message)), rowid))

    def settings(self, owner_id: str) -> Settings:
        """A person's settings (defaults if never saved)."""
        row = self._row("SELECT data FROM settings WHERE owner_id=?", (owner_id,))
        if row is None:
            return Settings()
        return codec.settings(json.loads(row["data"]))

    def save_settings(self, owner_id: str, settings: Settings) -> None:
        """Save a person's settings."""
        with self._transaction() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)",
                       (owner_id, json.dumps(dc.asdict(settings))))

    def start_send(self, owner_id: str, key: str) -> dict | None:
        """Marks a send as started. None: go on and send. Else the earlier send
        with this key: {"state", "message_id", "thread_id"}."""
        now = int(time.time())
        with self._transaction() as db:
            db.execute("DELETE FROM sends WHERE at < ?", (now - SECONDS_SENDS_KEPT,))
            row = db.execute("SELECT state, message_id, thread_id FROM sends "
                             "WHERE owner_id=? AND key=?", (owner_id, key)).fetchone()
            if row is not None:
                return dict(row)
            db.execute("INSERT INTO sends VALUES (?,?,'started',NULL,NULL,?)",
                       (owner_id, key, now))
        return None

    def finish_send(self, owner_id: str, key: str, message_id: str, thread_id: str) -> None:
        """The mail server took it."""
        with self._transaction() as db:
            db.execute("UPDATE sends SET state='sent', message_id=?, thread_id=? "
                       "WHERE owner_id=? AND key=?", (message_id, thread_id, owner_id, key))

    def forget_send(self, owner_id: str, key: str) -> None:
        """Nothing was sent, so the same key may try again."""
        with self._transaction() as db:
            db.execute("DELETE FROM sends WHERE owner_id=? AND key=?", (owner_id, key))

    def add_to_outbox(self, mail: OutboxMail, rfc822: bytes) -> bool:
        """Keep a message to send later. False when its id is there already."""
        too_old = int(time.time()) - SECONDS_SENDS_KEPT
        content = self._seal(zlib.compress(rfc822), self._outbox_where(mail, "content"))
        with self._transaction() as db:
            db.execute("DELETE FROM outbox WHERE state IN (?,?) AND send_at < ?",
                       (*(state.value for state in _OUT_OF_OUTBOX), too_old))
            if db.execute("SELECT 1 FROM outbox WHERE id=?", (mail.id,)).fetchone():
                return False
            db.execute("INSERT INTO outbox VALUES (?,?,?,?,?,?,?,?,?)", (
                mail.id, mail.owner_id, mail.account_id, int(mail.send_at.timestamp()),
                mail.state.value, mail.tries, int(mail.is_scheduled),
                self._sealed_outbox_details(mail), content))
        return True

    def change_outbox(self, mail: OutboxMail, was: OutboxState) -> bool:
        """Save mail over the one with its id, if that one is still in state
        was. False: something else changed it first, and nothing is saved."""
        is_out = mail.state in _OUT_OF_OUTBOX
        if is_out:
            mail = dc.replace(mail, to=[], subject="", snippet="", problem="")
        with self._transaction() as db:
            changed = db.execute(
                "UPDATE outbox SET state=?, send_at=?, tries=?, details=? "
                "WHERE id=? AND owner_id=? AND state=?",
                (mail.state.value, int(mail.send_at.timestamp()), mail.tries,
                 self._sealed_outbox_details(mail), mail.id, mail.owner_id, was.value)).rowcount
            if changed and is_out:
                db.execute("UPDATE outbox SET content=x'' WHERE id=?", (mail.id,))
        return bool(changed)

    def outbox_mail(self, owner_id: str, mail_id: str) -> OutboxMail:
        """One message in the outbox, or that was in it lately."""
        return self._outbox_mail_from(self._outbox_row(owner_id, mail_id))

    def outbox_content(self, owner_id: str, mail_id: str) -> bytes:
        """The message as it was written, with its Bcc header."""
        row = self._outbox_row(owner_id, mail_id)
        if not row["content"]:
            raise NotFound(mail_id)
        where = self._outbox_where(self._outbox_mail_from(row), "content")
        return zlib.decompress(self.keys.open(row["content"], where))

    def outbox(self, owner_id: str) -> list[OutboxMail]:
        """What this person still has in the outbox, the next to go first."""
        rows = self._rows("SELECT * FROM outbox WHERE owner_id=? AND state NOT IN (?,?) "
                          "ORDER BY send_at, rowid",
                          (owner_id, *(state.value for state in _OUT_OF_OUTBOX)))
        return [self._outbox_mail_from(row) for row in rows]

    def outbox_in_state(self, state: OutboxState) -> list[OutboxMail]:
        """Everyone's mail in this state, the next to go first."""
        rows = self._rows("SELECT * FROM outbox WHERE state=? ORDER BY send_at, rowid",
                          (state.value,))
        return [self._outbox_mail_from(row) for row in rows]

    def _outbox_row(self, owner_id: str, mail_id: str):
        row = self._row("SELECT * FROM outbox WHERE id=? AND owner_id=?", (mail_id, owner_id))
        if row is None:
            raise NotFound(mail_id)
        return row

    def _outbox_mail_from(self, row) -> OutboxMail:
        where = "outbox:%s:%s:details" % (row["owner_id"], row["id"])
        return codec.outbox_mail(row, self._open(row["details"], where))

    def _sealed_outbox_details(self, mail: OutboxMail) -> bytes:
        details = {"to": [dc.asdict(recipient) for recipient in mail.to],
                   "subject": mail.subject, "snippet": mail.snippet,
                   "draft_id": mail.draft_id, "problem": mail.problem}
        return self._seal(details, self._outbox_where(mail, "details"))

    @staticmethod
    def _outbox_where(mail: OutboxMail, column: str) -> str:
        return "outbox:%s:%s:%s" % (mail.owner_id, mail.id, column)

    def snooze_thread(self, owner_id: str, thread_id: str, until: dt.datetime) -> None:
        """Keep when a thread has to come back. An earlier time is replaced."""
        with self._transaction() as db:
            thread = db.execute("SELECT account_id FROM threads WHERE id=? AND owner_id=?",
                                (thread_id, owner_id)).fetchone()
            if thread is None:
                raise NotFound(thread_id)
            db.execute("INSERT OR REPLACE INTO snoozes VALUES (?,?,?,?,NULL)",
                       (thread_id, owner_id, thread["account_id"], int(until.timestamp())))
            self._refresh_thread(db, thread_id)

    def end_snooze(self, owner_id: str, thread_id: str) -> None:
        """It won't come back on its own. Nothing happens when it isn't snoozed."""
        with self._transaction() as db:
            db.execute("DELETE FROM snoozes WHERE thread_id=? AND owner_id=? "
                       "AND woke_at IS NULL", (thread_id, owner_id))

    def wake_thread(self, owner_id: str, thread_id: str, woke_at: dt.datetime) -> None:
        """It came back: list it as if it arrived then."""
        with self._transaction() as db:
            woke = db.execute("UPDATE snoozes SET woke_at=? WHERE thread_id=? AND owner_id=?",
                              (int(woke_at.timestamp()), thread_id, owner_id)).rowcount
            if woke:
                self._refresh_thread(db, thread_id)

    def snoozed_until(self, owner_id: str, thread_id: str) -> dt.datetime | None:
        """When it comes back, or None when it isn't away: an answer may have
        brought it back to the inbox before its time."""
        row = self._row("SELECT s.until FROM snoozes s JOIN threads t ON t.id=s.thread_id "
                        "WHERE s.thread_id=? AND s.owner_id=? AND s.woke_at IS NULL "
                        "AND NOT (t.roles_alive & ?)", (thread_id, owner_id, schema.INBOX))
        if row is None:
            return None
        return dt.datetime.fromtimestamp(row["until"], dt.timezone.utc)

    def snoozes(self) -> list[tuple[str, str, dt.datetime]]:
        """Everyone's (owner id, thread id, until), the next to come back first."""
        found = []
        for row in self._rows("SELECT * FROM snoozes WHERE woke_at IS NULL ORDER BY until, rowid"):
            until = dt.datetime.fromtimestamp(row["until"], dt.timezone.utc)
            found.append((row["owner_id"], row["thread_id"], until))
        return found

    def mute_thread(self, owner_id: str, thread_id: str) -> None:
        """New answers in it skip the inbox from now on."""
        with self._transaction() as db:
            thread = db.execute("SELECT account_id FROM threads WHERE id=? AND owner_id=?",
                                (thread_id, owner_id)).fetchone()
            if thread is None:
                raise NotFound(thread_id)
            db.execute("INSERT OR REPLACE INTO mutes VALUES (?,?,?)",
                       (thread_id, owner_id, thread["account_id"]))

    def unmute_thread(self, owner_id: str, thread_id: str) -> None:
        """Nothing happens when it isn't muted."""
        with self._transaction() as db:
            db.execute("DELETE FROM mutes WHERE thread_id=? AND owner_id=?", (thread_id, owner_id))

    def is_muted(self, owner_id: str, thread_id: str) -> bool:
        row = self._row("SELECT 1 FROM mutes WHERE thread_id=? AND owner_id=?",
                        (thread_id, owner_id))
        return row is not None

    def unanswered(self, owner_id: str, sent_after: dt.datetime,
                   sent_before: dt.datetime) -> list[Message]:
        """Sent messages from that time that are still the newest in their
        thread, newest first."""
        rows = self._rows(
            "SELECT * FROM messages m WHERE m.owner_id=? AND m.date>=? AND m.date<=? "
            "AND m.roles & ? AND m.roles & ? = 0 AND NOT EXISTS "
            "(SELECT 1 FROM messages newer WHERE newer.thread_id=m.thread_id "
            "AND (newer.date>m.date OR (newer.date=m.date AND newer.rowid>m.rowid)) "
            "AND newer.roles & ? = 0) ORDER BY m.date DESC, m.rowid DESC",
            (owner_id, int(sent_after.timestamp()), int(sent_before.timestamp()),
             schema.SENT, _NOT_IN_CONVERSATION, _NOT_IN_CONVERSATION))
        return [self._message_from_row(row) for row in rows]

    def follow_up(self, owner_id: str, message_id: str) -> FollowUp | None:
        """What Kevin said about this sent message, or None."""
        row = self._row("SELECT data FROM follow_ups WHERE message_id=? AND owner_id=?",
                        (message_id, owner_id))
        if row is None:
            return None
        return FollowUp(**self._open(row["data"], self._follow_up_where(owner_id, message_id)))

    def save_follow_up(self, owner_id: str, message_id: str, follow_up: FollowUp) -> None:
        """Save what Kevin said about a sent message of this person."""
        self._owned_row(owner_id, message_id)
        sealed = self._seal(dc.asdict(follow_up), self._follow_up_where(owner_id, message_id))
        with self._transaction() as db:
            db.execute("INSERT OR REPLACE INTO follow_ups VALUES (?,?,?)",
                       (message_id, owner_id, sealed))

    def dismiss_follow_up(self, owner_id: str, message_id: str) -> None:
        """The person doesn't want to be asked about this message."""
        follow_up = self.follow_up(owner_id, message_id)
        if follow_up is None:
            raise NotFound(message_id)
        self.save_follow_up(owner_id, message_id, dc.replace(follow_up, is_dismissed=True))

    @staticmethod
    def _follow_up_where(owner_id: str, message_id: str) -> str:
        return "follow_ups:%s:%s:data" % (owner_id, message_id)

    def queue_for_memory(self, owner_id: str, message_id: str, change: str) -> None:
        """Put a message on the list for Kevin's inbox. The newest change counts."""
        with self._transaction() as db:
            db.execute("INSERT OR REPLACE INTO memory_queue VALUES (?,?,?)",
                       (message_id, owner_id, change))

    def memory_queue(self) -> list[tuple[str, str, str]]:
        """(owner id, message id, change) of all that waits, oldest first."""
        rows = self._rows("SELECT owner_id, message_id, change FROM memory_queue ORDER BY rowid")
        return [(row["owner_id"], row["message_id"], row["change"]) for row in rows]

    def leave_memory_queue(self, message_id: str, change: str) -> None:
        """Take a message off the list, unless another change came meanwhile."""
        with self._transaction() as db:
            db.execute("DELETE FROM memory_queue WHERE message_id=? AND change=?",
                       (message_id, change))

    def queue_for_calendar(self, owner_id: str, message_id: str) -> None:
        """Put a message on the list for Kevin Calendar."""
        with self._transaction() as db:
            db.execute("INSERT OR REPLACE INTO calendar_queue VALUES (?,?)",
                       (message_id, owner_id))

    def calendar_queue(self) -> list[tuple[str, str]]:
        """(owner id, message id) of all that waits, oldest first."""
        rows = self._rows("SELECT owner_id, message_id FROM calendar_queue ORDER BY rowid")
        return [(row["owner_id"], row["message_id"]) for row in rows]

    def leave_calendar_queue(self, message_id: str) -> None:
        """Take a message off the list."""
        with self._transaction() as db:
            db.execute("DELETE FROM calendar_queue WHERE message_id=?", (message_id,))

    def reclean_html(self, cleaner_version: int, clean) -> int:
        """Clean every stored message's HTML again from its original mail,
        once per cleaner_version. clean(rfc822) gives (HTML, its links,
        remote picture count). Only those change: Kevin's text and marks stay.
        Plain-text mail is left alone.
        Returns how many messages changed."""
        if self._cleaner_version() >= cleaner_version:
            return 0
        changed = 0
        for row in self._rows("SELECT rowid FROM messages ORDER BY rowid"):
            if self._reclean_one(row["rowid"], clean):
                changed += 1
        with self._transaction() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('cleaner_version', ?)",
                       (str(cleaner_version).encode(),))
        return changed

    def _cleaner_version(self) -> int:
        """The cleaner version stored HTML was last made with. 1 before any."""
        row = self._row("SELECT v FROM meta WHERE k='cleaner_version'")
        if row is None:
            return 1
        return int(bytes(row["v"]).decode())

    def _reclean_one(self, rowid: int, clean) -> bool:
        """Clean one message's HTML again. One short transaction each, so
        sync can write between them. True if it changed."""
        with self._transaction() as db:
            row = db.execute("SELECT owner_id, id, body, raw FROM messages WHERE rowid=?",
                             (rowid,)).fetchone()
            if row is None:
                return False                    # deleted meanwhile
            owner_id, message_id = row["owner_id"], row["id"]
            body_where = self._message_where(owner_id, message_id, "body")
            body = codec.message(self._open(row["body"], body_where))
            raw_where = self._message_where(owner_id, message_id, "raw")
            rfc822 = zlib.decompress(self.keys.open(row["raw"], raw_where))
            try:
                body_html, links, remote_images = clean(rfc822)
            except Exception:  # noqa: BLE001 -- broken mail keeps the HTML it has
                return False
            if body_html is None or body_html == body.body_html:
                return False
            # The links come from the same HTML, so they always change with it.
            body = dc.replace(body, body_html=body_html, links=links,
                              remote_images=remote_images)
            db.execute("UPDATE messages SET body=? WHERE rowid=?",
                       (self._seal(body, body_where), rowid))
            return True

    def stats(self) -> dict:
        """For kevinmail_store_bytes and kevinmail_index_lag_messages.
        Indexing happens in the same transaction as storing, so lag is 0."""
        size = 0
        for suffix in ("", "-wal", "-shm"):
            with contextlib.suppress(OSError):
                size += os.path.getsize(self.path + suffix)
        return {"kevinmail_store_bytes": size, "kevinmail_index_lag_messages": 0}

    def snapshot(self, out_path: str) -> str:
        """A consistent copy for the backup (see snapshot.py)."""
        from .snapshot import snapshot_connection
        with self._lock:
            return snapshot_connection(self.db, out_path)


def _with_meaning(roles: dict[str, str]) -> dict[str, str]:
    """Folder roles that file mail. Plain labels don't, and a new one must not
    cost a look at every message."""
    kept = {}
    for folder_key, role in roles.items():
        if role in schema.ROLE_BITS:
            kept[folder_key] = role
    return kept


def _all_roles(rows) -> int:
    bits = 0
    for row in rows:
        bits |= row["roles"]
    return bits


def _any_unread(rows) -> int:
    for row in rows:
        if not row["seen"]:
            return 1
    return 0


def _any_starred(rows) -> int:
    for row in rows:
        if row["starred"]:
            return 1
    return 0


def _any_attachment(rows) -> int:
    for row in rows:
        if row["has_att"]:
            return 1
    return 0


def _index_words(message: Message) -> list[str]:
    """The words a message is found by, in order."""
    sender = message.from_ or Address("", "")
    pieces = [message.subject or "", message.body_text or "", sender.name, sender.email]
    for recipient in [*message.to, *message.cc]:
        pieces.append(recipient.name + " " + recipient.email)
    for attachment in message.attachments:
        pieces.append(attachment.filename)
    return textindex.tokens(" ".join(pieces))


def _has_phrases(message: Message, phrases) -> bool:
    """True if every phrase appears, in order, in the message's words."""
    if not phrases:
        return True
    words = _index_words(message)
    for phrase in phrases:
        if not textindex.has_phrase(words, phrase):
            return False
    return True


def _sender_filter_tokens(from_filter: str) -> list[str]:
    """What a from: filter matches: an address, a bare domain, or name words."""
    value = from_filter.strip().lower()
    if "@" in value:
        return ["@" + value.lstrip("@")]
    if "." in value and " " not in value:
        return ["@" + value]
    return textindex.tokens(value)


def _header(rfc822: bytes, name: str) -> str | None:
    """One header of raw mail, or None (broken mail gets its own thread)."""
    try:
        headers = email_parser.BytesHeaderParser(policy=email_policy.compat32).parsebytes(rfc822)
        value = headers.get(name)
    except Exception:  # noqa: BLE001
        return None
    if not value:
        return None
    return str(value).strip()


def _find_part(raw: bytes, attachment_id: str, filename: str, nth: int):
    """The MIME part for an attachment. Best: the parser's id is the part's
    position in walk() order ("part-7"). Else the nth part with that name."""
    parts = list(message_from_bytes(raw, policy=email_policy.default).walk())
    if attachment_id.startswith("part-") and attachment_id[5:].isdigit():
        index = int(attachment_id[5:])
        if index >= len(parts):
            return None
        part = parts[index]
        if part.is_multipart() and part.get_content_type() != "message/rfc822":
            return None
        return part
    named = []
    for part in parts:
        if not part.is_multipart() and (part.get_filename() or "") == filename:
            named.append(part)
    if nth < len(named):
        return named[nth]
    return None


def _part_bytes(part) -> bytes:
    """An attachment's bytes; an attached .eml comes back whole."""
    if part.get_content_type() == "message/rfc822":
        inner = part.get_payload()
        if isinstance(inner, list):
            inner = inner[0]
        return inner.as_bytes(policy=email_policy.SMTP)
    return part.get_payload(decode=True) or b""


def _message_ids(header: str | None) -> list[str]:
    """Every <id> in a Message-ID, In-Reply-To or References value, ignoring
    comments; a bare id without brackets if there are none."""
    if not header:
        return []
    found = []
    for message_id in _MESSAGE_ID.findall(header):
        if message_id.strip():
            found.append(message_id.strip())
    if found:
        return found
    bare = header.strip().split()
    if bare:
        return [bare[0]]
    return []


def _day(value) -> int:
    """Unix time of the start of a UTC day (date, "YYYY-MM-DD" or datetime)."""
    if isinstance(value, dt.datetime):
        return int(codec.utc(value).timestamp())
    if isinstance(value, str):
        value = dt.date.fromisoformat(value[:10])
    start = dt.datetime(value.year, value.month, value.day, tzinfo=dt.timezone.utc)
    return int(start.timestamp())


def _truthy(value) -> bool:
    """A query-string boolean."""
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes")
    return bool(value)
