"""feed.py -- which mail goes to Kevin's inbox, and when.

Mail goes only after its spam check, and only words a person can see. Everything
counts as written by others, so what Kevin learns from it waits for a yes.

The store keeps a short list of message ids still to send, so nothing is lost
while the inbox is down or this service restarts.
"""
from __future__ import annotations

import datetime as dt
import threading
from typing import Callable

from ..interfaces import NotFound, Store
from ..kevin.prompts import one_line, strip_quoted
from ..logjson import hid, log
from ..models import Message, Signal, Verdict
from ..safety.check import kevin_text
from . import InboxDown
from .inbox import Inbox

SECONDS_BETWEEN_SENDS = 30

NEW, DELETED = "new", "deleted"
_GOOD = (Verdict.OK, Verdict.SAFE)
_BAD = (Verdict.SPAM, Verdict.PHISHING)


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class MemoryFeed:
    """Sends checked mail to the inbox, for each person who turned that on."""

    def __init__(self, store: Store, inbox: Inbox,
                 clock: Callable[[], dt.datetime] = _utc_now):
        self.store, self.inbox, self.clock = store, inbox, clock
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._run, name="memory-feed", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        """Stop after the message it is busy with."""
        self._stopping.set()
        if self._thread.is_alive():
            self._thread.join()

    def judged(self, owner_id: str, message_id: str, verdict: Verdict,
               signals: list[Signal]) -> None:
        """Kevin or the person judged a message. Good mail goes to the inbox;
        mail that turned out bad is taken back from it."""
        if verdict in _BAD:
            self.store.queue_for_memory(owner_id, message_id, DELETED)
            return
        if verdict not in _GOOD or Signal.INJECTION_SUSPECTED in signals:
            return
        # A person who keeps Kevin from reading new mail means this too.
        if self.store.settings(owner_id).background_reading:
            self.store.queue_for_memory(owner_id, message_id, NEW)

    def is_on(self, owner_id: str) -> bool:
        """May Kevin remember things from this person's mail? Raises InboxDown."""
        return self.inbox.is_on(owner_id)

    def switch(self, owner_id: str, is_on: bool) -> bool:
        """Turn the memory on or off -> how it is now."""
        return self.inbox.switch(owner_id, is_on)

    def _run(self) -> None:
        while not self._stopping.wait(SECONDS_BETWEEN_SENDS):
            self.send_waiting()

    def send_waiting(self) -> None:
        """Send everything on the list. What fails stays for the next time."""
        switches: dict[str, bool] = {}
        for owner_id, message_id, change in self.store.memory_queue():
            if self._stopping.is_set():
                return
            try:
                if owner_id not in switches:
                    switches[owner_id] = self.inbox.is_on(owner_id)
                if switches[owner_id]:
                    self._send(owner_id, message_id, change)
            except InboxDown as problem:
                log("memory_not_sent", problem=str(problem))
                return
            except Exception as error:  # noqa: BLE001 -- one bad message must not hold up the rest
                log("memory_send_failed", message=hid(message_id), error=type(error).__name__)
            self.store.leave_memory_queue(message_id, change)

    def _send(self, owner_id: str, message_id: str, change: str) -> None:
        if change == DELETED:
            self.inbox.send(owner_id, {"source_id": message_id, "change": DELETED})
            return
        try:
            message = self.store.message(owner_id, message_id)
        except NotFound:
            return      # the person deleted it before Kevin could read it
        self.inbox.send(owner_id, make_item(message, self.clock()))


def make_item(message: Message, now: dt.datetime) -> dict:
    """A message in the form that the inbox takes from every app."""
    sent_at = message.date
    if sent_at.tzinfo is None:
        sent_at = sent_at.replace(tzinfo=dt.timezone.utc)
    sender = one_line(message.from_.name or message.from_.email, 80)
    lines = ["From: %s" % sender, "Subject: %s" % one_line(message.subject, 160), "",
             strip_quoted(kevin_text(message))]
    return {
        "source_id": message.id,
        "change": NEW,
        "written_by": "others",
        "text": "\n".join(lines),
        # The date is the sender's word, and the inbox refuses the future.
        "sent_at": min(sent_at, now).isoformat(),
    }
