"""mutes.py -- conversations the person doesn't want to hear about.

Muting archives a thread, and the store keeps that it is muted. A new answer in
it is archived as soon as it is synced, before the apps are told, so it doesn't
ring. It stays unread.

As in Gmail, some answers reach the inbox all the same: one that is only to the
person, and one that brings them into the conversation.

This is not Gmail's own mute, which IMAP has no documented way to reach.
"""
from __future__ import annotations

import dataclasses as dc

from .api.convert import same_mailbox_key
from .interfaces import Mailbox, Store
from .logjson import hid, log
from .models import Message, ThreadSummary
from .sync.mailbox import summary_of


class Mutes:
    """Mutes threads, and keeps their new answers out of the inbox."""

    def __init__(self, store: Store, mailbox: Mailbox):
        self.store, self.mailbox = store, mailbox

    def mute(self, owner_id: str, thread_id: str) -> ThreadSummary:
        """Saved first: an answer that comes while it is archived is kept out too."""
        was_muted = self.store.is_muted(owner_id, thread_id)
        self.store.mute_thread(owner_id, thread_id)
        try:
            summary = self.mailbox.apply(owner_id, thread_id, "archive")
        except Exception:
            if not was_muted:
                self.store.unmute_thread(owner_id, thread_id)
            raise
        log("muted", thread=hid(thread_id))
        return dc.replace(summary, muted=True)

    def unmute(self, owner_id: str, thread_id: str) -> ThreadSummary:
        """The thread stays where it is, as in Gmail. Only its next answers ring again."""
        self.store.unmute_thread(owner_id, thread_id)
        log("unmuted", thread=hid(thread_id))
        return summary_of(self.store, owner_id, thread_id)

    def keep_out(self, owner_id: str, message: Message) -> None:
        """Archive a new message of a muted thread, unless it is for the person."""
        if "inbox" not in message.labels:
            return
        if not self.store.is_muted(owner_id, message.thread_id):
            return
        if self._is_for_the_person(owner_id, message):
            return
        try:
            self.mailbox.apply(owner_id, message.thread_id, "archive")
        except Exception as error:  # noqa: BLE001 -- it stays in the inbox, and sync goes on
            log("mute_failed", thread=hid(message.thread_id), error=type(error).__name__)

    def _is_for_the_person(self, owner_id: str, message: Message) -> bool:
        own_mailbox = same_mailbox_key(self.store.account(owner_id, message.account_id).email)
        named = _mailboxes_named_in(message)
        if own_mailbox not in named:
            return False
        if named == {own_mailbox}:
            return True
        return not self._was_in_it_before(owner_id, message, own_mailbox)

    def _was_in_it_before(self, owner_id: str, message: Message, own_mailbox: str) -> bool:
        """True when another message of the thread is from the person, or names them."""
        for other in self.store.thread(owner_id, message.thread_id).messages:
            if other.id == message.id:
                continue
            if same_mailbox_key(other.from_.email) == own_mailbox:
                return True
            if own_mailbox in _mailboxes_named_in(other):
                return True
        return False


def _mailboxes_named_in(message: Message) -> set[str]:
    """Who the message is to, Cc included."""
    return {same_mailbox_key(person.email) for person in [*message.to, *message.cc]}
