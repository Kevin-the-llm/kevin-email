"""models.py -- the shapes every part of the mail service passes around.

SHARED CONTRACT. Owned by no single part: change it only in a small PR of
its own. The API's JSON shapes
live in shared/api/openapi.yaml; these are the inside-the-service shapes,
kept close to them so the API layer is a plain mapping.

Plain dataclasses, stdlib only.
"""
from __future__ import annotations

import dataclasses as dc
import datetime as dt
import enum


class ProviderKind(str, enum.Enum):
    GMAIL = "gmail"
    IMAP = "imap"
    PROTON_BRIDGE = "proton_bridge"   # reserved; not built yet


class AccountStatus(str, enum.Enum):
    SYNCING = "syncing"
    CONNECTED = "connected"
    LOGIN_FAILED = "login_failed"
    OFFLINE = "offline"


class Verdict(str, enum.Enum):
    CHECKING = "checking"
    OK = "ok"
    SPAM = "spam"
    PHISHING = "phishing"
    SAFE = "safe"
    NONE = "none"


class Signal(str, enum.Enum):
    DMARC_FAIL = "dmarc_fail"
    SPF_FAIL = "spf_fail"
    DKIM_FAIL = "dkim_fail"
    REPLY_TO_DIFFERS = "reply_to_differs"
    LOOKALIKE_DOMAIN = "lookalike_domain"
    LINK_MISMATCH = "link_mismatch"
    FIRST_TIME_SENDER = "first_time_sender"
    INJECTION_SUSPECTED = "injection_suspected"


class Priority(str, enum.Enum):
    NEEDS_YOU = "needs_you"
    CAN_WAIT = "can_wait"


# The label spam goes to. A normal Gmail label, so it shows in Gmail too.
KEVIN_SPAM_LABEL = "Kevin/Spam"


@dc.dataclass(frozen=True)
class Owner:
    """A person, as LibreChat knows them. Every store call is scoped to one."""
    id: str
    name: str


@dc.dataclass(frozen=True)
class Address:
    email: str
    name: str = ""


@dc.dataclass
class Account:
    id: str
    owner_id: str
    kind: ProviderKind
    email: str
    display_name: str
    username: str
    imap_host: str
    imap_port: int = 993
    smtp_host: str = ""
    smtp_port: int = 465
    status: AccountStatus = AccountStatus.SYNCING
    last_sync: dt.datetime | None = None
    provider_tls_group: str | None = None
    sender_name: str | None = None        # on mail it sends. None: not chosen or found yet
    signature: str = ""                   # plain text, put in by the app


@dc.dataclass(frozen=True)
class Folder:
    """A mailbox at the provider. For Gmail, labels are folders."""
    id: str                 # stable inside the account, e.g. the IMAP name
    account_id: str
    name: str
    role: str               # inbox|sent|drafts|trash|archive|spam|kevin_spam|starred|label
    unread: int = 0


@dc.dataclass(frozen=True)
class SyncState:
    """Where sync left off in one folder (IMAP UIDVALIDITY + highest UID)."""
    account_id: str
    folder_id: str
    uidvalidity: int
    last_uid: int


@dc.dataclass(frozen=True)
class RawMessage:
    """One message as fetched, before parsing."""
    account_id: str
    folder_id: str
    uid: int
    rfc822: bytes
    flags: frozenset[str] = frozenset()
    gmail_thread_id: str | None = None    # X-GM-THRID when the provider has it
    gmail_labels: tuple[str, ...] = ()    # X-GM-LABELS when the provider has it


@dc.dataclass(frozen=True)
class Link:
    text: str
    href: str
    host: str
    mismatch: bool


@dc.dataclass(frozen=True)
class Attachment:
    id: str
    filename: str
    content_type: str
    size: int


HIDDEN_TEXT_MAX = 4000
PLAIN_LINE_MAX = 500


@dc.dataclass(frozen=True)
class HiddenText:
    """What the parser left out of body_text because no reader would see it
    (safety/visible.py's report). For the injection check only: never shown
    to Kevin or the person, never logged, and NEVER STORED -- the
    NewMessageHook gets it on the Message the sync loop just parsed.
    Serializers (dc.asdict, JSON, the store) must drop Message.hidden: the
    field carries metadata {"secret": True} to say so."""
    # The attacker's words stay out of repr(), so a log line, an exception
    # or a failing test never prints them. text is cut to HIDDEN_TEXT_MAX.
    text: str = dc.field(default="", repr=False)
    chars: int = 0                      # how many characters were hidden
    invisible_chars: int = 0            # zero-width and direction marks removed
    plain_not_shown: tuple[str, ...] = dc.field(default=(), repr=False)   # text/plain lines the HTML never shows

    def __post_init__(self):
        if len(self.text) > HIDDEN_TEXT_MAX:
            object.__setattr__(self, "text", self.text[:HIDDEN_TEXT_MAX])
        if sum(len(l) for l in self.plain_not_shown) > HIDDEN_TEXT_MAX:
            # Cut the line that crosses the limit rather than drop it: one
            # long junk line first must not hide the lines after it entirely.
            # Each line is cut to PLAIN_LINE_MAX first, so the lines after a
            # junk line still fit in the budget.
            kept, used = [], 0
            for line in (l[:PLAIN_LINE_MAX] for l in self.plain_not_shown):
                room = HIDDEN_TEXT_MAX - used
                if room <= 0:
                    break
                kept.append(line[:room])
                used += len(kept[-1])
            object.__setattr__(self, "plain_not_shown", tuple(kept))


@dc.dataclass
class Message:
    """A parsed message. body_text is VISIBLE text only (hidden text stripped)."""
    id: str
    thread_id: str
    account_id: str
    message_id_header: str
    from_: Address
    to: list[Address]
    cc: list[Address]
    date: dt.datetime
    subject: str
    body_text: str
    bcc: list[Address] = dc.field(default_factory=list)   # own mail only
    body_html: str | None = None          # already sanitized
    reply_to: Address | None = None
    in_reply_to: str | None = None
    references: list[str] = dc.field(default_factory=list)
    links: list[Link] = dc.field(default_factory=list)
    attachments: list[Attachment] = dc.field(default_factory=list)
    remote_images: int = 0
    seen: bool = False
    starred: bool = False
    labels: list[str] = dc.field(default_factory=list)
    auth_results: str = ""                # the raw Authentication-Results header
    list_unsubscribe: str | None = None
    # Set by the parser for the first check only. None means UNKNOWN, not
    # clean: a stored message never has it, so a later check must rely on
    # the stored KevinMark for what the first check found.
    hidden: HiddenText | None = dc.field(default=None, repr=False, compare=False,
                                         metadata={"secret": True})


@dc.dataclass
class KevinMark:
    verdict: Verdict = Verdict.CHECKING
    reason: str = ""
    signals: list[Signal] = dc.field(default_factory=list)


@dc.dataclass
class Triage:
    priority: Priority
    why: str = ""
    todo: str | None = None


@dc.dataclass(frozen=True)
class FollowUp:
    """What Kevin said about one sent message that nobody answered."""
    is_wanted: bool             # False: it needs no answer
    why: str = ""
    text: str = ""              # the follow-up he suggests, without a greeting
    is_dismissed: bool = False


@dc.dataclass(frozen=True)
class QuickAction:
    kind: str           # unsubscribe|track_package
    label: str
    url: str | None = None


@dc.dataclass
class ThreadSummary:
    id: str
    account_id: str
    subject: str
    participants: list[Address]
    snippet: str
    last_date: dt.datetime
    unread: bool
    starred: bool
    has_attachment: bool
    message_count: int
    labels: list[str]
    kevin: KevinMark
    triage: Triage | None = None
    quick_action: QuickAction | None = None
    recipients: list[Address] | None = None    # Sent and Drafts views only
    snoozed_until: dt.datetime | None = None
    muted: bool = False


@dc.dataclass
class Thread:
    id: str
    account_id: str
    subject: str
    labels: list[str]
    messages: list[Message]


@dc.dataclass(frozen=True)
class Nudge:
    """A sent message that still waits for an answer, as the app shows it."""
    message: Message
    follow_up: FollowUp


@dc.dataclass(frozen=True)
class BlockedSender:
    address: str
    blocked_at: dt.datetime


@dc.dataclass(frozen=True)
class Subscription:
    """A sender of list mail to one account, with their mail of late."""
    account_id: str
    sender: Address
    recent_count: int
    last_date: dt.datetime
    unsubscribed_at: dt.datetime | None = None


@dc.dataclass(frozen=True)
class Page:
    """One page of anything, with an opaque cursor for the next."""
    items: list
    next_cursor: str | None = None


@dc.dataclass(frozen=True)
class SafetyReport:
    """What the rules found, and the text Kevin may see.

    kevin_text is the message as DATA for a prompt: visible text only,
    scored by injection_rules, links reduced to their real hosts.
    """
    signals: list[Signal]
    injection_score: float
    kevin_text: str
    quarantined: bool      # too hostile to show Kevin at all


@dc.dataclass(frozen=True)
class CalendarPart:
    """An invitation, or an answer to one, that goes with a mail (RFC 6047)."""
    method: str            # REQUEST|CANCEL|REPLY
    ics: str


TEXT_STYLES = ("bold", "italic", "underline", "strikethrough")


@dc.dataclass(frozen=True)
class TextFormat:
    """A styled part of a text. Counts characters, and end is not in it."""
    start: int
    end: int
    style: str              # one of TEXT_STYLES


@dc.dataclass(frozen=True)
class Quote:
    """The message whose original goes under what the person wrote."""
    message_id: str
    start: int              # where the quoted part of body_text starts


@dc.dataclass
class Outgoing:
    account_id: str
    to: list[Address]
    subject: str
    body_text: str
    cc: list[Address] = dc.field(default_factory=list)
    bcc: list[Address] = dc.field(default_factory=list)
    in_reply_to: str | None = None
    forward_of: str | None = None
    uploads: list[str] = dc.field(default_factory=list)
    draft_id: str | None = None
    calendar: CalendarPart | None = None
    formats: list[TextFormat] | None = None     # None: from an app that sends plain text only
    quote: Quote | None = None

    @property
    def own_text(self) -> str:
        """What the person wrote, without the message quoted under it."""
        if self.quote is None:
            return self.body_text
        return self.body_text[:self.quote.start].rstrip()

    @property
    def quoted_text(self) -> str:
        if self.quote is None:
            return ""
        return self.body_text[self.quote.start:]


class OutboxState(str, enum.Enum):
    WAITING = "waiting"         # for its time, or for the next try
    SENDING = "sending"
    CANCELLING = "cancelling"   # on its way back to Drafts
    FAILED = "failed"           # nothing was sent, and nobody tries again
    UNCLEAR = "unclear"         # it may have been sent
    SENT = "sent"
    CANCELLED = "cancelled"


@dc.dataclass(frozen=True)
class OutboxMail:
    """A message that the home server sends later. The message itself is
    kept beside it (Store.outbox_content)."""
    id: str
    owner_id: str
    account_id: str
    send_at: dt.datetime
    to: list[Address]
    subject: str
    snippet: str
    state: OutboxState = OutboxState.WAITING
    is_scheduled: bool = False      # the person chose the time
    draft_id: str | None = None     # the draft it was written in, to remove
    tries: int = 0
    problem: str = ""               # why it is not sent yet, for the person


# How long a sent message can be taken back, in seconds. As in Gmail.
UNDO_SEND_CHOICES = (5, 10, 20, 30)

# How readily Kevin calls mail spam, and how readily phishing. The two are
# chosen apart: spam marks tidy the Inbox, phishing marks turn links off.
SPAM_LEVELS = ("off", "relaxed", "normal", "strict")
PHISHING_LEVELS = ("off", "relaxed", "normal", "strict")


@dc.dataclass
class Settings:
    background_reading: bool = True
    spam_level: str = "normal"
    phishing_level: str = "normal"
    briefing: bool = True
    briefing_time: str = "08:00"
    theme: str = "system"
    nudges: bool = True
    undo_send_s: int = 5
    swipe_left: str = "archive"
    swipe_right: str = "archive"
    keyboard_shortcuts: bool = True


@dc.dataclass(frozen=True)
class Briefing:
    """The daily briefing: the mail of the last day, counted by thread."""
    made_at: dt.datetime
    text: str               # empty when Kevin could not write one
    needs_you: int
    can_wait: int
    spam: int


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


@dc.dataclass(frozen=True)
class Event:
    """A server-sent event. Ids and marks only, never mail words.

    at is when it happened, set when it is made, so an event replayed after
    a reconnect (Last-Event-ID) keeps its real time."""
    type: str          # thread.new|thread.updated|thread.removed|mark.updated|account.status|briefing.ready|outbox.changed|resync
    owner_id: str
    account_id: str | None = None
    thread_id: str | None = None
    message_id: str | None = None
    mark: KevinMark | None = None
    account_status: AccountStatus | None = None
    at: dt.datetime = dc.field(default_factory=_now)
