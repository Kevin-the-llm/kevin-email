"""finder.py -- the bookings of a thread.

The sender's own data comes first: it is exact and costs nothing. Only when
the newest mail has none, and reads like a booking, Kevin reads its words.
Spam, phishing and held mail are left out. So is what is cancelled or over.
"""
from __future__ import annotations

import datetime as dt
import email
import email.policy
import re
import threading
from typing import Callable

from ..interfaces import Kevin, Store
from ..kevin.service import KevinRefused, is_quarantine_mark
from ..models import Message, Thread, Verdict
from . import markup, reservations, words
from .booking import Booking

# Most threads with a booking are a confirmation and a few reminders.
NEWEST_MESSAGES = 10
MAX_KEPT_ANSWERS = 2000
_INVITATION = re.compile(r"^METHOD:(REQUEST|REPLY|CANCEL|COUNTER)\s*$", re.I | re.M)
_OWN_LABELS = {"sent", "drafts", "\\sent", "\\draft"}


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class BookingFinder:
    def __init__(self, store: Store, kevin: Kevin, home_zone: str,
                 clock: Callable[[], dt.datetime] = utcnow):
        self.store = store
        self.kevin = kevin
        self.home_zone = home_zone
        self.clock = clock
        # What Kevin found, by message id. A message never changes.
        self._kevins_answers: dict[str, list[Booking]] = {}
        self._lock = threading.Lock()

    def find(self, owner_id: str, thread: Thread) -> list[Booking]:
        """The thread's bookings, the earliest first. Raises KevinBusy when
        only Kevin could say and he can't now."""
        found: list[Booking] = []
        has_data = False
        newest_first = list(reversed(thread.messages[-NEWEST_MESSAGES:]))
        readable = [message for message in newest_first if self._is_readable(message)]
        # A newer mail about the same booking replaces what an older one said.
        settled: set[tuple[str, str]] = set()
        for message in readable:
            said = self._reservations_in(owner_id, message)
            has_data = has_data or bool(said)
            found += self._new_bookings(said, settled)
        if readable and not has_data:
            found = self._ask_kevin(owner_id, readable[0])
        now = self.clock()
        coming = [booking for booking in found if not booking.is_over(now)]
        return sorted(coming, key=lambda booking: booking.start.isoformat())

    def _is_readable(self, message: Message) -> bool:
        mark = self.store.mark(message.id)
        if mark.verdict in (Verdict.SPAM, Verdict.PHISHING) or is_quarantine_mark(mark):
            return False
        return not any(label.lower() in _OWN_LABELS for label in message.labels)

    def _reservations_in(self, owner_id: str, message: Message) -> list[dict]:
        found = []
        for html_text in _html_parts(self.store.raw_message(owner_id, message.id)):
            found += markup.find_reservations(html_text)
        return found

    def _new_bookings(self, said: list[dict], settled: set) -> list[Booking]:
        """The bookings in one message, without those that a newer message
        settled. Two travellers on one flight are one booking."""
        bookings: dict[tuple, Booking] = {}
        names = set()
        for reservation in said:
            booking = reservations.booking_of(reservation, self.home_zone)
            if booking is None:
                continue
            name = (booking.title, booking.number)
            names.add(name)
            if name not in settled and not reservations.is_cancelled(reservation):
                bookings.setdefault((booking.title, booking.start), booking)
        settled |= names
        return list(bookings.values())

    def _ask_kevin(self, owner_id: str, message: Message) -> list[Booking]:
        age = self.clock() - message.date
        if age.days > words.MAX_DAYS_AHEAD:
            return []
        if not words.looks_like_booking(message.subject, message.body_text):
            return []
        # An invitation has a card of its own.
        if has_invitation(self.store.raw_message(owner_id, message.id)):
            return []
        with self._lock:
            kept = self._kevins_answers.get(message.id)
        if kept is not None:
            return kept
        try:
            found = self.kevin.find_bookings(owner_id, message, self.home_zone)
        except KevinRefused:
            # He would stumble over the same mail each time the thread opens.
            found = []
        with self._lock:
            if len(self._kevins_answers) >= MAX_KEPT_ANSWERS:
                self._kevins_answers.clear()
            self._kevins_answers[message.id] = found
        return found


def _parts_of(rfc822: bytes, content_type: str) -> list[str]:
    """The text of each part of this type. Broken mail has none."""
    texts = []
    try:
        mail = email.message_from_bytes(rfc822, policy=email.policy.default)
        for mail_part in mail.walk():
            if mail_part.get_content_type() == content_type:
                texts.append(_text_of(mail_part))
    except Exception:  # noqa: BLE001 -- hostile structure
        return texts
    return texts


def _text_of(mail_part) -> str:
    payload = mail_part.get_payload(decode=True) or b""
    try:
        return payload.decode(mail_part.get_content_charset() or "utf-8", "replace")
    except LookupError:
        return payload.decode("utf-8", "replace")


def _html_parts(rfc822: bytes) -> list[str]:
    return _parts_of(rfc822, "text/html")


def has_invitation(rfc822: bytes) -> bool:
    """Whether the mail invites someone, answers that or calls it off."""
    return any(_INVITATION.search(text) for text in _parts_of(rfc822, "text/calendar"))
