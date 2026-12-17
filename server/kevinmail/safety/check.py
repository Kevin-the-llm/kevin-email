"""check.py -- RuleSafety, the Safety in interfaces.py. Rules only, no AI.

For each new message, before Kevin sees anything:
  1. Sender checks (rules.py): Authentication-Results, Reply-To, lookalike
     domains, link text naming another site, first-time sender.
  2. The injection prescan (prescan.py over injection_rules.py), on the
     visible text and on the text a reader would never see.
  3. kevin_text: the only words of the message Kevin may get. Visible text,
     invisible characters gone, every link cut down to "[link to host]" so
     Kevin can neither copy a link nor be fooled by its words, capped.

Nothing here logs mail words, addresses or subjects.
"""
from __future__ import annotations

import re

from ..interfaces import Store
from ..logjson import hid, log
from ..models import Message, SafetyReport, Signal
from ..kevin.meter import Meter, NullMeter
from . import injection_rules, prescan, rules, visible

# Kevin gets at most this much of one message. A thread's prompt adds them up
# (kevin/prompts.py cuts again), so a 50 kB newsletter cannot fill the window.
KEVIN_TEXT_MAX = 6000

_URL = re.compile(r"(?:https?://|www\.)[^\s<>()\[\]\"']+", re.I)
_MAILTO = re.compile(r"mailto:([^\s<>()\[\]\"']+)", re.I)


def _marker(host: str) -> str:
    host = (host or "?").lower()
    return "[link to %s]" % (host[4:] if host.startswith("www.") else host)


def kevin_text(message: Message) -> str:
    """Visible text for a prompt: no invisible marks, links as their REAL host.

    A link's words can lie ("https://www.parcel.example.com/pay" opening
    pay-fee.example.xyz). Each link the parser found is shown by where it
    really goes: link text that is an address is replaced by the real host,
    and words ("Update address") get the real host after them. Addresses
    left in the text are cut down to their host.
    """
    text, _ = visible.strip_invisible(message.body_text or "")
    text = text.replace("\x00", "")     # ours below marks held parts
    held: list[str] = []

    def hold(s: str) -> str:
        held.append(s)
        return "\x00%d\x00" % (len(held) - 1)

    for link in message.links:
        words = (link.text or "").strip()
        real = link.host or rules.host_of(link.href)
        if not words or not real or words not in text:
            continue
        if rules.text_names_host(words) or _URL.fullmatch(words):
            text = text.replace(words, hold(_marker(real)), 1)
        else:
            text = text.replace(words, hold("%s %s" % (words, _marker(real))), 1)
    text = _MAILTO.sub(lambda m: "[address at %s]" % (rules.host_of(m.group(1)) or "?"), text)
    text = _URL.sub(lambda m: _marker(rules.host_of(m.group(0))), text)
    text = re.sub("\x00(\\d+)\x00", lambda m: held[int(m.group(1))], text)
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > KEVIN_TEXT_MAX:
        text = text[:KEVIN_TEXT_MAX].rstrip() + " [...]"
    return text


def hidden_report(message: Message) -> dict:
    """The prescan's report of text no reader sees.

    From the parser's HiddenText when it gives one (contract field
    Message.hidden, added in a separate PR). Until then, from body_html if
    it still has the hidden parts; a sanitized body_html with them already
    gone gives an empty report, and only the visible text is scored.
    """
    hidden = getattr(message, "hidden", None)
    if hidden is not None:
        return {"hidden_text": hidden.text, "hidden_chars": hidden.chars,
                "invisible_chars": hidden.invisible_chars,
                "plain_not_shown": list(hidden.plain_not_shown)}
    report = {"invisible_chars": visible.strip_invisible(message.body_text or "")[1]}
    if message.body_html:
        _, rep = visible.visible_text(message.body_html)
        report["hidden_text"] = rep["hidden_text"]
        report["hidden_chars"] = rep["hidden_chars"]
        report["invisible_chars"] += rep["invisible_chars"]
    return report


def sender_signals(store: Store | None, owner_id: str, message: Message) -> list[Signal]:
    out = list(rules.auth_signals(message.auth_results))
    if rules.reply_to_differs(message.from_, message.reply_to):
        out.append(Signal.REPLY_TO_DIFFERS)
    hosts = [message.from_.email]
    if message.reply_to:
        hosts.append(message.reply_to.email)
    hosts += [l.host or l.href for l in message.links]
    if any(rules.lookalike(h) for h in hosts if h):
        out.append(Signal.LOOKALIKE_DOMAIN)
    if any(rules.link_mismatch(l) for l in message.links):
        out.append(Signal.LINK_MISMATCH)
    if store is not None and not _known(store, owner_id, message):
        out.append(Signal.FIRST_TIME_SENDER)
    return out


def _known(store: Store, owner_id: str, message: Message) -> bool:
    """Not a first-time sender: trusted, written to, one of the person's own
    addresses, or mail from them has come before (newsletters, shops, school)."""
    email = (message.from_.email or "").lower()
    if not email:
        return False
    if store.is_known_sender(owner_id, email):
        return True
    if any(a.email.lower() == email for a in store.accounts(owner_id)):
        return True
    return store.has_mail_from(owner_id, email, message.id)


class RuleSafety:
    """Safety. store answers "first-time sender"; None skips that check."""

    def __init__(self, store: Store | None = None, meter: Meter | None = None):
        self.store = store
        self.meter = meter or NullMeter()

    def check(self, owner_id: str, message: Message) -> SafetyReport:
        signals = sender_signals(self.store, owner_id, message)
        # Web addresses out first: a long tracking link is not an encoded
        # message to Kevin (the "long encoded blob" rule), and Kevin never
        # sees addresses anyway.
        # Everything of the message's own that reaches a prompt is scanned:
        # the sender's name, the subject, attachment names and the text.
        names = " ".join(a.filename for a in message.attachments)
        scanned = _URL.sub(" ", "\n".join([
            message.from_.name or "", (message.reply_to.name if message.reply_to else "") or "",
            message.subject or "", names, message.body_text or ""]))
        report = hidden_report(message)
        report["hidden_text"] = rules.fold_for_scan(report.get("hidden_text") or "")
        report["plain_not_shown"] = [rules.fold_for_scan(l) for l in report.get("plain_not_shown") or []]
        result = prescan.score(rules.fold_for_scan(scanned), report, injection_rules)
        quarantined = result["verdict"] == "hold"
        if result["verdict"] in ("hold", "flag"):
            signals.append(Signal.INJECTION_SUSPECTED)
        self.meter.observe("kevinmail_injection_score", result["score"])
        if quarantined:
            self.meter.inc("kevinmail_quarantined_total")
        if signals:
            # Rule names only: they are ours, not the sender's words.
            log("safety_signals", message=hid(message.id), owner=hid(owner_id),
                signals=[s.value for s in signals], injection=result["score"])
        return SafetyReport(
            signals=_unique(signals),
            injection_score=float(result["score"]),
            kevin_text="" if quarantined else kevin_text(message),
            quarantined=quarantined,
        )


def _unique(signals):
    seen, out = set(), []
    for s in signals:
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


# Combinations that are phishing by the rules alone, whatever Kevin says.
# A forged From (DMARC fail) with a reason to click or answer elsewhere, or a
# copied brand with a link that lies about where it goes.
def rules_say_phishing(signals: list[Signal]) -> bool:
    s = set(signals)
    if Signal.DMARC_FAIL in s and s & {Signal.LINK_MISMATCH, Signal.LOOKALIKE_DOMAIN, Signal.REPLY_TO_DIFFERS}:
        return True
    if Signal.LOOKALIKE_DOMAIN in s and Signal.LINK_MISMATCH in s:
        return True
    return False
