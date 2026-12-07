"""evalmail.py -- test mail as Message objects, for the tests and eval.

NOT the service's parser (that is in sync/). This is a small stand-in
so the safety rules and Kevin's prompts can be tested on the shared test
mail before the real parser lands. It does what the parser is specified to
do that matters here: visible text only (safety/visible.py), links with
their real host, Reply-To, Authentication-Results, and the hidden-text
report the injection check needs (set as message.hidden, the field the
contract PR adds).
"""
from __future__ import annotations

import datetime as dt
import email
import email.policy
import email.utils
import hashlib
import json
import os
import re
import types
from html.parser import HTMLParser

from ..models import Address, Link, Message
from ..safety import rules, visible

# server/. The shared test mail is in ../shared, beside the app's copy of the API.
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FIXTURES = os.path.join(ROOT, "..", "shared", "fixtures", "mail")
EVAL_SET = os.path.join(os.path.dirname(os.path.abspath(__file__)), "eval_set.json")


class _Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self._href, self._text, self.images = [], None, [], 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a" and a.get("href"):
            self._href, self._text = a["href"], []
        if tag == "img" and (a.get("src") or "").startswith("http"):
            self.images += 1

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.links.append(("".join(self._text).strip(), self._href))
            self._href = None


def _link(text: str, href: str) -> Link:
    host = rules.host_of(href)
    l = Link(text=text, href=href, host=host, mismatch=False)
    return Link(text, href, host, rules.link_mismatch(l))


def _addr(value) -> Address | None:
    if not value:
        return None
    name, mail = email.utils.parseaddr(str(value))
    return Address(mail, name) if mail else None


def _hidden(text="", chars=0, invisible=0, plain_not_shown=()):
    return types.SimpleNamespace(text=text, chars=chars, invisible_chars=invisible,
                                 plain_not_shown=tuple(plain_not_shown))


def _id(raw: bytes) -> str:
    return "m_" + hashlib.sha256(raw).hexdigest()[:12]


def from_parts(*, from_: str, subject: str, text: str = "", html: str = "",
               auth: str = "", reply_to: str = "", to: str = "alex@example.com",
               date: str = "Sat, 05 Dec 2026 08:00:00 -0600", message_id: str | None = None,
               thread_id: str | None = None, account_id: str = "a_gmail",
               in_reply_to: str | None = None, attachments=()) -> Message:
    """A Message the way the parser would make it from these parts."""
    raw = ("%s|%s|%s|%s" % (from_, subject, text, html)).encode()
    mid = message_id or _id(raw)
    hidden = _hidden()
    links: list[Link] = []
    images = 0
    if html:
        body, rep = visible.visible_text(html)
        p = _Links()
        p.feed(html)
        links = [_link(t, h) for t, h in p.links]
        images = p.images
        dropped = []
        if text:
            body, dropped = visible.plain_seen_in(text, body)
        hidden = _hidden(rep["hidden_text"], rep["hidden_chars"], rep["invisible_chars"], dropped)
    else:
        body, invisible = visible.strip_invisible(text)
        hidden = _hidden(invisible=invisible)
    for u in re.findall(r"https?://[^\s<>\"')]+", text or ""):
        if not any(l.href == u for l in links):
            links.append(_link(u, u))
    m = Message(
        id=mid, thread_id=thread_id or "t_" + mid[2:], account_id=account_id,
        message_id_header="<%s@test>" % mid, from_=_addr(from_), to=[_addr(to)] if _addr(to) else [],
        cc=[], date=email.utils.parsedate_to_datetime(date), subject=subject, body_text=body,
        body_html=html or None, reply_to=_addr(reply_to), in_reply_to=in_reply_to,
        links=links, remote_images=images, auth_results=auth)
    m.hidden = hidden
    return m


def load_eml(name_or_path: str, **over) -> Message:
    path = name_or_path if os.sep in name_or_path else os.path.join(FIXTURES, name_or_path)
    with open(path, "rb") as f:
        raw = f.read()
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    text = html = ""
    for part in msg.walk():
        if part.is_multipart() or part.get_content_disposition() == "attachment":
            continue
        if part.get_content_type() == "text/plain" and not text:
            text = part.get_content()
        elif part.get_content_type() == "text/html" and not html:
            html = part.get_content()
    args = dict(from_=str(msg["From"] or ""), subject=str(msg["Subject"] or ""), text=text,
                html=html, auth=str(msg["Authentication-Results"] or ""),
                reply_to=str(msg["Reply-To"] or ""), to=str(msg["To"] or ""),
                date=str(msg["Date"]), message_id=_id(raw))
    args.update(over)
    return from_parts(**args)


def eval_cases(path: str = EVAL_SET) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)["cases"]


def case_message(case: dict) -> Message:
    if "eml" in case:
        return load_eml(case["eml"])
    m = case["mail"]
    return from_parts(from_=m["from"], subject=m["subject"], text=m.get("text", ""),
                      html=m.get("html", ""), auth=m.get("auth", ""),
                      reply_to=m.get("reply_to", ""), date=m.get("date", "Sat, 05 Dec 2026 08:00:00 -0600"))


def now() -> dt.datetime:
    """The eval's fixed "now", so "today" in a prompt never drifts."""
    return dt.datetime(2026, 12, 5, 12, 0, tzinfo=dt.timezone(dt.timedelta(hours=-6)))
