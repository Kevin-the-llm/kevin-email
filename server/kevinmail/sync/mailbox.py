"""mailbox.py -- what a person asked for, done at the provider, then the store.

The Mailbox seam. Called by the API for a person's tap, and by the spam
rule for its one automatic move (to Kevin/Spam, made on first use).

Connections: one action connection per account, kept open and reused (the
sync loop holds its own, in IDLE). Logging in per tap would be the login
storm that gets an app password revoked; every login also goes through the
LoginGuard.

Gmail vs plain IMAP:
  archive         Gmail: remove the inbox label.   IMAP: move to Archive.
  trash           both: move to Trash.
  restore         both: move what is in Trash back to the inbox.
  move <label>    Gmail: add the label, remove inbox ("inbox" puts it back).
                  IMAP: move to that folder ("inbox" = INBOX).
  add/remove_label  Gmail labels; IMAP keywords.
  read/unread/star/unstar  \\Seen and \\Flagged.

A thread can be partly in Trash. An action then leaves the trashed messages
alone, and restore touches only those.
"""
from __future__ import annotations

import imaplib
import threading
import time
from typing import Callable

from ..interfaces import (
    EventBus, MailProvider, MaybeSent, NotFound, ProviderError, Store,
)
from ..logjson import log
from ..models import (
    KEVIN_SPAM_LABEL, Account, Event, Folder, KevinMark, Message, Outgoing, RawMessage,
    ThreadSummary,
)
from ..providers import provider_for as default_provider_for
from ..providers.imap import gmail_label_words
from . import compose
from .parser import MailParser, message_id_for

ACTIONS = {"archive", "trash", "star", "unstar", "read", "unread", "move",
           "add_label", "remove_label", "restore"}
NEEDS_LABEL = {"move", "add_label", "remove_label"}
IDLE_CHECK = 60          # reuse a connection idle longer than this only after a NOOP
IDLE_CLOSE = 600         # close an action connection unused this long


def summary_of(store: Store, owner_id: str, thread_id: str) -> ThreadSummary:
    t = store.thread(owner_id, thread_id)
    ms = t.messages
    last = ms[-1]
    return ThreadSummary(
        id=t.id, account_id=t.account_id, subject=last.subject,
        participants=list({m.from_.email: m.from_ for m in ms}.values()),
        snippet=" ".join(last.body_text.split())[:140], last_date=last.date,
        unread=any(not m.seen for m in ms), starred=any(m.starred for m in ms),
        has_attachment=any(m.attachments for m in ms), message_count=len(ms),
        labels=sorted({lab for m in ms for lab in m.labels}),
        kevin=_mark(store, last.id), snoozed_until=store.snoozed_until(owner_id, thread_id),
        muted=store.is_muted(owner_id, thread_id))


def _mark(store: Store, message_id: str) -> KevinMark:
    try:
        return store.mark(message_id)
    except (KeyError, NotFound):
        return KevinMark()


def is_trashed(message: Message) -> bool:
    return "trash" in message.labels


def _is_saved_draft(message: Message) -> bool:
    """Older versions of a draft sit in Trash and still say drafts."""
    return "drafts" in message.labels and not is_trashed(message)


def _labels_in_trash(message: Message) -> list[str]:
    if "drafts" in message.labels:
        return ["trash", "drafts"]
    return ["trash"]


def _touched_by(action: str, messages: list[Message]) -> list[Message]:
    """The messages that an action is about, oldest first."""
    live, trashed = [], []
    for message in messages:
        if not is_trashed(message):
            live.append(message)
        elif "drafts" not in message.labels:
            trashed.append(message)
    if action == "restore":
        return trashed
    if action == "trash":
        return live
    # Undo of a delete is a plain move, and then nothing is live.
    return live or trashed


class ImapMailbox:
    def __init__(self, store: Store,
                 provider_for: Callable[[str], MailProvider] = default_provider_for,
                 parser: MailParser | None = None, bus: EventBus | None = None,
                 uploads: compose.UploadReader | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.store, self.provider_for, self.bus, self.uploads = store, provider_for, bus, uploads
        self.parser = parser or MailParser()
        self.clock = clock
        self._sessions: dict[str, tuple[object, float]] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    # -- connections

    def _lock(self, account_id: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(account_id, threading.Lock())

    def _provider(self, account: Account) -> MailProvider:
        return self.provider_for(getattr(account.kind, "value", account.kind))

    def _session(self, account: Account):
        now = self.clock()
        cached = self._sessions.get(account.id)
        if cached:
            s, used = cached
            try:
                if now - used > IDLE_CLOSE:
                    raise ProviderError("stale")
                if now - used > IDLE_CHECK and hasattr(s, "noop"):
                    s.noop()
                self._sessions[account.id] = (s, now)
                return s
            except Exception:  # noqa: BLE001 -- dead connection: open a new one
                self._drop(account.id)
        s = self._provider(account).connect(account, self.store.password(account.id))
        self._sessions[account.id] = (s, now)
        return s

    def _drop(self, account_id: str) -> None:
        s, _ = self._sessions.pop(account_id, (None, 0))
        if s is not None:
            try:
                s.close()
            except Exception:  # noqa: BLE001
                pass

    def close(self) -> None:
        for aid in list(self._sessions):
            self._drop(aid)

    def _with_session(self, account: Account, fn):
        """Run fn(session); on a dropped connection reconnect once and retry."""
        with self._lock(account.id):
            try:
                return fn(self._session(account))
            except (OSError, EOFError, imaplib.IMAP4.abort) as e:
                log("mailbox_reconnect", account=account.id, error=type(e).__name__)
                self._drop(account.id)
                return fn(self._session(account))

    @staticmethod
    def _folder(session, folder_id: str) -> Folder:
        for f in getattr(session, "_folders", None) or session.list_folders():
            if f.id == folder_id:
                return f
        return Folder(folder_id, "", folder_id, "label")

    @staticmethod
    def _role_folder(session, role: str, make: str) -> Folder:
        f = session.folder_for(role) if hasattr(session, "folder_for") else None
        return f or session.ensure_folder(make)

    # -- actions

    def apply(self, owner_id: str, thread_id: str, action: str,
              label: str | None = None) -> ThreadSummary:
        if action not in ACTIONS:
            raise ValueError("Unknown action.")
        if action in NEEDS_LABEL and not label:
            raise ValueError("That action needs a label.")
        if label and label.casefold() == "inbox":
            # The app and the INBOX folder id say "INBOX"; Gmail's label word is "inbox".
            label = "inbox"
        thread = self.store.thread(owner_id, thread_id)
        ms = _touched_by(action, thread.messages)
        if action == "restore":
            action, label = "move", "inbox"
        if action == "read":
            targets = [m for m in ms if not m.seen]
        elif action == "unread":
            targets = ms[-1:]
        elif action == "star":
            targets = ms[-1:]
        elif action == "unstar":
            targets = [m for m in ms if m.starred]
        else:
            targets = ms
        for m in targets:
            account, folder_id, uid = self.store.locate(owner_id, m.id)
            self._with_session(account, lambda s: self._apply_one(s, account, m, folder_id,
                                                                  uid, action, label))
        log("mailbox_action", account=thread.account_id, action=action, messages=len(targets))
        if self.bus:
            kind = "thread.removed" if action == "trash" else "thread.updated"
            self.bus.publish(Event(kind, owner_id, account_id=thread.account_id,
                                   thread_id=thread_id))
        return summary_of(self.store, owner_id, thread_id)

    def move_message(self, owner_id: str, message_id: str, label: str) -> None:
        """Moves one message, and leaves the rest of its thread. The caller
        tells the apps."""
        message = self.store.message(owner_id, message_id)
        account, folder_id, uid = self.store.locate(owner_id, message_id)
        self._with_session(account, lambda s: self._apply_one(s, account, message, folder_id,
                                                              uid, "move", label))
        log("mailbox_message_moved", account=account.id)

    def _apply_one(self, s, account: Account, m, folder_id: str, uid: int,
                   action: str, label: str | None) -> None:
        folder = self._folder(s, folder_id)
        gmail = getattr(s, "gmail", False)
        labels = list(m.labels)
        if action in ("read", "unread"):
            flag = {"\\Seen"}
            s.set_flags(folder, uid, flag if action == "read" else set(),
                        set() if action == "read" else flag)
            self.store.set_flags(account.id, m.id, seen=action == "read")
            return
        if action in ("star", "unstar"):
            flag = {"\\Flagged"}
            s.set_flags(folder, uid, flag if action == "star" else set(),
                        set() if action == "star" else flag)
            self.store.set_flags(account.id, m.id, starred=action == "star")
            return
        if action in ("add_label", "remove_label"):
            if action == "add_label" and gmail:
                self._ensure_label(s, account, label)
            s.set_labels(folder, uid, {label} if action == "add_label" else set(),
                         set() if action == "add_label" else {label})
            labels = [x for x in labels if x != label] + ([label] if action == "add_label" else [])
            self.store.set_flags(account.id, m.id, labels=labels)
            return
        if action == "trash":
            to = self._role_folder(s, "trash", "Trash")
            if folder.id != to.id:
                self._move(s, account, m, folder, uid, to)
            self.store.set_flags(account.id, m.id, labels=_labels_in_trash(m))
            return
        if gmail and folder.role == "trash":
            self._leave_trash(s, account, m, folder, uid, action, label)
            return
        if gmail:                                  # archive / move as label edits
            # The store also keeps Gmail's raw names ("\\Inbox") beside the words,
            # and a raw one left behind would keep the thread in the inbox.
            labels = list(dict.fromkeys(gmail_label_words(labels)))
            if action == "archive":
                s.set_labels(folder, uid, set(), {"inbox"})
                labels = [x for x in labels if x != "inbox"]
            elif label == "inbox":
                s.set_labels(folder, uid, {"inbox"}, set())
                labels = [x for x in labels if x not in ("inbox", KEVIN_SPAM_LABEL, "trash", "spam")] + ["inbox"]
                if KEVIN_SPAM_LABEL in m.labels:
                    s.set_labels(folder, uid, set(), {KEVIN_SPAM_LABEL})
            else:
                s.ensure_folder(label)
                s.set_labels(folder, uid, {label}, {"inbox"})
                labels = [x for x in labels if x not in ("inbox", label)] + [label]
            self.store.set_flags(account.id, m.id, labels=labels)
            return
        if action == "archive":
            to = self._role_folder(s, "archive", "Archive")
            word = None
        elif label == "inbox":
            to, word = s.folder_for("inbox"), "inbox"
        elif label == KEVIN_SPAM_LABEL:
            to, word = s.ensure_folder(KEVIN_SPAM_LABEL), KEVIN_SPAM_LABEL
        else:
            to, word = s.ensure_folder(label), label
        if folder.id != to.id:
            self._move(s, account, m, folder, uid, to)
        self.store.set_flags(account.id, m.id, labels=[word] if word else [])

    def _ensure_label(self, s, account: Account, label: str) -> None:
        """Make the label if it is new, and list it without waiting for a sync."""
        made = s.ensure_folder(label)
        known = [folder.id for folder in self.store.folders(account.owner_id, account.id)]
        if made.id not in known:
            self.store.save_folders(account.id, s.list_folders())

    def _leave_trash(self, s, account: Account, m, folder: Folder, uid: int,
                     action: str, label: str | None) -> None:
        """Gmail's Trash is a real folder: a label edit would not take mail out."""
        word = None if action == "archive" else label
        if word is None:
            to = self._role_folder(s, "archive", "Archive")
        elif word == "inbox":
            to = s.folder_for("inbox")
        else:
            to = s.ensure_folder(word)
        self._move(s, account, m, folder, uid, to)
        labels = []
        for known in gmail_label_words(m.labels):
            if known not in ("inbox", "trash", "spam", KEVIN_SPAM_LABEL, word):
                labels.append(known)
        if word is not None:
            labels.append(word)
        self.store.set_flags(account.id, m.id, labels=labels)

    def _move(self, s, account: Account, m, folder: Folder, uid: int, to: Folder) -> None:
        new_uid = s.move(folder, uid, to)
        if not new_uid:
            return                                   # the sync loop will find it
        # Tell the store where it is now, so the next tap acts on the right
        # UID. Fetch that one message only.
        raw = s.fetch_one(to, new_uid) if hasattr(s, "fetch_one") else None
        if raw is not None:
            self.store.upsert_message(raw, self.parser.parse(raw, m.id, m.thread_id))

    # -- sending and drafts

    def send(self, owner_id: str, outgoing: Outgoing) -> tuple[str, str]:
        """Sends, then files the copy. MaybeSent is the only error after which the
        message can be out. Any other one means that nothing was sent."""
        account = self.store.account(owner_id, outgoing.account_id)
        built = compose.build(account, owner_id, outgoing, self.store, self.uploads)
        return self._deliver(owner_id, account, built, outgoing.draft_id)

    def compose(self, owner_id: str, outgoing: Outgoing) -> bytes:
        """The whole message, attachments and Bcc included, to send later."""
        account = self.store.account(owner_id, outgoing.account_id)
        built = compose.build(account, owner_id, outgoing, self.store, self.uploads, draft=True)
        return built.rfc822

    def send_composed(self, owner_id: str, account_id: str, rfc822: bytes) -> tuple[str, str]:
        """Sends what compose() gave. Answers and raises as send()."""
        account = self.store.account(owner_id, account_id)
        return self._deliver(owner_id, account, compose.ready_to_send(rfc822), None)

    def _deliver(self, owner_id: str, account: Account, built: compose.Composed,
                 draft_id: str | None) -> tuple[str, str]:
        password = self.store.password(account.id)
        provider = self._provider(account)
        with self._lock(account.id):
            try:
                provider.send(account, password, built.rfc822, built.recipients)
            except ProviderError:
                raise
            except Exception as e:
                # Nobody knows how far it came.
                raise MaybeSent("Something broke while sending. Look in Sent.") from e
        try:
            return self._file_sent(owner_id, account, built, draft_id)
        except Exception as e:
            log("sent_not_filed", account=account.id, error=type(e).__name__)
            raise MaybeSent("It went out, but could not be filed. Do not send it again.") from e

    def _file_sent(self, owner_id: str, account: Account, built: compose.Composed,
                   draft_id: str | None) -> tuple[str, str]:
        """What comes after a send. Gives the message's id and its thread's."""
        mid = message_id_for(account.id, built.rfc822)
        raw = RawMessage(account.id, "", 0, built.rfc822, frozenset({"\\Seen"}),
                         gmail_labels=("\\Sent",) if self._is_gmail(account) else ())
        tid = self.store.thread_id_for(account.id, raw, built.in_reply_to, built.references)
        log("mailbox_sent", account=account.id, recipients=len(built.recipients))
        if not self._is_gmail(account):
            # Gmail files sent mail itself; other servers need a copy in Sent.
            try:
                self._with_session(account, lambda s: self._store_copy(
                    s, account, self._role_folder(s, "sent", "Sent"), built.rfc822,
                    {"\\Seen"}, mid, tid))
            except Exception as e:  # noqa: BLE001 -- it was sent; a missing copy is not a failure
                log("sent_copy_failed", account=account.id, error=type(e).__name__)
        if draft_id:
            try:
                self.delete_draft(owner_id, draft_id)
            except (NotFound, KeyError, ProviderError):
                pass
        if self.bus:
            self.bus.publish(Event("thread.updated", owner_id, account_id=account.id,
                                   thread_id=tid, message_id=mid))
        return mid, tid

    @staticmethod
    def _is_gmail(account: Account) -> bool:
        return getattr(account.kind, "value", account.kind) == "gmail"

    def _store_copy(self, s, account: Account, folder: Folder, rfc822: bytes,
                    flags: set[str], mid: str, tid: str) -> int:
        uid = s.append(folder, rfc822, flags)
        labels = ()
        if getattr(s, "gmail", False):
            labels = ("\\Draft",) if "\\Draft" in flags else ("\\Sent",)
        raw = RawMessage(account.id, folder.id, uid, rfc822, frozenset(flags),
                         gmail_labels=labels)
        self.parser.roles.setdefault((account.id, folder.id), folder.role)
        self.store.upsert_message(raw, self.parser.parse(raw, mid, tid))
        return uid

    def save_draft(self, owner_id: str, outgoing: Outgoing,
                   draft_id: str | None = None) -> str:
        account = self.store.account(owner_id, outgoing.account_id)
        built = compose.build(account, owner_id, outgoing, self.store, self.uploads, draft=True)
        mid, _ = self._store_draft(owner_id, account, built)
        if draft_id:
            try:
                self.delete_draft(owner_id, draft_id)
            except (NotFound, KeyError):
                pass
        return mid

    def save_composed(self, owner_id: str, account_id: str, rfc822: bytes) -> tuple[str, str]:
        """Puts what compose() gave in Drafts. Returns (draft_id, thread_id)."""
        account = self.store.account(owner_id, account_id)
        return self._store_draft(owner_id, account, compose.as_written(rfc822))

    def _store_draft(self, owner_id: str, account: Account,
                     built: compose.Composed) -> tuple[str, str]:
        mid = message_id_for(account.id, built.rfc822)
        raw = RawMessage(account.id, "", 0, built.rfc822)
        tid = self.store.thread_id_for(account.id, raw, built.in_reply_to, built.references)
        self._with_session(account, lambda s: self._store_copy(
            s, account, self._role_folder(s, "drafts", "Drafts"), built.rfc822,
            {"\\Draft", "\\Seen"}, mid, tid))
        if self.bus:
            self.bus.publish(Event("thread.updated", owner_id, account_id=account.id,
                                   thread_id=tid, message_id=mid))
        return mid, tid

    def delete_draft(self, owner_id: str, draft_id: str) -> None:
        account, folder_id, uid = self.store.locate(owner_id, draft_id)
        m = self.store.message(owner_id, draft_id)
        if not _is_saved_draft(m):
            raise NotFound(draft_id)

        def go(s):
            folder = self._folder(s, folder_id)
            if folder.role == "drafts":
                s.delete(folder, uid)
            else:                                    # Gmail's All Mail copy
                s.move(folder, uid, self._role_folder(s, "trash", "Trash"))
        self._with_session(account, go)
        self.store.set_flags(account.id, draft_id, labels=_labels_in_trash(m))
        if self.bus:
            self.bus.publish(Event("thread.updated", owner_id, account_id=account.id,
                                   thread_id=m.thread_id))

    def owns_draft(self, owner_id: str, draft_id: str) -> bool:
        """True if draft_id is one of this person's saved drafts."""
        try:
            return _is_saved_draft(self.store.message(owner_id, draft_id))
        except (NotFound, KeyError):
            return False

    def test_login(self, account: Account, password: str) -> None:
        self._provider(account).connect(account, password).close()


__all__ = ["ImapMailbox", "summary_of"]
