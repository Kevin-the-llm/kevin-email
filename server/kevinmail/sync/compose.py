"""compose.py -- an Outgoing (what the person wrote) to RFC 822 bytes.

Replies get In-Reply-To and References from the message answered, so every
mail client threads them. Forwards carry the original's attachments. Bcc goes
to the envelope only, never into the headers of mail that goes out. Mail from
an app with formatting has an HTML part beside the plain text.
"""
from __future__ import annotations

import dataclasses as dc
import email.policy
import email.utils
from email.message import EmailMessage
from typing import Callable

from ..interfaces import ProviderError, Store
from ..models import Account, Address, CalendarPart, Outgoing
from . import rich_text
from .parser import headers
from .quote import pictures_in, quoted_html

# (owner_id, upload_id) -> (filename, content_type, bytes). The API owns uploads.
UploadReader = Callable[[str, str], tuple[str, str, bytes]]


# What a mail with only Bcc says under To. Some servers refuse one without To.
NOBODY_NAMED = "undisclosed-recipients:;"


@dc.dataclass
class Composed:
    rfc822: bytes
    recipients: list[str]
    message_id_header: str | None
    in_reply_to: str | None
    references: list[str]


def _one_line(s: str) -> str:
    return " ".join((s or "").split())


def _fmt(addrs: list[Address]) -> str:
    return ", ".join(email.utils.formataddr((_one_line(a.name), a.email.strip())) for a in addrs)


def _check(addrs: list[Address]) -> None:
    for a in addrs:
        e = a.email.strip()
        if "@" not in e or any(c in e for c in "\r\n,<> "):
            raise ValueError("That address does not look right.")


def build(account: Account, owner_id: str, out: Outgoing, store: Store,
          uploads: UploadReader | None = None, draft: bool = False) -> Composed:
    _check(out.to + out.cc + out.bcc)
    msg = EmailMessage(policy=email.policy.SMTP)
    msg["From"] = _fmt([Address(account.email, account.sender_name or "")])
    if out.to:
        msg["To"] = _fmt(out.to)
    if out.cc:
        msg["Cc"] = _fmt(out.cc)
    if not draft and not (out.to or out.cc):
        msg["To"] = NOBODY_NAMED
    if draft and out.bcc:
        msg["Bcc"] = _fmt(out.bcc)       # a draft keeps Bcc so it can be edited
    msg["Subject"] = _one_line(out.subject)
    msg["Date"] = email.utils.formatdate(localtime=False, usegmt=True)
    domain = account.email.rpartition("@")[2] or None
    mid = email.utils.make_msgid(domain=domain)
    msg["Message-ID"] = mid
    in_reply_to, refs = None, []
    if out.in_reply_to:
        parent = store.message(owner_id, out.in_reply_to)
        if parent.message_id_header:
            in_reply_to = parent.message_id_header
            refs = [r for r in parent.references if r != in_reply_to][-20:] + [in_reply_to]
            msg["In-Reply-To"] = in_reply_to
            msg["References"] = " ".join(refs)
    msg.set_content(out.body_text or "", charset="utf-8")
    if out.calendar:
        _add_calendar(msg, out.calendar)
    shown_in_quote: set[str] = set()
    if out.formats is not None or out.quote is not None:
        shown_in_quote = _add_html(msg, owner_id, out, store)
    if out.forward_of:
        original = store.message(owner_id, out.forward_of)
        if "drafts" in original.labels:
            # The pictures of a quote that the person took out don't come along.
            shown_in_quote |= pictures_in(original)
        elif out.quote is None or out.quote.message_id != out.forward_of:
            shown_in_quote = set()
        for att in original.attachments:
            if att.id in shown_in_quote:
                continue
            name, ctype, data = store.attachment(owner_id, out.forward_of, att.id)
            _attach(msg, name, ctype, data)
    if out.uploads:
        if uploads is None:
            raise ProviderError("Attachments can't be sent yet.")
        for upload_id in out.uploads:
            _attach(msg, *uploads(owner_id, upload_id))
    rcpts = list(dict.fromkeys(a.email.strip() for a in out.to + out.cc + out.bcc))
    return Composed(msg.as_bytes(), rcpts, mid, in_reply_to, refs)


def _add_html(msg: EmailMessage, owner_id: str, out: Outgoing, store: Store) -> set[str]:
    """Add the HTML beside the plain text. Returns the ids of the attachments
    that the quoted message shows as pictures, which are in it now."""
    own_html = '<div dir="ltr">%s</div>' % rich_text.to_html(out.own_text, out.formats or [])
    if out.quote is None:
        msg.add_alternative(own_html, subtype="html")
        return set()
    quoted = quoted_html(owner_id, out, store)
    msg.add_alternative(own_html + "<br>" + quoted.html, subtype="html")
    html_part = msg.get_payload()[-1]
    for content_id, (ctype, data) in quoted.pictures.items():
        maintype, _, subtype = ctype.partition("/")
        html_part.add_related(data, maintype=maintype, subtype=subtype, cid="<%s>" % content_id,
                              disposition="inline")
    return quoted.shown_attachments


def ready_to_send(rfc822: bytes) -> Composed:
    """What build(draft=True) made, as it goes out now: dated now, and with
    Bcc taken out of the headers."""
    msg = email.message_from_bytes(rfc822, policy=email.policy.SMTP)
    recipients = []
    for name in ("To", "Cc", "Bcc"):
        if msg[name] is not None:
            recipients += [address.addr_spec for address in msg[name].addresses]
    del msg["Bcc"]
    if msg["To"] is None and msg["Cc"] is None:
        msg["To"] = NOBODY_NAMED
    msg.replace_header("Date", email.utils.formatdate(localtime=False, usegmt=True))
    message_id, in_reply_to, references = headers(rfc822)
    return Composed(msg.as_bytes(), list(dict.fromkeys(recipients)), message_id,
                    in_reply_to, references)


def as_written(rfc822: bytes) -> Composed:
    """What build(draft=True) made, unchanged, to go back in Drafts."""
    message_id, in_reply_to, references = headers(rfc822)
    return Composed(rfc822, [], message_id, in_reply_to, references)


def _add_calendar(msg: EmailMessage, part: CalendarPart) -> None:
    """Twice, as Google does: Outlook and Gmail draw their buttons from the part
    beside the text, and other calendars open the file."""
    content = part.ics.encode("utf-8")
    msg.add_alternative(content, maintype="text", subtype="calendar",
                        params={"method": part.method, "charset": "utf-8"})
    msg.add_attachment(content, maintype="application", subtype="ics", filename="invite.ics")


def _attach(msg: EmailMessage, filename: str, ctype: str, data: bytes) -> None:
    maintype, _, subtype = (ctype or "application/octet-stream").partition("/")
    msg.add_attachment(data, maintype=maintype, subtype=subtype or "octet-stream",
                       filename=_one_line(filename) or "attachment")
