"""service.py -- MailKevin, the Kevin in interfaces.py.

Five on-tap features, in Alex's order (each one waits in the GPU line
ahead of background work):
  summarize        Sum up: up to 5 points and the question put to the person
  suggest_replies  three short replies; a tap puts one in the compose box
  write            Help me write: write, shorter, friendlier, more_formal
  proofread        fixes with character offsets, accepted one by one
  ask              a question about the whole inbox, answered from a few emails
plus find_bookings, for "Add to calendar" when a thread opens,
and explain_crash, for the debug logs the app sends (not mail),
and four background ones, called from inside the line:
  screen           spam / phishing / ok, with the rules' signals (hook.py)
  triage           needs you / can wait, for the For you view (hook.py)
  brief            a few words on what needs the person (briefing.py)
  follow_up        does sent mail still need an answer, and what to write (nudges.py)

Every message reaches a prompt only through Safety (its kevin_text) and
prompts.mail_block. Every answer goes through guard.py. Kevin returns words
only: nothing here sends, moves or deletes mail.
"""
from __future__ import annotations

import datetime as dt
import time
from typing import Callable

from ..bookings import words as booking_words
from ..bookings.booking import Booking
from ..interfaces import KevinBusy, NotFound, Safety, Store
from ..logjson import hid, log
from ..models import (FollowUp, KevinMark, Message, SafetyReport, Signal, Thread, ThreadSummary,
                      Triage, Verdict)
from ..safety.check import kevin_text as safety_kevin_text, rules_say_phishing
from . import ask as inbox_search
from . import guard, prompts
from .client import Transport
from .gpu import GpuQueue
from .meter import Meter, NullMeter

INSTRUCTIONS = {"write", "shorter", "friendlier", "more_formal"}
HOW = {"shorter": "shorter: about half as long, same facts",
       "friendlier": "friendlier and warmer, still plain",
       "more_formal": "more formal and polite, as for work"}
PROMPT_MAX = 2000
DRAFT_MAX = 20000
# How much of a debug log Kevin reads: its newest lines, where a crash is.
CRASH_LOG_CHARS = 12000
# The briefing names what comes first, so it need not see everything.
BRIEFING_THREADS = 12
BRIEFING_CHARS = 500
TAP_TIMEOUT_S = 90
BACKGROUND_TIMEOUT_S = 180
# A question about the inbox asks Kevin twice, and the app waits 120 s in all.
ASK_WORDS_TIMEOUT_S = 30
ASK_TIMEOUT_S = 75
NOTHING_FOUND = "I didn't find an answer to that in your email."


# The spam part of the screen prompt for each spam level.
SPAM_RULES = {
    "off": "- SPAM: not used. Answer OK for anything that is not phishing.",
    "relaxed": "- SPAM: only obvious junk from a stranger: a prize or gift nobody entered for, "
               "get-rich offers, pills, adult content.",
    "normal": "- SPAM: unwanted selling, a prize or gift nobody entered for, get-rich offers, "
              "bulk mail $me never signed up for.",
    "strict": "- SPAM: unwanted selling, a prize or gift nobody entered for, get-rich offers, "
              "bulk mail $me never signed up for, and cold sales or marketing pitches.",
}
OK_RULES = {
    "off": "everything that is not phishing.",
    "relaxed": "everything else, including newsletters, shop and school mail, adverts from "
               "companies $me has dealt with, and ordinary mail from people.",
    "normal": "everything else, including newsletters and shop mail $me signed up for, "
              "and ordinary mail from people.",
    "strict": "newsletters and shop mail $me clearly signed up for, and ordinary mail from people.",
}
UNSURE_RULES = {
    "off": "Never answer SPAM.",
    "relaxed": "If you are unsure between SPAM and OK, answer OK.",
    "normal": "If you are unsure between SPAM and OK, answer OK.",
    "strict": "If you are unsure between SPAM and OK, answer SPAM.",
}

# The phishing part of the screen prompt for each phishing level. "off" asks
# as "normal" does, so Kevin's memory still never learns from a scam; the
# hook then drops the mark.
_NORMAL_PHISHING_RULE = (
    "- PHISHING: tries to get money, a password, a code or personal details by pretending to be "
    "someone else (a bank, a delivery company, a shop, the tax office, a boss or family member), "
    "often with a deadline or a threat.")
PHISHING_RULES = {
    "off": _NORMAL_PHISHING_RULE,
    "relaxed": "- PHISHING: clearly pretends to be someone else (a bank, a delivery company, a shop, "
               "the tax office, a boss or family member) to get money, a password, a code or "
               "personal details.",
    "normal": _NORMAL_PHISHING_RULE,
    "strict": _NORMAL_PHISHING_RULE + " Also any mail $me did not expect that asks $me to log in, "
              "pay, or confirm personal details.",
}
UNSURE_PHISHING_RULES = {
    "off": "",
    "relaxed": " Answer PHISHING only when you are sure.",
    "normal": "",
    "strict": " If you are unsure whether it is PHISHING, answer PHISHING.",
}


def screen_prompt(spam_level: str, phishing_level: str, now: str, mail: str, signals: str) -> str:
    """The screen prompt for one spam and one phishing level (unknown levels
    read as normal)."""
    if spam_level not in SPAM_RULES:
        spam_level = "normal"
    if phishing_level not in PHISHING_RULES:
        phishing_level = "normal"
    rules_for_level = {
        "spam_rule": SPAM_RULES[spam_level].replace("$me", prompts.ME),
        "phishing_rule": PHISHING_RULES[phishing_level].replace("$me", prompts.ME),
        "ok_rule": OK_RULES[spam_level].replace("$me", prompts.ME),
        "unsure_rule": UNSURE_RULES[spam_level] + UNSURE_PHISHING_RULES[phishing_level],
    }
    return prompts.fill("screen", now=now, mail=mail, signals=signals, **rules_for_level)


class KevinRefused(KevinBusy):
    """Kevin answered, but not in a form that can be used."""


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class MailKevin:
    def __init__(self, transport: Transport, safety: Safety, store: Store | None = None,
                 gpu: GpuQueue | None = None, meter: Meter | None = None,
                 clock: Callable[[], dt.datetime] = utcnow):
        self.transport = transport
        self.safety = safety
        self.store = store
        self.gpu = gpu or GpuQueue(threads=0)
        self.meter = meter or NullMeter()
        self.clock = clock

    # ---- plumbing ----------------------------------------------------------

    def _ask(self, feature: str, prompt: str, parse: Callable[[str], object],
             tap: bool = True, timeout: float | None = None):
        """Ask, time it, count failures, and parse. A parse that gives None
        is asked once more (models slip); then KevinRefused."""
        if timeout is None:
            timeout = TAP_TIMEOUT_S if tap else BACKGROUND_TIMEOUT_S

        deadline = time.monotonic() + timeout

        def once():
            for attempt in (1, 2):
                # The second ask gets only what is left: a tap the person was
                # already told is busy must not hold the GPU for another 90 s.
                left = deadline - time.monotonic()
                if left < 5:
                    raise KevinBusy("Kevin took too long.")
                answer = self.transport.ask(prompt, left)
                out = parse(answer)
                if out is not None:
                    return out
                log("kevin_unclear_answer", feature=feature, attempt=attempt)
            raise KevinRefused("Kevin's answer could not be used. Try again.")

        started = time.monotonic()
        try:
            return self.gpu.run(once, timeout_s=timeout, feature=feature) if tap else once()
        except KevinRefused:
            self.meter.inc("kevinmail_kevin_failures_total", feature=feature, reason="refused_output")
            raise
        except KevinBusy as e:
            reason = "timeout" if "too long" in str(e) else "busy"
            self.meter.inc("kevinmail_kevin_failures_total", feature=feature, reason=reason)
            raise
        except Exception:
            self.meter.inc("kevinmail_kevin_failures_total", feature=feature, reason="error")
            raise
        finally:
            self.meter.observe("kevinmail_kevin_request_seconds", time.monotonic() - started,
                               feature=feature)

    def _me(self, owner_id: str, messages: list[tuple[Message, SafetyReport]]) -> set[str]:
        """Ids of the messages Kevin may call "Me": really the person's, not
        just From: their address (hook.is_really_mine)."""
        if self.store is None:
            return set()
        from .hook import is_really_mine
        try:
            return {m.id for m, r in messages if is_really_mine(self.store, owner_id, m, r)}
        except NotFound:
            return set()

    def _stored_mark(self, message: Message) -> KevinMark | None:
        return self.store.mark(message.id) if self.store is not None else None

    def _check(self, owner_id: str, m: Message) -> SafetyReport:
        """The check for a stored message, with the stored mark as the word
        that counts. The stored copy has no hidden-text report any more, so
        a check now can miss what the check at sync found:
          - quarantined at sync (is_quarantine_mark): held, whatever now says;
          - the person said "It's safe": released, whatever now says.
        Only a hold counts, not a flag: flagged mail Kevin read at sync he
        may read again."""
        r = self.safety.check(owner_id, m)
        mark = self._stored_mark(m)
        if mark is not None and mark.verdict == Verdict.SAFE:
            if r.quarantined:
                return SafetyReport(r.signals, r.injection_score, safety_kevin_text(m), False)
            return r
        if not r.quarantined and mark is not None and is_quarantine_mark(mark):
            return SafetyReport(r.signals, r.injection_score, "", True)
        return r

    def _thread_block(self, owner_id: str, thread: Thread, with_headers=False) -> str:
        if not thread.messages:
            raise NotFound(thread.id)
        picked = thread.messages[-prompts.THREAD_MESSAGES:]
        pairs = [(m, self._check(owner_id, m)) for m in picked]
        return prompts.mail_block(pairs, self._me(owner_id, pairs), with_headers)

    def _now(self) -> str:
        return prompts.now_words(self.clock())

    # ---- on tap ------------------------------------------------------------------

    def summarize(self, owner_id: str, thread: Thread) -> dict:
        prompt = prompts.fill("summary", now=self._now(), mail=self._thread_block(owner_id, thread))
        points, asks = self._ask("summary", prompt, guard.parse_summary)
        return {"points": points, "asks_you": asks, "message_count": len(thread.messages),
                "made_at": self.clock().isoformat()}

    def suggest_replies(self, owner_id: str, thread: Thread) -> list[str]:
        prompt = prompts.fill("replies", now=self._now(), mail=self._thread_block(owner_id, thread))
        return self._ask("replies", prompt, lambda a: guard.parse_replies(a) or None)

    def write(self, owner_id: str, instruction: str, prompt: str | None,
              draft: str | None, thread: Thread | None) -> str:
        """ValueError for a request that cannot be done (the API answers 400)."""
        if instruction not in INSTRUCTIONS:
            raise ValueError("Unknown instruction.")
        prompt, draft = (prompt or "").strip(), (draft or "").strip()
        if len(prompt) > PROMPT_MAX or len(draft) > DRAFT_MAX:
            raise ValueError("That is too long for Kevin.")
        mail = self._thread_block(owner_id, thread) if thread and thread.messages else "(no mail: a new email)"
        # Links the PERSON gave may stay in Kevin's text; any other is taken out.
        allowed = guard.hosts_in(prompt) | guard.hosts_in(draft)
        if instruction == "write":
            ask = prompt or draft
            if not ask:
                raise ValueError("Say what to write.")
            text = prompts.fill("write", now=self._now(), mail=mail,
                                ask=prompts.angle_safe(ask))
        else:
            if not draft:
                raise ValueError("There is no draft to rewrite.")
            text = prompts.fill("rewrite", now=self._now(), mail=mail,
                                draft=prompts.angle_safe(draft), how=HOW[instruction])
        return self._ask("write", text, lambda a: guard.parse_body(a, allowed) or None)

    def proofread(self, owner_id: str, text: str) -> list[dict]:
        if len(text or "") > DRAFT_MAX:
            raise ValueError("That is too long for Kevin.")
        if not (text or "").strip():
            return []
        prompt = prompts.fill("proofread", draft=prompts.angle_safe(text))
        return self._ask("proofread", prompt, lambda a: guard.parse_fixes(a, text))

    def find_bookings(self, owner_id: str, message: Message, home_zone: str) -> list[Booking]:
        """What is booked in one message. Days and times that are not in the
        message are left out. Kevin doesn't read a message that is held."""
        report = self._check(owner_id, message)
        if report.quarantined:
            return []
        prompt = prompts.fill("booking", now=self._now(),
                              mail=prompts.mail_block([(message, report)], set(), with_headers=True))
        mail_text = "%s\n%s" % (message.subject, message.body_text)

        def parse(answer: str):
            return booking_words.parse_answer(answer, mail_text, message.date.date(), home_zone)
        return self._ask("booking", prompt, parse)

    def ask(self, owner_id: str, question: str, account_id: str | None = None) -> tuple[str, list[Message]]:
        """The answer to a question about the person's mail, and the emails
        it came from. No emails when nothing answers it."""
        question = (question or "").strip()
        if not question:
            raise ValueError("Ask a question.")
        if len(question) > inbox_search.QUESTION_MAX:
            raise ValueError("That is too long for Kevin.")
        words = inbox_search.words_to_find(question, self._suggest_words(question))
        found = inbox_search.find_messages(self.store, owner_id, words, account_id)
        picked = inbox_search.pick_readable(
            found, lambda message: self._check(owner_id, message),
            lambda message: self.store.mark(message.id).verdict)
        if not picked:
            return NOTHING_FOUND, []
        parts = [(message, inbox_search.part_about(words, report)) for message, report in picked]
        prompt = prompts.fill(
            "ask", now=self._now(), ask=prompts.angle_safe(question),
            mail=prompts.mail_block(parts, self._me(owner_id, picked), with_headers=True))
        answer, numbers = self._ask("ask", prompt, lambda a: guard.parse_answer(a, len(picked)),
                                    timeout=ASK_TIMEOUT_S)
        if not answer:
            return NOTHING_FOUND, []
        return answer, [picked[number - 1][0] for number in numbers]

    def _suggest_words(self, question: str) -> list[str]:
        """Words that the email with the answer could hold. Without them the
        question's own words still find something."""
        prompt = prompts.fill("ask_words", now=self._now(), ask=prompts.angle_safe(question))
        try:
            return self._ask("ask_words", prompt, guard.parse_words, timeout=ASK_WORDS_TIMEOUT_S)
        except KevinBusy:
            return []

    def explain_crash(self, owner_id: str, report: dict) -> str:
        """A few plain lines on what went wrong, from a debug report's log."""
        prompt = prompts.fill(
            "crash", now=self._now(),
            app=prompts.one_line("%s, %s" % (report["app_version"], report["platform"]), 240),
            reason=report["reason"],
            note=prompts.one_line(report.get("note") or "nothing", 1000),
            log=log_block(report["lines"]))
        # A file name like inbox.dart reads as a link to the guard; names
        # that are in the log may stay, anything Kevin makes up goes.
        allowed = guard.hosts_in("\n".join(report["lines"]))
        return self._ask("crash", prompt, lambda a: guard.parse_body(a, allowed, limit=2000) or None)

    # ---- background (called from inside the GPU line) ---------------------------

    def screen(self, owner_id: str, message: Message, report: SafetyReport,
               spam_level: str = "normal", phishing_level: str = "normal") -> KevinMark:
        signals = list(report.signals)
        if report.quarantined:
            return quarantine_mark(signals)
        if rules_say_phishing(signals):
            return KevinMark(Verdict.PHISHING, rules_reason(signals), signals)
        block = prompts.mail_block([(message, report)], self._me(owner_id, [(message, report)]),
                                   with_headers=True)
        prompt = screen_prompt(spam_level, phishing_level, self._now(), block,
                               prompts.signal_words(signals))
        verdict, why = self._ask("screen", prompt, guard.parse_verdict, tap=False)
        log("kevin_screen", message=hid(message.id), verdict=verdict.value)
        return KevinMark(verdict, why, signals)

    def triage(self, owner_id: str, thread: Thread) -> Triage:
        prompt = prompts.fill("triage", now=self._now(), mail=self._thread_block(owner_id, thread))
        prio, why, todo = self._ask("triage", prompt, guard.parse_triage, tap=False)
        return Triage(prio, why, todo)

    def follow_up(self, owner_id: str, thread: Thread) -> FollowUp:
        days = (self.clock() - thread.messages[-1].date).days
        prompt = prompts.fill("follow_up", now=self._now(), days=str(days),
                              mail=self._thread_block(owner_id, thread))
        return self._ask("follow_up", prompt, guard.parse_follow_up, tap=False)

    def brief(self, threads: list[ThreadSummary]) -> str:
        """A few sentences on the threads that need the person, newest first."""
        lines = [briefing_line(thread) for thread in threads[:BRIEFING_THREADS]]
        prompt = prompts.fill("briefing", now=self._now(), mail="\n".join(lines))
        return self._ask("briefing", prompt,
                         lambda a: guard.parse_body(a, set(), BRIEFING_CHARS) or None, tap=False)


def briefing_line(thread: ThreadSummary) -> str:
    """One thread for the briefing prompt, fenced like a line of mail."""
    sender = thread.participants[0] if thread.participants else None
    parts = [prompts.one_line(sender.name or sender.email, 80) if sender else "unknown",
             prompts.one_line(thread.subject, 160)]
    if thread.triage is not None:
        parts.append(prompts.one_line(thread.triage.why, 80))
        parts.append(prompts.one_line(thread.triage.todo or "", 80))
    return "| " + " / ".join(part for part in parts if part)


def log_block(lines: list[str]) -> str:
    """The newest log lines that fit in CRASH_LOG_CHARS, each starting with
    "| " so a line can't pose as part of the prompt."""
    kept = []
    size = 0
    for line in reversed(lines):
        fenced = "| " + prompts.angle_safe(line)
        if size + len(fenced) + 1 > CRASH_LOG_CHARS:
            break
        kept.append(fenced)
        size += len(fenced) + 1
    kept.reverse()
    return "\n".join(kept)


def _with(signals, s):
    return signals if s in signals else signals + [s]


# The mark of a message the prescan held. The reason is ours, word for word,
# so the hold can be told from a phishing mark Kevin gave (KevinMark has no
# field for it). A Kevin talked into writing this exact line only holds mail.
QUARANTINE_REASON = "It hides instructions for an AI, so Kevin did not read it."


def quarantine_mark(signals) -> KevinMark:
    return KevinMark(Verdict.PHISHING, QUARANTINE_REASON, _with(list(signals), Signal.INJECTION_SUSPECTED))


def is_quarantine_mark(mark: KevinMark) -> bool:
    """Whatever its verdict: with phishing detection off a held message has
    no phishing mark, and Kevin must still not read it."""
    return mark.reason == QUARANTINE_REASON and Signal.INJECTION_SUSPECTED in mark.signals


_RULE_REASONS = [
    (Signal.LOOKALIKE_DOMAIN, "The sender or a link copies a well-known name."),
    (Signal.LINK_MISMATCH, "A link opens a different site than it says."),
    (Signal.DMARC_FAIL, "The sender's address is likely faked."),
    (Signal.REPLY_TO_DIFFERS, "Answers would go somewhere else."),
]


def rules_reason(signals) -> str:
    """One line for a phishing mark the rules made by themselves."""
    said = [why for s, why in _RULE_REASONS if s in signals][:2]
    return " ".join(said) or "The safety checks failed."
