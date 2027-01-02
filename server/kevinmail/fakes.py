"""fakes.py -- stand-ins for every seam in interfaces.py.

So each part can be built and tested on its own. A fake keeps
the contract's rules that matter to its callers (owner scoping, NotFound,
KevinBusy) and nothing else: no encryption, no IMAP, no model.

Owned jointly: when a part changes the real thing's behaviour in a way
callers can see, it updates its fake in the same PR.
"""
from __future__ import annotations

import dataclasses as dc
import datetime as dt
import itertools
import queue
import threading

from .interfaces import KevinBusy, LoginFailed, NotFound
from .models import (
    KEVIN_SPAM_LABEL, Account, BlockedSender, Event, Folder, FollowUp, KevinMark, OutboxMail, OutboxState, Owner, Page,
    Priority, ProviderKind,
    RawMessage, SafetyReport, Settings, Subscription, Thread, ThreadSummary, Triage, Verdict,
)


class FakeAuth:
    def __init__(self, tokens: dict[str, Owner] | None = None):
        self.tokens = tokens or {"alex-token": Owner("u_alex", "Alex")}

    def who(self, bearer_token: str) -> Owner | None:
        return self.tokens.get(bearer_token)


class FakeStore:
    """In memory. Threads by thread_id; no index, search is a substring match.
    Views go by the parser's label words: inbox, sent, drafts, trash, Kevin/Spam."""

    def __init__(self):
        self._accounts: dict[str, Account] = {}
        self._passwords: dict[str, str] = {}
        self._folders: dict[str, list[Folder]] = {}
        self._sync: dict[tuple[str, str], SyncState] = {}
        self._messages: dict[str, Message] = {}
        self._where: dict[str, tuple[str, int]] = {}
        self._raw: dict[str, bytes] = {}
        self._marks: dict[str, KevinMark] = {}
        self._triage: dict[str, Triage] = {}
        self._trusted: set[tuple[str, str]] = set()
        self._image_senders: set[tuple[str, str]] = set()
        self._blocked: dict[tuple[str, str], dt.datetime] = {}
        self._unsubscribed: dict[tuple[str, str, str], dt.datetime] = {}
        self._settings: dict[str, Settings] = {}
        self._memory_queue: dict[str, tuple[str, str]] = {}
        self._calendar_queue: dict[str, str] = {}
        self._sends: dict[tuple[str, str], dict] = {}
        self._follow_ups: dict[tuple[str, str], FollowUp] = {}
        self._outbox: dict[str, tuple[OutboxMail, bytes]] = {}
        self._snoozes: dict[str, tuple[str, dt.datetime]] = {}
        self._woke_at: dict[str, dt.datetime] = {}
        self._mutes: dict[str, str] = {}

    # accounts
    def add_account(self, account, password):
        self._accounts[account.id] = account
        self._passwords[account.id] = password

    def accounts(self, owner_id):
        return [a for a in self._accounts.values() if a.owner_id == owner_id]

    def all_accounts(self):
        return list(self._accounts.values())

    def account(self, owner_id, account_id):
        a = self._accounts.get(account_id)
        if not a or a.owner_id != owner_id:
            raise NotFound(account_id)
        return a

    def password(self, account_id):
        return self._passwords[account_id]

    def set_password(self, owner_id, account_id, password):
        self.account(owner_id, account_id)
        self._passwords[account_id] = password

    def update_account(self, account):
        self._accounts[account.id] = account

    def remove_account(self, owner_id, account_id):
        self.account(owner_id, account_id)
        del self._accounts[account_id]
        self._passwords.pop(account_id, None)
        self._folders.pop(account_id, None)
        for key in [k for k in self._sync if k[0] == account_id]:
            del self._sync[key]
        for mid in [m for m, msg in self._messages.items() if msg.account_id == account_id]:
            tid = self._messages.pop(mid).thread_id
            self._where.pop(mid, None)
            self._marks.pop(mid, None)
            self._triage.pop(tid, None)

    # sync
    def sync_state(self, account_id, folder_id):
        return self._sync.get((account_id, folder_id))

    def save_sync_state(self, state):
        self._sync[(state.account_id, state.folder_id)] = state

    def save_folders(self, account_id, folders):
        self._folders[account_id] = folders

    def folders(self, owner_id, account_id):
        self.account(owner_id, account_id)
        return self._folders.get(account_id, [])

    # mail
    def thread_id_for(self, account_id, raw, in_reply_to, references):
        if raw.gmail_thread_id:
            return "t_" + raw.gmail_thread_id
        for ref in [*references, in_reply_to]:
            for m in self._messages.values():
                if ref and m.account_id == account_id and m.message_id_header == ref:
                    return m.thread_id
        # A UID is unique only within one folder, so the folder is part of it.
        return "t_%s_%s_%d" % (account_id, raw.folder_id, raw.uid)

    def upsert_message(self, raw, message):
        new = message.id not in self._messages
        # As the real store: Message.hidden is never kept.
        self._messages[message.id] = dc.replace(message, hidden=None)
        self._where[message.id] = (raw.folder_id, raw.uid)
        self._raw[message.id] = raw.rfc822
        self._marks.setdefault(message.id, KevinMark())
        return new

    def set_flags(self, account_id, message_id, seen=None, starred=None, labels=None):
        m = self._messages[message_id]
        if seen is not None:
            m.seen = seen
        if starred is not None:
            m.starred = starred
        if labels is not None:
            m.labels = labels

    def _owned(self, owner_id, message_id):
        m = self._messages.get(message_id)
        if not m or self._accounts[m.account_id].owner_id != owner_id:
            raise NotFound(message_id)
        return m

    def locate(self, owner_id, message_id):
        m = self._owned(owner_id, message_id)
        folder, uid = self._where[message_id]
        return self._accounts[m.account_id], folder, uid

    def messages_at(self, account_id, folder_id):
        found = {}
        for message_id, (folder, uid) in self._where.items():
            if folder == folder_id and self._messages[message_id].account_id == account_id:
                found[uid] = message_id
        return found

    def remove_message(self, account_id, message_id):
        m = self._messages.get(message_id)
        if m is None or m.account_id != account_id:
            raise NotFound(message_id)
        thread_id = m.thread_id
        del self._messages[message_id]
        del self._where[message_id]
        self._marks.pop(message_id, None)
        # As the real store: an emptied thread loses its triage too.
        if not self._thread_in_use(thread_id):
            self._triage.pop(thread_id, None)
            self._snoozes.pop(thread_id, None)
            self._mutes.pop(thread_id, None)

    def _thread_in_use(self, thread_id):
        for other in self._messages.values():
            if other.thread_id == thread_id:
                return True
        return False

    def _thread_messages(self, owner_id, thread_id):
        ms = [m for m in self._messages.values()
              if m.thread_id == thread_id and self._accounts[m.account_id].owner_id == owner_id]
        if not ms:
            raise NotFound(thread_id)
        return sorted(ms, key=lambda m: m.date)

    def _summary(self, owner_id, thread_id):
        ms = self._thread_messages(owner_id, thread_id)
        last = ms[-1]
        return ThreadSummary(
            id=thread_id, account_id=last.account_id, subject=last.subject,
            participants=list({m.from_.email: m.from_ for m in ms}.values()),
            snippet=last.body_text[:140],
            last_date=max(last.date, self._woke_at.get(thread_id, last.date)),
            unread=any(not m.seen for m in ms), starred=any(m.starred for m in ms),
            has_attachment=any(m.attachments for m in ms), message_count=len(ms),
            labels=sorted({lab for m in ms for lab in m.labels}),
            kevin=self._marks.get(last.id, KevinMark()),
            triage=self._triage.get(thread_id),
            snoozed_until=self.snoozed_until(owner_id, thread_id),
            muted=self.is_muted(owner_id, thread_id))

    def threads(self, owner_id, view, account_id=None, folder_id=None, cursor=None, limit=50):
        ids = {m.thread_id for m in self._messages.values()
               if self._accounts[m.account_id].owner_id == owner_id
               and (account_id is None or m.account_id == account_id)
               and (view != "folder" or self._where[m.id][0] == folder_id)}
        out = [s for s in (self._summary(owner_id, t) for t in ids) if self._in_view(s, view)]
        out.sort(key=lambda s: s.last_date, reverse=True)
        if view == "for_you":   # needs_you first, then newest first (stable sort)
            out.sort(key=lambda s: 0 if s.triage and s.triage.priority == Priority.NEEDS_YOU else 1)
        start = int(cursor or 0)
        page = out[start:start + limit]
        nxt = str(start + limit) if start + limit < len(out) else None
        return Page(page, nxt)

    @staticmethod
    def _is_archived(labels):
        """Out of the inbox and not spam, trash or only your own mail.
        Rougher than the real store, which looks at each message."""
        if "inbox" in labels or KEVIN_SPAM_LABEL.casefold() in labels:
            return False
        own_or_dead = {"sent", "drafts", "trash", "spam"}
        return not labels & own_or_dead

    @staticmethod
    def _in_view(s, view):
        # Label words as the parser emits and the store reads
        # them: inbox, sent, drafts, trash, spam, important, plus Kevin/Spam.
        # Compared casefolded, as the real store does.
        labels = {lab.casefold() for lab in s.labels}
        spam = KEVIN_SPAM_LABEL.casefold() in labels
        return {
            "for_you": "inbox" in labels and not spam,
            "inbox": "inbox" in labels and not spam,
            "archived": FakeStore._is_archived(labels) and s.snoozed_until is None,
            "snoozed": s.snoozed_until is not None and not spam,
            "all": not spam and "trash" not in labels,
            "unread": s.unread and not spam,
            "starred": s.starred,
            "sent": "sent" in labels,
            "drafts": "drafts" in labels,
            "kevin_spam": spam,
            "trash": "trash" in labels,
            "folder": True,
        }[view]

    def thread(self, owner_id, thread_id):
        ms = self._thread_messages(owner_id, thread_id)
        return Thread(thread_id, ms[-1].account_id, ms[-1].subject,
                      sorted({lab for m in ms for lab in m.labels}), ms)

    def message(self, owner_id, message_id):
        return self._owned(owner_id, message_id)

    def raw_message(self, owner_id, message_id):
        self._owned(owner_id, message_id)
        return self._raw[message_id]

    def attachment(self, owner_id, message_id, attachment_id):
        self._owned(owner_id, message_id)
        raise NotFound(attachment_id)

    def search(self, owner_id, query, filters, cursor=None, limit=50):
        q = query.lower()
        hits = [m for m in self._messages.values()
                if self._accounts[m.account_id].owner_id == owner_id
                and (q in m.subject.lower() or q in m.body_text.lower())]
        return Page(hits[:limit], None)

    # marks
    def set_mark(self, message_id, mark):
        self._marks[message_id] = mark

    def mark(self, message_id):
        return self._marks.get(message_id, KevinMark())

    def set_triage(self, thread_id, triage):
        self._triage[thread_id] = triage

    def trust_sender(self, owner_id, email):
        self._trusted.add((owner_id, email.lower()))

    def is_known_sender(self, owner_id, email):
        return (owner_id, email.lower()) in self._trusted

    def contacts(self, owner_id, limit):
        newest_first = sorted(self._messages.values(), key=lambda m: m.date, reverse=True)
        found = {}
        for message in newest_first:
            is_own = self._accounts[message.account_id].owner_id == owner_id
            if not is_own or "sent" not in message.labels:
                continue
            for recipient in [*message.to, *message.cc]:
                found.setdefault(recipient.email.lower(), recipient)
        return list(found.values())[:limit]

    def set_sender_images(self, owner_id, email, always):
        if always:
            self._image_senders.add((owner_id, email.lower()))
        else:
            self._image_senders.discard((owner_id, email.lower()))

    def sender_images_allowed(self, owner_id, email):
        return (owner_id, email.lower()) in self._image_senders

    def has_mail_from(self, owner_id, email, other_than):
        email = (email or "").lower()
        for message in self._messages.values():
            if message.id == other_than or self._accounts[message.account_id].owner_id != owner_id:
                continue
            if self._marks.get(message.id, KevinMark()).verdict not in (Verdict.OK, Verdict.SAFE):
                continue
            if email and (message.from_.email or "").lower() == email:
                return True
        return False

    # senders the person is done with
    def block_sender(self, owner_id, email, at):
        self._blocked[(owner_id, email.lower())] = at

    def unblock_sender(self, owner_id, email):
        self._blocked.pop((owner_id, email.lower()), None)

    def is_blocked(self, owner_id, email):
        return (owner_id, email.lower()) in self._blocked

    def blocked_senders(self, owner_id):
        found = []
        for (owner, email), blocked_at in self._blocked.items():
            if owner == owner_id:
                found.append(BlockedSender(email, blocked_at))
        found.sort(key=lambda blocked: blocked.blocked_at, reverse=True)
        return found

    def set_unsubscribed(self, owner_id, account_id, email, at):
        self._unsubscribed[(owner_id, account_id, email.lower())] = at

    def end_unsubscribed(self, owner_id, account_id, email):
        self._unsubscribed.pop((owner_id, account_id, email.lower()), None)

    def is_unsubscribed(self, owner_id, account_id, email):
        return (owner_id, account_id, email.lower()) in self._unsubscribed

    def _list_mail(self, owner_id, since=None):
        """List mail that is not spam or phishing, the newest first."""
        found = []
        for message in self._messages.values():
            is_own = self._accounts[message.account_id].owner_id == owner_id
            is_hostile = self.mark(message.id).verdict in (Verdict.SPAM, Verdict.PHISHING)
            is_recent = since is None or message.date >= since
            if is_own and message.list_unsubscribe and is_recent and not is_hostile:
                found.append(message)
        found.sort(key=lambda message: message.date, reverse=True)
        return found

    def subscriptions(self, owner_id, since):
        by_sender = {}
        for message in self._list_mail(owner_id, since):
            key = (owner_id, message.account_id, message.from_.email.lower())
            by_sender.setdefault(key, []).append(message)
        found = []
        for key, messages in by_sender.items():
            newest = messages[0]
            found.append(Subscription(newest.account_id, newest.from_, len(messages), newest.date,
                                      self._unsubscribed.get(key)))
        found.sort(key=lambda subscription: -subscription.recent_count)
        return found

    def newest_list_mail(self, owner_id, account_id, email):
        for message in self._list_mail(owner_id):
            if message.account_id == account_id and message.from_.email.lower() == email.lower():
                return message
        raise NotFound(email)

    # settings
    def settings(self, owner_id):
        return self._settings.get(owner_id, Settings())

    def save_settings(self, owner_id, settings):
        self._settings[owner_id] = settings

    # sent mail that nobody answered
    def unanswered(self, owner_id, sent_after, sent_before):
        found = []
        for message in self._messages.values():
            is_own = self._accounts[message.account_id].owner_id == owner_id
            if is_own and "sent" in message.labels and sent_after <= message.date <= sent_before:
                if self.conversation(owner_id, message.thread_id).messages[-1] is message:
                    found.append(message)
        return sorted(found, key=lambda message: message.date, reverse=True)

    def conversation(self, owner_id, thread_id):
        left_out = {"drafts", "trash", "spam", KEVIN_SPAM_LABEL}
        thread = self.thread(owner_id, thread_id)
        kept = [message for message in thread.messages if not left_out & set(message.labels)]
        if not kept:
            raise NotFound(thread_id)
        return dc.replace(thread, messages=kept)

    def follow_up(self, owner_id, message_id):
        return self._follow_ups.get((owner_id, message_id))

    def save_follow_up(self, owner_id, message_id, follow_up):
        self._owned(owner_id, message_id)
        self._follow_ups[(owner_id, message_id)] = follow_up

    def dismiss_follow_up(self, owner_id, message_id):
        if (owner_id, message_id) not in self._follow_ups:
            raise NotFound(message_id)
        found = self._follow_ups[(owner_id, message_id)]
        self._follow_ups[(owner_id, message_id)] = dc.replace(found, is_dismissed=True)

    # sends that came with an Idempotency-Key
    def start_send(self, owner_id, key):
        if (owner_id, key) in self._sends:
            return self._sends[(owner_id, key)]
        self._sends[(owner_id, key)] = {"state": "started", "message_id": None, "thread_id": None}
        return None

    def finish_send(self, owner_id, key, message_id, thread_id):
        self._sends[(owner_id, key)] = {
            "state": "sent", "message_id": message_id, "thread_id": thread_id}

    def forget_send(self, owner_id, key):
        self._sends.pop((owner_id, key), None)

    # mail the home server sends later
    def add_to_outbox(self, mail, rfc822):
        if mail.id in self._outbox:
            return False
        self._outbox[mail.id] = (mail, rfc822)
        return True

    def change_outbox(self, mail, was):
        current, rfc822 = self._outbox[mail.id]
        if current.state != was or current.owner_id != mail.owner_id:
            return False
        if mail.state in (OutboxState.SENT, OutboxState.CANCELLED):
            mail, rfc822 = dc.replace(mail, to=[], subject="", snippet="", problem=""), b""
        self._outbox[mail.id] = (mail, rfc822)
        return True

    def outbox_mail(self, owner_id, mail_id):
        mail, _ = self._outbox.get(mail_id, (None, b""))
        if mail is None or mail.owner_id != owner_id:
            raise NotFound(mail_id)
        return mail

    def outbox_content(self, owner_id, mail_id):
        self.outbox_mail(owner_id, mail_id)
        rfc822 = self._outbox[mail_id][1]
        if not rfc822:
            raise NotFound(mail_id)
        return rfc822

    def outbox(self, owner_id):
        is_out = (OutboxState.SENT, OutboxState.CANCELLED)
        found = [mail for mail, _ in self._outbox.values()
                 if mail.owner_id == owner_id and mail.state not in is_out]
        return sorted(found, key=lambda mail: mail.send_at)

    def outbox_in_state(self, state):
        found = [mail for mail, _ in self._outbox.values() if mail.state == state]
        return sorted(found, key=lambda mail: mail.send_at)

    # threads that are away until a time
    def snooze_thread(self, owner_id, thread_id, until):
        self._thread_messages(owner_id, thread_id)
        self._snoozes[thread_id] = (owner_id, until)
        self._woke_at.pop(thread_id, None)

    def end_snooze(self, owner_id, thread_id):
        snoozed_by, _ = self._snoozes.get(thread_id, (None, None))
        if snoozed_by == owner_id:
            del self._snoozes[thread_id]

    def wake_thread(self, owner_id, thread_id, woke_at):
        self.end_snooze(owner_id, thread_id)
        self._woke_at[thread_id] = woke_at

    def snoozed_until(self, owner_id, thread_id):
        snoozed_by, until = self._snoozes.get(thread_id, (None, None))
        if snoozed_by != owner_id:
            return None
        for message in self._thread_messages(owner_id, thread_id):
            if "inbox" in [label.casefold() for label in message.labels]:
                return None
        return until

    def snoozes(self):
        found = [(owner_id, thread_id, until)
                 for thread_id, (owner_id, until) in self._snoozes.items()]
        return sorted(found, key=lambda snooze: snooze[2])

    # threads whose new answers skip the inbox
    def mute_thread(self, owner_id, thread_id):
        self._thread_messages(owner_id, thread_id)
        self._mutes[thread_id] = owner_id

    def unmute_thread(self, owner_id, thread_id):
        if self.is_muted(owner_id, thread_id):
            del self._mutes[thread_id]

    def is_muted(self, owner_id, thread_id):
        return self._mutes.get(thread_id) == owner_id

    # what still has to go to Kevin's inbox
    def queue_for_memory(self, owner_id, message_id, change):
        self._memory_queue.pop(message_id, None)
        self._memory_queue[message_id] = (owner_id, change)

    def memory_queue(self):
        return [(owner_id, message_id, change)
                for message_id, (owner_id, change) in self._memory_queue.items()]

    def leave_memory_queue(self, message_id, change):
        waiting = self._memory_queue.get(message_id)
        if waiting is not None and waiting[1] == change:
            del self._memory_queue[message_id]

    # what Kevin Calendar still has to see
    def queue_for_calendar(self, owner_id, message_id):
        self._calendar_queue[message_id] = owner_id

    def calendar_queue(self):
        return [(owner_id, message_id) for message_id, owner_id in self._calendar_queue.items()]

    def leave_calendar_queue(self, message_id):
        self._calendar_queue.pop(message_id, None)


class FakeSession:
    tls_group = "X25519MLKEM768"

    def __init__(self, account_id: str, messages: list[bytes]):
        self.account_id = account_id
        self.inbox = Folder("INBOX", account_id, "Inbox", "inbox")
        self.messages = messages

    def list_folders(self):
        return [self.inbox]

    def fetch_since(self, folder, state):
        last = state.last_uid if state else 0
        for uid, raw in enumerate(self.messages, start=1):
            if uid > last:
                yield RawMessage(self.account_id, folder.id, uid, raw)

    def fetch_flags(self, folder, uids):
        return {u: frozenset() for u in uids}

    def idle(self, folder, timeout_s):
        return False

    def set_flags(self, folder, uid, add, remove):
        pass

    def move(self, folder, uid, to):
        pass

    def append(self, folder, rfc822, flags):
        self.messages.append(rfc822)
        return len(self.messages)

    def close(self):
        pass


class FakeProvider:
    """Serves a fixed list of .eml bytes as one INBOX. Records what was sent."""
    kind = "imap"

    # A fake server's password for tests, not a real secret.
    def __init__(self, messages: list[bytes] | None = None, password: str = "app-password"):  # nosemgrep: python.lang.security.audit.hardcoded-password-default-argument.hardcoded-password-default-argument
        self.messages = messages or []
        self.good_password = password
        self.sent: list[tuple[bytes, list[str]]] = []

    def connect(self, account, password):
        if password != self.good_password:
            raise LoginFailed("The mail server refused the password.")
        return FakeSession(account.id, self.messages)

    def send(self, account, password, rfc822, recipients):
        self.sent.append((rfc822, recipients))


class FakeSafety:
    def check(self, owner_id, message):
        return SafetyReport(signals=[], injection_score=0.0,
                            kevin_text=message.body_text, quarantined=False)


class FakeKevin:
    """Canned answers. Set busy=True to get KevinBusy, as when the GPU is full."""

    def __init__(self, busy: bool = False):
        self.busy = busy

    def _check(self):
        if self.busy:
            raise KevinBusy("Kevin is busy. Try again in a minute.")

    def summarize(self, owner_id, thread):
        self._check()
        return {"points": ["Summary of %d messages." % len(thread.messages)],
                "asks_you": None, "message_count": len(thread.messages),
                "made_at": dt.datetime.now(dt.timezone.utc).isoformat()}

    def suggest_replies(self, owner_id, thread):
        self._check()
        return ["Sounds good!", "Thanks, I'll take a look.", "Can we talk tomorrow?"]

    def write(self, owner_id, instruction, prompt, draft, thread):
        self._check()
        return (draft or prompt or "").strip()

    def proofread(self, owner_id, text):
        self._check()
        return []

    def ask(self, owner_id, question, account_id=None):
        self._check()
        return "Nothing in your mail says that.", []

    def screen(self, owner_id, message, report, spam_level="normal", phishing_level="normal"):
        self._check()
        return KevinMark(Verdict.OK)

    def triage(self, owner_id, thread):
        self._check()
        return Triage(Priority.CAN_WAIT)

    def find_bookings(self, owner_id, message, home_zone):
        self._check()
        return []

    def follow_up(self, owner_id, thread):
        self._check()
        return FollowUp(True, "You asked a question", "Did you get a chance to look at this?")

    def brief(self, threads):
        self._check()
        return "Start with %s." % threads[0].subject

    def explain_crash(self, owner_id, report):
        self._check()
        return "The log has %d lines and no clear error." % len(report["lines"])


class FakeEventBus:
    """Each subscribe() gets its own queue, registered before the replay so
    nothing published in between is lost, deduplicated by id, and dropped
    when the stream closes. Two devices each get every event."""

    def __init__(self):
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self.events: list[tuple[str, Event]] = []
        self._subs: dict[str, list[queue.Queue]] = {}

    def publish(self, event):
        with self._lock:
            eid = str(next(self._ids))
            self.events.append((eid, event))
            subs = list(self._subs.get(event.owner_id, ()))
        for q in subs:
            q.put((eid, event))

    def subscribe(self, owner_id, last_event_id):
        # Not a generator itself: the queue is registered at the call, not
        # at the first next(), so nothing published in between is missed.
        q: queue.Queue = queue.Queue()
        with self._lock:
            self._subs.setdefault(owner_id, []).append(q)
            # No Last-Event-ID: a fresh start, only events from now on.
            start = int(last_event_id) if last_event_id is not None else \
                (int(self.events[-1][0]) if self.events else 0)
            backlog = [(eid, e) for eid, e in self.events
                       if e.owner_id == owner_id and int(eid) > start]
        return _Subscription(self, owner_id, q, start, backlog)

    def _drop(self, owner_id, q):
        with self._lock:
            subs = self._subs.get(owner_id, [])
            if q in subs:
                subs.remove(q)


class _Subscription:
    """One /v1/events stream. Iterate it; close() it when the client goes,
    even before the first next(), and the bus stops queueing for it."""

    def __init__(self, bus, owner_id, q, start, backlog):
        self._bus, self._owner, self._q = bus, owner_id, q
        self._seen = start
        self._backlog = list(backlog)
        self._closed = False

    def __iter__(self):
        return self

    def __next__(self):
        if self._closed:
            raise StopIteration
        if self._backlog:
            eid, e = self._backlog.pop(0)
            self._seen = int(eid)
            return eid, e
        while True:
            eid, e = self._q.get()
            if int(eid) > self._seen:
                self._seen = int(eid)
                return eid, e

    def close(self):
        if not self._closed:
            self._closed = True
            self._bus._drop(self._owner, self._q)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __del__(self):
        self.close()


def fake_account(owner_id="u_alex", account_id="a_gmail") -> Account:
    return Account(id=account_id, owner_id=owner_id, kind=ProviderKind.GMAIL,
                   email="alex@example.com", display_name="Alex's Gmail",
                   username="alex@example.com", imap_host="imap.gmail.com",
                   smtp_host="smtp.gmail.com")


