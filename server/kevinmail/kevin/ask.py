"""ask.py -- finds the emails that may answer a question about the inbox.

The search index knows words, not meaning. So Kevin first names words that the
email could hold (MailKevin.ask in service.py), and this file looks for each
word and puts the emails with the most telling ones first.
"""
from __future__ import annotations

from typing import Callable

from ..interfaces import Store
from ..models import Message, SafetyReport, Signal, Verdict
from ..safety.check import rules_say_phishing
from ..store import textindex
from . import prompts

QUESTION_MAX = 500
# What Kevin reads for one answer. Five parts of this size fit in BLOCK_CHARS.
MESSAGES_TO_READ = 5
PART_CHARS = 2600
HITS_PER_WORD = 40
MESSAGES_TO_CHECK = 25
SHORTEST_WORD = 3
MAX_WORDS = 20

# English question words say nothing about the email. In other languages they
# only weigh little, because many emails hold them.
QUESTION_WORDS = frozenset("""
a about am an and any are at be been by can come comes could did do does email emails for from
get go had has have how i if in inbox is it its mail me message my of on or our say says send
sent should tell that the their them there they this to us was we were what when where which
who whom whose why will with would you your
""".split())


def words_to_find(question: str, suggested: list[str]) -> list[str]:
    """The words to look for: those of the question first, then Kevin's."""
    found = []
    for word in textindex.tokens(" ".join([question, *suggested])):
        is_useful = len(word) >= SHORTEST_WORD or not word.isascii() or word.isdigit()
        if is_useful and word not in QUESTION_WORDS and word not in found:
            found.append(word)
    return found[:MAX_WORDS]


def find_messages(store: Store, owner_id: str, words: list[str],
                  account_id: str | None) -> list[Message]:
    """Emails that hold any of the words, the best first."""
    filters = {"account": account_id} if account_id else {}
    messages: dict[str, Message] = {}
    scores: dict[str, float] = {}
    for word in words:
        hits = store.search(owner_id, word, filters, limit=HITS_PER_WORD).items
        for message in hits:
            messages[message.id] = message
            # A word in few emails tells more than one in many.
            scores[message.id] = scores.get(message.id, 0) + 1 / len(hits)

    def rank(message: Message):
        return scores[message.id], message.date

    return sorted(messages.values(), key=rank, reverse=True)


def pick_readable(messages: list[Message], check: Callable[[Message], SafetyReport],
                  verdict_of: Callable[[Message], Verdict]) -> list[tuple[Message, SafetyReport]]:
    """The best few that Kevin may read, oldest first, as in a thread."""
    picked = []
    for message in messages[:MESSAGES_TO_CHECK]:
        report = check(message)
        if may_read(verdict_of(message), report):
            picked.append((message, report))
        if len(picked) == MESSAGES_TO_READ:
            break
    picked.sort(key=lambda pair: pair[0].date)
    return picked


def may_read(verdict: Verdict, report: SafetyReport) -> bool:
    """Here Kevin picks the email and not the person, so the bar is higher than
    for a summary: nothing bad, and nothing that seems to give an AI orders."""
    if report.quarantined or verdict in (Verdict.SPAM, Verdict.PHISHING):
        return False
    if verdict == Verdict.SAFE:
        return True
    if Signal.INJECTION_SUSPECTED in report.signals or rules_say_phishing(report.signals):
        return False
    if verdict == Verdict.OK:
        return True
    # Never screened, as most mail from before the account was added. It counts
    # when the rules find nothing odd, and a sender who is new is odd.
    return not report.signals


def part_about(words: list[str], report: SafetyReport) -> SafetyReport:
    """The report with only the part of the text around the words, so that a
    long newsletter does not push out the other emails."""
    text = prompts.strip_quoted(report.kevin_text)
    if len(text) > PART_CHARS:
        text, _highlights = textindex.snippet(text, " ".join(words), PART_CHARS)
    return SafetyReport(report.signals, report.injection_score, text, report.quarantined)
