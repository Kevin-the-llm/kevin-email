"""hook.py -- what happens to each new message: the NewMessageHook.

The sync loop calls the hook after a message is stored. The hook only puts
a job in the GPU line (background, behind every tap) and returns, so sync
never waits on Kevin. The job:

  1. Safety rules (no AI), always, even with Kevin switched off: a
     phishing mark by the rules alone needs no model.
  2. Settings: background reading off -> rules only, verdict "none", no
     triage. The spam and phishing levels pick Kevin's prompt. Spam level
     off -> nothing is marked or moved as spam. Phishing level off ->
     nothing is marked phishing, not even by the rules.
  3. Kevin's verdict (screen). Skipped for the person's own mail, and for a
     known sender whose domain vouched for it (DMARC pass) with no signal.
  4. The spam rule: SPAM moves the thread to Kevin/Spam through Mailbox.
     The one automatic move; never a delete; "Not spam" undoes it.
     PHISHING stays where it is; the app shows it with links and pictures
     off. Kevin himself never moves anything: this code does, on his word.
  5. Mail that Kevin read and found good goes on the list for his memory
     (memory/feed.py). With background reading off nothing does.
     A calendar file in mail that is not marked spam or phishing goes on the
     list for Kevin Calendar (invitations/feed.py).
  6. Triage (needs you / can wait) for mail that is not marked spam or
     phishing, when background reading is on.

Each step's result is stored and announced (mark.updated, thread.updated)
before the next runs. If Kevin is busy, the job tries again later (three
times in all); the mark stays "checking" until then.
"""
from __future__ import annotations

import threading
from typing import Callable

from ..interfaces import EventBus, KevinBusy, Mailbox, NewMessageHook, Safety, Store
from ..invitations.feed import InvitationFeed
from ..logjson import hid, log
from ..memory.feed import MemoryFeed
from ..models import (KEVIN_SPAM_LABEL, Event, KevinMark, Message, Priority, SafetyReport, Signal,
                      Triage, Verdict)
from ..safety import rules
from ..safety.check import rules_say_phishing
from .gpu import GpuQueue
from .meter import Meter, NullMeter
from .service import is_quarantine_mark, quarantine_mark, rules_reason

TRIES = 3
RETRY_AFTER_S = 120


def _later(seconds: float, fn: Callable[[], None]) -> None:
    t = threading.Timer(seconds, fn)
    t.daemon = True
    t.start()


SENT_LABELS = {"\\sent", "sent", "[gmail]/sent mail", "sent mail", "sent items"}
_FORGED = {Signal.DMARC_FAIL, Signal.SPF_FAIL, Signal.DKIM_FAIL}


def is_really_mine(store: Store, owner_id: str, message: Message, report: SafetyReport) -> bool:
    """The person sent it: From is one of their addresses AND it is in their
    Sent mail, or their provider says the domain vouched for it (DMARC pass)
    with no failing check. A From alone proves nothing."""
    sender = (message.from_.email or "").lower()
    if not sender or not any(a.email.lower() == sender for a in store.accounts(owner_id)):
        return False
    if set(report.signals) & _FORGED:
        return False
    if any(l.lower() in SENT_LABELS for l in message.labels):
        return True
    return rules.auth_passed(message.auth_results)


def spam_allowed_by_level(spam_level: str, mark: KevinMark) -> KevinMark:
    """Kevin's mark, with a SPAM verdict the person's spam level does not
    allow turned into OK. Off allows none; relaxed only from a first-time
    sender. Phishing marks are for phishing_allowed_by_level."""
    if mark.verdict != Verdict.SPAM:
        return mark
    if spam_level == "off":
        return KevinMark(Verdict.OK, "", list(mark.signals))
    if spam_level == "relaxed" and Signal.FIRST_TIME_SENDER not in mark.signals:
        return KevinMark(Verdict.OK, "", list(mark.signals))
    return mark


def phishing_allowed_by_level(phishing_level: str, mark: KevinMark) -> KevinMark:
    """Kevin's mark, with a PHISHING verdict the person's phishing level does
    not allow turned into NONE. Off allows none; relaxed only when a rule
    check found something too. NONE and not OK: the app must not say that
    mail Kevin doubts "looks OK"."""
    if mark.verdict != Verdict.PHISHING:
        return mark
    if phishing_level == "off" or (phishing_level == "relaxed" and not mark.signals):
        # The reason of held mail stays: it keeps Kevin from reading it later.
        reason = mark.reason if is_quarantine_mark(mark) else ""
        return KevinMark(Verdict.NONE, reason, list(mark.signals))
    return mark


class NewMail:
    """Build once in main.py; pass `.hook` to the sync loop."""

    def __init__(self, store: Store, safety: Safety, kevin, mailbox: Mailbox,
                 gpu: GpuQueue, events: EventBus | None = None, meter: Meter | None = None,
                 later: Callable[[float, Callable[[], None]], None] = _later,
                 memory: MemoryFeed | None = None,
                 invitations: InvitationFeed | None = None):
        self.store, self.safety, self.kevin, self.mailbox = store, safety, kevin, mailbox
        self.gpu, self.events = gpu, events
        self.meter = meter or NullMeter()
        self.later = later
        self.memory = memory
        self.invitations = invitations

    @property
    def hook(self) -> NewMessageHook:
        return self.on_new_message

    def on_new_message(self, owner_id: str, message: Message) -> None:
        self._queue(owner_id, message, 1)

    def _queue(self, owner_id, message, attempt):
        ok = self.gpu.submit(lambda: self.process(owner_id, message, attempt), feature="screen")
        if not ok:
            log("new_mail_dropped", message=hid(message.id))

    # ---- the job -----------------------------------------------------------------

    def process(self, owner_id: str, message: Message, attempt: int = 1) -> KevinMark:
        try:
            mark = self._process(owner_id, message)
        except KevinBusy:
            if attempt < TRIES:
                self.later(RETRY_AFTER_S * attempt, lambda: self._queue(owner_id, message, attempt + 1))
            else:
                log("new_mail_gave_up", message=hid(message.id), tries=attempt)
            return self.store.mark(message.id)
        if self.invitations is not None:
            self.invitations.checked(owner_id, message, mark.verdict)
        return mark

    def _process(self, owner_id: str, message: Message) -> KevinMark:
        settings = self.store.settings(owner_id)
        # The rules run first, always: "From: you" is the easiest thing to
        # forge, so it never skips a check by itself (is_really_mine).
        report = self.safety.check(owner_id, message)
        rule_phish = report.quarantined or rules_say_phishing(report.signals)
        if not rule_phish and is_really_mine(self.store, owner_id, message, report):
            mark = KevinMark(Verdict.OK)
            self._set_mark(owner_id, message, mark)
            if settings.background_reading:
                self._remember(owner_id, message, KevinMark(Verdict.OK, "", list(report.signals)))
                self._set_triage(owner_id, message, Triage(Priority.CAN_WAIT, "You wrote last"))
            return mark

        if not settings.background_reading:
            if rule_phish:
                mark = phishing_allowed_by_level(settings.phishing_level, self.kevin_free_phishing(report))
            else:
                mark = KevinMark(Verdict.NONE, "", list(report.signals))
            self._set_mark(owner_id, message, mark)
            if settings.background_reading and not rule_phish:
                self._triage(owner_id, message)
            return mark

        if self._vouched(owner_id, message, report):
            mark = KevinMark(Verdict.OK, "", list(report.signals))
        else:
            mark = self.kevin.screen(owner_id, message, report, settings.spam_level,
                                     settings.phishing_level)
        # Kevin's own verdict counts here: spam or phishing that the levels
        # let through to the person is still nothing to remember.
        self._remember(owner_id, message, mark)
        mark = spam_allowed_by_level(settings.spam_level, mark)
        mark = phishing_allowed_by_level(settings.phishing_level, mark)
        self._set_mark(owner_id, message, mark)
        self.meter.inc("kevinmail_spam_verdict_total", verdict=mark.verdict.value)

        if mark.verdict == Verdict.SPAM:
            self._move_to_spam(owner_id, message, report)
        elif mark.verdict != Verdict.PHISHING:
            self._triage(owner_id, message)
        return mark

    # ---- steps -------------------------------------------------------------------

    def _remember(self, owner_id, message, mark):
        if self.memory is not None:
            self.memory.judged(owner_id, message.id, mark.verdict, mark.signals)

    @staticmethod
    def kevin_free_phishing(report) -> KevinMark:
        if report.quarantined:
            return quarantine_mark(report.signals)
        return KevinMark(Verdict.PHISHING, rules_reason(report.signals), list(report.signals))

    def _vouched(self, owner_id, message, report) -> bool:
        """A sender the person knows, really sending (DMARC pass), with no
        signal at all: Kevin need not read it for spam."""
        return (not report.signals and rules.auth_passed(message.auth_results)
                and self.store.is_known_sender(owner_id, message.from_.email))

    def _set_mark(self, owner_id, message, mark):
        self.store.set_mark(message.id, mark)
        self._publish(Event("mark.updated", owner_id, message.account_id, message.thread_id,
                            message.id, mark))

    def _set_triage(self, owner_id, message, triage):
        self.store.set_triage(message.thread_id, triage)
        self._publish(Event("thread.updated", owner_id, message.account_id, message.thread_id))

    def _triage(self, owner_id, message):
        thread = self.store.thread(owner_id, message.thread_id)
        self._set_triage(owner_id, message, self.kevin.triage(owner_id, thread))

    def _move_to_spam(self, owner_id, message, report):
        """Only a thread that is all this sender's moves. Anyone can reply
        into a real conversation (a Message-ID is often quoted), so one
        spam reply must not hide the person's thread: then the message
        keeps its spam mark and the thread stays."""
        # A forged From could make a real sender's thread look "all one
        # sender": with a failing check, only the message is marked.
        if set(report.signals) & _FORGED:
            log("spam_not_moved_forged", message=hid(message.id))
            return
        thread = self.store.thread(owner_id, message.thread_id)
        sender = (message.from_.email or "").lower()
        if any((m.from_.email or "").lower() != sender for m in thread.messages):
            log("spam_not_moved_shared_thread", message=hid(message.id), thread=hid(message.thread_id))
            return
        try:
            self.mailbox.apply(owner_id, message.thread_id, "move", label=KEVIN_SPAM_LABEL)
            log("spam_moved", message=hid(message.id), thread=hid(message.thread_id))
        except Exception as e:  # noqa: BLE001 -- the mark stays; the app still shows it as spam
            log("spam_move_failed", message=hid(message.id), error=type(e).__name__)
            return
        self._publish(Event("thread.updated", owner_id, message.account_id, message.thread_id))

    def _publish(self, event):
        if self.events is not None:
            self.events.publish(event)
