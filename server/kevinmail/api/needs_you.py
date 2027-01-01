"""needs_you.py -- the answer for Kevin's morning summary: who needs the person.

Another of Kevin's services asks, with the secret they share. It gets a count,
and a name and a few of Kevin's words for the first threads. Never a subject or
the mail itself.
"""
from __future__ import annotations

import hmac

from ..kevin import guard, prompts
from ..models import ThreadSummary

THREADS_TOLD = 3
MAX_NAME_LETTERS = 40
MAX_WORDS_LETTERS = 80
NO_NAME = "Someone"
NO_WORDS = "wrote to you"


def has_secret(given: str, secret: str | None) -> bool:
    """True when the caller is one of Kevin's services. Without a secret, nobody is."""
    if not secret:
        return False
    return hmac.compare_digest(given.encode(), secret.encode())


def answer(threads: list[ThreadSummary], own_addresses: set[str]) -> dict:
    """The JSON for the threads that need the person, newest first."""
    told = []
    for thread in threads[:THREADS_TOLD]:
        name = sender_name(thread, own_addresses)
        told.append({"from": name, "what": what_it_needs(thread, name)})
    return {"count": len(threads), "threads": told}


def sender_name(thread: ThreadSummary, own_addresses: set[str]) -> str:
    """Who wrote, and not the person, who may have started the thread."""
    others = [address for address in thread.participants
              if address.email.lower() not in own_addresses]
    if not others:
        return NO_NAME
    newest = others[-1]
    # The sender chooses this name, so it may hold a web address.
    name, _links_removed = guard.scrub_links(guard.plain(newest.name))
    return prompts.one_line(name, MAX_NAME_LETTERS) or newest.email or NO_NAME


def what_it_needs(thread: ThreadSummary, name: str) -> str:
    """Kevin's to-do for the thread, else his reason."""
    if thread.triage is None:
        return NO_WORDS
    if thread.triage.todo:
        words = thread.triage.todo.removeprefix("To do: ")
    else:
        # "Dana: Dana asked you" would say the name twice.
        words = thread.triage.why.removeprefix(name.split()[0] + " ")
    return prompts.one_line(words, MAX_WORDS_LETTERS) or NO_WORDS
