"""nudges.py -- mail the person sent that nobody answered.

Every 15 minutes plain code looks for sent mail that is still the last word in
its thread after DAYS_TO_WAIT days. Kevin then reads each one once, says
whether it needs an answer, and suggests a follow-up. The app shows it in For
you. Nothing here sends mail: the person edits and sends the follow-up.

An answer takes the nudge away at once, because every reading of the list
checks again that the message is still the last one.
"""
from __future__ import annotations

import datetime as dt
import re
import threading
from typing import Callable

from .interfaces import EventBus, Kevin, KevinBusy, NotFound, Safety, Store
from .kevin.gpu import GpuQueue
from .kevin.hook import is_really_mine
from .kevin.service import KevinRefused
from .logjson import hid, log
from .models import Event, FollowUp, Message, Nudge, Thread, Verdict

DAYS_TO_WAIT = 4
# Older mail is left alone, so a new account doesn't bring up forgotten mail.
DAYS_TO_SHOW = 14
SECONDS_BETWEEN_LOOKS = 900

_ROBOT = re.compile(r"^(no|not|do-?not)[-_.]?reply|^(mailer-daemon|postmaster|bounces?|unsubscribe)\b", re.I)
_NOT_IN_CONVERSATION = {"drafts", "trash", "spam"}
_BAD = (Verdict.SPAM, Verdict.PHISHING)


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class Nudges:
    """Finds unanswered mail, has Kevin judge it, and lists the nudges."""

    def __init__(self, store: Store, safety: Safety, kevin: Kevin, gpu: GpuQueue,
                 events: EventBus | None = None,
                 clock: Callable[[], dt.datetime] = _utc_now):
        self.store, self.safety, self.kevin, self.gpu = store, safety, kevin, gpu
        self.events, self.clock = events, clock
        # Message ids already in the GPU line, so the next look skips them.
        self._in_line: set[str] = set()
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._run, name="nudges", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        """Stop after the look it is busy with."""
        self._stopping.set()
        if self._thread.is_alive():
            self._thread.join()

    def open_nudges(self, owner_id: str) -> list[Nudge]:
        """What the app shows now, the newest mail first."""
        if not self._is_on(owner_id):
            return []
        found = []
        for message in self._unanswered(owner_id):
            follow_up = self.store.follow_up(owner_id, message.id)
            if follow_up is not None and follow_up.is_wanted and not follow_up.is_dismissed:
                found.append(Nudge(message, follow_up))
        return found

    def dismiss(self, owner_id: str, message_id: str) -> None:
        """The person doesn't want this one. NotFound when there is none."""
        self.store.dismiss_follow_up(owner_id, message_id)

    def look(self) -> None:
        """Put each newly unanswered message in Kevin's line."""
        owner_ids = {account.owner_id for account in self.store.all_accounts()}
        for owner_id in sorted(owner_ids):
            if self._stopping.is_set():
                return
            if self._is_on(owner_id):
                self._look_for(owner_id)

    def _run(self) -> None:
        # The first look waits too: sync has to catch up after a restart, or
        # an answer that came meanwhile would not be seen.
        while not self._stopping.wait(SECONDS_BETWEEN_LOOKS):
            try:
                self.look()
            except Exception as error:  # noqa: BLE001 -- the next look tries again
                log("nudge_look_failed", error=type(error).__name__)

    def _is_on(self, owner_id: str) -> bool:
        settings = self.store.settings(owner_id)
        return settings.nudges and settings.background_reading

    def _unanswered(self, owner_id: str) -> list[Message]:
        now = self.clock()
        return self.store.unanswered(owner_id, now - dt.timedelta(days=DAYS_TO_SHOW),
                                     now - dt.timedelta(days=DAYS_TO_WAIT))

    def _look_for(self, owner_id: str) -> None:
        for message in self._unanswered(owner_id):
            if message.id in self._in_line:
                continue
            if self.store.follow_up(owner_id, message.id) is not None:
                continue
            self._put_in_line(owner_id, message)

    def _put_in_line(self, owner_id: str, message: Message) -> None:
        self._in_line.add(message.id)
        is_queued = self.gpu.submit(lambda: self._judge_and_leave(owner_id, message),
                                    feature="follow_up")
        if not is_queued:
            self._in_line.discard(message.id)

    def _judge_and_leave(self, owner_id: str, message: Message) -> None:
        try:
            self._judge(owner_id, message)
        finally:
            self._in_line.discard(message.id)

    def _judge(self, owner_id: str, message: Message) -> None:
        """Save whether this message needs a nudge, so Kevin reads it once."""
        try:
            thread = self._conversation(owner_id, message)
            if thread is None:
                return      # answered, or deleted, while it waited in line
            follow_up = FollowUp(is_wanted=False)
            if self._may_need_answer(owner_id, thread):
                follow_up = self.kevin.follow_up(owner_id, thread)
            self.store.save_follow_up(owner_id, message.id, follow_up)
        except KevinRefused:
            self.store.save_follow_up(owner_id, message.id, FollowUp(is_wanted=False))
            return
        except (KevinBusy, NotFound):
            return          # the next look tries again, if the mail is still there
        log("nudge_judged", message=hid(message.id), wanted=follow_up.is_wanted)
        if follow_up.is_wanted and self.events is not None:
            self.events.publish(Event("thread.updated", owner_id, message.account_id,
                                      message.thread_id))

    def _conversation(self, owner_id: str, message: Message) -> Thread | None:
        """The thread without drafts and deleted mail, or None when the
        message is no longer its last word."""
        thread = self.store.thread(owner_id, message.thread_id)
        kept = []
        for each in thread.messages:
            labels = {label.lower() for label in each.labels}
            if not labels & _NOT_IN_CONVERSATION:
                kept.append(each)
        if not kept or kept[-1].id != message.id:
            return None
        return Thread(thread.id, thread.account_id, thread.subject, thread.labels, kept)

    def _may_need_answer(self, owner_id: str, thread: Thread) -> bool:
        """The checks that need no Kevin."""
        sent = thread.messages[-1]
        if not self._is_own(owner_id, sent) or not self._is_to_a_person(owner_id, sent):
            return False
        for message in thread.messages:
            if message.list_unsubscribe or self.store.mark(message.id).verdict in _BAD:
                return False
        return not self._was_nudged_before(owner_id, thread)

    def _is_own(self, owner_id: str, message: Message) -> bool:
        report = self.safety.check(owner_id, message)
        return not report.quarantined and is_really_mine(self.store, owner_id, message, report)

    def _is_to_a_person(self, owner_id: str, message: Message) -> bool:
        """At least one recipient is someone else, and not a robot."""
        own_addresses = {account.email.lower() for account in self.store.accounts(owner_id)}
        for recipient in message.to:
            address = recipient.email.lower()
            if address and address not in own_addresses and not _ROBOT.search(address):
                return True
        return False

    def _was_nudged_before(self, owner_id: str, thread: Thread) -> bool:
        """One nudge for each silence: a follow-up that gets no answer either
        does not bring a second one."""
        for message in reversed(thread.messages[:-1]):
            if not self._is_own(owner_id, message):
                return False
            earlier = self.store.follow_up(owner_id, message.id)
            if earlier is not None and earlier.is_wanted:
                return True
        return False
