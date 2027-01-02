"""unwanted.py -- new mail from senders the person is done with.

A blocked sender's new mail goes straight to Kevin/Spam, and so does new list
mail from a sender the person unsubscribed from. As in Gmail, mail that is here
already stays where it is.

The sync loop asks before it tells the apps, so this mail never rings, and
Kevin never reads it. Only the one message moves: a blocked person can write in
a conversation with others, and that stays in the inbox.
"""
from __future__ import annotations

from .interfaces import EventBus, Mailbox, Store
from .logjson import hid, log
from .models import KEVIN_SPAM_LABEL, Event, KevinMark, Message, Verdict

BLOCKED = "You blocked this sender."
UNSUBSCRIBED = "You unsubscribed from this sender."


class UnwantedMail:
    """Give `.turn_away` to the sync loop."""

    def __init__(self, store: Store, mailbox: Mailbox, events: EventBus | None = None):
        self.store, self.mailbox, self.events = store, mailbox, events

    def turn_away(self, owner_id: str, message: Message) -> bool:
        """Put message in Kevin/Spam if its sender is not wanted. False for
        other mail. When the mail server refuses the move, the message still
        has its spam mark."""
        reason = self._why_unwanted(owner_id, message)
        if reason is None:
            return False
        mark = KevinMark(Verdict.SPAM, reason)
        self.store.set_mark(message.id, mark)
        try:
            self.mailbox.move_message(owner_id, message.id, KEVIN_SPAM_LABEL)
            log("unwanted_moved", message=hid(message.id))
        except Exception as error:  # noqa: BLE001 -- sync goes on
            log("unwanted_move_failed", message=hid(message.id), error=type(error).__name__)
        if self.events is not None:
            self.events.publish(Event("mark.updated", owner_id, message.account_id,
                                      message.thread_id, message.id, mark))
        return True

    def _why_unwanted(self, owner_id: str, message: Message) -> str | None:
        address = message.from_.email
        if self.store.is_blocked(owner_id, address):
            return BLOCKED
        # Only list mail: a shop's receipts often come from the same address.
        if message.list_unsubscribe and self.store.is_unsubscribed(
                owner_id, message.account_id, address):
            return UNSUBSCRIBED
        return None
