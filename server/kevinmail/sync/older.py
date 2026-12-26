"""older.py -- bring in the mail that a first sync left behind.

A first sync takes each folder's newest messages only, so a person can start at
once. The rest comes here, newest first, a small batch at a time between new mail.

Gmail suspends IMAP for an account that downloads more than 2500 MB in a day
(knowledge.workspace.google.com, "Gmail bandwidth limits"). So after each batch
this waits long enough to stay well under that, whatever the server.
"""
from __future__ import annotations

import time
from typing import Callable

from ..interfaces import Store
from ..logjson import hid, log
from ..models import Folder, RawMessage
from .parser import MailParser, headers, message_id_for

BATCH = 100
# Big messages end a batch early, so no batch alone uses up much of a day.
BATCH_BYTES = 20 * 1024 * 1024
BYTES_PER_DAY = 1000 * 1024 * 1024
BYTES_PER_SECOND = BYTES_PER_DAY / 86400
NO_ROOM_WAIT = 60 * 60


class OlderMail:
    """The older mail of one account."""

    def __init__(self, account_id: str, store: Store, parser: MailParser,
                 has_room: Callable[[], bool] = lambda: True,
                 now: Callable[[], float] = time.time, batch: int = BATCH):
        self.account_id, self.store, self.parser = account_id, store, parser
        self.has_room, self.now, self.batch = has_room, now, batch
        self._next_at = 0.0
        self._complete: set[str] = set()
        # UIDs that were fetched. Two copies of one message share a store entry,
        # so one of them always looks missing and must not be fetched forever.
        self._fetched: dict[str, set[int]] = {}

    def bring_some(self, session, folders: list[Folder]) -> float | None:
        """Store the next batch if it is time. -> seconds until the one after
        it, or None when nothing is left."""
        if not hasattr(session, "uids_in"):
            return None
        for folder in folders:
            if folder.id in self._complete:
                continue
            seconds_left = self._next_at - self.now()
            if seconds_left > 0:
                return seconds_left
            if not self.has_room():
                log("older_mail_no_room", account=self.account_id)
                return self._wait(NO_ROOM_WAIT)
            uids = self._next_uids(session, folder)
            if uids:
                size = self._store_batch(session, folder, uids)
                return self._wait(size / BYTES_PER_SECOND)
            self._complete.add(folder.id)
            log("older_mail_complete", account=self.account_id, folder=hid(folder.id))
        return None

    def _wait(self, seconds: float) -> float:
        self._next_at = self.now() + seconds
        return seconds

    def _next_uids(self, session, folder: Folder) -> list[int]:
        """The newest messages of the folder that the store does not have."""
        state = self.store.sync_state(self.account_id, folder.id)
        if state is None:
            return []
        stored = self.store.messages_at(self.account_id, folder.id)
        fetched = self._fetched.setdefault(folder.id, set())
        missing = []
        for uid in session.uids_in(folder):
            # Mail after last_uid is new, and the normal sync brings it in.
            if uid <= state.last_uid and uid not in stored and uid not in fetched:
                missing.append(uid)
        missing.sort(reverse=True)
        return missing[:self.batch]

    def _store_batch(self, session, folder: Folder, uids: list[int]) -> int:
        """Store these messages. -> how many bytes they were. The apps are not
        told, or a phone would hear about every one of them."""
        size = 0
        count = 0
        fetched = self._fetched[folder.id]
        for raw in session.fetch_uids(folder, uids):
            self._store_one(raw)
            fetched.add(raw.uid)
            count += 1
            size += len(raw.rfc822)
            if size >= BATCH_BYTES:
                break
        else:
            # A UID without a message is gone at the server.
            fetched.update(uids)
        log("older_mail", account=self.account_id, folder=hid(folder.id), messages=count)
        return size

    def _store_one(self, raw: RawMessage) -> None:
        _message_id, in_reply_to, references = headers(raw.rfc822)
        message_id = message_id_for(self.account_id, raw.rfc822)
        thread_id = self.store.thread_id_for(self.account_id, raw, in_reply_to, references)
        self.store.upsert_message(raw, self.parser.parse(raw, message_id, thread_id))
