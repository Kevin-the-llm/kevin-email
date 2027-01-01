"""feed.py -- tells Kevin Calendar about invitations and answers in new mail.

Mail goes there only after its spam check. The calendar decides what it does with
it: an invitation from a stranger waits in the mail until the person answers it.

The store keeps a short list of message ids still to tell, so nothing is lost
while the calendar is down or this service restarts.
"""
from __future__ import annotations

import threading

from ..interfaces import NotFound, Store
from ..logjson import hid, log
from ..models import Message, Verdict
from . import CalendarDown, NotForCalendar
from .calendar import KevinCalendar
from .find import calendar_file, find_invitation

SECONDS_BETWEEN_SENDS = 30
_BAD = (Verdict.SPAM, Verdict.PHISHING)


class InvitationFeed:
    """Hands over calendar files, one after the other."""

    def __init__(self, store: Store, calendar: KevinCalendar, authserv_ids: frozenset[str]):
        self.store, self.calendar, self.authserv_ids = store, calendar, authserv_ids
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._run, name="invitation-feed", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        """Stop after the message it is busy with."""
        self._stopping.set()
        if self._thread.is_alive():
            self._thread.join()

    def checked(self, owner_id: str, message: Message, verdict: Verdict) -> None:
        """A new message passed its spam check, or didn't."""
        if verdict not in _BAD and calendar_file(message) is not None:
            self.store.queue_for_calendar(owner_id, message.id)

    def _run(self) -> None:
        while not self._stopping.wait(SECONDS_BETWEEN_SENDS):
            self.send_waiting()

    def send_waiting(self) -> None:
        """Tell the calendar all that is on the list. What fails stays on it."""
        for owner_id, message_id in self.store.calendar_queue():
            if self._stopping.is_set():
                return
            try:
                self._send(owner_id, message_id)
            except CalendarDown as problem:
                log("calendar_not_told", problem=str(problem))
                return
            except (NotForCalendar, NotFound):
                # Any .ics file comes here, and the person may delete the mail first.
                log("calendar_skipped", message=hid(message_id))
            except Exception as error:  # noqa: BLE001 -- one bad message must not hold up the rest
                log("calendar_tell_failed", message=hid(message_id), error=type(error).__name__)
            self.store.leave_calendar_queue(message_id)

    def _send(self, owner_id: str, message_id: str) -> None:
        message = self.store.message(owner_id, message_id)
        mail = find_invitation(self.store, owner_id, message, self.authserv_ids)
        if mail is None:
            return
        did = self.calendar.receive(owner_id, mail)
        log("calendar_told", message=hid(message_id), did=did)
