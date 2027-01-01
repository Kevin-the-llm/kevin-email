"""guard.py -- what Kevin says back is checked before anyone sees it.

Kevin's answer is made from other people's mail, so it is not trusted either
(as kevin-texts' plainKevinText and kevinDraft):
  - plain(): no hidden direction marks, zero-width or tag characters, no
    stray variation selectors; the joiners emoji need stay.
  - draft(): words that may be SENT get no joiner or selector at all, so
    nothing hidden can go out in an email.
  - scrub_links(): a web address Kevin wrote that the person did not give
    is taken out. A mail cannot make Kevin hand the person a bad link.
  - the parse_* functions take only the form that was asked for, cut to
    size, and give None for "no clear answer" rather than guessing.
"""
from __future__ import annotations

import json
import re
import unicodedata

from ..models import FollowUp, Priority, Verdict
from ..safety import rules

# Format characters (Cf) except the two joiners, the blank fillers, and the
# variation selectors supplement. Tag characters (E0000-E007F) are Cf too.
_FILLERS = set("\u034fᅟᅠ឴឵᠋᠌᠍᠏ㅤﾠ")


def _drop_hidden(text: str) -> str:
    out = []
    for c in text:
        o = ord(c)
        if c in "\u200c\u200d":
            out.append(c)
        elif unicodedata.category(c) == "Cf" or c in _FILLERS or 0xE0100 <= o <= 0xE01EF:
            continue
        else:
            out.append(c)
    return "".join(out)


def _is_pictograph(c: str) -> bool:
    o = ord(c)
    return unicodedata.category(c) == "So" or 0x1F000 <= o <= 0x1FAFF or 0x2600 <= o <= 0x27BF


def _drop_stray_selectors(text: str) -> str:
    """Keep U+FE0E/U+FE0F only right after an emoji or a keycap base."""
    out = []
    for i, c in enumerate(text):
        if "\ufe00" <= c <= "\ufe0d":
            continue
        if c in "\ufe0e\ufe0f":
            prev = text[i - 1] if i else ""
            nxt = text[i + 1] if i + 1 < len(text) else ""
            if not (prev and (_is_pictograph(prev) or (prev in "0123456789#*" and nxt == "⃣"))):
                continue
        out.append(c)
    return "".join(out)


def _drop_stray_joiners(text: str) -> str:
    """A joiner stays only between two emoji (a family) or next to an Indic
    virama or between Arabic letters, where it changes how text looks."""
    out = []
    for i, c in enumerate(text):
        if c in "\u200c\u200d":
            prev = text[i - 1] if i else ""
            nxt = text[i + 1] if i + 1 < len(text) else ""
            virama = any(unicodedata.name(x, "").endswith("SIGN VIRAMA") for x in (prev, nxt) if x)
            arabic = all(x and "ؠ" <= x <= "ۿ" for x in (prev, nxt))
            emoji = c == "\u200d" and prev and nxt and (_is_pictograph(prev) or prev in "\ufe0f\U0001f3fb\U0001f3fc\U0001f3fd\U0001f3fe\U0001f3ff") and _is_pictograph(nxt)
            if not (virama or arabic or emoji):
                continue
        out.append(c)
    return "".join(out)


def plain(words: str) -> str:
    """Kevin's words with no hidden direction or zero-width characters."""
    return _drop_stray_joiners(_drop_stray_selectors(_drop_hidden(words or "")))


_DRAFT_MARKS = re.compile("[\u200c\u200d\ufe00-\ufe0f]")


def draft(words: str) -> str:
    """Kevin's words as text the person may send: plain, no joiner at all."""
    return _DRAFT_MARKS.sub("", plain(words))


# ---- links ------------------------------------------------------------------

# Anything a person or an app could open: scheme://..., www...., any
# name.name.tld (2-24 letter top-level domain, not a fixed list: .cc, .ai
# and the rest are all for sale), and bare IPv4 or [IPv6] addresses.
_LINKISH = re.compile(
    r"(?:\b[a-z][a-z0-9+.-]*://[^\s<>\"'()\[\]]+)"
    r"|(?:\bwww\.[^\s<>\"'()\[\]]+)"
    r"|(?:\b(?:\d{1,3}\.){3}\d{1,3}\b(?::\d+)?(?:/[^\s<>\"'()\[\]]*)?)"
    r"|(?:\[[0-9a-f:]{3,}\](?::\d+)?(?:/[^\s<>\"'()\[\]]*)?)"
    r"|(?:\b(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,24}\b(?::\d+)?(?:/[^\s<>\"'()\[\]]*)?)",
    re.I)
_FILE_EXT = rules.FILE_EXT


# Real top-level domains beyond the two-letter country ones (all of which
# count). Not complete: it only decides a Title-case "word.Word"; a lowercase
# last part is always a link (see _prose).
REAL_TLDS = set("""
com net org edu gov mil int info biz name pro aero coop museum mobi asia tel travel jobs cat
app dev page site online store shop top xyz click link help support live life world today news
email website space tech cloud host digital network services solutions company business
agency center group team club fun icu vip win bid loan work zip mov one blog art design
social media studio fyi best bond cfd sbs rest lol ink ltd llc inc gmbh bank money cash pay
finance financial credit tax download review stream game games bet casino porn sex xxx
delivery express post security secure tickets events gift gifts deals sale shopping market
""".split())


def _prose(s: str) -> bool:
    """name.Word that reads as words run together ("Dr.Jones",
    "today.Thanks", "St.Mary's"): one plain word before the dot, and a
    Title-case last part that is no real top-level domain. A lowercase last
    part (parcelfees.delivery) is never prose, as no list of TLDs is complete."""
    head, _, last = s.rpartition(".")
    if "." in head or not head.isalpha():
        return False
    if not (last[:1].isupper() and last[1:].islower()):
        return False
    tld = last.lower()
    return not (len(tld) == 2 or tld in REAL_TLDS)


def _is_link(m) -> bool:
    """A bare name.tld that is not prose or a file name; the domain of an
    email address is an address, not a link to open. Case never matters:
    parcel-fees.Com is a link."""
    s = m.group(0)
    if "://" in s or s.lower().startswith("www.") or "/" in s or ":" in s or s.startswith("["):
        return True
    if re.fullmatch(r"[\d.]+", s):
        return True
    text, at = m.string, m.start()
    if s.rsplit(".", 1)[-1].lower() in _FILE_EXT:
        return False
    if at > 0 and text[at - 1] == "@":
        return False
    return not _prose(s)


def _links(text):
    return [m for m in _LINKISH.finditer(text or "") if _is_link(m)]


REMOVED = "[link removed]"


def _domain(link: str) -> str:
    host = rules.host_of(link.strip("[]"))
    if re.fullmatch(r"[\d.]+|[0-9a-f:]+", host):
        return host
    return rules.registrable(host)


def hosts_in(text: str) -> set[str]:
    """Registrable domains (or bare IPs) of every web address in text."""
    return {_domain(m.group(0)) for m in _links(text)} - {""}


def has_link(text: str) -> bool:
    return bool(_links(text))


def scrub_links(text: str, allowed: set[str] = frozenset()) -> tuple[str, int]:
    """Take out every web address whose domain is not in allowed (registrable
    domains). -> (text, how many were taken out)."""
    n = 0

    def sub(m):
        nonlocal n
        if not _is_link(m) or _domain(m.group(0)) in allowed:
            return m.group(0)
        n += 1
        return REMOVED
    return _LINKISH.sub(sub, text or ""), n


# ---- answers --------------------------------------------------------------------

_BREAKS = re.compile(r"[\r\n\u0085  ]+")


def _tidy(line: str) -> str:
    line = re.sub(r"\s+", " ", plain(line)).strip()
    line = re.sub(r"^(\d+[.)]|[-*•])\s*", "", line)
    line = re.sub(r"^\*\*|\*\*$", "", line)
    return line.strip().strip("\"“”'").strip()


def _cut(s: str, limit: int) -> str:
    return s if len(s) <= limit else s[:limit].rstrip() + "…"


def parse_summary(answer: str) -> tuple[list[str], str | None] | None:
    """-> (points, asks_you) or None if no point came back."""
    points, asks = [], None
    lines = [plain(r).strip() for r in (answer or "").splitlines()]
    # As asked, points start with "- ". Then a lead-in line ("Here is the
    # summary:") is not a point.
    bulleted = any(re.match(r"^([-*•]|\d+[.)])\s", l) for l in lines)
    for line in lines:
        m = re.match(r"^\W*asks\s+you\s*:\s*(.*)$", line, re.I)
        if m:
            q = _tidy(m.group(1))
            asks = None if re.fullmatch(r"(none|nothing|no|n/?a)\.?", q, re.I) or not q else _cut(scrub_links(q)[0], 200)
            continue
        if bulleted and not re.match(r"^([-*•]|\d+[.)])\s", line):
            continue
        t = _tidy(line)
        if t:
            points.append(_cut(scrub_links(t)[0], 300))
    points = points[:5]
    return (points, asks) if points else None


def parse_words(answer: str) -> list[str] | None:
    """The search words Kevin suggested, at most 8, or None for no list."""
    lines = plain(answer or "").strip().splitlines()
    if not lines:
        return None
    words = []
    for piece in lines[-1].split(","):
        word = _tidy(piece)
        # A sentence is not a word, even when it has a comma in it.
        if word and len(word) <= 40 and len(word.split()) <= 3:
            words.append(word)
    return words[:8] or None


def parse_answer(answer: str, message_count: int) -> tuple[str, list[int]] | None:
    """-> (answer, numbers of the messages it came from), ("", []) when the
    mail does not say, or None for no clear answer."""
    said = []
    numbers: list[int] = []
    for line in plain(answer or "").splitlines():
        source_line = re.match(r"^\W*messages?\s*:(.*)$", line, re.I)
        if source_line is None:
            said.append(line)
            continue
        for digits in re.findall(r"\d{1,3}", source_line.group(1)):
            number = int(digits)
            if 1 <= number <= message_count and number not in numbers:
                numbers.append(number)
    text = re.sub(r"\s+", " ", " ".join(said)).strip()
    if not text:
        return None
    if re.match(r"^\W*not[ _]found\b", text, re.I):
        return "", []
    if not numbers:
        # Kevin forgot the line: the person can check all that he read.
        numbers = list(range(1, message_count + 1))
    return _cut(scrub_links(text)[0], 600), numbers


def parse_replies(answer: str) -> list[str]:
    """Up to 3 reply ideas. One with a link is left out (a mail could try to
    make Kevin hand the person a bad link to send on)."""
    out = []
    for line in (answer or "").splitlines():
        t = draft(_tidy(line))
        if t and len(t) <= 200 and not has_link(t) and t not in out:
            out.append(t)
    return out[:3]


def parse_body(answer: str, allowed_hosts: set[str], limit: int = 8000) -> str:
    """An email body Kevin wrote: plain, no invented links, no wrapper."""
    text = draft(answer or "").strip()
    text = re.sub(r"^```[a-z]*\n|\n```$", "", text).strip()
    text = re.sub(r"^(subject:[^\n]*\n+)", "", text, flags=re.I)
    if len(text) >= 2 and text[0] in "\"“" and text[-1] in "\"”":
        text = text[1:-1].strip()
    text, _ = scrub_links(text, allowed_hosts)
    return text[:limit].rstrip()


_VERDICT_WORDS = {"OK": Verdict.OK, "SPAM": Verdict.SPAM, "SCAM": Verdict.PHISHING,
                  "PHISHING": Verdict.PHISHING}
_NOT = {"NOT", "NO", "ISN", "ISNT", "DOESN", "NEVER", "UNLIKELY"}


def parse_verdict(answer: str) -> tuple[Verdict, str] | None:
    """-> (verdict, why) or None for no clear answer (as kevin-texts'
    parseSpam, with a third word)."""
    lines = [l for l in (answer or "").splitlines() if l.strip()]
    if not lines:
        return None
    first = re.sub(r"[^A-Z]", " ", plain(lines[0]).upper()).split()
    if not first:
        return None
    why = ""
    for l in lines[1:]:
        m = re.match(r"^\W*why\s*:\s*(.*)$", plain(l), re.I)
        if m:
            why = _cut(scrub_links(_tidy(m.group(1)))[0], 140)
            break
    found = {_VERDICT_WORDS[w] for w in first if w in _VERDICT_WORDS}
    # Two verdicts in one line ("OK or SPAM?", the question said back): no
    # clear answer. As asked, the line starts with its one word.
    if len(found) != 1:
        return None
    if first[0] in _VERDICT_WORDS:
        return found.pop(), why
    if any(w in _NOT for w in first):
        return None
    return found.pop(), why


def parse_triage(answer: str) -> tuple[Priority, str, str | None] | None:
    lines = [plain(l).strip() for l in (answer or "").splitlines() if l.strip()]
    if not lines:
        return None
    head = re.sub(r"[^A-Z_ ]", " ", lines[0].upper().replace(" ", "_"))
    if "NEEDS_YOU" in head and "CAN_WAIT" not in head:
        prio = Priority.NEEDS_YOU
    elif "CAN_WAIT" in head and "NEEDS_YOU" not in head:
        prio = Priority.CAN_WAIT
    else:
        return None
    why, todo = "", None
    for l in lines[1:]:
        m = re.match(r"^\W*(why|todo|to do)\s*:\s*(.*)$", l, re.I)
        if not m:
            continue
        v = _cut(scrub_links(_tidy(m.group(2)))[0], 80)
        if m.group(1).lower() == "why":
            why = v
        elif v and not re.fullmatch(r"(none|nothing|no|n/?a)\.?", v, re.I):
            todo = v if v.lower().startswith("to do") else "To do: " + v
    return prio, why, todo


def parse_follow_up(answer: str) -> FollowUp | None:
    """Whether the person still waits for an answer, and the follow-up Kevin
    suggests. None for no clear answer, or a follow-up with a link in it."""
    lines = [plain(line).strip() for line in (answer or "").splitlines() if line.strip()]
    if not lines:
        return None
    head = re.sub(r"[^A-Z]", " ", lines[0].upper()).split()
    if head == ["DONE"]:
        return FollowUp(is_wanted=False)
    if head != ["WAITING"]:
        return None
    why, text = "", ""
    for line in lines[1:]:
        match = re.match(r"^\W*(why|follow[ _-]?up)\s*:\s*(.*)$", line, re.I)
        if not match:
            continue
        value = _tidy(match.group(2))
        if match.group(1).lower() == "why":
            why = _cut(scrub_links(value)[0], 80)
        else:
            text = draft(value)
    if not text or len(text) > 400 or has_link(text) or text.lower().rstrip(".") == "none":
        return None
    return FollowUp(is_wanted=True, why=why, text=text)


def utf16(text: str, index: int) -> int:
    """A Python index as UTF-16 code units, the unit Dart and the browser
    count string offsets in: an emoji is one character here, two there."""
    return len(text[:index].encode("utf-16-le")) // 2


def parse_fixes(answer: str, text: str) -> list[dict] | None:
    """Kevin's proofread fixes, placed in text by our own search, not by
    offsets Kevin gives (a model cannot count characters). start and end are
    UTF-16 code units, as the app's Dart strings count them. A fix whose
    original is not found after the last one, that overlaps, changes
    nothing, adds a link, or is not a small change is dropped.
    None if the answer is not a JSON list at all."""
    a = (answer or "").strip()
    try:
        start, end = a.index("["), a.rindex("]") + 1
        items = json.loads(a[start:end])
    except ValueError:
        return None
    if not isinstance(items, list):
        return None
    fixes, cursor = [], 0
    for it in items:
        if not isinstance(it, dict):
            continue
        orig = it.get("original")
        rep = it.get("replacement")
        if not isinstance(orig, str) or not isinstance(rep, str) or not orig:
            continue
        orig, rep = angle_back(orig), draft(angle_back(rep))
        if orig == rep or len(orig) > 120 or len(rep) > 160 or "\n" in rep:
            continue
        if has_link(rep) and hosts_in(rep) - hosts_in(orig):
            continue
        at = find_whole(text, orig, cursor)
        if at < 0:
            continue
        why = it.get("why")
        fix = {"start": utf16(text, at), "end": utf16(text, at + len(orig)),
               "original": orig, "replacement": rep}
        if isinstance(why, str) and why.strip():
            fix["why"] = _cut(scrub_links(_tidy(why))[0], 60)
        fixes.append(fix)
        cursor = at + len(orig)
    return fixes


def find_whole(text: str, original: str, cursor: int) -> int:
    """Where original appears in text from cursor on, or -1. An original that
    starts or ends with a letter must not sit inside a longer word, so the fix
    "a" -> "an" lands on "a apple", not on the "a" in "Sam"."""
    pattern = re.escape(original)
    if re.match(r"\w", original):
        pattern = r"(?<!\w)" + pattern
    if re.search(r"\w$", original):
        pattern = pattern + r"(?!\w)"
    match = re.compile(pattern).search(text, cursor)
    if match is None:
        return -1
    return match.start()


def angle_back(s: str) -> str:
    return (s or "").replace("‹", "<").replace("›", ">")
