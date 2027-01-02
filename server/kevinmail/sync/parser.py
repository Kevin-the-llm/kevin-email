"""parser.py -- RFC 822 bytes to a Message (the Parser seam).

What a person and Kevin get from one message:

  body_text  Visible text only (visible.py): text hidden by CSS, comments and
             zero-width characters is gone, and a text/plain part that says
             something the HTML does not show is cut to what the HTML shows.
  body_html  Sanitized: an allowlist of tags and attributes, hidden elements
             dropped (so the person sees what Kevin sees), no scripts, forms,
             frames or CSS urls. Remote images are BLOCKED: their src moves to
             data-remote-src for a "show pictures" tap. Inline images point at
             their attachment as src="cid:<attachment id>".
  links      Every link with its real host, and mismatch=True when the link
             text names a different site than the link goes to.
  attachments  Ids "part-<N>", N = the part's index in the message's walk()
             order, which is how the store finds the bytes; or call
             attachment_parts(rfc822). An attached email (.eml) is one
             attachment; its own parts are not walked into. Filenames are
             reduced to a safe base name.
  auth_results  Only the topmost Authentication-Results header, and only when
             its authserv-id is the receiving provider's (mx.google.com for
             Gmail, KEVINMAIL_TRUSTED_AUTHSERV for others). Any other header
             was written by the sender and is dropped.

Never raises on bad mail: a message that will not parse (even one built to
crash the parser, like thousands of nested parts) still becomes a Message
with whatever headers could be read, so it can't stall sync.
"""
from __future__ import annotations

import datetime as dt
import email
import email.policy
import email.utils
import hashlib
import html
import os
import re
from dataclasses import replace
from email.message import EmailMessage
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit

from ..models import KEVIN_SPAM_LABEL, Address, Attachment, HiddenText, Link, Message, RawMessage
from ..safety import visible

# How the folder a message sits in becomes a label word (non-Gmail servers).
# Gmail's own labels are mapped in providers/imap.py the same way.
ROLE_LABEL = {"inbox": "inbox", "sent": "sent", "drafts": "drafts", "trash": "trash",
              "spam": "spam", "kevin_spam": KEVIN_SPAM_LABEL, "archive": None,
              "starred": None}

_DROP_WITH_CONTENT = {"script", "style", "head", "title", "template", "object",
                      "iframe", "embed", "svg", "math", "form", "noscript", "frameset",
                      "frame", "applet", "audio", "video", "canvas", "select", "textarea",
                      "button"}
_ALLOWED = {"a", "abbr", "b", "blockquote", "br", "caption", "center", "code", "col",
            "colgroup", "dd", "del", "div", "dl", "dt", "em", "font", "h1", "h2", "h3",
            "h4", "h5", "h6", "hr", "i", "img", "ins", "li", "ol", "p", "pre", "q", "s",
            "small", "span", "strike", "strong", "sub", "sup", "table", "tbody", "td",
            "tfoot", "th", "thead", "tr", "tt", "u", "ul"}
# Every HTML void element (as visible.py): a void tag left on the stack would
# hide all the text after it from the person but not from Kevin.
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "keygen", "link",
         "meta", "param", "source", "track", "wbr"}
_ATTRS = {"align", "valign", "dir", "colspan", "rowspan", "width", "height", "bgcolor",
          "color", "border", "cellpadding", "cellspacing", "alt", "style"}
_STYLE_PROPS = re.compile(
    r"^(color|background-color|font-(weight|style|size|family)|text-(align|decoration|transform)"
    r"|line-height|letter-spacing|(padding|margin)(-(top|right|bottom|left))?"
    r"|border(-(top|right|bottom|left))?(-(width|style|color))?|border-radius"
    r"|width|max-width|min-width|height|vertical-align|white-space|list-style-type)$")
_STYLE_BAD = re.compile(r"url\s*\(|expression|javascript:|@import|\\|behavior|-moz-binding", re.I)
# What Gmail, and compose.py, put around a quoted message.
QUOTE_CLASS = "gmail_quote"
# A picture the mail carries in its own HTML. Raster types only, as the
# image proxy: an SVG can carry script.
_INLINE_PICTURE = re.compile(r"data:image/(png|jpeg|gif|webp);base64,[A-Za-z0-9+/]+={0,2}")
_DOMAIN = re.compile(r"(?:[a-z][a-z0-9+.-]*://)?((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
                     r"(?:[a-z]{2,63}|xn--[a-z0-9-]+))\b", re.I)
# Longer than any address with its host (253 at most). _DOMAIN takes minutes
# on one very long word, and nothing else in the service runs meanwhile.
_MAX_ADDRESS_START = 500
_URL = re.compile(r"\bhttps?://[^\s<>\"')\]]+", re.I)
_SECOND_LEVEL = {"co", "com", "org", "net", "ac", "gov", "edu", "ne", "or"}


# ---- ids ------------------------------------------------------------------

def message_id_for(account_id: str, rfc822: bytes) -> str:
    """The service's id for a message: a hash of the account and the exact
    bytes. NOT the Message-ID header, which the sender chooses: a second mail
    reusing someone's Message-ID would otherwise replace the stored one and
    skip Kevin's check. The same bytes moved to another folder keep their id,
    so moves don't duplicate. (Message-ID is still used for threading.)"""
    h = hashlib.sha256(account_id.encode() + b"\0" + rfc822)
    return "m_" + h.hexdigest()[:32]


def _load(rfc822: bytes) -> EmailMessage:
    return email.message_from_bytes(rfc822, policy=email.policy.default)


def _header(msg, name: str) -> str:
    try:
        v = msg.get(name)
    except Exception:  # noqa: BLE001 -- malformed header
        v = None
    if v is None:
        try:
            raw = msg.get_all(name, failobj=[])
            v = raw[0] if raw else None
        except Exception:  # noqa: BLE001
            v = None
    return str(v).strip() if v is not None else ""


def _msgids(value: str) -> list[str]:
    return re.findall(r"<[^<>\s]+>", value or "")


def _head(rfc822: bytes) -> bytes:
    return rfc822.split(b"\r\n\r\n", 1)[0].split(b"\n\n", 1)[0]


def headers(rfc822: bytes) -> tuple[str | None, str | None, list[str]]:
    """(Message-ID, In-Reply-To, References) without parsing the body.
    The sync loop needs these to pick the thread before parse()."""
    try:
        msg = email.message_from_bytes(_head(rfc822) + b"\r\n\r\n", policy=email.policy.default)
        mid = _msgids(_header(msg, "Message-ID"))
        irt = _msgids(_header(msg, "In-Reply-To"))
        refs = _msgids(_header(msg, "References"))
    except Exception:  # noqa: BLE001 -- never let one message stop sync
        return None, None, []
    return (mid[0] if mid else None, irt[0] if irt else None, refs)


TRUSTED_AUTHSERV_ENV = "KEVINMAIL_TRUSTED_AUTHSERV"
GMAIL_AUTHSERV = "mx.google.com"


def _authserv(value: str) -> str:
    return value.split(";", 1)[0].strip().split()[0].lower() if value.strip() else ""


# ---- links ----------------------------------------------------------------

def _base(host: str) -> str:
    parts = host.lower().rstrip(".").split(".")
    if parts and parts[0] == "www":
        parts = parts[1:]
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in _SECOND_LEVEL:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def host_of(href: str) -> str:
    href = href.strip()
    if href.lower().startswith("mailto:"):
        addr = href[7:].split("?")[0]
        return addr.rpartition("@")[2].lower()
    try:
        return (urlsplit(href).hostname or "").lower()
    except ValueError:
        return ""


def named_sites(text: str) -> list[str]:
    """The sites that a link's text names, such as "shop.com"."""
    sites = []
    for word in text.split():
        for match in _DOMAIN.finditer(word[:_MAX_ADDRESS_START]):
            sites.append(match.group(1))
    return sites


def make_link(text: str, href: str) -> Link:
    text = " ".join(text.split())
    host = host_of(href)
    scheme = href.split(":", 1)[0].lower() if ":" in href else ""
    if scheme not in ("http", "https", "mailto") or not host:
        return Link(text, href, host, True)
    named = named_sites(text)
    # "Click here" names no site: nothing to contradict. Text naming a site
    # other than the target's is the classic phishing link.
    mismatch = any(_base(n) != _base(host) for n in named if "." in n and not n[-1].isdigit())
    return Link(text, href, host, mismatch)


# ---- HTML -----------------------------------------------------------------

def _clean_style(value: str) -> str:
    keep = []
    for decl in value.split(";"):
        k, sep, v = decl.partition(":")
        k, v = k.strip().lower(), v.strip()
        # Without this, white text on "background: #d00" is white on white.
        if k == "background" and visible.plain_color(v.replace("!important", "").strip()):
            k = "background-color"
        if sep and _STYLE_PROPS.match(k) and v and not _STYLE_BAD.search(v):
            keep.append("%s: %s" % (k, v))
    return "; ".join(keep)


class _Sanitizer(HTMLParser):
    def __init__(self, cid_to_attachment: dict[str, str], sheet: dict | None = None):
        super().__init__(convert_charrefs=True)
        self.cids = cid_to_attachment
        self.sheet = sheet or {}
        self.out: list[str] = []
        self.stack: list[tuple[str, visible.Look, str | None]] = []  # tag, look, emitted tag
        self.links: list[Link] = []
        self.remote_images = 0
        self._link: tuple[str, list[str]] | None = None

    def _look(self) -> visible.Look:
        """How things look at this point of the mail."""
        return self.stack[-1][1] if self.stack else visible.Look()

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        outer = self._look()
        look = visible.look_inside(tag, a, outer, self.sheet)
        # A dropped tag hides everything in it, whatever its style says.
        if tag in _DROP_WITH_CONTENT:
            look = replace(look, reasons=("dropped",) + look.reasons)
        shows_hidden_text = bool(set(outer.reasons) - set(look.reasons))
        emitted_tag = None
        if not look.hides_pictures():
            if tag in _ALLOWED:
                emitted_tag = tag
            elif shows_hidden_text and tag not in _VOID:
                # A <section> is left out, but the style that shows its text
                # must reach the app, or only Kevin would see that text.
                emitted_tag = "span"
        if emitted_tag:
            if shows_hidden_text:
                a["style"] = self._style_that_shows(a)
            self.out.append(self._open(emitted_tag, a))
            if tag == "a" and a.get("href"):
                self._link = (a["href"], [])
        if tag not in _VOID:
            self.stack.append((tag, look, emitted_tag))

    def _style_that_shows(self, a: dict) -> str:
        """The element's style, ending with the size and colors that made its
        text count as readable. So the person always sees what Kevin gets,
        also when a class set them (the app gets no classes)."""
        merged = visible.merged_style(a, self.sheet)
        declarations = [a.get("style", "")]
        for name in ("font-size", "color", "background", "background-color"):
            if name in merged:
                declarations.append("%s: %s !important" % (name, merged[name]))
        return "; ".join(declarations)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def _open(self, tag: str, a: dict) -> str:
        keep: list[tuple[str, str]] = []
        # The one class that stays: the app folds quoted text by it, and a
        # draft's quote is found by it (rich_text.split_quote).
        if tag in ("div", "blockquote") and QUOTE_CLASS in a.get("class", "").split():
            keep.append(("class", QUOTE_CLASS))
        for k, v in a.items():
            if k == "style":
                v = _clean_style(v)
                if v:
                    keep.append((k, v))
            elif k in _ATTRS:
                keep.append((k, v))
        if tag == "a":
            href = a.get("href", "").strip()
            if href.split(":", 1)[0].lower() in ("http", "https", "mailto"):
                keep += [("href", href), ("rel", "noopener noreferrer nofollow"),
                         ("target", "_blank")]
        if tag == "img":
            src = a.get("src", "").strip()
            if src.lower().startswith("cid:"):
                att = self._inline_attachment(src[4:])
                if att:
                    keep.append(("src", "cid:" + att))
            elif src.lower().startswith(("http://", "https://", "//")):
                self.remote_images += 1
                keep.append(("data-remote-src", src))
            elif _INLINE_PICTURE.fullmatch(src):
                keep.append(("src", src))
        attrs = "".join(' %s="%s"' % (k, html.escape(v, quote=True)) for k, v in keep)
        return "<%s%s%s>" % (tag, attrs, " /" if tag in _VOID else "")

    def _inline_attachment(self, content_id: str) -> str | None:
        """The attachment a cid: picture shows. A cid: URL is URL-encoded
        (RFC 2392), so cid:logo%40shop.com names <logo@shop.com>."""
        content_id = content_id.strip("<>")
        attachment = self.cids.get(content_id)
        if attachment:
            return attachment
        return self.cids.get(unquote(content_id))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                for _, _, emitted_tag in reversed(self.stack[i:]):
                    if emitted_tag:
                        self.out.append("</%s>" % emitted_tag)
                        if emitted_tag == "a" and self._link:
                            href, words = self._link
                            self.links.append(make_link("".join(words), href))
                            self._link = None
                del self.stack[i:]
                return

    def handle_data(self, data):
        if self._look().reasons:
            return
        clean, _ = visible.strip_invisible(data)
        self.out.append(html.escape(clean, quote=False))
        if self._link:
            self._link[1].append(clean)

    def close_all(self) -> str:
        for _, _, emitted_tag in reversed(self.stack):
            if emitted_tag:
                self.out.append("</%s>" % emitted_tag)
        self.stack.clear()
        return "".join(self.out)


def sanitize(html_text: str, cid_to_attachment: dict[str, str] | None = None):
    """-> (safe HTML, links, remote image count). Elements hidden by inline
    styles or by the mail's own <style> classes are left out."""
    s = _Sanitizer(cid_to_attachment or {}, visible.style_rules(html_text))
    try:
        s.feed(html_text or "")
        s.close()
    except Exception:  # noqa: BLE001 -- malformed HTML must never crash sync
        pass
    if s._link:
        s.links.append(make_link("".join(s._link[1]), s._link[0]))
    return s.close_all(), s.links, s.remote_images


# ---- parts ----------------------------------------------------------------

# Bump when sanitize() keeps more of a mail than before, so stored mail is
# cleaned again from its original (SqliteStore.reclean_html). 2: pictures.
# 3: readable text inside a tiny-font or white-text element, and "background".
# 4: the gmail_quote class.
CLEANER_VERSION = 4


def clean_html(rfc822: bytes) -> tuple[str | None, list[Link], int]:
    """(safe HTML or None, its links, remote picture count) of a raw
    message, made the way _parse makes them."""
    msg = _load(rfc822)
    cids = {}
    for attachment, _, content_id in attachment_parts(msg):
        if content_id:
            cids[content_id] = attachment.id
    html_part, _ = _body_parts(msg)
    if html_part is None:
        return None, [], 0
    return sanitize(_text_of(html_part), cids)


def _text_of(part) -> str:
    try:
        return part.get_content()
    except Exception:  # noqa: BLE001 -- unknown charset, broken encoding
        payload = part.get_payload(decode=True) or b""
        return payload.decode("utf-8", "replace")


def _body_parts(msg):
    try:
        h = msg.get_body(preferencelist=("html",))
        p = msg.get_body(preferencelist=("plain",))
    except Exception:  # noqa: BLE001
        h = p = None
    return h, p


_SAFE_TYPE = re.compile(r"^[a-z0-9][a-z0-9!#$&^_.+-]{0,63}/[a-z0-9][a-z0-9!#$&^_.+-]{0,126}$")


def safe_filename(name: str | None, fallback: str) -> str:
    """A base name only: no path, no control characters, no quotes."""
    name = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r'[\x00-\x1f\x7f"<>|:*?]', "", name).strip(" .")
    return name[:200] or fallback


def _safe_type(ctype: str) -> str:
    ctype = (ctype or "").lower()
    return ctype if _SAFE_TYPE.match(ctype) else "application/octet-stream"


def hidden_text_from(report: dict, plain_not_shown: list[str]) -> HiddenText:
    """visible_text()'s report as the contract's HiddenText, for the
    injection check only (it is never stored or logged)."""
    lines = [line for line in plain_not_shown if line]
    return HiddenText(text=report.get("hidden_text", ""),
                      chars=report.get("hidden_chars", 0),
                      invisible_chars=report.get("invisible_chars", 0),
                      plain_not_shown=tuple(lines))


def attachment_parts(rfc822: bytes | EmailMessage) -> list[tuple[Attachment, bytes, str | None]]:
    """[(Attachment, bytes, content-id or None)] in walk() order."""
    try:
        msg = _load(rfc822) if isinstance(rfc822, bytes) else rfc822
        h, p = _body_parts(msg)
        out = []
        skip = 0
        calendar_part = _only_calendar_part(msg)
        for n, part in enumerate(msg.walk()):
            if skip:                     # inside an attached email: not ours
                skip -= 1
                continue
            ctype = part.get_content_type()
            if ctype == "message/rfc822":
                skip = sum(1 for _ in part.walk()) - 1
                inner = part.get_payload()
                data = inner[0].as_bytes() if isinstance(inner, list) and inner else b""
                name = safe_filename(_filename(part), "message-%d.eml" % n)
                out.append((Attachment("part-%d" % n, name, ctype, len(data)), data, None))
                continue
            if part.is_multipart() or part is h or part is p:
                continue
            disp = part.get_content_disposition()
            filename = _filename(part)
            cid = _header(part, "Content-ID").strip("<> ") or None
            if not (disp == "attachment" or filename or cid or not ctype.startswith("text/")
                    or part is calendar_part):
                continue
            data = part.get_payload(decode=True) or b""
            ext = re.sub(r"[^a-z0-9]", "", ctype.split("/")[-1].split("+")[0])[:10] or "bin"
            fallback = "invite.ics" if part is calendar_part else "part-%d.%s" % (n, ext)
            name = safe_filename(filename, fallback)
            out.append((Attachment("part-%d" % n, name, _safe_type(ctype), len(data)), data, cid))
        return out
    except (RecursionError, Exception):  # noqa: BLE001 -- hostile structure
        return []


def _only_calendar_part(msg):
    """An invitation that is only beside the text, as Outlook sends it. Google
    also attaches it as a file, and the person needs to see it just once."""
    beside_the_text = None
    for part in msg.walk():
        filename = _filename(part) or ""
        if part.get_content_type() == "application/ics" or filename.lower().endswith(".ics"):
            return None
        if part.get_content_type() == "text/calendar" and beside_the_text is None:
            beside_the_text = part
    return beside_the_text


def _filename(part) -> str | None:
    try:
        return part.get_filename()
    except Exception:  # noqa: BLE001
        return None


def _addresses(value: str) -> list[Address]:
    out = []
    for name, addr in email.utils.getaddresses([value or ""]):
        if addr and "@" in addr:
            out.append(Address(addr.strip(), name.strip()))
    return out


def _date(value: str) -> dt.datetime:
    try:
        d = email.utils.parsedate_to_datetime(value)
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except (TypeError, ValueError, IndexError):
        return dt.datetime.now(dt.timezone.utc)


# ---- the Parser -----------------------------------------------------------

class MailParser:
    """Parser. `roles` maps (account_id, folder_id) to a folder role, so a
    message in a plain IMAP folder gets the right label; the sync loop fills it."""

    def __init__(self, roles: dict[tuple[str, str], str] | None = None,
                 trusted_authserv: set[str] | None = None):
        self.roles = roles if roles is not None else {}
        if trusted_authserv is None:
            env = os.environ.get(TRUSTED_AUTHSERV_ENV, "")
            trusted_authserv = {x.strip().lower() for x in env.split(",") if x.strip()}
        self.trusted_authserv = trusted_authserv

    def auth_results(self, raw: RawMessage, values: list) -> str:
        """The receiving provider's own header, or "" (see the module doc)."""
        if not values:
            return ""
        top = str(values[0]).strip()
        gmail = bool(raw.gmail_labels or raw.gmail_thread_id)
        trusted = {GMAIL_AUTHSERV} if gmail else self.trusted_authserv
        return top if _authserv(top) in trusted else ""

    def labels(self, raw: RawMessage) -> list[str]:
        from ..providers.imap import gmail_label_words, role_for   # no cycle at load
        role = self.roles.get((raw.account_id, raw.folder_id)) or role_for(raw.folder_id, [], "/")
        if role == "trash":
            return self._trash_labels(raw)
        if raw.gmail_labels or raw.gmail_thread_id:
            return gmail_label_words(raw.gmail_labels)
        word = ROLE_LABEL.get(role, raw.folder_id) if role != "label" else raw.folder_id
        keywords = [f for f in sorted(raw.flags) if not f.startswith("\\")]
        return ([word] if word else []) + keywords

    @staticmethod
    def _trash_labels(raw: RawMessage) -> list[str]:
        """Gmail leaves out the label of the open folder, so Trash is named here.
        Drafts keep their word: old versions of a draft are not deleted mail."""
        from ..providers.imap import gmail_label_words
        labels = ["trash"]
        if "\\Draft" in raw.flags:
            labels.append("drafts")
        for word in gmail_label_words(raw.gmail_labels):
            if word not in ("inbox", "trash", "drafts"):
                labels.append(word)
        return labels

    def parse(self, raw: RawMessage, message_id: str, thread_id: str) -> Message:
        try:
            return self._parse(raw, message_id, thread_id)
        except (RecursionError, Exception):  # noqa: BLE001 -- see the module doc
            return self.placeholder(raw, message_id, thread_id)

    def placeholder(self, raw: RawMessage, message_id: str, thread_id: str) -> Message:
        """What a message that won't parse becomes: its headers, no body."""
        head = _head(raw.rfc822).decode("utf-8", "replace")

        def field(name):
            m = re.search(r"(?im)^%s:[ \t]*(.*(?:\r?\n[ \t].*)*)" % name, head)
            return " ".join(m.group(1).split())[:500] if m else ""

        frm = _addresses(field("From"))
        mid = _msgids(field("Message-ID"))
        return Message(
            id=message_id, thread_id=thread_id, account_id=raw.account_id,
            message_id_header=mid[0] if mid else "",
            from_=frm[0] if frm else Address("", ""), to=[], cc=[],
            date=_date(field("Date")), subject=visible.strip_invisible(field("Subject"))[0],
            body_text="", seen="\\Seen" in raw.flags,
            starred="\\Flagged" in raw.flags or "\\Starred" in raw.gmail_labels,
            labels=self.labels(raw))

    def _parse(self, raw: RawMessage, message_id: str, thread_id: str) -> Message:
        msg = _load(raw.rfc822)
        atts = attachment_parts(msg)
        cids = {cid: a.id for a, _, cid in atts if cid}
        h, p = _body_parts(msg)
        body_html, links, remote = None, [], 0
        hidden = HiddenText()
        if h is not None:
            html_text = _text_of(h)
            body_html, links, remote = sanitize(html_text, cids)
            shown, report = visible.visible_text(html_text)
            dropped: list[str] = []
            if p is not None:
                plain, _ = visible.strip_invisible(_text_of(p))
                kept, dropped = visible.plain_seen_in(plain, shown)
                body_text = kept.strip() or shown
            else:
                body_text = shown
            hidden = hidden_text_from(report, dropped)
        elif p is not None:
            body_text, invisible = visible.strip_invisible(_text_of(p))
            body_text = body_text.strip()
            links = [make_link(u, u) for u in dict.fromkeys(_URL.findall(body_text))]
            hidden = HiddenText(invisible_chars=invisible)
        else:
            body_text = ""
        mid = _msgids(_header(msg, "Message-ID"))
        irt = _msgids(_header(msg, "In-Reply-To"))
        reply_to = _addresses(_header(msg, "Reply-To"))
        frm = _addresses(_header(msg, "From"))
        try:
            auth = msg.get_all("Authentication-Results", failobj=[])
        except Exception:  # noqa: BLE001
            auth = []
        return Message(
            id=message_id, thread_id=thread_id, account_id=raw.account_id,
            message_id_header=mid[0] if mid else "",
            from_=frm[0] if frm else Address("", _header(msg, "From")[:200]),
            to=_addresses(_header(msg, "To")), cc=_addresses(_header(msg, "Cc")),
            bcc=_addresses(_header(msg, "Bcc")),
            date=_date(_header(msg, "Date")),
            subject=" ".join(visible.strip_invisible(_header(msg, "Subject"))[0].split()),
            body_text=body_text, body_html=body_html,
            reply_to=reply_to[0] if reply_to else None,
            in_reply_to=irt[0] if irt else None,
            references=_msgids(_header(msg, "References")),
            links=links, attachments=[a for a, _, _ in atts], remote_images=remote,
            seen="\\Seen" in raw.flags,
            starred="\\Flagged" in raw.flags or "\\Starred" in raw.gmail_labels,
            labels=self.labels(raw),
            auth_results=self.auth_results(raw, auth),
            list_unsubscribe=_header(msg, "List-Unsubscribe") or None,
            hidden=hidden,
        )
