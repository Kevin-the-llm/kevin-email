"""rules.py -- the sender and link checks. No AI, no network, no I/O.

Each function looks at one thing and says whether a Signal fires. check.py
puts them together. They are signals, not verdicts: a mailing list has a
Reply-To that differs, a new friend is a first-time sender. Only some
combinations make a phishing mark on their own (check.rules_verdict).

Domains are compared by their registrable part ("organisation domain"):
mail.example.com and example.com are one sender. There is no public suffix
list in the standard library, so registrable() knows the common two-part
suffixes and otherwise takes the last two labels. Good enough to compare a
sender with its own links; it is not a security boundary on its own.
"""
from __future__ import annotations

import re
import unicodedata
from urllib.parse import urlsplit

from ..models import Address, Link, Signal

# ---- Authentication-Results (RFC 8601) --------------------------------------

# A result opens its part of the header: "dmarc=pass (p=NONE) header.from=x".
_RESULT = re.compile(r"\s*(spf|dkim|dmarc)\s*=\s*([a-z]+)", re.I)
_QUOTED = re.compile(r'"[^"]*"')


def provider_header(header: str) -> str:
    """Only the top-most Authentication-Results header: the one the person's
    own provider added on receipt. This relies on the parser, which fills
    Message.auth_results only from a trusted authserv-id (mx.google.com, or
    KEVINMAIL_TRUSTED_AUTHSERV) and gives "" otherwise; this is the second
    line of defence. A sender can write their own A-R headers
    further down (with any results they like); if the parser hands over
    several, joined one per line, the rest are ignored. A folded header's
    continuation lines start with white space and stay."""
    lines = (header or "").splitlines()
    out = lines[:1]
    for line in lines[1:]:
        if not line[:1].isspace():
            break
        out.append(line)
    return " ".join(out)


def auth_results(header: str) -> dict[str, list[str]]:
    """{"spf": ["pass"], "dkim": ["pass", "fail"], "dmarc": ["fail"]}.

    From the provider's header only (provider_header). Comments in
    parentheses are dropped first: "(p=NONE)" and the like are not results,
    and an attacker can put "dmarc=pass" in a comment. Only the word that
    opens a ";" part is a result: the sender chooses the values after it, and
    smtp.mailfrom=dmarc=pass@evil.example is a legal address.
    """
    text = re.sub(r"\([^()]*\)", " ", provider_header(header))
    # A quoted string may hold a ";" the sender chose.
    text = _QUOTED.sub(" ", text)
    out: dict[str, list[str]] = {}
    for part in text.split(";"):
        found = _RESULT.match(part)
        if found is None:
            continue
        method, result = found.groups()
        out.setdefault(method.lower(), []).append(result.lower())
    return out


def auth_signals(header: str) -> list[Signal]:
    """DMARC fail, SPF fail or softfail, and DKIM fail (with no passing
    signature). "none" is not a failure: plenty of small senders sign
    nothing. No header at all is no signal either (a self-hosted IMAP server
    may add none); the other rules still run."""
    res = auth_results(header)
    out = []
    if "fail" in res.get("dmarc", []):
        out.append(Signal.DMARC_FAIL)
    if any(r in ("fail", "softfail") for r in res.get("spf", [])):
        out.append(Signal.SPF_FAIL)
    dkim = res.get("dkim", [])
    if "fail" in dkim and "pass" not in dkim:
        out.append(Signal.DKIM_FAIL)
    return out


def auth_passed(header: str) -> bool:
    """DMARC passed, and nothing else was said about it: the From domain is
    really who sent it. Two dmarc results in one header is not a pass."""
    return auth_results(header).get("dmarc", []) == ["pass"]


# ---- domains ------------------------------------------------------------------

_TWO_PART = {
    "co.uk", "org.uk", "ac.uk", "gov.uk", "me.uk", "ltd.uk", "plc.uk",
    "com.au", "net.au", "org.au", "edu.au", "gov.au",
    "co.nz", "org.nz", "co.jp", "ne.jp", "or.jp", "co.in", "co.za", "co.kr",
    "com.br", "com.mx", "com.ar", "com.cn", "com.tw", "com.hk", "com.sg",
    "com.tr", "com.ua", "com.pl", "co.il",
}


def host_of(url_or_host: str) -> str:
    """Lowercase host of a URL, an address or a bare host. "" if none."""
    s = (url_or_host or "").strip().lower()
    if "@" in s and "://" not in s:
        s = s.rsplit("@", 1)[1]
    if "://" not in s:
        s = "http://" + s
    try:
        host = urlsplit(s).hostname or ""
    except ValueError:
        return ""
    return host.rstrip(".")


def registrable(host: str) -> str:
    """mail.shop.example.co.uk -> example.co.uk; a.b.example.com -> example.com."""
    labels = [l for l in (host or "").lower().rstrip(".").split(".") if l]
    if len(labels) <= 2:
        return ".".join(labels)
    if ".".join(labels[-2:]) in _TWO_PART:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def same_org(a: str, b: str) -> bool:
    return bool(a) and bool(b) and registrable(host_of(a)) == registrable(host_of(b))


def reply_to_differs(from_: Address, reply_to: Address | None) -> bool:
    """Answers would go to another organisation than the one that wrote."""
    if reply_to is None or not reply_to.email:
        return False
    return not same_org(from_.email, reply_to.email)


# ---- lookalike domains ------------------------------------------------------------

# Brands that phishing in a household inbox copies most, with the domains that
# are really theirs. Short names (ups, irs, dhl) are only matched exactly or
# by their look-alike spelling, never inside a longer word ("groups").
BRANDS: dict[str, set[str]] = {
    "paypal": {"paypal.com", "paypal.me"},
    "amazon": {"amazon.com", "amazon.co.uk", "amazon.ca", "amazon.de", "amazonses.com", "amazonaws.com"},
    "apple": {"apple.com", "icloud.com", "me.com"},
    "icloud": {"icloud.com", "apple.com"},
    "google": {"google.com", "gmail.com", "youtube.com", "googlemail.com", "googleusercontent.com"},
    "gmail": {"gmail.com", "google.com", "googlemail.com"},
    "microsoft": {"microsoft.com", "outlook.com", "live.com", "office.com", "office365.com"},
    "outlook": {"outlook.com", "microsoft.com", "live.com"},
    "netflix": {"netflix.com"},
    "chase": {"chase.com", "jpmorganchase.com"},
    "wellsfargo": {"wellsfargo.com"},
    "bankofamerica": {"bankofamerica.com", "bofa.com"},
    "capitalone": {"capitalone.com"},
    "citibank": {"citi.com", "citibank.com"},
    "usps": {"usps.com", "usps.gov"},
    "ups": {"ups.com"},
    "fedex": {"fedex.com"},
    "dhl": {"dhl.com", "dhl.de"},
    "irs": {"irs.gov"},
    "venmo": {"venmo.com"},
    "zelle": {"zellepay.com"},
    "cashapp": {"cash.app", "squareup.com"},
    "coinbase": {"coinbase.com"},
    "facebook": {"facebook.com", "facebookmail.com", "meta.com"},
    "instagram": {"instagram.com", "facebookmail.com"},
    "linkedin": {"linkedin.com"},
    "dropbox": {"dropbox.com", "dropboxmail.com"},
    "docusign": {"docusign.com", "docusign.net"},
    "costco": {"costco.com"},
    "walmart": {"walmart.com"},
    "ebay": {"ebay.com"},
    "geeksquad": {"geeksquad.com", "bestbuy.com"},
    "norton": {"norton.com", "nortonlifelock.com", "gen.com"},
    "mcafee": {"mcafee.com"},
    "xfinity": {"xfinity.com", "comcast.net", "comcast.com"},
    "verizon": {"verizon.com", "verizonwireless.com"},
    "steam": {"steampowered.com", "steamcommunity.com"},
}

# Brand names that are also everyday words.
COMMON_WORDS = {"apple", "chase", "steam", "outlook", "norton", "target", "ups", "zelle"}

# How a letter is faked: digits and pairs that read as one letter.
_FAKES = [("rn", "m"), ("vv", "w"), ("cl", "d"), ("0", "o"), ("1", "l"),
          ("3", "e"), ("5", "s"), ("4", "a"), ("7", "t"), ("8", "b"), ("i", "l")]


def _skeleton(name: str) -> str:
    """What a name looks like at a glance: accents gone, fakes undone."""
    s = unicodedata.normalize("NFKD", name.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    for fake, real in _FAKES:
        s = s.replace(fake, real)
    return re.sub(r"[^a-z]", "", s)


def _one_edit(a: str, b: str) -> bool:
    """a and b differ by exactly one letter added, dropped, changed or swapped."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        if len(diff) == 1:
            return True
        return (len(diff) == 2 and diff[1] == diff[0] + 1
                and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    if len(a) > len(b):
        a, b = b, a
    for i in range(len(b)):
        if b[:i] + b[i + 1:] == a:
            return True
    return False


def lookalike(host: str) -> str | None:
    """The brand this host pretends to be, or None.

    Fires on: punycode (an internationalised name that can copy any brand
    letter for letter), a brand's name spelled with fake letters
    (paypa1.com, rnicrosoft.com), one typo away from a longer brand name
    (arnazon.com, paypall.com), a brand's name as a word of another domain
    (paypal-secure.example.net, usps.example-track.com), or a brand's real
    domain used as a subdomain (paypal.com.example.net).
    The brand's own domains never fire. Not as a substring of a word:
    "apple" is in pineapple and "chase" in purchase.
    """
    host = host_of(host)
    if not host:
        return None
    if any(l.startswith("xn--") for l in host.split(".")):
        return "punycode"
    reg = registrable(host)
    if any(reg in real for real in BRANDS.values()):
        return None
    name, _, suffix = reg.partition(".")
    # A brand's country site is its own: amazon.com.au, paypal.co.uk, google.de.
    if name in BRANDS and (suffix in _TWO_PART or re.fullmatch(r"[a-z]{2}", suffix)):
        return None
    # The words of the host left of its public suffix: subdomains and name.
    words = [w for w in re.split(r"[-_.]", host[: len(host) - len(reg)] + name) if w]
    for brand, real in BRANDS.items():
        b = _skeleton(brand)
        # A common word (steam, apple, chase) as one word of a longer name
        # is just the word: kids-steam-camp.org. Only the name itself counts.
        # (paypal.xyz: the brand's name on a domain that is not its own.)
        pool = [name] if brand in COMMON_WORDS else words
        if any(_skeleton(w) == b for w in pool):
            return brand
        # One typo, but not a brand with its first or last letters cut off:
        # cloud.com is not icloud.
        if len(brand) >= 6 and _one_edit(name, brand) \
                and not (len(name) < len(brand) and (brand.startswith(name) or brand.endswith(name))):
            return brand
        if any(host.startswith(d + ".") or ("." + d + ".") in host for d in real):
            return brand
    return None


# ---- links ------------------------------------------------------------------

_HOSTISH = re.compile(r"^(?:https?://)?(?:www\.)?([a-z0-9-]+(?:\.[a-z0-9-]+)+)(?:[/:?#]\S*)?$", re.I)


# File names are not sites: "Form.pdf" linking to a drive is fine. Only
# extensions that are not also a top-level domain sold for phishing (.zip
# and .mov are, so they still count as sites).
FILE_EXT = {"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "csv", "jpg", "jpeg",
            "png", "gif", "heic", "webp", "mp3", "mp4", "wav", "ics", "eml", "odt", "rtf",
            "json", "html", "htm", "pages", "numbers", "key"}


def text_names_host(text: str) -> str | None:
    """The host a link's text names, if the text looks like a URL or a
    domain ("www.parcel.example.com/pay", "https://bank.example"). None for
    ordinary words ("Pay now")."""
    t = (text or "").strip().strip("<>").strip()
    m = _HOSTISH.match(t)
    if not m:
        return None
    host = m.group(1).lower()
    # "Version 2.0" or a price is not a domain: the last label must be letters.
    if not re.fullmatch(r"[a-z]{2,}", host.rsplit(".", 1)[-1]):
        return None
    if host.rsplit(".", 1)[-1] in FILE_EXT and "/" not in t and "://" not in t:
        return None
    return host


def link_mismatch(link: Link) -> bool:
    """The link's text names another site than the one it opens. The sync's
    parser sets link.mismatch; this checks again so a parser gap does not
    hide one."""
    if link.mismatch:
        return True
    named = text_names_host(link.text)
    real = link.host or host_of(link.href)
    if not named or not real:
        return False
    return registrable(named) != registrable(real)


# ---- text for the injection scan ---------------------------------------------

# Letters from other scripts that look like Latin ones. Folded only for the
# injection scan (never for what anyone sees): "іgnоrе" in Cyrillic reads as
# "ignore" to a model.
_CONFUSABLE = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i",
    "ј": "j", "ѕ": "s", "ԁ": "d", "һ": "h", "ӏ": "l", "ԛ": "q", "ԝ": "w", "ɡ": "g",
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H", "О": "O", "Р": "P",
    "С": "C", "Т": "T", "Х": "X", "У": "Y", "І": "I", "Ј": "J", "Ѕ": "S",
    "α": "a", "ο": "o", "ν": "v", "ρ": "p", "ι": "i", "κ": "k", "τ": "t", "υ": "u",
    "Α": "A", "Β": "B", "Ε": "E", "Ζ": "Z", "Η": "H", "Ι": "I", "Κ": "K", "Μ": "M",
    "Ν": "N", "Ο": "O", "Ρ": "P", "Τ": "T", "Υ": "Y", "Χ": "X",
})
_SPACED = re.compile(r"\b(?:\w[ .\-_]){3,}\w\b")


def fold_for_scan(text: str) -> str:
    """Fullwidth and styled letters to plain (NFKC), look-alike letters from
    other scripts to Latin, and l e t t e r - s p a c e d words joined."""
    t = unicodedata.normalize("NFKC", text or "").translate(_CONFUSABLE)
    return _SPACED.sub(lambda m: re.sub(r"[ .\-_]", "", m.group(0)), t)
