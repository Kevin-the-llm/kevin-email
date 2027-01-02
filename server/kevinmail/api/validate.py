"""validate.py -- checks on what the app sends, matching openapi.yaml.

Hand-written rather than read from the YAML so the image stays stdlib only.
test_api_contract.py sends the spec's own examples and edge cases through
these to keep them honest. Every refusal is a Bad with words safe to show.
"""
from __future__ import annotations

import datetime as dt
import re

from ..models import (
    PHISHING_LEVELS, SPAM_LEVELS, TEXT_STYLES, UNDO_SEND_CHOICES, Address, CalendarPart, Outgoing,
    ProviderKind, Quote, Settings, TextFormat,
)


class Bad(ValueError):
    """400 with this message."""


def obj(body) -> dict:
    if not isinstance(body, dict):
        raise Bad("send a JSON object")
    return body


def string(body: dict, name: str, required: bool = True, max_len: int = 1000,
           allowed: tuple | None = None) -> str | None:
    v = body.get(name)
    if v is None:
        if required:
            raise Bad("%s is required" % name)
        return None
    if not isinstance(v, str):
        raise Bad("%s must be text" % name)
    if len(v) > max_len:
        raise Bad("%s is too long" % name)
    if allowed is not None and v not in allowed:
        raise Bad("%s must be one of %s" % (name, ", ".join(allowed)))
    return v


def integer(body: dict, name: str, default: int, lo: int, hi: int) -> int:
    v = body.get(name, default)
    if v is None:
        return default
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise Bad("%s must be a whole number from %d to %d" % (name, lo, hi))
    return v


def boolean(body: dict, name: str) -> bool:
    v = body.get(name)
    if not isinstance(v, bool):
        raise Bad("%s must be true or false" % name)
    return v


_EMAIL = re.compile(r"^[^\s@<>,;\"]+@[^\s@<>,;\"]+$")
_HOST = re.compile(r"^[A-Za-z0-9.\-]{1,253}$")


def email(v, name: str) -> str:
    if not isinstance(v, str) or len(v) > 320 or not _EMAIL.fullmatch(v):
        raise Bad("%s is not an email address" % name)
    return v


def addresses(body: dict, name: str, required: bool = False, max_items: int = 100) -> list[Address]:
    v = body.get(name)
    if v is None:
        if required:
            raise Bad("%s is required" % name)
        return []
    if not isinstance(v, list) or len(v) > max_items:
        raise Bad("%s must be a list of up to %d addresses" % (name, max_items))
    out = []
    for item in v:
        if not isinstance(item, dict):
            raise Bad("each address in %s needs an email" % name)
        nm = item.get("name", "")
        if not isinstance(nm, str) or len(nm) > 200 or "\n" in nm or "\r" in nm:
            raise Bad("a name in %s is not valid" % name)
        out.append(Address(email(item.get("email"), name), nm))
    if required and not out:
        raise Bad("%s needs at least one address" % name)
    return out


def host(v, name: str) -> str:
    if not isinstance(v, str) or not _HOST.fullmatch(v):
        raise Bad("%s is not a host name" % name)
    return v


def date(v: str | None, name: str) -> dt.date | None:
    if v is None:
        return None
    try:
        return dt.date.fromisoformat(v)
    except ValueError:
        raise Bad("%s must be a date like 2026-12-05" % name) from None


ACCOUNT_KINDS = tuple(k.value for k in ProviderKind)
GMAIL = {"imap_host": "imap.gmail.com", "imap_port": 993,
         "smtp_host": "smtp.gmail.com", "smtp_port": 465}


def account_create(body) -> dict:
    """AccountCreate, with Gmail's servers filled in."""
    b = obj(body)
    kind = string(b, "kind", allowed=ACCOUNT_KINDS)
    if kind == ProviderKind.PROTON_BRIDGE.value:
        raise Bad("Proton Mail isn't supported yet")
    out = {"kind": ProviderKind(kind),
           "email": email(b.get("email"), "email"),
           "display_name": string(b, "display_name", max_len=100),
           "username": string(b, "username", max_len=320),
           "password": string(b, "password", max_len=1000)}
    if not out["password"]:
        raise Bad("password is required")
    if kind == ProviderKind.GMAIL.value:
        out.update(GMAIL)
        return out
    # Mail over TLS only, and only mail ports, so this can't be used to probe
    # other services: IMAP on 993, SMTP on 465 (TLS) or 587 (STARTTLS).
    out["imap_host"] = host(b.get("imap_host"), "imap_host")
    out["imap_port"] = integer(b, "imap_port", 993, 1, 65535)
    out["smtp_host"] = host(b.get("smtp_host"), "smtp_host")
    out["smtp_port"] = integer(b, "smtp_port", 465, 1, 65535)
    if out["imap_port"] != 993:
        raise Bad("imap_port must be 993 (IMAP over TLS)")
    if out["smtp_port"] not in (465, 587):
        raise Bad("smtp_port must be 465 or 587")
    return out


def google_code(body) -> dict:
    """GoogleSignInCode."""
    b = obj(body)
    code = string(b, "code", max_len=2000)
    if not code:
        raise Bad("code is required")
    return {"code": code, "display_name": string(b, "display_name", required=False, max_len=100)}


MAX_BODY_TEXT = 1_000_000


def idempotency_key(header: str | None) -> str | None:
    """The key an app gives a send, so a second try does not send twice."""
    if header is None:
        return None
    if not 1 <= len(header) <= 100:
        raise Bad("Idempotency-Key must have 1 to 100 characters")
    return header


def outgoing(body, is_draft: bool = False) -> Outgoing:
    """A message to send, or a draft, which may not have a recipient yet."""
    b = obj(body)
    uploads = b.get("uploads") or []
    if not isinstance(uploads, list) or len(uploads) > 50 or \
            not all(isinstance(u, str) and len(u) <= 100 for u in uploads):
        raise Bad("uploads must be a list of upload ids")
    subject = string(b, "subject", max_len=1000)
    if "\n" in subject or "\r" in subject:
        raise Bad("subject must be one line")
    to, cc, bcc = addresses(b, "to"), addresses(b, "cc"), addresses(b, "bcc")
    if not is_draft and not (to or cc or bcc):
        raise Bad("to, cc or bcc needs at least one address")
    body_text = string(b, "body_text", max_len=MAX_BODY_TEXT)
    return Outgoing(
        account_id=string(b, "account_id", max_len=100),
        to=to,
        subject=subject,
        body_text=body_text,
        cc=cc, bcc=bcc,
        in_reply_to=string(b, "in_reply_to", required=False, max_len=200),
        forward_of=string(b, "forward_of", required=False, max_len=200),
        uploads=list(uploads),
        draft_id=string(b, "draft_id", required=False, max_len=200),
        calendar=calendar_part(b),
        formats=text_formats(b, len(body_text)),
        quote=quote(b, len(body_text)))


MAX_FORMATS = 1000


def text_formats(body: dict, text_length: int) -> list[TextFormat] | None:
    """The styled parts of body_text. None from an app that has no formatting."""
    items = body.get("formats")
    if items is None:
        return None
    if not isinstance(items, list) or len(items) > MAX_FORMATS:
        raise Bad("formats must be a list of up to %d parts" % MAX_FORMATS)
    formats = []
    for item in items:
        part = obj(item)
        start = integer(part, "start", 0, 0, text_length)
        end = integer(part, "end", start, start, text_length)
        formats.append(TextFormat(start, end, string(part, "style", allowed=TEXT_STYLES)))
    return formats


def quote(body: dict, text_length: int) -> Quote | None:
    """The message that is quoted, and where that starts in body_text."""
    if body.get("quote") is None:
        return None
    part = obj(body["quote"])
    return Quote(message_id=string(part, "message_id", max_len=200),
                 start=integer(part, "start", 0, 0, text_length))


def sender(body) -> dict:
    """The name and signature for the mail an account sends."""
    b = obj(body)
    name = string(b, "sender_name", max_len=100).strip()
    if not name.isprintable():
        raise Bad("sender_name must be one line")
    return {"sender_name": name, "signature": string(b, "signature", max_len=2000).strip()}


# Gmail keeps scheduled mail this long too, give or take. A typo in the year
# is more likely than a plan.
MAX_DAYS_AHEAD = 366


def send_at(body: dict, now: dt.datetime) -> dt.datetime | None:
    """When to send it, or None when the body names no time."""
    text = string(body, "send_at", required=False, max_len=40)
    if text is None:
        return None
    return _time_ahead(text, "send_at", now)


def snooze_until(body: dict, now: dt.datetime) -> dt.datetime:
    """When a snoozed thread comes back."""
    return _time_ahead(string(body, "until", max_len=40), "until", now)


def _time_ahead(text: str, name: str, now: dt.datetime) -> dt.datetime:
    """A moment in the year to come."""
    try:
        moment = dt.datetime.fromisoformat(text)
    except ValueError:
        raise Bad("%s must be a time like 2026-12-05T08:00:00Z" % name) from None
    if moment.tzinfo is None:
        raise Bad("%s needs a time zone, such as Z" % name)
    if moment <= now:
        raise Bad("That time has already passed.")
    if moment > now + dt.timedelta(days=MAX_DAYS_AHEAD):
        raise Bad("That is more than a year away.")
    return moment


CALENDAR_METHODS = ("REQUEST", "CANCEL", "REPLY")
MAX_ICS = 500_000


def calendar_part(body: dict) -> CalendarPart | None:
    """The invitation or answer that goes with a mail, if there is one."""
    if body.get("calendar") is None:
        return None
    part = obj(body["calendar"])
    return CalendarPart(method=string(part, "method", allowed=CALENDAR_METHODS),
                        ics=string(part, "ics", max_len=MAX_ICS))


INVITATION_ANSWERS = ("accepted", "tentative", "declined")


def invitation_answer(body) -> tuple[str, str | None]:
    """(answer, what the person wrote with it)"""
    b = obj(body)
    return (string(b, "answer", allowed=INVITATION_ANSWERS),
            string(b, "note", required=False, max_len=500))


_TIME = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


def settings(body, current: Settings) -> Settings:
    """New settings from a PUT body. current is what is saved now, for apps
    older than spam levels, which send only the spam_protection switch, and
    apps older than phishing levels, which send nothing about phishing."""
    b = obj(body)
    t = string(b, "briefing_time", max_len=5)
    if not _TIME.fullmatch(t):
        raise Bad("briefing_time must be like 08:00")
    return Settings(background_reading=boolean(b, "background_reading"),
                    spam_level=spam_level(b, current),
                    phishing_level=phishing_level(b, current),
                    briefing=boolean(b, "briefing"), briefing_time=t,
                    theme=string(b, "theme", allowed=("system", "light", "dark")),
                    nudges=nudges(b, current),
                    undo_send_s=undo_send_s(b, current),
                    swipe_left=swipe(b, "swipe_left", current.swipe_left),
                    swipe_right=swipe(b, "swipe_right", current.swipe_right),
                    keyboard_shortcuts=keyboard_shortcuts(b, current))


SWIPES = ("archive", "delete", "read_unread", "move", "snooze", "none")


def swipe(b: dict, name: str, saved: str) -> str:
    """What a swipe does. An app older than the choice keeps the saved one."""
    if name in b:
        return string(b, name, allowed=SWIPES)
    return saved


def keyboard_shortcuts(b: dict, current: Settings) -> bool:
    """The shortcuts switch. An app older than it keeps the saved one."""
    if "keyboard_shortcuts" in b:
        return boolean(b, "keyboard_shortcuts")
    return current.keyboard_shortcuts


def nudges(b: dict, current: Settings) -> bool:
    """The nudges switch. An app older than it keeps the saved one."""
    if "nudges" in b:
        return boolean(b, "nudges")
    return current.nudges


def undo_send_s(b: dict, current: Settings) -> int:
    """How long a sent message can be taken back. An app older than this
    setting keeps the saved one."""
    if "undo_send_s" not in b:
        return current.undo_send_s
    seconds = integer(b, "undo_send_s", current.undo_send_s, 0, 60)
    if seconds not in UNDO_SEND_CHOICES:
        raise Bad("undo_send_s must be 5, 10, 20 or 30")
    return seconds


def spam_level(b: dict, current: Settings) -> str:
    """spam_level when the app sends it. From an older app's switch: off is
    "off", and on keeps the saved level (or "normal" if that was off)."""
    if "spam_level" in b:
        return string(b, "spam_level", allowed=SPAM_LEVELS)
    if not boolean(b, "spam_protection"):
        return "off"
    if current.spam_level == "off":
        return "normal"
    return current.spam_level


def phishing_level(b: dict, current: Settings) -> str:
    """phishing_level when the app sends it. An older app keeps the saved one."""
    if "phishing_level" in b:
        return string(b, "phishing_level", allowed=PHISHING_LEVELS)
    return current.phishing_level


THREAD_ACTIONS = ("archive", "trash", "star", "unstar", "read", "unread",
                  "move", "add_label", "remove_label", "restore", "snooze", "mute", "unmute")
# Words with a meaning of their own in Gmail or here. As a label they would
# file mail as spam, or make a folder that looks like Gmail's own.
RESERVED_LABELS = ("inbox", "sent", "drafts", "trash", "spam", "starred", "important",
                   "all mail", "kevin/spam")
RESERVED_STARTS = ("\\", "[gmail]", "[google mail]")


def label_name(label: str) -> str:
    """A label that a person may put on mail, or take off."""
    name = label.strip()
    if not name or name.casefold() in RESERVED_LABELS or name.casefold().startswith(RESERVED_STARTS):
        raise Bad("That name can't be used for a label.")
    if "*" in name or "%" in name:
        raise Bad("A label can't have * or % in its name.")
    if "" in [part.strip() for part in name.split("/")]:
        raise Bad("A label needs a name on both sides of a /.")
    return name


def thread_action(body) -> tuple[str, str | None]:
    b = obj(body)
    action = string(b, "action", allowed=THREAD_ACTIONS)
    label = string(b, "label", required=action in ("move", "add_label", "remove_label"),
                   max_len=500)
    if action in ("add_label", "remove_label"):
        label = label_name(label)
    return action, label


WRITE_INSTRUCTIONS = ("write", "shorter", "friendlier", "more_formal")


def write_request(body) -> dict:
    b = obj(body)
    out = {"instruction": string(b, "instruction", allowed=WRITE_INSTRUCTIONS),
           "prompt": string(b, "prompt", required=False, max_len=2000),
           "draft": string(b, "draft", required=False, max_len=20000),
           "thread_id": string(b, "thread_id", required=False, max_len=200)}
    if out["instruction"] == "write" and not (out["prompt"] or out["draft"]):
        raise Bad("say what to write")
    if out["instruction"] != "write" and not out["draft"]:
        raise Bad("there is no draft to rewrite")
    return out


DEBUG_REASONS = ("manual", "crash")


def debug_report(body) -> dict:
    """A debug report from the app: its log lines and a few facts about it."""
    b = obj(body)
    lines = b.get("lines")
    if not isinstance(lines, list) or not lines:
        raise Bad("lines must be a list of text")
    if len(lines) > 2000:
        raise Bad("too many lines")
    for line in lines:
        if not isinstance(line, str) or len(line) > 1000:
            raise Bad("each line must be text of at most 1000 characters")
    return {"reason": string(b, "reason", allowed=DEBUG_REASONS),
            "app_version": string(b, "app_version", max_len=40),
            "platform": string(b, "platform", max_len=200),
            "note": string(b, "note", required=False, max_len=1000),
            "lines": lines}


VIEWS = ("for_you", "inbox", "archived", "all", "unread", "starred", "sent", "drafts",
         "kevin_spam", "trash", "snoozed", "folder")
VERDICTS = ("not_spam", "safe", "spam", "phishing")
