"""quote.py -- the original message under a reply or a forward, as HTML.

It is made from the sanitized HTML, so no script, form or hidden text of the
original goes out again. The markup is Gmail's, so that other mail apps fold
the quoted text as they fold Gmail's own.
"""
from __future__ import annotations

import dataclasses as dc
import email.utils
import html
import re

from ..interfaces import NotFound, Store
from ..models import Message, Outgoing, Verdict
from . import rich_text
from .parser import QUOTE_CLASS

_BLOCKQUOTE = ('<blockquote class="%s" style="margin:0px 0px 0px 0.8ex;'
               'border-left:1px solid #cccccc;padding-left:1ex">%%s</blockquote>' % QUOTE_CLASS)
# The sanitizer writes every tag itself and escapes ">" in attributes, so this
# finds whole tags.
_IMG_TAG = re.compile(r"<img\b[^>]*>")
_INLINE_SOURCE = re.compile(r' src="cid:([^"]*)"')


@dc.dataclass
class QuotedHtml:
    html: str
    pictures: dict[str, tuple[str, bytes]] = dc.field(default_factory=dict)  # by content id
    shown_attachments: set[str] = dc.field(default_factory=set)


def quoted_html(owner_id: str, out: Outgoing, store: Store) -> QuotedHtml:
    """The message that out.quote names, with its pictures."""
    source = store.message(owner_id, out.quote.message_id)
    quoted = QuotedHtml(_markup(out, source, store))
    quoted.html = _IMG_TAG.sub(
        lambda tag: _img_to_send(tag.group(), owner_id, source, store, quoted), quoted.html)
    return quoted


def pictures_in(message: Message) -> set[str]:
    """The ids of the attachments that a message's HTML shows as pictures."""
    return set(_INLINE_SOURCE.findall(message.body_html or ""))


def _markup(out: Outgoing, source: Message, store: Store) -> str:
    heading, _, quoted_text = out.quoted_text.partition("\n\n")
    if "drafts" in source.labels:
        # A draft that is saved again keeps the quote that it has.
        _, saved_quote = rich_text.split_quote(source.body_html or "")
        return saved_quote or _quote(heading, rich_text.to_html(quoted_text, []))
    original = rich_text.to_html(source.body_text, [])
    if source.body_html and store.mark(source.id).verdict != Verdict.PHISHING:
        # Phishing goes on as text only, as the app shows it: no links to tap.
        original = source.body_html
    if out.quote.message_id == out.forward_of:
        return _quote(heading, "<br>" + original)
    return _quote(heading, _BLOCKQUOTE % original)


def _quote(heading: str, content: str) -> str:
    heading_html = "<br>".join(html.escape(line, quote=False) for line in heading.split("\n"))
    return '<div class="%s"><div dir="ltr">%s</div>%s</div>' % (QUOTE_CLASS, heading_html, content)


def _img_to_send(tag: str, owner_id: str, source: Message, store: Store, quoted: QuotedHtml) -> str:
    """An <img> as it was before the sanitizer blocked it. A picture that is in
    the mail itself is added to quoted, under a content id of its own."""
    inline = _INLINE_SOURCE.search(tag)
    if inline is None:
        return tag.replace(' data-remote-src="', ' src="', 1)
    try:
        _, ctype, data = store.attachment(owner_id, source.id, inline.group(1))
    except NotFound:
        return ""
    if not ctype.startswith("image/"):
        return ""
    content_id = email.utils.make_msgid(domain="kevinmail").strip("<>")
    quoted.pictures[content_id] = (ctype, data)
    quoted.shown_attachments.add(inline.group(1))
    return _INLINE_SOURCE.sub(' src="cid:%s"' % content_id, tag)
