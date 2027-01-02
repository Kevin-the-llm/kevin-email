"""main.py -- start the mail service: the API, /metrics, sync and Kevin.

The real parts: the encrypted SQLite store, the IMAP sync and Mailbox,
the Kevin and new-mail hook. KEVINMAIL_FAKES=1 swaps the store, Mailbox
and Kevin for fakes (local runs and tests); the login check is always real.

Settings, all from the environment:

  KEVINMAIL_CHAT_URL     LibreChat, to check logins (GET /api/user)
  KEVINMAIL_OWNERS       whole email addresses allowed to use mail, comma-separated
  KEVINMAIL_CA_FILE      CA file for LibreChat, if its certificate is not public
  KEVINMAIL_HOST_ALLOWLIST  private mail hosts a person may add (default none)
  KEVINMAIL_HOST         listen address (default 0.0.0.0)
  KEVINMAIL_PORT         the API (default 8080)
  KEVINMAIL_METRICS_PORT /metrics (default 9100)
  KEVINMAIL_CALENDAR_WEB_URL  optional; where a browser opens Kevin Calendar, for
                         "Add to calendar" on mail with a booking
  KEVINMAIL_VPN_NETS     VPN client networks, for /v1/connection (10.13.13.0/24)
  KEVINMAIL_TRUSTED_AUTHSERV mail servers whose Authentication-Results are believed
                         besides Gmail's mx.google.com (same setting as the sync)
  KEVINMAIL_GOOGLE_CLIENT_ID, KEVINMAIL_GOOGLE_CLIENT_SECRET  this server's web
                         client at Google, for "Log into Google" (both or none)
  KEVINMAIL_DB           the store's file (default /data/kevinmail.db)
  KEVINMAIL_STORE_KEY    the store's key
  KEVINMAIL_DEBUG_DIR    where the app's debug reports are kept (default
                         debug-reports next to the store's file)
  KEVINMAIL_LIBRECHAT_URL, _EMAIL, _PASSWORD  Kevin's service login
  KEVINMAIL_OLLAMA_URL    optional; new mail's checks wait while it has no model loaded
  KEVINMAIL_INBOX_URL    optional; Kevin's inbox, which makes memories and reminders of
                         mail for each person who turned that on
  KEVINMAIL_INBOX_SECRET the secret that Kevin's services share, needed with the URL
  KEVINMAIL_SERVICE_SECRET optional; the secret that Kevin's services share. With it,
                         Kevin's morning summary may ask which mail needs a person,
                         and his main chat may put a person's question to their inbox
  KEVINMAIL_CALENDAR_URL  optional; Kevin Calendar, which gets the invitations in mail
                         and keeps the person's answers
  KEVINMAIL_CALENDAR_SECRET  its KEVINCAL_SERVICE_SECRET, needed with the URL
  KEVINMAIL_SENDER_LOGOS off = no brand logos in notifications (default on;
                         the service then asks DNS and mark authorities)
  KEVINMAIL_TASKS_URL    optional; Kevin Tasks, for "Add to Kevin Tasks" on an email
  KEVINMAIL_TASKS_SECRET the secret that Kevin's services share, needed with the URL
  KEVINMAIL_WEBSITE      where a browser opens this service, like https://mail.example.com,
                         needed with the URL: a task links back to its email there
  KEVINMAIL_FAKES        1 = run on fakes (never in production)
"""
from __future__ import annotations

import datetime as dt
import os
import shutil
import signal
import ssl
import sys
import tempfile
import threading

from . import fakes, kevin, providers
from .api.auth import LibreChatAuth, open_without_redirects, owner_moves, parse_owners
from .api.connection import DEFAULT_VPN_NETS, parse_nets
from .api.devparts import StoreOnlyMailbox
from .api.events import MemoryEventBus
from .api.prom import REGISTRY, LabelDictMeter
from .api.server import Parts, make_api, make_metrics
from .api.uploads import Uploads
from .bookings.finder import BookingFinder
from .debug_reports import DebugReports
from .interfaces import ProviderError
from .invitations.calendar import KevinCalendar
from .invitations.feed import InvitationFeed
from .kevin.briefing import DailyBriefing
from .kevin.prompts import home_zone_name
from .kevin_tasks import KevinTasks
from .logjson import log
from .logos.service import SenderLogos
from .memory.feed import MemoryFeed
from .memory.inbox import Inbox
from .metrics import METRICS
from .nudges import Nudges
from .mutes import Mutes
from .outbox import Outbox
from .providers.google import GoogleSignIn
from .providers.google_contacts import GoogleContacts
from .providers.imap import ImapProvider
from .snooze import Snoozer
from .store.crypto import Keyring
from .store.owner_move import move_owners
from .store.sqlite_store import SqliteStore
from .sync import parser
from .sync.loop import SyncManager
from .sync.mailbox import ImapMailbox
from .unsubscribe import RECENT, Unsubscriber
from .unwanted import UnwantedMail

# Post-quantum key exchange (X25519MLKEM768) needs OpenSSL 3.5 or later.
MIN_OPENSSL = (3, 5)
DEFAULT_DB = "/data/kevinmail.db"
# Sync also re-checks its accounts this often, restarting any loop that died.
SYNC_CHECK_S = 60
# Older mail stops coming in when the volume has less than this left.
KEEP_FREE_BYTES = 1024 * 1024 * 1024


class Service:
    """The parts the API uses, plus what runs beside it and must be stopped."""

    def __init__(self, parts: Parts, collectors=(), sync: SyncManager | None = None):
        self.parts = parts
        self.collectors = list(collectors)
        self.sync = sync
        self.closers: list = []

    def run_sync(self) -> None:
        """Start every account's sync now, then re-check each minute."""
        if self.sync is None:
            return
        self.check_sync()
        while not self.parts.stopping.wait(SYNC_CHECK_S):
            self.check_sync()

    def check_sync(self) -> None:
        """One ensure(). A failure (say a locked database) is logged and the
        next minute tries again, so one error never ends sync for good."""
        try:
            self.sync.ensure()
        except Exception as error:  # noqa: BLE001
            log("sync_check_failed", error=type(error).__name__)

    def close(self) -> None:
        """Stop sync first, so nothing new arrives, then Kevin, then the store."""
        if self.sync is not None:
            self.sync.stop()
        for close in self.closers:
            close()


def build_auth(env) -> LibreChatAuth:
    """The real LibreChat login check, in every mode.

    A fake login with a known token must never be one missing setting away
    from real mail, so fakes mode uses it too."""
    if not env.get("KEVINMAIL_CHAT_URL"):
        raise SystemExit("KEVINMAIL_CHAT_URL is required.")
    owners = parse_owners(env.get("KEVINMAIL_OWNERS", ""))
    return LibreChatAuth(env["KEVINMAIL_CHAT_URL"], owners,
                         ca_file=env.get("KEVINMAIL_CA_FILE") or None)


def comma_set(text: str) -> frozenset:
    """'a, B,,c' -> {'a', 'b', 'c'}"""
    words = set()
    for word in text.split(","):
        if word.strip():
            words.add(word.strip().lower())
    return frozenset(words)


def calendar_address(env) -> str | None:
    """Where a browser opens Kevin Calendar, or None at a home without one."""
    address = env.get("KEVINMAIL_CALENDAR_WEB_URL", "").strip().rstrip("/")
    if not address:
        return None
    if not address.startswith("https://"):
        raise SystemExit("KEVINMAIL_CALENDAR_WEB_URL must start with https://.")
    return address


def trusted_authserv_ids(env) -> frozenset:
    """The mail servers whose word about a sender is believed."""
    return comma_set("mx.google.com," + env.get("KEVINMAIL_TRUSTED_AUTHSERV", ""))


def base_parts(env, auth, store, mailbox, kevin_part, bus, uploads) -> Parts:
    """Parts with the settings both modes share."""
    return Parts(store=store, mailbox=mailbox, kevin=kevin_part, auth=auth,
                 bus=bus, uploads=uploads,
                 vpn_nets=parse_nets(env.get("KEVINMAIL_VPN_NETS", DEFAULT_VPN_NETS)),
                 authserv_ids=trusted_authserv_ids(env),
                 mail_host_allow=comma_set(env.get("KEVINMAIL_HOST_ALLOWLIST", "")),
                 unsubscriber=Unsubscriber(store, mailbox, trusted_authserv_ids(env)),
                 calendar_address=calendar_address(env),
                 bookings=BookingFinder(store, kevin_part, home_zone_name()))


def build_fake_service(env) -> Service:
    """Fake store, Mailbox and Kevin; no sync."""
    auth = build_auth(env)
    store = fakes.FakeStore()
    parts = base_parts(env, auth, store, StoreOnlyMailbox(store), fakes.FakeKevin(),
                       MemoryEventBus(), Uploads())
    parts.debug_reports = DebugReports(env.get("KEVINMAIL_DEBUG_DIR") or tempfile.mkdtemp())
    service = Service(parts)
    start_outbox(service)
    start_snoozer(service)
    return service


def start_outbox(service: Service) -> None:
    """Start sending what waits in the outbox."""
    parts = service.parts
    parts.outbox = Outbox(parts.store, parts.mailbox, parts.bus)
    parts.outbox.start()
    # Before the mailbox and the store close, because it uses both.
    service.closers.insert(0, parts.outbox.stop)


def start_snoozer(service: Service) -> None:
    """Start bringing back snoozed threads at their time."""
    parts = service.parts
    parts.snoozer = Snoozer(parts.store, parts.mailbox, parts.bus)
    parts.snoozer.start()
    # Before the mailbox and the store close, because it uses both.
    service.closers.insert(0, parts.snoozer.stop)


def upload_reader(uploads: Uploads):
    """The UploadReader over the API's uploads. The sync unpacks the answer, so
    a missing or someone else's upload must be a refusal, not None."""
    def read(owner_id: str, upload_id: str):
        found = uploads.get(owner_id, upload_id)
        if found is None:
            raise ProviderError("That attachment is gone. Attach it again.")
        return found
    return read


def build_google(env) -> GoogleSignIn | None:
    """This server's client at Google, or None when it has none."""
    client_id = env.get("KEVINMAIL_GOOGLE_CLIENT_ID", "").strip()
    client_secret = env.get("KEVINMAIL_GOOGLE_CLIENT_SECRET", "").strip()
    if not client_id and not client_secret:
        return None
    if not client_id or not client_secret:
        raise SystemExit("KEVINMAIL_GOOGLE_CLIENT_ID and KEVINMAIL_GOOGLE_CLIENT_SECRET "
                         "go together: set both or none.")
    return GoogleSignIn(client_id, client_secret)


def metered_provider_for(meter: LabelDictMeter, google: GoogleSignIn | None = None):
    """providers.provider_for, but with providers reporting to /metrics instead
    of their own in-memory sink. Other kinds go to providers.provider_for,
    which refuses them."""
    def provider_for(kind):
        kind_name = getattr(kind, "value", kind)
        if kind_name == "gmail":
            return ImapProvider("gmail", gmail=True, metrics=meter, google=google)
        if kind_name == "imap":
            return ImapProvider("imap", gmail=False, metrics=meter)
        return providers.provider_for(kind)
    return provider_for


def forget_account_metrics(meter: LabelDictMeter, account_id: str) -> None:
    """Drop a removed account's series, so its frozen heartbeat doesn't
    trip the stale-sync alert until the next restart."""
    for name, definition in METRICS.items():
        label_names = definition[1]
        if "account" in label_names:
            meter.clear(name, account=account_id)


def account_removed(sync: SyncManager, meter: LabelDictMeter):
    """Stop the removed account's sync, then forget its metrics."""
    def removed(account) -> None:
        sync.ensure()
        forget_account_metrics(meter, account.id)
    return removed


def debug_folder(env, store_path: str) -> str:
    """KEVINMAIL_DEBUG_DIR, or a debug-reports folder beside the store, so
    the reports live on the same volume and in the same backup."""
    chosen = env.get("KEVINMAIL_DEBUG_DIR")
    if chosen:
        return chosen
    return os.path.join(os.path.dirname(store_path), "debug-reports")


def build_memory_feed(env, store) -> MemoryFeed | None:
    """The feed to Kevin's inbox, or None when this home server has none."""
    inbox_url = env.get("KEVINMAIL_INBOX_URL")
    if not inbox_url:
        return None
    inbox_secret = env.get("KEVINMAIL_INBOX_SECRET")
    if not inbox_secret:
        raise SystemExit("KEVINMAIL_INBOX_URL needs KEVINMAIL_INBOX_SECRET.")
    return MemoryFeed(store, Inbox(inbox_url, inbox_secret, open_without_redirects()))


def build_kevin_tasks(env) -> KevinTasks | None:
    """What makes tasks from emails, or None without Kevin Tasks."""
    tasks_url = env.get("KEVINMAIL_TASKS_URL")
    if not tasks_url:
        return None
    secret = env.get("KEVINMAIL_TASKS_SECRET")
    website = env.get("KEVINMAIL_WEBSITE", "")
    if not secret or not website.startswith("https://"):
        raise SystemExit("KEVINMAIL_TASKS_URL needs KEVINMAIL_TASKS_SECRET, and a "
                         "KEVINMAIL_WEBSITE that starts with https://.")
    return KevinTasks(tasks_url, secret, website, open_without_redirects())


def build_calendar(env) -> KevinCalendar | None:
    """Kevin Calendar, or None when this home server has none."""
    calendar_url = env.get("KEVINMAIL_CALENDAR_URL")
    if not calendar_url:
        return None
    calendar_secret = env.get("KEVINMAIL_CALENDAR_SECRET")
    if not calendar_secret:
        raise SystemExit("KEVINMAIL_CALENDAR_URL needs KEVINMAIL_CALENDAR_SECRET.")
    return KevinCalendar(calendar_url, calendar_secret, open_without_redirects())


def build_real_service(env) -> Service:
    """The encrypted store, IMAP sync and Mailbox, and Kevin, sharing one bus."""
    auth = build_auth(env)        # a missing setting fails before the store opens
    google = build_google(env)
    meter = LabelDictMeter(REGISTRY)
    provider_for = metered_provider_for(meter, google)
    store_path = env.get("KEVINMAIL_DB", DEFAULT_DB)
    store_keys = Keyring.from_env(env)
    # Mail from before 0.2.0 sits under short owner ids: move it first.
    moved = move_owners(store_path, store_keys, owner_moves(auth.owners))
    if moved is not None:
        log("owners_moved", **moved)
    store = SqliteStore(store_path, store_keys)
    # In the background: a big mailbox takes a while, and sync can run meanwhile.
    threading.Thread(target=reclean_stored_html, args=(store,), name="reclean-html",
                     daemon=True).start()
    threading.Thread(target=note_stored_list_mail, args=(store,), name="note-list-mail",
                     daemon=True).start()
    threading.Thread(target=collect_stored_contacts, args=(store,), name="collect-contacts",
                     daemon=True).start()
    bus = MemoryEventBus()
    uploads = Uploads()
    mailbox = ImapMailbox(store, provider_for=provider_for, bus=bus,
                          uploads=upload_reader(uploads))
    memory_feed = build_memory_feed(env, store)
    calendar = build_calendar(env)
    invitation_feed = None
    if calendar is not None:
        invitation_feed = InvitationFeed(store, calendar, trusted_authserv_ids(env))
    safety, mail_kevin, new_mail = kevin.build(store, mailbox, bus, REGISTRY, env,
                                               memory=memory_feed,
                                               invitations=invitation_feed)
    sync = SyncManager(store, provider_for=provider_for, hook=new_mail.hook, bus=bus,
                       metrics=meter, has_room=lambda: has_room_beside(store_path),
                       mutes=Mutes(store, mailbox),
                       turn_away=UnwantedMail(store, mailbox, bus).turn_away)
    parts = base_parts(env, auth, store, mailbox, mail_kevin, bus, uploads)
    parts.on_account_added = lambda account: sync.ensure()
    parts.on_account_removed = account_removed(sync, meter)
    parts.google = google
    if google is not None:
        parts.google_contacts = GoogleContacts(google)
    parts.on_account_switched = lambda account: sync.restart(account.id)
    parts.sender_logos = build_sender_logos(env)
    parts.debug_reports = DebugReports(debug_folder(env, store_path))
    parts.memory = memory_feed
    parts.kevin_tasks = build_kevin_tasks(env)
    parts.calendar = calendar
    briefings = DailyBriefing(store, mail_kevin, new_mail.gpu, bus)
    parts.todays_briefing = briefings.todays
    parts.needs_you_now = briefings.needs_you_now
    parts.service_secret = env.get("KEVINMAIL_SERVICE_SECRET")
    briefings.start()
    nudges = Nudges(store, safety, mail_kevin, new_mail.gpu, bus)
    parts.nudges = nudges
    nudges.start()
    service = Service(parts, collectors=[store.stats], sync=sync)
    service.closers = [briefings.stop, nudges.stop, new_mail.gpu.stop, mailbox.close, store.close]
    start_outbox(service)
    start_snoozer(service)
    if memory_feed is not None:
        memory_feed.start()
        # Before the store closes, because the feed reads from it.
        service.closers.insert(0, memory_feed.stop)
    if invitation_feed is not None:
        invitation_feed.start()
        service.closers.insert(0, invitation_feed.stop)
    return service


def has_room_beside(store_path: str) -> bool:
    """Whether the store's volume has room for older mail. New mail and the
    store's own upkeep need the last part of it."""
    folder = os.path.dirname(os.path.abspath(store_path))
    return shutil.disk_usage(folder).free > KEEP_FREE_BYTES


def reclean_stored_html(store: SqliteStore) -> None:
    """Clean stored mail's HTML again when the cleaner keeps more than it
    did (CLEANER_VERSION), so old mail gets its pictures back too."""
    try:
        changed = store.reclean_html(parser.CLEANER_VERSION, parser.clean_html)
    except Exception as error:  # noqa: BLE001 -- the server runs on without it
        log("html_reclean_failed", error=type(error).__name__)
        return
    log("html_recleaned", version=parser.CLEANER_VERSION, changed=changed)


def collect_stored_contacts(store: SqliteStore) -> None:
    """Fill the To suggestions from mail that was sent before there were any."""
    try:
        messages = store.collect_contacts()
    except Exception as error:  # noqa: BLE001 -- the server runs on without it
        log("contacts_collect_failed", error=type(error).__name__)
        return
    log("contacts_collected", messages=messages)


def note_stored_list_mail(store: SqliteStore) -> None:
    """Find the list mail of late that was stored before the store noted it."""
    since = dt.datetime.now(dt.timezone.utc) - RECENT
    try:
        messages = store.note_list_mail(since)
    except Exception as error:  # noqa: BLE001 -- the server runs on without it
        log("list_mail_note_failed", error=type(error).__name__)
        return
    log("list_mail_noted", messages=messages)


def build_sender_logos(env) -> SenderLogos | None:
    """Brand logos for notifications, unless KEVINMAIL_SENDER_LOGOS=off."""
    if env.get("KEVINMAIL_SENDER_LOGOS", "on") == "off":
        return None

    def count(result: str) -> None:
        REGISTRY.inc("kevinmail_sender_logo_lookups_total", result=result)
    return SenderLogos(count=count)


def build_service(env=os.environ) -> Service:
    """Fakes only when KEVINMAIL_FAKES=1 asks; otherwise the real parts."""
    if env.get("KEVINMAIL_FAKES") == "1":
        return build_fake_service(env)
    return build_real_service(env)


def build_parts(env=os.environ) -> Parts:
    """For tests: just the parts the API uses."""
    return build_service(env).parts


def check_openssl() -> None:
    if ssl.OPENSSL_VERSION_INFO[:2] < MIN_OPENSSL:
        raise SystemExit("OpenSSL %s is too old for post-quantum TLS; need 3.5 or later."
                         % ssl.OPENSSL_VERSION)


def main(env=os.environ) -> None:
    check_openssl()
    service = build_service(env)
    parts = service.parts
    host = env.get("KEVINMAIL_HOST", "0.0.0.0")
    api = make_api(parts, host, int(env.get("KEVINMAIL_PORT", "8080")))
    metrics = make_metrics(parts.registry, host, int(env.get("KEVINMAIL_METRICS_PORT", "9100")),
                           collectors=service.collectors)
    threading.Thread(target=metrics.serve_forever, daemon=True).start()
    threading.Thread(target=service.run_sync, name="sync-check", daemon=True).start()

    def stop(*_):
        parts.stopping.set()
        threading.Thread(target=api.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    log("started", openssl=ssl.OPENSSL_VERSION, fakes=env.get("KEVINMAIL_FAKES") == "1",
        port=api.server_address[1])
    api.serve_forever()
    service.close()
    metrics.shutdown()
    log("stopped")


if __name__ == "__main__":
    sys.exit(main())
