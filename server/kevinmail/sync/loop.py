"""loop.py -- keep each account's copy current, with IMAP IDLE.

Lessons from running IMAP IDLE for a long time:

  * Log in ONCE and hold the connection. Google revokes app passwords after
    repeated logins, and a revoked one looks like a wrong one. A refused
    password is never retried (providers/guard.py) until the person enters a
    new one.
  * The failure mode is silence: a hung loop looks like a quiet mailbox. So
    kevinmail_idle_heartbeat_seconds is set every wake, and an alert can fire
    when it is older than 30 minutes.
  * IDLE is re-issued every 24 minutes (RFC 2177; Gmail drops at ~29). The
    renewal also re-syncs, so a push lost on the way still arrives within 24
    minutes.
  * TCP keepalive (home routers forget silent connections), select() rather
    than read timeouts, and backoff from 5 s to 5 min on errors.

Per account:  connect -> list folders -> fetch new mail in each synced folder
-> store it -> NewMessageHook -> some older mail (older.py) -> IDLE -> repeat. On a reconnect, mail that
arrived while the connection was down is found by UID, never lost.
"""
from __future__ import annotations

import dataclasses as dc
import datetime as dt
import threading
import time
from typing import Callable

from ..interfaces import EventBus, LoginFailed, MailProvider, NewMessageHook, Store
from ..logjson import hid, log
from ..models import Account, AccountStatus, Event, Folder, Message, SyncState
from ..mutes import Mutes
from ..providers import provider_for as default_provider_for
from ..providers.guard import GUARD, LoginGuard
from .older import OlderMail
from .parser import MailParser, headers, message_id_for
from .telemetry import SINK

RENEW = 24 * 60
DEBOUNCE = 2            # a burst of arrivals becomes one sync
BACKOFF_MIN, BACKOFF_MAX = 5, 300
LOCKED_RECHECK = 60     # how often a refused account looks for a new password
SAVE_EVERY = 50         # save sync progress this often
BACKFILL = 5000         # first sync of a folder: the newest this many messages
SCREEN_BACKFILL_DAYS = 3  # old mail found on the first sync is not sent to Kevin
SYNC_ROLES = ("inbox", "sent", "drafts", "archive", "kevin_spam", "trash")
CHANGES_PER_PASS = 500  # flag and label changes brought in per sync pass
EXPUNGE_CHECK = 10 * 60  # how often each folder is checked for deleted mail


def _cut_at_modseq(changes: list[tuple[int, int]], limit: int) -> list[tuple[int, int]]:
    """The first `limit` changes, plus any more that share the last one's
    modseq: one STORE can give many messages the same number, and the next
    pass starts after that number."""
    kept = changes[:limit]
    last_modseq = kept[-1][0]
    for change in changes[limit:]:
        if change[0] != last_modseq:
            break
        kept.append(change)
    return kept


class AccountSync:
    """The loop for one account. run() blocks until stop() is called."""

    def __init__(self, account_id: str, store: Store,
                 provider_for: Callable[[str], MailProvider] = default_provider_for,
                 parser: MailParser | None = None, hook: NewMessageHook | None = None,
                 bus: EventBus | None = None, metrics=SINK, guard: LoginGuard = GUARD,
                 renew: int = RENEW, debounce: float = DEBOUNCE, backfill: int = BACKFILL,
                 now: Callable[[], float] = time.time,
                 has_room: Callable[[], bool] = lambda: True, mutes: Mutes | None = None,
                 turn_away: Callable[[str, Message], bool] = lambda owner_id, message: False):
        self.account_id = account_id
        self.store, self.provider_for = store, provider_for
        self.parser = parser or MailParser()
        self.hook, self.bus, self.metrics, self.guard = hook, bus, metrics, guard
        self.mutes = mutes
        # Puts new mail from an unwanted sender away (unwanted.py).
        self.turn_away = turn_away
        self.renew, self.debounce, self.backfill, self.now = renew, debounce, backfill, now
        self.older_mail = OlderMail(account_id, store, self.parser, has_room=has_room, now=now)
        self._stop = threading.Event()
        self.session = None
        self._failures = 0
        self._backoff = BACKOFF_MIN
        # Folders whose first sync has not finished. Kept across reconnects,
        # so a resumed backfill is still treated as old mail.
        self._backfilling: set[str] = set()
        # Each folder's CONDSTORE starting point, in memory only (SyncState
        # has no field for it yet), so changes made while down are missed.
        self._modseq: dict[str, int] = {}
        self._expunge_checked: dict[str, float] = {}
        self._zero_login_counters()

    # -- helpers

    def _account(self) -> Account | None:
        for a in self.store.all_accounts():
            if a.id == self.account_id:
                return a
        return None

    def _beat(self) -> None:
        self.metrics.set("kevinmail_idle_heartbeat_seconds", {"account": self.account_id}, self.now())

    def _status(self, account: Account, status: AccountStatus, **changes) -> None:
        # Read again: the person may have changed their name or signature since.
        account = self._account() or account
        changed = account.status != status
        account = dc.replace(account, status=status, **changes)
        self.store.update_account(account)
        if changed:
            log("account_status", account=self.account_id, status=status.value)
            if self.bus:
                self.bus.publish(Event("account.status", account.owner_id,
                                       account_id=account.id, account_status=status))

    def _close(self) -> None:
        if self.session is not None:
            try:
                self.session.close()
            except Exception:  # noqa: BLE001
                pass
        self.session = None

    def stop(self) -> None:
        """End the loop from another thread. run() closes the session itself:
        a polite logout here would wait for a server that is busy with IDLE."""
        self._stop.set()
        session = self.session
        if session is None:
            return
        interrupt = getattr(session, "interrupt", None)
        if interrupt is None:                        # a session without a socket
            self._close()
            return
        interrupt()

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    # -- connecting

    def connect(self) -> bool:
        account = self._account()
        if account is None:
            self._stop.set()
            return False
        password = self.store.password(account.id)
        if self.guard.is_locked(account.id, password):
            self._status(account, AccountStatus.LOGIN_FAILED)
            self._stop.wait(LOCKED_RECHECK)
            return False
        try:
            self.session = self.provider_for(account.kind.value
                                             if hasattr(account.kind, "value") else account.kind
                                             ).connect(account, password)
        except LoginFailed:
            self._status(account, AccountStatus.LOGIN_FAILED)
            return False
        self._status(account, account.status if account.status == AccountStatus.CONNECTED
                     else AccountStatus.SYNCING,
                     provider_tls_group=getattr(self.session, "tls_group", None))
        return True

    # -- syncing

    def sync_all(self) -> int:
        """Fetch what is new in every synced folder. Returns messages stored."""
        s = self.session
        folders = s.list_folders()
        self.store.save_folders(self.account_id, folders)
        for f in folders:
            self.parser.roles[(self.account_id, f.id)] = f.role
        synced = self._synced_folders(folders)
        total = sum(self.sync_folder(f) for f in synced)
        # Only after every folder was read: mail that moved (to Trash, say) is
        # then known at its new place, and keeps Kevin's mark.
        for folder in synced:
            self._check_expunged(folder)
        account = self._account()
        if account is not None:
            self._status(account, AccountStatus.CONNECTED,
                         last_sync=dt.datetime.now(dt.timezone.utc))
        return total

    def _synced_folders(self, folders: list[Folder]) -> list[Folder]:
        """The folders whose mail is kept here."""
        if hasattr(self.session, "sync_folders"):
            return self.session.sync_folders()
        return [folder for folder in folders if folder.role in SYNC_ROLES]

    def _bring_older_mail(self) -> float:
        """Store some older mail when it is time. -> how long to IDLE then."""
        folders = []
        for folder in self._synced_folders(self.session.list_folders()):
            if folder.role != "trash":
                folders.append(folder)
        seconds = self.older_mail.bring_some(self.session, folders)
        if seconds is None:
            return self.renew
        return min(self.renew, max(seconds, 1))

    def watch_folder(self) -> Folder:
        s = self.session
        if hasattr(s, "sync_folders"):
            synced = s.sync_folders()
            if getattr(s, "gmail", False) and synced:
                return synced[0]                     # All Mail sees every arrival
            inbox = s.folder_for("inbox")
            if inbox:
                return inbox
        return s.list_folders()[0]

    def sync_folder(self, folder: Folder) -> int:
        """Store what is new in one folder. Messages come oldest first, and
        progress is saved every SAVE_EVERY messages, so a dropped connection
        during a long first sync resumes where it stopped."""
        s = self.session
        state = self.store.sync_state(self.account_id, folder.id)
        knew_changes = folder.id in self._modseq
        if not knew_changes:
            # Before fetching, so a change made during the fetch is not missed.
            self._start_watching_changes(folder)
        uv = None
        try:
            fetched = s.fetch_since(folder, state, limit=self.backfill)
        except TypeError:                            # a session without limit
            fetched = s.fetch_since(folder, state)
        last_uid = 0
        count = 0
        owner = None
        fetched_uids: set[int] = set()
        for raw in fetched:
            if uv is None:
                uv = getattr(s, "uidvalidity", 0)
                if state is None or state.uidvalidity != uv:
                    # First sync (or the server renumbered): old mail, not news.
                    self._backfilling.add(folder.id)
                    last_uid = 0
                else:
                    last_uid = state.last_uid
                owner = self._account().owner_id
            _mid_h, irt, refs = headers(raw.rfc822)
            mid = message_id_for(self.account_id, raw.rfc822)
            tid = self.store.thread_id_for(self.account_id, raw, irt, refs)
            msg = self.parser.parse(raw, mid, tid)      # never raises
            new = self.store.upsert_message(raw, msg)
            last_uid = max(last_uid, raw.uid)
            fetched_uids.add(raw.uid)
            count += 1
            self.metrics.inc("kevinmail_sync_messages_total", {"account": self.account_id})
            if folder.role == "trash":
                if not new:                          # moved here from a list
                    self._tell_apps("thread.updated", owner, msg)
            elif new:
                self._arrived(owner, msg, backfill=folder.id in self._backfilling)
            if count % SAVE_EVERY == 0:
                self.store.save_sync_state(SyncState(self.account_id, folder.id, uv, last_uid))
        if count:
            self.store.save_sync_state(SyncState(self.account_id, folder.id, uv, last_uid))
            log("sync_folder", account=self.account_id, folder=hid(folder.id), messages=count)
        self._backfilling.discard(folder.id)           # caught up
        if knew_changes:
            self.refresh_changed(folder, fetched_uids)
        return count

    def _check_expunged(self, folder: Folder) -> None:
        """Look for deleted mail, if the last look was long enough ago."""
        if self.now() - self._expunge_checked.get(folder.id, 0) >= EXPUNGE_CHECK:
            self.remove_expunged(folder)
            self._expunge_checked[folder.id] = self.now()

    def _zero_login_counters(self) -> None:
        """Show every login result at 0 from the start (the alerts use increase())."""
        zero = getattr(self.metrics, "zero", None)
        if zero is None:
            return
        for result in ("ok", "refused", "error"):
            zero("kevinmail_imap_login_total", account=self.account_id, result=result)

    def remove_expunged(self, folder: Folder) -> int:
        """Forget stored messages the server no longer has (deleted in Gmail
        on the web or another phone). -> how many were removed."""
        uids_in = getattr(self.session, "uids_in", None)
        if uids_in is None:
            return 0
        # The store is read BEFORE the server: a message moved here meanwhile
        # is then not in `stored`, so it can't be mistaken for a deleted one.
        stored = self.store.messages_at(self.account_id, folder.id)
        at_server = uids_in(folder)
        owner = self._account().owner_id
        removed = 0
        for uid, message_id in stored.items():
            if uid in at_server:
                continue
            if self._forget(owner, folder, uid, message_id):
                removed += 1
        if removed:
            log("sync_expunged", account=self.account_id, folder=hid(folder.id), messages=removed)
        return removed

    def _forget(self, owner_id: str, folder: Folder, uid: int, message_id: str) -> bool:
        """Remove one expunged message and tell the apps. False when it moved
        meanwhile (Mailbox re-stores a moved message at its new place)."""
        try:
            _account, where, where_uid = self.store.locate(owner_id, message_id)
            if (where, where_uid) != (folder.id, uid):
                return False
            thread_id = self.store.message(owner_id, message_id).thread_id
            self.store.remove_message(self.account_id, message_id)
        except KeyError:                                # NotFound: already gone
            return False
        if self.bus:
            kind = "thread.updated"
            try:
                self.store.thread(owner_id, thread_id)
            except KeyError:
                kind = "thread.removed"
            self.bus.publish(Event(kind, owner_id, account_id=self.account_id,
                                   thread_id=thread_id, message_id=message_id))
        return True

    def _start_watching_changes(self, folder: Folder) -> None:
        """Note where the folder's change counter is now (servers with CONDSTORE)."""
        changed_since = getattr(self.session, "changed_since", None)
        if changed_since is None:
            return
        answer = changed_since(folder, None)
        if answer is not None:
            self._modseq[folder.id] = answer[0]

    def refresh_changed(self, folder: Folder, just_fetched: set[int]) -> int:
        """Bring read, star and label changes made elsewhere (Gmail on the
        web, another phone) into the store. -> how many messages changed."""
        answer = self.session.changed_since(folder, self._modseq[folder.id])
        if answer is None:
            return 0
        highest, changes = answer
        todo = []
        for modseq, uid in changes:
            if uid not in just_fetched:
                todo.append((modseq, uid))
        if len(todo) > CHANGES_PER_PASS:
            todo = _cut_at_modseq(todo, CHANGES_PER_PASS)
            highest = todo[-1][0]
        uids = []
        for _modseq, uid in todo:
            uids.append(uid)
        updated = 0
        owner = self._account().owner_id if uids else None
        for raw in self.session.fetch_uids(folder, uids):
            if self._apply_flags(owner, raw):
                updated += 1
        self._modseq[folder.id] = highest
        if updated:
            log("sync_changes", account=self.account_id, folder=hid(folder.id), messages=updated)
        return updated

    def _apply_flags(self, owner_id: str, raw) -> bool:
        """Copy one message's flags and labels into the store. False when the
        store doesn't have it (older than the first sync's backfill)."""
        message_id = message_id_for(self.account_id, raw.rfc822)
        seen = "\\Seen" in raw.flags
        starred = "\\Flagged" in raw.flags or "\\Starred" in raw.gmail_labels
        try:
            self.store.set_flags(self.account_id, message_id, seen=seen, starred=starred,
                                 labels=self.parser.labels(raw))
        except KeyError:                                # NotFound is a KeyError
            return False
        if self.bus:
            _mid_h, irt, refs = headers(raw.rfc822)
            thread_id = self.store.thread_id_for(self.account_id, raw, irt, refs)
            self.bus.publish(Event("thread.updated", owner_id, account_id=self.account_id,
                                   thread_id=thread_id, message_id=message_id))
        return True

    def _tell_apps(self, kind: str, owner_id: str, msg: Message) -> None:
        if self.bus:
            self.bus.publish(Event(kind, owner_id, account_id=self.account_id,
                                   thread_id=msg.thread_id, message_id=msg.id))

    def _arrived(self, owner_id: str, msg: Message, backfill: bool) -> None:
        # The Date header is the sender's word: a message "from 2099" must not
        # pin the freshness gauge. New mail counts as arriving now.
        now = self.now()
        ts = min(msg.date.timestamp(), now) if backfill else now
        key = {"account": self.account_id}
        if ts > self.metrics.get("kevinmail_last_message_seconds", key):
            self.metrics.set("kevinmail_last_message_seconds", key, ts)
        is_own = "sent" in msg.labels or "drafts" in msg.labels
        # Before the apps hear of it, so it never rings.
        if not is_own and not backfill and self._is_turned_away(owner_id, msg):
            self._tell_apps("thread.updated", owner_id, msg)
            return
        if self.mutes is not None:
            # Before the apps hear of it: they ring for what is in the inbox.
            self.mutes.keep_out(owner_id, msg)
        kind = "thread.updated" if (msg.in_reply_to or msg.references) else "thread.new"
        self._tell_apps(kind, owner_id, msg)
        if not self.hook or is_own:
            return
        if backfill and (now - msg.date.timestamp()) > SCREEN_BACKFILL_DAYS * 86400:
            return
        try:
            self.hook(owner_id, msg)
        except Exception as e:  # noqa: BLE001 -- Kevin trouble never stops sync
            log("new_message_hook_failed", account=self.account_id, error=type(e).__name__)

    def _is_turned_away(self, owner_id: str, msg: Message) -> bool:
        try:
            return self.turn_away(owner_id, msg)
        except Exception as e:  # noqa: BLE001 -- the message then comes in as usual
            log("turn_away_failed", account=self.account_id, error=type(e).__name__)
            return False

    # -- the loop

    def step(self) -> None:
        """One turn: connect if needed, sync, IDLE once. Errors back off."""
        try:
            if self.session is None and not self.connect():
                return
            self._beat()
            self.sync_all()
            self._failures, self._backoff = 0, BACKOFF_MIN
            self._beat()
            idle_seconds = self._bring_older_mail()
            self._beat()
            changed = self.session.idle(self.watch_folder(), idle_seconds)
            self._beat()
            if changed:
                self._stop.wait(self.debounce)
        except Exception as e:  # noqa: BLE001 -- every failure path reconnects
            if self.stopped:
                return
            self._failures += 1
            log("sync_error", account=self.account_id, error=type(e).__name__,
                retry_in=self._backoff)
            self.metrics.inc("kevinmail_imap_reconnect_total", {"account": self.account_id})
            self._close()
            if self._failures >= 2:
                account = self._account()
                if account is not None and account.status != AccountStatus.LOGIN_FAILED:
                    self._status(account, AccountStatus.OFFLINE)
            self._beat()
            self._stop.wait(self._backoff)
            self._backoff = min(self._backoff * 2, BACKOFF_MAX)

    def run(self) -> None:
        log("sync_start", account=self.account_id, renew=self.renew)
        while not self.stopped:
            self.step()
        self._close()


class SyncManager:
    """One AccountSync thread per account in the store. ensure() starts new
    accounts and stops removed ones; main.py calls it every minute and
    right after an account is added."""

    def __init__(self, store: Store, factory: Callable[[str], AccountSync] | None = None, **kw):
        self.store = store
        self.factory = factory or (lambda aid: AccountSync(aid, store, **kw))
        self.loops: dict[str, tuple[AccountSync, threading.Thread]] = {}
        self._lock = threading.Lock()

    def ensure(self) -> None:
        with self._lock:
            want = {a.id for a in self.store.all_accounts()}
            for aid in list(self.loops):
                loop, thread = self.loops[aid]
                if aid not in want or not thread.is_alive():
                    loop.stop()
                    del self.loops[aid]
            for aid in want - set(self.loops):
                loop = self.factory(aid)
                t = threading.Thread(target=loop.run, name="sync-" + aid, daemon=True)
                self.loops[aid] = (loop, t)
                t.start()

    def restart(self, account_id: str) -> None:
        """Start an account's loop anew, so it signs in with a changed secret now."""
        with self._lock:
            loop, _thread = self.loops.pop(account_id, (None, None))
            if loop is not None:
                loop.stop()
        self.ensure()

    def stop(self) -> None:
        with self._lock:
            for loop, _ in self.loops.values():
                loop.stop()
            for _, t in self.loops.values():
                t.join(timeout=5)
            self.loops.clear()
