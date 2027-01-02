"""devparts.py -- a Mailbox stand-in that only changes the store.

fakes.py has no Mailbox fake yet, so the API's tests and main.py's
KEVINMAIL_FAKES mode use this. It goes away once the Mailbox lands (or
moves into fakes.py through a contract PR). Never used in production:
main.py refuses to start with fakes unless KEVINMAIL_FAKES=1.
"""
from __future__ import annotations

import datetime as dt
import secrets

from .. import interfaces as i
from ..models import Address, Message, Outgoing, RawMessage
from ..sync.compose import build
from ..sync.parser import MailParser


def _outgoing_from(account_id: str, rfc822: bytes) -> Outgoing:
    """What the person wrote, read back from the finished message."""
    written = MailParser().parse(RawMessage(account_id, "", 0, rfc822), "", "")
    return Outgoing(account_id, to=written.to, cc=written.cc, bcc=written.bcc,
                    subject=written.subject, body_text=written.body_text)


class StoreOnlyMailbox:
    def __init__(self, store: i.Store, refuse_password: str | None = None):
        self.store = store
        self.refuse_password = refuse_password
        self.sent: list = []
        self.drafts: dict[str, tuple[str, object]] = {}

    def apply(self, owner_id, thread_id, action, label=None):
        t = self.store.thread(owner_id, thread_id)
        for m in t.messages:
            labels = list(m.labels)
            if action in ("read", "unread"):
                self.store.set_flags(m.account_id, m.id, seen=action == "read")
            elif action in ("star", "unstar"):
                self.store.set_flags(m.account_id, m.id, starred=action == "star")
            elif action == "archive":
                self.store.set_flags(m.account_id, m.id, labels=[x for x in labels if x != "INBOX"])
            elif action == "trash":
                self.store.set_flags(m.account_id, m.id, labels=["TRASH"])
            elif action == "restore":
                self.store.set_flags(m.account_id, m.id, labels=["INBOX"])
            elif action == "move":
                self.store.set_flags(m.account_id, m.id, labels=[label])
            elif action == "add_label" and label not in labels:
                self.store.set_flags(m.account_id, m.id, labels=labels + [label])
            elif action == "remove_label":
                self.store.set_flags(m.account_id, m.id, labels=[x for x in labels if x != label])
        summary = getattr(self.store, "_summary", None)    # FakeStore's
        if summary is not None:
            return summary(owner_id, thread_id)
        for view in ("all", "kevin_spam", "trash", "sent", "drafts", "starred"):
            cursor = None
            while True:
                page = self.store.threads(owner_id, view, cursor=cursor, limit=100)
                for s in page.items:
                    if s.id == thread_id:
                        return s
                if not page.next_cursor:
                    break
                cursor = page.next_cursor
        raise i.NotFound(thread_id)

    def move_message(self, owner_id, message_id, label):
        message = self.store.message(owner_id, message_id)
        self.store.set_flags(message.account_id, message_id, labels=[label])

    def send(self, owner_id, outgoing):
        account = self.store.account(owner_id, outgoing.account_id)
        mid = "m_" + secrets.token_hex(6)
        thread_id = None
        if outgoing.in_reply_to:
            thread_id = self.store.message(owner_id, outgoing.in_reply_to).thread_id
        thread_id = thread_id or "t_" + mid
        msg = Message(id=mid, thread_id=thread_id, account_id=account.id,
                      message_id_header="<%s@kevinmail.invalid>" % mid,
                      from_=Address(account.email), to=outgoing.to, cc=outgoing.cc,
                      date=dt.datetime.now(dt.timezone.utc), subject=outgoing.subject,
                      body_text=outgoing.body_text, seen=True, labels=["SENT"])
        self.store.upsert_message(RawMessage(account.id, "SENT", len(self.sent) + 1, b""), msg)
        self.sent.append(outgoing)
        if outgoing.draft_id and self.owns_draft(owner_id, outgoing.draft_id):
            del self.drafts[outgoing.draft_id]
        return mid, thread_id

    def compose(self, owner_id, outgoing):
        account = self.store.account(owner_id, outgoing.account_id)
        return build(account, owner_id, outgoing, self.store, draft=True).rfc822

    def send_composed(self, owner_id, account_id, rfc822):
        return self.send(owner_id, _outgoing_from(account_id, rfc822))

    def save_composed(self, owner_id, account_id, rfc822):
        draft_id = self.save_draft(owner_id, _outgoing_from(account_id, rfc822))
        return draft_id, "t_" + draft_id

    def owns_draft(self, owner_id, draft_id):
        return self.drafts.get(draft_id, (None,))[0] == owner_id

    def save_draft(self, owner_id, outgoing, draft_id=None):
        if draft_id is not None:
            if self.drafts.get(draft_id, (None,))[0] != owner_id:
                raise i.NotFound(draft_id)
        draft_id = draft_id or "d_" + secrets.token_hex(6)
        self.drafts[draft_id] = (owner_id, outgoing)
        return draft_id

    def delete_draft(self, owner_id, draft_id):
        if self.drafts.get(draft_id, (None,))[0] != owner_id:
            raise i.NotFound(draft_id)
        del self.drafts[draft_id]

    def test_login(self, account, password):
        if self.refuse_password is not None and password == self.refuse_password:
            raise i.LoginFailed("The mail server refused the password.")
