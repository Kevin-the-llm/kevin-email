"""convert.py -- the service's dataclasses (models.py) as the API's JSON
(openapi.yaml). A plain mapping; tests check every output against the
OpenAPI schemas.
"""
from __future__ import annotations

import base64
import datetime as dt
import re

from ..bookings.booking import Booking
from ..models import (
    Account, Address, BlockedSender, Briefing, Event, Folder, KevinMark, KEVIN_SPAM_LABEL, Message, Nudge,
    OutboxMail, Settings, Subscription, TextFormat,
    Thread, ThreadSummary, Triage, Verdict,
)
from ..outbox import seconds_to_take_back
from ..safety.visible import visible_text
from ..sync import rich_text


def when(d: dt.datetime | None) -> str | None:
    if d is None:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def address(a: Address) -> dict:
    out = {"email": a.email}
    if a.name:
        out["name"] = a.name
    return out


def same_mailbox_key(address: str) -> str:
    """The same text for every way to write one mailbox. Gmail ignores dots
    in the name, and googlemail.com is gmail.com."""
    name, _, domain = address.lower().rpartition("@")
    if domain in ("gmail.com", "googlemail.com"):
        return name.replace(".", "") + "@gmail.com"
    return address.lower()


def account(a: Account, sender_name: str | None = None) -> dict:
    """sender_name is the one to show while none was chosen."""
    return {"id": a.id, "kind": _v(a.kind), "email": a.email,
            "display_name": a.display_name, "status": _v(a.status),
            "last_sync": when(a.last_sync), "provider_tls_group": a.provider_tls_group,
            "sender_name": a.sender_name or sender_name or "", "signature": a.signature}


def folder(f: Folder) -> dict:
    return {"id": f.id, "name": f.name, "role": f.role, "unread": f.unread}


def mark(m: KevinMark) -> dict:
    out = {"verdict": _v(m.verdict)}
    if m.reason:
        out["reason"] = m.reason
    if m.signals:
        out["signals"] = [_v(s) for s in m.signals]
    return out


def triage(t: Triage) -> dict:
    out = {"priority": _v(t.priority), "todo": t.todo}
    if t.why:
        out["why"] = t.why
    return out


def summary(s: ThreadSummary) -> dict:
    out = {"id": s.id, "account_id": s.account_id, "subject": s.subject,
           "participants": [address(a) for a in s.participants],
           "snippet": s.snippet, "last_date": when(s.last_date),
           "unread": s.unread, "starred": s.starred,
           "has_attachment": s.has_attachment, "message_count": s.message_count,
           "labels": list(s.labels), "kevin": mark(s.kevin)}
    if s.triage is not None:
        out["triage"] = triage(s.triage)
    if s.quick_action is not None:
        qa = {"kind": s.quick_action.kind, "label": s.quick_action.label}
        if s.quick_action.url:
            qa["url"] = s.quick_action.url
        out["quick_action"] = qa
    if s.recipients is not None:
        out["recipients"] = [address(a) for a in s.recipients]
    if s.snoozed_until is not None:
        out["snoozed_until"] = when(s.snoozed_until)
    out["muted"] = s.muted
    return out


DEFAULT_AUTHSERV = frozenset({"mx.google.com"})
_COMMENT = re.compile(r"\([^()]*\)")


def sender_verified(m: Message, authserv_ids: frozenset[str] = DEFAULT_AUTHSERV) -> bool:
    """DMARC passed for the From domain, as the receiving provider said.

    Only the first Authentication-Results header is read (the provider adds
    its own on top; anything below it may have come with the message), only
    when its authserv-id is one we trust, and only a dmarc=pass whose
    header.from is the From address's domain. A sender can write their own
    "dmarc=pass" into a header or a comment; none of that counts.
    """
    raw = (m.auth_results or "").replace("\r\n", "\n")
    first = raw.split("\n\n")[0].split("\nAuthentication-Results:")[0]
    first = _COMMENT.sub(" ", " ".join(first.split()))
    parts = [p.strip() for p in first.split(";")]
    head = parts[0].split()
    if len(parts) < 2 or not head or head[0].lower() not in authserv_ids:
        return False
    domain = m.from_.email.rsplit("@", 1)[-1].strip().lower()
    for res in parts[1:]:
        words = res.lower().split()
        if words[:1] == ["dmarc=pass"] and "header.from=" + domain in words:
            return True
    return False


def message(m: Message, km: KevinMark,
            authserv_ids: frozenset[str] = DEFAULT_AUTHSERV,
            show_images: bool = False, sender_blocked: bool = False) -> dict:
    # A phishing message is shown as text only: no HTML, so nothing to tap
    # by mistake. "It's safe" (verdict safe) brings the HTML back.
    html = None if km.verdict == Verdict.PHISHING else m.body_html
    out = {"id": m.id, "thread_id": m.thread_id, "account_id": m.account_id,
           "from": address(m.from_), "to": [address(a) for a in m.to],
           "cc": [address(a) for a in m.cc], "bcc": [address(a) for a in m.bcc],
           "date": when(m.date),
           "subject": m.subject, "body_text": m.body_text, "body_html": html,
           "remote_images": m.remote_images, "show_images": show_images,
           "links": [{"text": k.text, "href": k.href, "host": k.host,
                      "mismatch": k.mismatch} for k in m.links],
           "attachments": [{"id": a.id, "filename": a.filename,
                            "content_type": a.content_type, "size": a.size}
                           for a in m.attachments],
           "seen": m.seen, "starred": m.starred, "labels": list(m.labels),
           "kevin": mark(km),
           "sender_verified": sender_verified(m, authserv_ids),
           "sender_blocked": sender_blocked}
    if m.reply_to is not None:
        out["reply_to"] = address(m.reply_to)
    if "drafts" in m.labels and html is not None:
        out["draft"] = draft_text(m)
    return out


def draft_text(m: Message) -> dict:
    """DraftText as in openapi.yaml: what Compose goes on with."""
    own_html, quote_html = rich_text.split_quote(m.body_html)
    text, formats = rich_text.from_html(own_html)
    out = {"body_text": text, "formats": [text_format(f) for f in formats]}
    if quote_html is not None:
        out["quoted_text"] = _quoted_text(m.body_text, quote_html)
    return out


def _quoted_text(body_text: str, quote_html: str) -> str:
    """The quoted part of a draft's text. The plain text marks each quoted line
    with "> ", so it is used where the quote can be found in it."""
    shown, _ = visible_text(quote_html)
    if not shown:
        return ""
    # The first such line: a forwarded forward has the same heading again inside.
    heading = re.search("^" + re.escape(shown.split("\n")[0]), body_text, re.MULTILINE)
    return body_text[heading.start():] if heading else shown


def text_format(f: TextFormat) -> dict:
    return {"start": f.start, "end": f.end, "style": f.style}


def thread(t: Thread, marks: dict[str, KevinMark], kevin_summary: dict | None,
           authserv_ids: frozenset[str] = DEFAULT_AUTHSERV,
           show_images: dict[str, bool] | None = None, can_make_task: bool = False,
           snoozed_until: dt.datetime | None = None, muted: bool = False,
           from_blocked: frozenset[str] = frozenset()) -> dict:
    """show_images says, by message id, which messages load their remote
    pictures without asking. from_blocked has the ids of messages from a
    blocked sender."""
    show_images = show_images or {}
    messages = []
    for m in t.messages:
        km = marks.get(m.id, KevinMark())
        messages.append(message(m, km, authserv_ids, show_images.get(m.id, False),
                                m.id in from_blocked))
    out = {"id": t.id, "account_id": t.account_id, "subject": t.subject,
           "labels": list(t.labels), "messages": messages, "can_make_task": can_make_task}
    # Left out, not null, when there is none: openapi.yaml wraps it in allOf,
    # and OpenAPI 3.0 validators don't let null through allOf.
    if kevin_summary is not None:
        out["summary"] = kevin_summary
    if snoozed_until is not None:
        out["snoozed_until"] = when(snoozed_until)
    out["muted"] = muted
    return out


def booking(b: Booking) -> dict:
    """Booking as in openapi.yaml. Whole days end on the day after the last
    one there, as in Kevin Calendar."""
    end = b.end
    if b.all_day and end is not None:
        end += dt.timedelta(days=1)
    return {"title": b.title, "all_day": b.all_day, "start": _day_or_clock_time(b.start),
            "end": None if end is None else _day_or_clock_time(end),
            "time_zone": b.zone, "end_time_zone": b.end_zone,
            "location": b.location, "notes": b.notes, "by_kevin": b.by_kevin}


def _day_or_clock_time(moment: dt.date | dt.datetime) -> str:
    if isinstance(moment, dt.datetime):
        return moment.strftime("%Y-%m-%dT%H:%M")
    return moment.isoformat()


def images_may_always_show(m: Message, km: KevinMark,
                           authserv_ids: frozenset[str] = DEFAULT_AUTHSERV) -> bool:
    """May this message's pictures load without asking, if the person chose
    that for its sender? Only when the mail server proved the sender (a
    spoofed From can't use it) and nobody marked it spam or phishing."""
    if km.verdict in (Verdict.SPAM, Verdict.PHISHING):
        return False
    if KEVIN_SPAM_LABEL in m.labels:
        return False
    return sender_verified(m, authserv_ids)


def image(content_type: str, data: bytes) -> dict:
    return {"content_type": content_type, "data": base64.b64encode(data).decode("ascii")}


def briefing(b: Briefing) -> dict:
    return {"made_at": when(b.made_at), "text": b.text, "needs_you": b.needs_you,
            "can_wait": b.can_wait, "spam": b.spam}


def settings(s: Settings) -> dict:
    return {"background_reading": s.background_reading,
            "spam_level": s.spam_level,
            # For apps older than spam levels, which show one switch.
            "spam_protection": s.spam_level != "off",
            "phishing_level": s.phishing_level,
            "briefing": s.briefing,
            "briefing_time": s.briefing_time, "theme": s.theme,
            "nudges": s.nudges, "undo_send_s": s.undo_send_s,
            "swipe_left": s.swipe_left, "swipe_right": s.swipe_right,
            "keyboard_shortcuts": s.keyboard_shortcuts}


def outbox_mail(mail: OutboxMail, now: dt.datetime) -> dict:
    """OutboxMail as in openapi.yaml."""
    out = {"id": mail.id, "account_id": mail.account_id, "state": _v(mail.state),
           "send_at": when(mail.send_at), "scheduled": mail.is_scheduled,
           "to": [address(a) for a in mail.to], "subject": mail.subject,
           "snippet": mail.snippet, "seconds_left": seconds_to_take_back(mail, now)}
    if mail.problem:
        out["problem"] = mail.problem
    return out


def blocked_sender(b: BlockedSender) -> dict:
    return {"email": b.address, "blocked_at": when(b.blocked_at)}


def subscription(s: Subscription, is_blocked: bool) -> dict:
    """Subscription as in openapi.yaml."""
    out = {"account_id": s.account_id, "sender": address(s.sender),
           "recent_count": s.recent_count, "last_date": when(s.last_date),
           "blocked": is_blocked}
    if s.unsubscribed_at is not None:
        out["unsubscribed_at"] = when(s.unsubscribed_at)
    return out


def nudge(n: Nudge) -> dict:
    message = n.message
    return {"message_id": message.id, "thread_id": message.thread_id,
            "account_id": message.account_id, "subject": message.subject,
            "to": [address(a) for a in message.to], "sent_at": when(message.date),
            "why": n.follow_up.why, "text": n.follow_up.text}


def event(id_: int | str, at: dt.datetime, e: Event) -> dict:
    out = {"id": str(id_), "type": e.type, "at": when(at)}
    for name in ("account_id", "thread_id", "message_id"):
        v = getattr(e, name)
        if v is not None:
            out[name] = v
    if e.mark is not None:
        out["mark"] = mark(e.mark)
    if e.account_status is not None:
        out["account_status"] = _v(e.account_status)
    return out


def message_ref(m: Message) -> dict:
    """MessageRef as in openapi.yaml."""
    return {"message_id": m.id, "thread_id": m.thread_id, "subject": m.subject,
            "from": address(m.from_), "date": when(m.date)}


def search_hit(item, query: str = "", snippet=None) -> dict:
    """The store's search results as SearchHit. The store returns Message
    items; snippet(text, query) -> (snippet, [[start, end], ...]) makes
    the highlighted line when the store provides it."""
    if isinstance(item, dict):
        return item
    m: Message = item
    text, marks = m.body_text[:200], []
    if snippet is not None:
        text, marks = snippet(m.body_text, query)
    return {"ref": message_ref(m), "snippet": text,
            "highlights": [[int(a), int(b)] for a, b in marks]}


def _v(x):
    return getattr(x, "value", x)


def debug_report(report: dict) -> dict:
    """DebugReport as in openapi.yaml: the stored report without its owner,
    and with no nulls."""
    out = {}
    for key in ("id", "received_at", "reason", "app_version", "platform", "note",
                "lines", "analysis", "analysis_error"):
        if report.get(key) is not None:
            out[key] = report[key]
    return out
