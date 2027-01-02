"""outbox.py -- mail that the home server sends later.

Every message the app sends waits here for the few seconds in which the
person can take it back, and a scheduled one waits for its time. So it goes
out even when the app is closed or the phone is off. Taking it back puts it in
Drafts.

Nothing is sent twice: a message whose sending broke off half way is "unclear"
and is never tried again on its own. One that the mail server did not take is
tried a few more times, and then waits for the person.
"""
from __future__ import annotations

import dataclasses as dc
import datetime as dt
import hashlib
import secrets
import threading
from typing import Callable

from .interfaces import (
    EventBus, LoginFailed, Mailbox, MaybeSent, NotFound, ProviderError, Refused, Store,
)
from .logjson import hid, log
from .models import Event, Outgoing, OutboxMail, OutboxState
from .providers.smtp import MAX_BYTES

# The app's Undo button ends a little before the message goes out, so that a
# tap in the last moment still arrives in time.
SECONDS_TO_SPARE = 2
SECONDS_BETWEEN_TRIES = (60, 300, 900, 3600)
LONGEST_WAIT_S = 60
SNIPPET_LENGTH = 140

STOPPED_HALF_WAY = "The home server stopped while sending this. Look in Sent before you send it again."
NOT_IN_DRAFTS = "You took this back, but it could not be put in Drafts."


class TooLate(Exception):
    """It was sent, or is on its way out, so it can't be changed."""


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class Outbox:
    """Keeps mail until its time, sends it, and gives it back."""

    def __init__(self, store: Store, mailbox: Mailbox, events: EventBus | None = None,
                 clock: Callable[[], dt.datetime] = _utc_now):
        self.store, self.mailbox, self.events, self.clock = store, mailbox, events, clock
        self._is_stopping = False
        self._changed = threading.Condition()
        self._thread = threading.Thread(target=self._run, name="outbox", daemon=True)

    def start(self) -> None:
        self._settle_interrupted()
        self._thread.start()

    def stop(self) -> None:
        """Stop after the message it is busy with."""
        with self._changed:
            self._is_stopping = True
            self._changed.notify_all()
        if self._thread.is_alive():
            self._thread.join()

    def add(self, owner_id: str, outgoing: Outgoing, send_at: dt.datetime | None = None,
            key: str | None = None) -> OutboxMail:
        """Keep a message until send_at, or for as long as it can be taken
        back. The same key twice adds it once."""
        mail_id = _id_for(owner_id, key)
        rfc822 = self.mailbox.compose(owner_id, outgoing)
        if len(rfc822) > MAX_BYTES:
            raise Refused("The message is over 25 MB.")
        mail = OutboxMail(
            id=mail_id, owner_id=owner_id, account_id=outgoing.account_id,
            send_at=send_at or self._after_undo(owner_id), is_scheduled=send_at is not None,
            to=outgoing.to, subject=outgoing.subject, draft_id=outgoing.draft_id,
            snippet=" ".join(outgoing.body_text.split())[:SNIPPET_LENGTH])
        if not self.store.add_to_outbox(mail, rfc822):
            return self.store.outbox_mail(owner_id, mail_id)
        log("outbox_added", mail=hid(mail.id), scheduled=mail.is_scheduled)
        mail = self._remove_draft(mail)
        self._wake(mail)
        return mail

    def added_before(self, owner_id: str, key: str) -> OutboxMail | None:
        """What an earlier add() with this key kept, or None."""
        try:
            return self.store.outbox_mail(owner_id, _id_for(owner_id, key))
        except NotFound:
            return None

    def cancel(self, owner_id: str, mail_id: str) -> tuple[str, str]:
        """Put it back in Drafts -> (draft id, thread id). It is not sent, also
        when Drafts can't be reached: then it stays here as failed."""
        mail = self._claim(owner_id, mail_id, OutboxState.CANCELLING)
        try:
            rfc822 = self.store.outbox_content(owner_id, mail_id)
            draft_id, thread_id = self.mailbox.save_composed(owner_id, mail.account_id, rfc822)
        except Exception:
            self._finish(mail, OutboxState.FAILED, NOT_IN_DRAFTS)
            raise
        self._finish(mail, OutboxState.CANCELLED)
        return draft_id, thread_id

    def reschedule(self, owner_id: str, mail_id: str, send_at: dt.datetime | None) -> OutboxMail:
        """Send it at another time, or now when send_at is None."""
        mail = self.store.outbox_mail(owner_id, mail_id)
        changed = dc.replace(mail, state=OutboxState.WAITING, send_at=send_at or self.clock(),
                             tries=0, problem="")
        self._check_can_change(mail)
        if not self.store.change_outbox(changed, was=mail.state):
            raise TooLate()
        self._wake(changed)
        return changed

    def send_due(self) -> None:
        """Send everything whose time has come."""
        for mail in self.store.outbox_in_state(OutboxState.WAITING):
            if self._is_stopping or mail.send_at > self.clock():
                return
            self._send(mail)

    def _run(self) -> None:
        while not self._is_stopping:
            try:
                self.send_due()
            except Exception as error:  # noqa: BLE001 -- the next round tries again
                log("outbox_failed", error=type(error).__name__)
            self._wait_for_next()

    def _wait_for_next(self) -> None:
        with self._changed:
            if not self._is_stopping:
                self._changed.wait(self._seconds_to_next())

    def _seconds_to_next(self) -> float:
        waiting = self.store.outbox_in_state(OutboxState.WAITING)
        if not waiting:
            return LONGEST_WAIT_S
        seconds = (waiting[0].send_at - self.clock()).total_seconds()
        # At least a moment, so that an error that stays doesn't spin.
        return min(max(seconds, 0.2), LONGEST_WAIT_S)

    def _send(self, mail: OutboxMail) -> None:
        sending = dc.replace(mail, state=OutboxState.SENDING)
        if not self.store.change_outbox(sending, was=OutboxState.WAITING):
            return      # the person took it back just now
        try:
            rfc822 = self.store.outbox_content(mail.owner_id, mail.id)
            self.mailbox.send_composed(mail.owner_id, mail.account_id, rfc822)
        except MaybeSent as problem:
            self._finish(sending, OutboxState.UNCLEAR, str(problem))
        except (LoginFailed, Refused) as problem:
            self._finish(sending, OutboxState.FAILED, str(problem))
        except ProviderError as problem:
            self._try_later(sending, str(problem))
        except Exception as error:  # noqa: BLE001 -- the mailbox sends nothing before it raises these
            log("outbox_send_broke", mail=hid(mail.id), error=type(error).__name__)
            self._finish(sending, OutboxState.FAILED, "Something went wrong on the home server.")
        else:
            self._remove_draft(sending)
            self._finish(sending, OutboxState.SENT)

    def _try_later(self, mail: OutboxMail, problem: str) -> None:
        if mail.tries >= len(SECONDS_BETWEEN_TRIES):
            self._finish(mail, OutboxState.FAILED, problem)
            return
        wait = dt.timedelta(seconds=SECONDS_BETWEEN_TRIES[mail.tries])
        again = dc.replace(mail, tries=mail.tries + 1, send_at=self.clock() + wait)
        self._finish(again, OutboxState.WAITING, problem)

    def _finish(self, mail: OutboxMail, state: OutboxState, problem: str = "") -> None:
        """Leave the state that mail was claimed in."""
        self.store.change_outbox(dc.replace(mail, state=state, problem=problem), was=mail.state)
        log("outbox_" + state.value, mail=hid(mail.id), tries=mail.tries)
        self._tell(mail)

    def _claim(self, owner_id: str, mail_id: str, state: OutboxState) -> OutboxMail:
        mail = self.store.outbox_mail(owner_id, mail_id)
        self._check_can_change(mail)
        claimed = dc.replace(mail, state=state)
        if not self.store.change_outbox(claimed, was=mail.state):
            raise TooLate()
        return claimed

    @staticmethod
    def _check_can_change(mail: OutboxMail) -> None:
        if mail.state not in (OutboxState.WAITING, OutboxState.FAILED, OutboxState.UNCLEAR):
            raise TooLate()

    def _remove_draft(self, mail: OutboxMail) -> OutboxMail:
        """Take the draft it was written in out of Drafts. When that fails, it
        is tried once more after the message went out."""
        if mail.draft_id is None:
            return mail
        try:
            self.mailbox.delete_draft(mail.owner_id, mail.draft_id)
        except NotFound:
            pass
        except Exception as error:  # noqa: BLE001 -- a draft left behind loses nothing
            log("outbox_draft_stays", mail=hid(mail.id), error=type(error).__name__)
            return mail
        without_draft = dc.replace(mail, draft_id=None)
        self.store.change_outbox(without_draft, was=mail.state)
        return without_draft

    def _settle_interrupted(self) -> None:
        """What the last run of the server was busy with when it stopped."""
        for mail in self.store.outbox_in_state(OutboxState.SENDING):
            self._finish(mail, OutboxState.UNCLEAR, STOPPED_HALF_WAY)
        for mail in self.store.outbox_in_state(OutboxState.CANCELLING):
            self._finish(mail, OutboxState.FAILED, NOT_IN_DRAFTS)

    def _after_undo(self, owner_id: str) -> dt.datetime:
        seconds = self.store.settings(owner_id).undo_send_s + SECONDS_TO_SPARE
        return self.clock() + dt.timedelta(seconds=seconds)

    def _wake(self, mail: OutboxMail) -> None:
        with self._changed:
            self._changed.notify_all()
        self._tell(mail)

    def _tell(self, mail: OutboxMail) -> None:
        if self.events is not None:
            self.events.publish(Event("outbox.changed", mail.owner_id, account_id=mail.account_id))


def seconds_to_take_back(mail: OutboxMail, now: dt.datetime) -> int:
    """For how long the app may still offer Undo. Seconds rather than a time,
    because the phone's clock may be off."""
    if mail.state != OutboxState.WAITING:
        return 0
    return max(0, round((mail.send_at - now).total_seconds()) - SECONDS_TO_SPARE)


def _id_for(owner_id: str, key: str | None) -> str:
    """The same id for the same key, so a repeated call adds nothing."""
    if key is None:
        return "o_" + secrets.token_hex(16)
    digest = hashlib.sha256((owner_id + "\0" + key).encode())
    return "o_" + digest.hexdigest()[:32]
