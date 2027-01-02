"""interfaces.py -- the seams between the mail service's parts.

SHARED CONTRACT. Each Protocol below is implemented by exactly one part of
the service and used by others. Every
implementation ships with a fake in fakes.py's style so its users can build
and test before it exists. Change this file only in a small PR of its own.

Rules every implementation keeps:
  - Every Store call is scoped to an owner id. One person never sees
    another's data, even by a guessed id: an id from another owner is
    "not found".
  - Nothing here logs mail words, addresses or subjects. Hash ids in logs.
  - Kevin never sends, deletes or moves mail. Only Mailbox does, called by
    the API for a person's tap, or by the spam rule (move to Kevin/Spam).
"""
from __future__ import annotations

import datetime as dt
from typing import Callable, Iterable, Iterator, Protocol, runtime_checkable

from .bookings.booking import Booking
from .models import (
    Account, Address, BlockedSender, Event, Folder, FollowUp, KevinMark, Message, Outgoing,
    OutboxMail, OutboxState, Owner, Page, RawMessage,
    SafetyReport, Settings, Subscription, SyncState, Thread, ThreadSummary, Triage,
)


# ---- Sync: providers, parsing, the sync loop, actions at the provider -----

class ProviderError(Exception):
    """The provider refused or could not be reached. Message is safe to show."""


class MaybeSent(ProviderError):
    """The connection broke while the message went out. It may have arrived."""


class Refused(ProviderError):
    """The server said no to this message. Trying it again won't help."""


class LoginFailed(ProviderError):
    """Wrong or revoked password (Gmail revokes app passwords without warning)."""


@runtime_checkable
class ProviderSession(Protocol):
    """One open connection to one account's IMAP server."""

    tls_group: str | None     # negotiated key exchange, e.g. X25519MLKEM768

    def list_folders(self) -> list[Folder]: ...

    def fetch_since(self, folder: Folder, state: SyncState | None) -> Iterator[RawMessage]:
        """Messages with UID above state.last_uid, in ASCENDING UID order (all
        of them if state is None or UIDVALIDITY changed). Ascending, so sync
        can save last_uid after each stored message and an interrupted first
        sync resumes where it stopped instead of skipping older mail."""

    def fetch_flags(self, folder: Folder, uids: Iterable[int]) -> dict[int, frozenset[str]]: ...

    def idle(self, folder: Folder, timeout_s: int) -> bool:
        """Wait for a change (IMAP IDLE). True if something changed."""

    def set_flags(self, folder: Folder, uid: int, add: set[str], remove: set[str]) -> None: ...

    def move(self, folder: Folder, uid: int, to: Folder) -> None: ...

    def append(self, folder: Folder, rfc822: bytes, flags: set[str]) -> int:
        """Store a message (drafts, sent copies). Returns its UID."""

    def close(self) -> None: ...


@runtime_checkable
class MailProvider(Protocol):
    """IMAP+SMTP for one kind of account. Proton Bridge is just another one."""

    kind: str

    def connect(self, account: Account, password: str) -> ProviderSession:
        """Before every connect (and send), resolve the host and refuse a
        loopback, link-local, private, CGNAT or cluster address unless it is
        on KEVINMAIL_HOST_ALLOWLIST, and connect to the address that was
        checked (no second lookup), so DNS rebinding can't reach the home
        network. Ports: IMAP 993; SMTP 465, or 587 with STARTTLS required.
        Raises ProviderError for a refused host.
        KEVINMAIL_HOST_ALLOWLIST is a comma-separated list of host names,
        matched exactly (case-insensitive, no wildcards) against the account's
        configured host before resolving. A match only skips the private-
        address refusal; the port rules still apply. Empty in production."""

    def send(self, account: Account, password: str, rfc822: bytes,
             recipients: list[str]) -> None: ...


@runtime_checkable
class Parser(Protocol):
    """RFC 822 bytes to a Message: visible text, sanitized HTML, real links."""

    def parse(self, raw: RawMessage, message_id: str, thread_id: str) -> Message: ...


@runtime_checkable
class Mailbox(Protocol):
    """Changes a person asked for, applied at the provider and then the store."""

    def apply(self, owner_id: str, thread_id: str, action: str,
              label: str | None = None) -> ThreadSummary: ...

    def move_message(self, owner_id: str, message_id: str, label: str) -> None:
        """Moves one message, and leaves the rest of its thread."""

    def send(self, owner_id: str, outgoing: Outgoing) -> tuple[str, str]:
        """Returns (message_id, thread_id). Raises MaybeSent when the message can
        be out. After any other error nothing was sent."""

    def compose(self, owner_id: str, outgoing: Outgoing) -> bytes:
        """The whole message, attachments and Bcc included, to send later."""

    def send_composed(self, owner_id: str, account_id: str, rfc822: bytes) -> tuple[str, str]:
        """Sends what compose() gave. Answers and raises as send()."""

    def save_composed(self, owner_id: str, account_id: str, rfc822: bytes) -> tuple[str, str]:
        """Puts what compose() gave in Drafts. Returns (draft_id, thread_id)."""

    def save_draft(self, owner_id: str, outgoing: Outgoing,
                   draft_id: str | None = None) -> str: ...

    def delete_draft(self, owner_id: str, draft_id: str) -> None: ...

    def test_login(self, account: Account, password: str) -> None:
        """Raises LoginFailed or ProviderError."""


# ---- Store: the encrypted copy, the index, credentials --------------------

class NotFound(KeyError):
    """No such thing for this owner."""


@runtime_checkable
class Store(Protocol):
    # accounts and secrets (password encrypted at rest; never returned by the API)
    def add_account(self, account: Account, password: str) -> None: ...
    def accounts(self, owner_id: str) -> list[Account]: ...
    def all_accounts(self) -> list[Account]:
        """For the sync loop only."""
    def account(self, owner_id: str, account_id: str) -> Account: ...
    def password(self, account_id: str) -> str: ...
    def set_password(self, owner_id: str, account_id: str, password: str) -> None:
        """Replace the account's secret. NotFound for another person's account."""
    def update_account(self, account: Account) -> None: ...
    def remove_account(self, owner_id: str, account_id: str) -> None: ...

    # sync bookkeeping
    def sync_state(self, account_id: str, folder_id: str) -> SyncState | None: ...
    def save_sync_state(self, state: SyncState) -> None: ...
    def save_folders(self, account_id: str, folders: list[Folder]) -> None: ...
    def folders(self, owner_id: str, account_id: str) -> list[Folder]: ...

    # mail
    def thread_id_for(self, account_id: str, raw: RawMessage,
                      in_reply_to: str | None, references: list[str]) -> str:
        """Pick the thread: X-GM-THRID when present, else References."""
    def upsert_message(self, raw: RawMessage, message: Message) -> bool:
        """Store body encrypted and index it. True if it was new."""
    def set_flags(self, account_id: str, message_id: str, seen: bool | None = None,
                  starred: bool | None = None, labels: list[str] | None = None) -> None: ...
    def locate(self, owner_id: str, message_id: str) -> tuple[Account, str, int]:
        """(account, folder_id, uid) for acting on a message at the provider."""
    def messages_at(self, account_id: str, folder_id: str) -> dict[int, str]:
        """{uid: message id} for every message stored at this folder. For the
        sync loop, to find mail the provider expunged."""
    def remove_message(self, account_id: str, message_id: str) -> None:
        """Forget a message the provider expunged (the sync loop only; the
        API never deletes). Raises NotFound when it isn't stored."""
    def threads(self, owner_id: str, view: str, account_id: str | None = None,
                folder_id: str | None = None, cursor: str | None = None,
                limit: int = 50) -> Page: ...
    def thread(self, owner_id: str, thread_id: str) -> Thread: ...
    def message(self, owner_id: str, message_id: str) -> Message: ...
    def attachment(self, owner_id: str, message_id: str, attachment_id: str) -> tuple[str, str, bytes]:
        """(filename, content_type, bytes)."""
    def raw_message(self, owner_id: str, message_id: str) -> bytes:
        """The message as it came, before parsing."""
    def search(self, owner_id: str, query: str, filters: dict,
               cursor: str | None = None, limit: int = 50) -> Page: ...

    # Kevin's marks
    def set_mark(self, message_id: str, mark: KevinMark) -> None: ...
    def mark(self, message_id: str) -> KevinMark: ...
    def set_triage(self, thread_id: str, triage: Triage) -> None: ...
    def trust_sender(self, owner_id: str, email: str) -> None: ...
    def is_known_sender(self, owner_id: str, email: str) -> bool:
        """Trusted, or someone the owner has written to."""
    def contacts(self, owner_id: str, limit: int) -> list[Address]:
        """The people the owner has written to, the most recent first."""
    def set_sender_images(self, owner_id: str, email: str, always: bool) -> None:
        """Whether this sender's remote pictures load without asking."""
    def sender_images_allowed(self, owner_id: str, email: str) -> bool: ...
    def has_mail_from(self, owner_id: str, email: str, other_than: str) -> bool:
        """The owner already has mail from this address, besides message
        other_than. Only mail already screened as OK or safe counts."""

    # senders the person is done with (unwanted.py, unsubscribe.py)
    def block_sender(self, owner_id: str, email: str, at: dt.datetime) -> None: ...
    def unblock_sender(self, owner_id: str, email: str) -> None: ...
    def is_blocked(self, owner_id: str, email: str) -> bool: ...
    def blocked_senders(self, owner_id: str) -> list[BlockedSender]:
        """The last one blocked first."""
    def subscriptions(self, owner_id: str, since: dt.datetime) -> list[Subscription]:
        """Who sent list mail since then, the most frequent first. Spam and
        phishing don't count."""
    def newest_list_mail(self, owner_id: str, account_id: str, email: str) -> Message:
        """The newest message from this sender that says how to unsubscribe,
        and that is not a trick. Raises NotFound."""
    def set_unsubscribed(self, owner_id: str, account_id: str, email: str,
                         at: dt.datetime) -> None: ...
    def end_unsubscribed(self, owner_id: str, account_id: str, email: str) -> None:
        """The person wants this sender's list mail again."""
    def is_unsubscribed(self, owner_id: str, account_id: str, email: str) -> bool: ...

    # per-person settings
    def settings(self, owner_id: str) -> Settings: ...
    def save_settings(self, owner_id: str, settings: Settings) -> None: ...

    # what still has to go to Kevin's inbox (memory/feed.py)
    def queue_for_memory(self, owner_id: str, message_id: str, change: str) -> None: ...
    def memory_queue(self) -> list[tuple[str, str, str]]:
        """(owner id, message id, change) of all that waits, oldest first."""
    def leave_memory_queue(self, message_id: str, change: str) -> None:
        """Take a message off the list, unless another change came meanwhile."""

    # sent mail that nobody answered (nudges.py)
    def unanswered(self, owner_id: str, sent_after: dt.datetime,
                   sent_before: dt.datetime) -> list[Message]:
        """Sent messages from that time that are still the newest in their
        thread, newest first. Drafts, trash and spam don't count as newer."""
    def conversation(self, owner_id: str, thread_id: str) -> Thread:
        """The thread without its drafts, trash and spam, by the same rule as
        unanswered(). NotFound when nothing is left."""
    def follow_up(self, owner_id: str, message_id: str) -> FollowUp | None:
        """What Kevin said about this message, or None when he hasn't read it."""
    def save_follow_up(self, owner_id: str, message_id: str, follow_up: FollowUp) -> None: ...
    def dismiss_follow_up(self, owner_id: str, message_id: str) -> None:
        """Raises NotFound when there is none for this message."""

    # mail with a calendar file that Kevin Calendar still has to see (invitations/feed.py)
    def queue_for_calendar(self, owner_id: str, message_id: str) -> None: ...
    def calendar_queue(self) -> list[tuple[str, str]]:
        """(owner id, message id) of all that waits, oldest first."""
    def leave_calendar_queue(self, message_id: str) -> None: ...

    # sends that came with an Idempotency-Key, so a second try sends nothing
    def start_send(self, owner_id: str, key: str) -> dict | None:
        """None: go on and send. Else the earlier send with this key."""
    def finish_send(self, owner_id: str, key: str, message_id: str,
                    thread_id: str) -> None: ...
    def forget_send(self, owner_id: str, key: str) -> None:
        """Nothing was sent, so the same key may try again."""

    # mail the home server sends later (outbox.py)
    def add_to_outbox(self, mail: OutboxMail, rfc822: bytes) -> bool:
        """False when its id is there already."""
    def change_outbox(self, mail: OutboxMail, was: OutboxState) -> bool:
        """Save mail over the one with its id, if that one is still in state
        was. Mail that is sent or cancelled loses its content."""
    def outbox_mail(self, owner_id: str, mail_id: str) -> OutboxMail: ...
    def outbox_content(self, owner_id: str, mail_id: str) -> bytes: ...
    def outbox(self, owner_id: str) -> list[OutboxMail]:
        """What still has to go out, the next to go first."""
    def outbox_in_state(self, state: OutboxState) -> list[OutboxMail]:
        """Everyone's, for the outbox worker only."""

    # threads that are away until a time (snooze.py)
    def snooze_thread(self, owner_id: str, thread_id: str, until: dt.datetime) -> None:
        """Raises NotFound when the thread is not theirs."""
    def end_snooze(self, owner_id: str, thread_id: str) -> None: ...
    def wake_thread(self, owner_id: str, thread_id: str, woke_at: dt.datetime) -> None:
        """It came back: from now on it is listed as if it arrived at woke_at."""
    def snoozed_until(self, owner_id: str, thread_id: str) -> dt.datetime | None:
        """None as well when it is back in the inbox before its time."""
    def snoozes(self) -> list[tuple[str, str, dt.datetime]]:
        """Everyone's (owner id, thread id, until), soonest first. For the
        snooze worker only."""

    # threads whose new answers skip the inbox (mutes.py)
    def mute_thread(self, owner_id: str, thread_id: str) -> None:
        """Raises NotFound when the thread is not theirs."""
    def unmute_thread(self, owner_id: str, thread_id: str) -> None: ...
    def is_muted(self, owner_id: str, thread_id: str) -> bool: ...


# ---- Kevin and safety ------------------------------------------------------

class KevinBusy(Exception):
    """Kevin is down or the GPU queue is full. The API answers 503."""


@runtime_checkable
class Safety(Protocol):
    """Rules, no AI. Runs before Kevin sees anything."""

    def check(self, owner_id: str, message: Message) -> SafetyReport: ...


@runtime_checkable
class Kevin(Protocol):
    """The mail-helper entry in LibreChat (tool-less). Returns words only."""

    def summarize(self, owner_id: str, thread: Thread) -> dict:
        """KevinSummary as in openapi.yaml."""
    def suggest_replies(self, owner_id: str, thread: Thread) -> list[str]: ...
    def write(self, owner_id: str, instruction: str, prompt: str | None,
              draft: str | None, thread: Thread | None) -> str: ...
    def proofread(self, owner_id: str, text: str) -> list[dict]: ...
    def ask(self, owner_id: str, question: str,
            account_id: str | None = None) -> tuple[str, list[Message]]:
        """An answer from the person's own mail, and the emails it came from
        (none when nothing answers it). ValueError for an unusable question."""
    def screen(self, owner_id: str, message: Message, report: SafetyReport,
               spam_level: str = "normal", phishing_level: str = "normal") -> KevinMark:
        """Spam and phishing verdict for one new message. The levels are from
        models.SPAM_LEVELS and models.PHISHING_LEVELS. The verdict is Kevin's
        own; the caller drops one the person's level does not allow."""
    def triage(self, owner_id: str, thread: Thread) -> Triage: ...
    def find_bookings(self, owner_id: str, message: Message, home_zone: str) -> list[Booking]:
        """Flights, stays, tables and tickets that the message's words tell of."""
    def follow_up(self, owner_id: str, thread: Thread) -> FollowUp:
        """Does the person's own last message still need an answer, and what
        could they write to ask again?"""
    def brief(self, threads: list[ThreadSummary]) -> str:
        """A few sentences on the threads that need the person, for the daily
        briefing."""
    def explain_crash(self, owner_id: str, report: dict) -> str:
        """What most likely went wrong, from a debug report the app sent
        (its log lines, never mail)."""


# Called by the sync loop for each new message, after it is stored. Kevin
# provides the implementation (screen, triage, the spam rule) and queues the
# work so sync never waits on the GPU.
NewMessageHook = Callable[[str, Message], None]


# ---- API: login and the live connection ------------------------------------

@runtime_checkable
class Auth(Protocol):
    def who(self, bearer_token: str) -> Owner | None:
        """Ask LibreChat GET /api/user. Cached briefly. None means 401."""


@runtime_checkable
class EventBus(Protocol):
    def publish(self, event: Event) -> None: ...
    def subscribe(self, owner_id: str, last_event_id: str | None) -> Iterator[tuple[str, Event]]:
        """Replays from last_event_id (24 h), then blocks for new ones."""


Clock = Callable[[], dt.datetime]
