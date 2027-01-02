"""snooze.py -- puts a thread away, and brings it back at its time.

A snoozed thread is archived at the mail provider, and the store keeps when it
has to come back. At that time it moves to the inbox again, unread and on top,
so it also rings like new mail.

The time is saved before the thread is archived: if the server stops in
between, the thread is still in the inbox, and nothing is lost.
"""
from __future__ import annotations

import dataclasses as dc
import datetime as dt
import threading
from typing import Callable

from .interfaces import EventBus, Mailbox, NotFound, Store
from .logjson import hid, log
from .models import KEVIN_SPAM_LABEL, Event, Message, ThreadSummary

LONGEST_WAIT_S = 60
# After one of these the person decided where the thread belongs.
ENDS_SNOOZE = ("archive", "trash", "move", "restore", "mute")
_GONE = {"trash", "spam", KEVIN_SPAM_LABEL.casefold()}


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class Snoozer:
    """Snoozes threads, and wakes them when their time has come."""

    def __init__(self, store: Store, mailbox: Mailbox, events: EventBus | None = None,
                 clock: Callable[[], dt.datetime] = _utc_now):
        self.store, self.mailbox, self.events, self.clock = store, mailbox, events, clock
        self._is_stopping = False
        self._changed = threading.Condition()
        self._thread = threading.Thread(target=self._run, name="snooze", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        """Stop after the thread it is busy with."""
        with self._changed:
            self._is_stopping = True
            self._changed.notify_all()
        if self._thread.is_alive():
            self._thread.join()

    def snooze(self, owner_id: str, thread_id: str, until: dt.datetime) -> ThreadSummary:
        """Out of the inbox until then. Again on a snoozed thread: another time."""
        earlier = self.store.snoozed_until(owner_id, thread_id)
        self.store.snooze_thread(owner_id, thread_id, until)
        try:
            summary = self.mailbox.apply(owner_id, thread_id, "archive")
        except Exception:
            self._put_back(owner_id, thread_id, earlier)
            raise
        log("snoozed", thread=hid(thread_id))
        with self._changed:
            self._changed.notify_all()
        return dc.replace(summary, snoozed_until=until)

    def wake_due(self) -> bool:
        """Bring back everything whose time has come. False when one of them
        could not be moved, and has to be tried again."""
        all_woke = True
        for owner_id, thread_id, until in self.store.snoozes():
            if self._is_stopping or until > self.clock():
                break
            try:
                self._wake(owner_id, thread_id)
            except Exception as error:  # noqa: BLE001 -- one account must not hold up the others
                log("snooze_wake_failed", thread=hid(thread_id), error=type(error).__name__)
                all_woke = False
        return all_woke

    def _put_back(self, owner_id: str, thread_id: str, earlier: dt.datetime | None) -> None:
        if earlier is None:
            self.store.end_snooze(owner_id, thread_id)
        else:
            self.store.snooze_thread(owner_id, thread_id, earlier)

    def _run(self) -> None:
        while not self._is_stopping:
            all_woke = False
            try:
                all_woke = self.wake_due()
            except Exception as error:  # noqa: BLE001 -- the next round tries again
                log("snooze_failed", error=type(error).__name__)
            self._wait_for_next(all_woke)

    def _wait_for_next(self, all_woke: bool) -> None:
        seconds = LONGEST_WAIT_S
        if all_woke:
            seconds = self._seconds_to_next()
        with self._changed:
            if not self._is_stopping:
                self._changed.wait(seconds)

    def _seconds_to_next(self) -> float:
        waiting = self.store.snoozes()
        if not waiting:
            return LONGEST_WAIT_S
        _, _, until = waiting[0]
        seconds = (until - self.clock()).total_seconds()
        return min(max(seconds, 0.2), LONGEST_WAIT_S)

    def _wake(self, owner_id: str, thread_id: str) -> None:
        """Back to the top of the inbox, unless it is there already (someone
        answered), or is in Trash or spam by now."""
        try:
            messages = self.store.thread(owner_id, thread_id).messages
        except NotFound:
            messages = []
        if not _is_put_away(messages):
            self.store.end_snooze(owner_id, thread_id)
            return
        self.mailbox.apply(owner_id, thread_id, "move", "inbox")
        self.mailbox.apply(owner_id, thread_id, "unread")
        self.store.wake_thread(owner_id, thread_id, self.clock())
        log("snooze_woke", thread=hid(thread_id))
        if self.events is not None:
            self.events.publish(Event("thread.updated", owner_id,
                                      account_id=messages[-1].account_id, thread_id=thread_id))


def _is_put_away(messages: list[Message]) -> bool:
    """True when a message is left outside Trash and spam, and none is in the inbox."""
    is_any_left = False
    for message in messages:
        labels = {label.casefold() for label in message.labels}
        if labels & _GONE:
            continue
        if "inbox" in labels:
            return False
        is_any_left = True
    return is_any_left
