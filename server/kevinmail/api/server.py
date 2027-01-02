"""server.py -- the HTTP door in shared/api/openapi.yaml.

Standard library only (http.server), like errand-runner. Two listeners:

  * the API (default port 8080), behind the ingress at https://mail.example.com.
    Every call but /v1/health needs a Kevin login (auth.py). /v1/service/
    needs the secret that Kevin's services share.
  * /metrics (default port 9100), for the ServiceMonitor only. Not routed by
    the ingress.

House rules kept here: no mail words, addresses or subjects in logs or
metrics (route templates and hashed ids only); Kevin's calls only return
words; nothing is sent, moved or deleted unless the person asked for it in
this request.
"""
from __future__ import annotations

import base64
import dataclasses as dc
import datetime as dt
import http.server
import json
import re
import secrets
import socket
import socketserver
import threading
import time
import traceback
import urllib.parse
import uuid
from typing import Callable

from .. import interfaces as i
from ..bookings.finder import BookingFinder
from ..invitations import CalendarDown, NotForCalendar
from ..invitations.find import find_invitation
from ..kevin_tasks import KevinTasks, NoTasksAccount, TasksDown
from ..logjson import hid, log
from ..memory import InboxDown, SharedLogin
from ..models import (
    Account, AccountStatus, Address, Briefing, Event, KevinMark, KEVIN_SPAM_LABEL, Outgoing,
    Owner, ProviderKind, ThreadSummary, Verdict,
)
from ..mutes import Mutes
from ..outbox import NOT_IN_DRAFTS, Outbox, TooLate
from ..snooze import ENDS_SNOOZE, Snoozer
from ..providers.google import GoogleKey, GoogleSignIn
from ..providers.google_contacts import GoogleContacts, merge_contacts
from ..unsubscribe import RECENT, NoWayOut, Unsubscriber
from . import convert, images, needs_you, sender, validate
from .auth import AuthUnavailable, owner_id_for
from .hosts import PrivateHost, UnknownHost, check_mail_host
from .connection import DEFAULT_VPN_NETS, describe, parse_nets
from .prom import REGISTRY, Registry
from .uploads import TooLarge, Uploads

CALENDAR_DOWN = "Kevin Calendar can't be reached right now. Try again in a minute."
MAX_JSON = 2 * 1024 * 1024
KEEPALIVE_S = 25
MAX_CONTACTS = 2000            # the app filters them as the person types
MAX_STREAMS_PER_OWNER = 5      # phone, web, a tab or two
MAX_CONNECTIONS = 200          # threads; past this, new connections are closed


@dc.dataclass
class Parts:
    """Everything the API talks to. main.py fills it in (fakes until the real
    parts land)."""
    store: i.Store
    mailbox: i.Mailbox
    kevin: i.Kevin
    auth: i.Auth
    bus: object                       # MemoryEventBus (needs start/wait for keepalives)
    uploads: Uploads = dc.field(default_factory=Uploads)
    registry: Registry = REGISTRY
    vpn_nets: list = dc.field(default_factory=lambda: parse_nets(DEFAULT_VPN_NETS))
    # Told when a person adds an account, or after one is removed, so sync
    # starts or stops it.
    on_account_added: Callable[[Account], None] = lambda a: None
    on_account_removed: Callable[[Account], None] = lambda a: None
    # Told when an account's secret changed, so sync signs in with the new one.
    on_account_switched: Callable[[Account], None] = lambda a: None
    todays_briefing: Callable[[str], Briefing | None] = lambda owner_id: None
    # The threads that need a person now, for Kevin's morning summary.
    needs_you_now: Callable[[str], list[ThreadSummary]] = lambda owner_id: []
    # Proves a call from Kevin's other services. None refuses them all.
    service_secret: str | None = None
    google: GoogleSignIn | None = None        # None: app passwords only
    google_contacts: GoogleContacts | None = None
    # Mail servers whose Authentication-Results we believe (sender_verified).
    authserv_ids: frozenset = convert.DEFAULT_AUTHSERV
    # Private mail hosts a person may add (a test mail server); everything else
    # must resolve to public addresses. resolve is socket.getaddrinfo's shape.
    mail_host_allow: frozenset = frozenset()
    resolve: Callable = socket.getaddrinfo
    max_streams_per_owner: int = MAX_STREAMS_PER_OWNER
    streams: dict = dc.field(default_factory=dict)       # owner id -> open streams
    keepalive_s: float = KEEPALIVE_S
    stopping: threading.Event = dc.field(default_factory=threading.Event)
    summaries: dict = dc.field(default_factory=dict)   # (owner, thread) -> (count, summary)
    summaries_lock: threading.Lock = dc.field(default_factory=threading.Lock)
    # Where the image proxy may fetch from (images.py). Tests point it at
    # a local server.
    image_fence: images.FetchFence = dc.field(default_factory=images.FetchFence)
    # logos.service.SenderLogos, or None for no logos (tests, fakes mode).
    sender_logos: object | None = None
    # debug_reports.DebugReports, or None when the service keeps no reports.
    debug_reports: object | None = None
    # memory.feed.MemoryFeed, or None on a home server without Kevin's inbox.
    memory: object | None = None
    # Where a browser opens Kevin Calendar. None at a home without one: then no
    # mail offers "Add to calendar".
    calendar_address: str | None = None
    bookings: BookingFinder | None = None
    # nudges.Nudges, or None in fakes mode.
    nudges: object | None = None
    # outbox.Outbox, or None: then the app sends with /v1/send.
    outbox: Outbox | None = None
    # snooze.Snoozer, or None: then nothing can be snoozed.
    snoozer: Snoozer | None = None
    # unsubscribe.Unsubscriber, or None: then nobody can be asked to stop.
    unsubscriber: Unsubscriber | None = None
    # None on a home server without Kevin Tasks.
    kevin_tasks: KevinTasks | None = None
    # invitations.calendar.KevinCalendar, or None on a home server without it.
    calendar: object | None = None


class Reply(Exception):
    """Stop here and answer with this status and JSON body."""

    def __init__(self, code: int, error: str, error_code: str | None = None):
        super().__init__(error)
        self.code, self.error, self.error_code = code, error, error_code


# For Kevin's other services, not for the app.
NEEDS_YOU_PATH = "/v1/service/needs-you"
ASK_PATH = "/v1/service/ask"

ROUTES: list[tuple[str, str, str]] = [
    # (method, path template, handler name)
    ("GET", "/v1/health", "health"),
    ("GET", "/v1/me", "me"),
    ("GET", "/v1/connection", "connection"),
    ("GET", "/v1/accounts", "list_accounts"),
    ("POST", "/v1/accounts", "add_account"),
    ("DELETE", "/v1/accounts/{accountId}", "remove_account"),
    ("PUT", "/v1/accounts/{accountId}/sender", "set_sender"),
    ("GET", "/v1/google/sign-in", "google_sign_in"),
    ("POST", "/v1/google/sign-in", "add_google_account"),
    ("GET", "/v1/google/contacts", "google_contacts_shared"),
    ("GET", "/v1/accounts/{accountId}/folders", "folders"),
    ("GET", "/v1/threads", "threads"),
    ("GET", "/v1/threads/{threadId}", "thread"),
    ("POST", "/v1/threads/{threadId}/actions", "thread_action"),
    ("GET", "/v1/threads/{threadId}/sender-logo", "sender_logo"),
    ("GET", "/v1/threads/{threadId}/bookings", "thread_bookings"),
    ("POST", "/v1/threads/{threadId}/task", "make_task"),
    ("DELETE", "/v1/tasks/{taskId}", "delete_task"),
    ("GET", "/v1/messages/{messageId}/thread", "thread_of_message"),
    ("POST", "/v1/messages/{messageId}/verdict", "verdict"),
    ("GET", "/v1/messages/{messageId}/attachments/{attachmentId}", "attachment"),
    ("GET", "/v1/messages/{messageId}/images/{index}", "message_image"),
    ("PUT", "/v1/messages/{messageId}/sender-images", "sender_images"),
    ("GET", "/v1/messages/{messageId}/invitation", "invitation"),
    ("POST", "/v1/messages/{messageId}/invitation/answer", "answer_invitation"),
    ("POST", "/v1/uploads", "upload"),
    ("POST", "/v1/drafts", "save_draft"),
    ("PUT", "/v1/drafts/{draftId}", "replace_draft"),
    ("DELETE", "/v1/drafts/{draftId}", "delete_draft"),
    ("POST", "/v1/send", "send"),
    ("GET", "/v1/outbox", "outbox"),
    ("POST", "/v1/outbox", "add_to_outbox"),
    ("PUT", "/v1/outbox/{mailId}", "reschedule"),
    ("DELETE", "/v1/outbox/{mailId}", "take_back"),
    ("GET", "/v1/search", "search"),
    ("GET", "/v1/contacts", "contacts"),
    ("POST", "/v1/kevin/summary", "kevin_summary"),
    ("POST", "/v1/kevin/replies", "kevin_replies"),
    ("POST", "/v1/kevin/write", "kevin_write"),
    ("POST", "/v1/kevin/proofread", "kevin_proofread"),
    ("POST", "/v1/kevin/ask", "kevin_ask"),
    ("GET", "/v1/briefing", "briefing"),
    ("GET", "/v1/nudges", "nudges"),
    ("DELETE", "/v1/nudges/{messageId}", "dismiss_nudge"),
    ("GET", "/v1/blocked-senders", "blocked_senders"),
    ("PUT", "/v1/blocked-senders", "block_sender"),
    ("GET", "/v1/subscriptions", "subscriptions"),
    ("POST", "/v1/subscriptions/unsubscribe", "unsubscribe"),
    ("GET", NEEDS_YOU_PATH, "needs_you"),
    ("POST", ASK_PATH, "service_ask"),
    ("POST", "/v1/debug-reports", "send_debug_report"),
    ("GET", "/v1/debug-reports", "debug_reports"),
    ("GET", "/v1/kevin/memory", "get_memory"),
    ("PUT", "/v1/kevin/memory", "put_memory"),
    ("GET", "/v1/settings", "get_settings"),
    ("PUT", "/v1/settings", "put_settings"),
    ("GET", "/v1/events", "events"),
]
# The two for services look at a secret instead (_service_owner).
NO_LOGIN = {"/v1/health", NEEDS_YOU_PATH, ASK_PATH}


def _compile(template: str):
    parts = re.split(r"(\{[A-Za-z]+\})", template)
    rx = "".join("(?P<%s>[^/]{1,200})" % p[1:-1] if p.startswith("{") else re.escape(p)
                 for p in parts)
    return re.compile("^" + rx + "$")


_TABLE = [(m, t, _compile(t), h) for m, t, h in ROUTES]


def _route(method: str, path: str):
    """(template, handler name, params) or (template, None, allowed methods)."""
    allowed = []
    for m, t, rx, h in _TABLE:
        got = rx.match(path)
        if got:
            params = {k: urllib.parse.unquote(v) for k, v in got.groupdict().items()}
            if m == method:
                return t, h, params
            allowed.append(m)
    return None, None, allowed


class Api(http.server.BaseHTTPRequestHandler):
    server_version = "kevinmail"
    sys_version = ""
    timeout = 60           # a slow client can't hold a thread forever

    # --- plumbing ---------------------------------------------------------

    @property
    def parts(self) -> Parts:
        return self.server.parts

    def log_message(self, *a):
        pass            # one JSON line per request instead, in _dispatch

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def _dispatch(self, method: str):
        started = time.monotonic()
        url = urllib.parse.urlsplit(self.path)
        self.query = urllib.parse.parse_qs(url.query, keep_blank_values=True)
        template, handler, params = _route(method, url.path)
        route = template or "unmatched"
        self.code = 500
        self.owner = None
        self.streaming = False
        try:
            self._handle(route, template, handler, params)
        except (BrokenPipeError, ConnectionResetError):
            self.code = 499      # the client left while we were answering
        self._record(method, route, started)

    def _handle(self, route, template, handler, params):
        try:
            if handler is None:
                if params:
                    self._json(405, {"error": "method not allowed"},
                               {"Allow": ", ".join(params)})
                else:
                    self._json(404, {"error": "not found"})
            else:
                if template not in NO_LOGIN:
                    self.owner = self._login()
                    self._count_pq()
                getattr(self, "h_" + handler)(**params)
        except Reply as r:
            body = {"error": r.error}
            if r.error_code is not None:
                body["code"] = r.error_code
            self._json(r.code, body)
        except validate.Bad as e:
            self._json(400, {"error": str(e)})
        except i.NotFound:
            self._json(404, {"error": "not found"})
        except AuthUnavailable:
            # LibreChat is down or slow: not a sign-out, so not a 401.
            self._json(503, {"error": "Can't check your login right now. Try again in a minute.",
                             "code": "login_check_down"}, {"Retry-After": "30"})
        except i.KevinBusy:
            self._json(503, {"error": "Kevin is busy. Try again in a minute.", "code": "kevin_busy"})
        except (BrokenPipeError, ConnectionResetError):
            self.code = 499
        except Exception as e:  # noqa: BLE001 -- answer, log the kind, carry on
            # Only the exception's type and where: its message may hold mail words.
            tb = traceback.extract_tb(e.__traceback__)
            where = "%s:%d" % (tb[-1].filename.rsplit("/", 1)[-1], tb[-1].lineno) if tb else ""
            log("http_error", route=route, error=type(e).__name__, at=where)
            if self.streaming:
                # Status and headers are already out: end the stream, don't
                # write a second response into it.
                self.close_connection = True
            else:
                try:
                    self._json(500, {"error": "Something went wrong on the home server."})
                except OSError:
                    pass

    def _record(self, method, route, started):
        seconds = time.monotonic() - started
        reg = self.parts.registry
        reg.inc("kevinmail_http_requests_total", route=route, code=str(self.code))
        if route != "/v1/events":
            reg.observe("kevinmail_http_request_seconds", seconds, route=route)
        log("http", method=method, route=route, code=self.code,
            ms=int(seconds * 1000), owner=hid(self.owner.id) if self.owner else None)

    def _login(self) -> Owner:
        auth = self.headers.get("Authorization", "")
        owner = self.parts.auth.who(auth[7:].strip()) if auth.startswith("Bearer ") else None
        if owner is None:
            raise Reply(401, "sign in again")
        return owner

    def _count_pq(self):
        curve = self.headers.get("X-SSL-Curve")
        pq = "unknown" if not curve else str(describe(curve, None, [])["post_quantum"]).lower()
        self.parts.registry.inc("kevinmail_client_pq_total", post_quantum=pq)

    def _security_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")

    def _json(self, code: int, body, headers: dict | None = None):
        raw = b"" if code == 204 else json.dumps(body).encode()
        self.code = code
        self.send_response(code)
        if code != 204:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self._security_headers()
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _body(self, limit: int) -> bytes:
        if self.headers.get("Transfer-Encoding"):
            raise Reply(411, "send Content-Length")
        try:
            n = int(self.headers.get("Content-Length", ""))
        except ValueError:
            raise Reply(411, "send Content-Length") from None
        if n < 0:
            raise validate.Bad("bad Content-Length")
        if n > limit:
            self.close_connection = True
            raise Reply(413, "too large")
        return self.rfile.read(n)

    def _read_json(self):
        ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if ctype != "application/json":
            raise validate.Bad("send Content-Type: application/json")
        try:
            return json.loads(self._body(MAX_JSON) or b"null")
        except (ValueError, UnicodeDecodeError):
            raise validate.Bad("the body is not valid JSON") from None

    def _q(self, name: str) -> str | None:
        v = self.query.get(name)
        if not v:
            return None
        if len(v) > 1:
            raise validate.Bad("%s given twice" % name)
        return v[0]

    def _publish(self, type_: str, **fields):
        try:
            self.parts.bus.publish(Event(type=type_, owner_id=self.owner.id, **fields))
        except Exception as e:  # noqa: BLE001 -- a lost event costs a refetch only
            log("event_publish_failed", error=type(e).__name__)

    def _own_account(self, account_id: str) -> Account:
        try:
            return self.parts.store.account(self.owner.id, account_id)
        except i.NotFound:
            raise validate.Bad("unknown account") from None

    # --- the calls --------------------------------------------------------

    def h_health(self):
        self._json(200, {"ok": True})

    def h_me(self):
        accounts = self.parts.store.accounts(self.owner.id)
        self._json(200, {"user": {"id": self.owner.id, "name": self.owner.name},
                         "accounts": [self._account_json(a) for a in accounts]})

    def _account_json(self, account: Account) -> dict:
        return convert.account(account, sender.name_for(self.parts.store, account, self.owner))

    def h_connection(self):
        self._json(200, describe(self.headers.get("X-SSL-Curve"),
                                 self.headers.get("X-Real-IP"), self.parts.vpn_nets))

    def h_list_accounts(self):
        accounts = self.parts.store.accounts(self.owner.id)
        self._json(200, {"accounts": [self._account_json(a) for a in accounts]})

    def h_add_account(self):
        b = validate.account_create(self._read_json())
        store = self.parts.store
        for a in store.accounts(self.owner.id):
            if a.email.lower() == b["email"].lower():
                raise validate.Bad("that account is already added")
        account = Account(
            id="a_" + secrets.token_hex(6), owner_id=self.owner.id, kind=b["kind"],
            email=b["email"], display_name=b["display_name"], username=b["username"],
            imap_host=b["imap_host"], imap_port=b["imap_port"],
            smtp_host=b["smtp_host"], smtp_port=b["smtp_port"],
            status=AccountStatus.SYNCING)
        if account.kind != ProviderKind.GMAIL:
            for h, port in ((account.imap_host, account.imap_port),
                            (account.smtp_host, account.smtp_port)):
                try:
                    check_mail_host(h, port, self.parts.mail_host_allow, self.parts.resolve)
                except PrivateHost:
                    raise validate.Bad("%s is on a private network; only public mail "
                                       "servers can be added" % h) from None
                except UnknownHost:
                    raise Reply(422, "Couldn't find the mail server %s." % h) from None
        self._test_login(account, b["password"])
        self._save_new_account(account, b["password"])

    def _test_login(self, account: Account, secret: str) -> None:
        """422 with safe words when the mail server refuses the login."""
        try:
            self.parts.mailbox.test_login(account, secret)
        except i.ProviderError as e:
            log("account_login_refused", account=account.id, error=type(e).__name__)
            raise Reply(422, _said(e) or "The mail server refused the login.") from None

    def _save_new_account(self, account: Account, secret: str) -> None:
        """Store a tested account, start its sync and answer 201."""
        self.parts.store.add_account(account, secret)
        log("account_added", account=account.id, kind=account.kind.value)
        self.parts.on_account_added(account)
        self._publish("account.status", account_id=account.id,
                      account_status=AccountStatus.SYNCING)
        self._json(201, self._account_json(account))

    def h_google_sign_in(self):
        google = self.parts.google
        self._json(200, {"client_id": google.client_id if google else None})

    def h_add_google_account(self):
        b = validate.google_code(self._read_json())
        if self.parts.google is None:
            raise validate.Bad("this server is not set up for logging into Google")
        try:
            key = self.parts.google.exchange(b["code"])
        except i.ProviderError as e:
            raise Reply(422, _said(e) or "Google refused the login.") from None
        existing = self._account_with_address(key.email)
        if existing is not None:
            self._switch_to_google(existing, key)
            return
        account = Account(
            id="a_" + secrets.token_hex(6), owner_id=self.owner.id, kind=ProviderKind.GMAIL,
            email=key.email, display_name=b["display_name"] or key.email, username=key.email,
            status=AccountStatus.SYNCING, **validate.GMAIL)
        self._test_login(account, key.secret)
        self._save_new_account(account, key.secret)

    def _account_with_address(self, address: str) -> Account | None:
        """The person's account for this mailbox, however its address is written."""
        wanted = convert.same_mailbox_key(address)
        for account in self.parts.store.accounts(self.owner.id):
            if convert.same_mailbox_key(account.email) == wanted:
                return account
        return None

    def _switch_to_google(self, account: Account, key: GoogleKey) -> None:
        """Replace an account's app password with Google's key and answer 200.
        Nothing changes unless the new key can sign in."""
        if account.kind != ProviderKind.GMAIL:
            raise validate.Bad("that address is already added as another kind of account")
        switched = dc.replace(account, username=key.email, status=AccountStatus.SYNCING)
        self._test_login(switched, key.secret)
        self.parts.store.set_password(self.owner.id, account.id, key.secret)
        self.parts.store.update_account(switched)
        log("account_switched_to_google", account=account.id)
        self.parts.on_account_switched(switched)
        self._publish("account.status", account_id=account.id,
                      account_status=AccountStatus.SYNCING)
        self._json(200, self._account_json(switched))

    def h_remove_account(self, accountId):
        account = self.parts.store.account(self.owner.id, accountId)
        self.parts.store.remove_account(self.owner.id, accountId)
        # After the removal, so sync sees the account is gone and stops it.
        self.parts.on_account_removed(account)
        log("account_removed", account=accountId)
        self._publish("resync")
        self._json(204, None)

    def h_set_sender(self, accountId):
        changes = validate.sender(self._read_json())
        account = dc.replace(self.parts.store.account(self.owner.id, accountId), **changes)
        self.parts.store.update_account(account)
        log("sender_saved", account=accountId, has_signature=bool(account.signature))
        self._json(200, self._account_json(account))

    def h_folders(self, accountId):
        folders = self.parts.store.folders(self.owner.id, accountId)
        self._json(200, {"folders": [convert.folder(f) for f in folders]})

    def h_threads(self):
        view = self._q("view")
        if view not in validate.VIEWS:
            raise validate.Bad("view must be one of " + ", ".join(validate.VIEWS))
        folder = self._q("folder")
        if (view == "folder") != (folder is not None):
            raise validate.Bad("folder goes with view=folder, and only with it")
        account = self._q("account")
        if account is not None:
            self._own_account(account)
        try:
            page = self.parts.store.threads(self.owner.id, view, account_id=account,
                                            folder_id=folder, cursor=self._cursor(),
                                            limit=self._limit())
        except i.NotFound:
            raise
        except ValueError:      # the store's BadCursor, or a view it can't do
            raise validate.Bad("that page or view isn't valid any more; start again") from None
        self._json(200, {"threads": [convert.summary(s) for s in page.items],
                         "next_cursor": page.next_cursor})

    def _cursor(self):
        c = self._q("cursor")
        if c is not None and len(c) > 500:
            raise validate.Bad("cursor is not valid")
        return c

    def _limit(self) -> int:
        raw = self._q("limit")
        if raw is None:
            return 50
        if not re.fullmatch(r"[0-9]{1,3}", raw) or not 1 <= int(raw) <= 100:
            raise validate.Bad("limit must be from 1 to 100")
        return int(raw)

    def h_thread(self, threadId):
        store = self.parts.store
        t = self._shown_thread(threadId, trash=self._q("trash") == "true")
        marks = {m.id: store.mark(m.id) for m in t.messages}
        show_images = {}
        from_blocked = set()
        for m in t.messages:
            show_images[m.id] = self._images_always_shown(m, marks[m.id])
            if store.is_blocked(self.owner.id, m.from_.email):
                from_blocked.add(m.id)
        self._json(200, convert.thread(t, marks, self._cached_summary(threadId, len(t.messages)),
                                       self.parts.authserv_ids, show_images,
                                       can_make_task=self.parts.kevin_tasks is not None,
                                       snoozed_until=store.snoozed_until(self.owner.id, threadId),
                                       muted=store.is_muted(self.owner.id, threadId),
                                       from_blocked=frozenset(from_blocked)))

    def _shown_thread(self, thread_id: str, trash: bool = False):
        """The thread without what was deleted from it, or only that part.
        A thread without the wanted part comes whole."""
        thread = self.parts.store.thread(self.owner.id, thread_id)
        wanted = []
        for message in thread.messages:
            words = [label.casefold() for label in message.labels]
            is_old_draft = "trash" in words and "drafts" in words
            if ("trash" in words) == trash and not is_old_draft:
                wanted.append(message)
        if not wanted:
            return thread
        labels = set()
        for message in wanted:
            labels.update(message.labels)
        return dc.replace(thread, subject=wanted[-1].subject, labels=sorted(labels),
                                   messages=wanted)

    def h_thread_of_message(self, messageId):
        message = self.parts.store.message(self.owner.id, messageId)      # 404 if not theirs
        self._json(200, {"thread_id": message.thread_id})

    def h_make_task(self, threadId):
        again = validate.boolean(validate.obj(self._read_json()), "again")
        kevin_tasks = self._kevin_tasks()
        thread = self.parts.store.thread(self.owner.id, threadId)
        try:
            task = None if again else kevin_tasks.find(self.owner.id, thread.messages)
            if task is not None:
                return self._json(200, {**task, "is_new": False})
            message = self._message_to_link(thread)
            task = kevin_tasks.add(self.owner.id, message)
        except NoTasksAccount:
            raise Reply(422, "Open Kevin Tasks once, then try again.") from None
        except TasksDown:
            raise Reply(502, "Kevin Tasks can't be reached right now.") from None
        log("task_made", message=hid(message.id))
        return self._json(201, {**task, "is_new": True})

    def _message_to_link(self, thread):
        """The newest message that somebody else wrote, or the newest one."""
        own_address = self._own_account(thread.account_id).email
        own_key = convert.same_mailbox_key(own_address)
        for message in reversed(thread.messages):
            if convert.same_mailbox_key(message.from_.email) != own_key:
                return message
        return thread.messages[-1]

    def h_delete_task(self, taskId):
        kevin_tasks = self._kevin_tasks()
        try:
            task_id = uuid.UUID(taskId)
        except ValueError:
            raise i.NotFound(taskId) from None
        try:
            kevin_tasks.remove(self.owner.id, task_id)
        except TasksDown:
            raise Reply(502, "Kevin Tasks can't be reached right now.") from None
        self._json(204, None)

    def _kevin_tasks(self) -> KevinTasks:
        if self.parts.kevin_tasks is None:
            raise Reply(404, "This server has no Kevin Tasks.")
        return self.parts.kevin_tasks

    def _images_always_shown(self, m, mark) -> bool:
        """True when the person chose to always see this sender's pictures
        and this message is allowed to use that choice."""
        if not m.remote_images:
            return False
        if not convert.images_may_always_show(m, mark, self.parts.authserv_ids):
            return False
        return self.parts.store.sender_images_allowed(self.owner.id, m.from_.email)

    def h_sender_logo(self, threadId):
        thread = self.parts.store.thread(self.owner.id, threadId)
        png = self._sender_logo(thread)
        encoded = base64.b64encode(png).decode("ascii") if png else None
        self._json(200, {"png": encoded})

    def _sender_logo(self, thread) -> bytes | None:
        """The newest sender's logo, only when DMARC passed for their domain."""
        if self.parts.sender_logos is None or not thread.messages:
            return None
        newest = thread.messages[-1]
        if not convert.sender_verified(newest, self.parts.authserv_ids):
            return None
        domain = newest.from_.email.rsplit("@", 1)[-1]
        return self.parts.sender_logos.png_for(domain)

    def _cached_summary(self, thread_id: str, count: int):
        with self.parts.summaries_lock:
            hit = self.parts.summaries.get((self.owner.id, thread_id))
        return hit[1] if hit and hit[0] == count else None

    def h_thread_bookings(self, threadId):
        thread = self.parts.store.thread(self.owner.id, threadId)      # 404 if not theirs
        found = []
        if self.parts.calendar_address is not None and self.parts.bookings is not None:
            found = self.parts.bookings.find(self.owner.id, thread)
        self._json(200, {"calendar_address": self.parts.calendar_address,
                         "bookings": [convert.booking(b) for b in found]})

    def h_thread_action(self, threadId):
        body = self._read_json()
        action, label = validate.thread_action(body)
        self.parts.store.thread(self.owner.id, threadId)      # 404 if not theirs
        try:
            if action == "snooze":
                s = self._snooze(threadId, body)
            elif action == "mute":
                s = Mutes(self.parts.store, self.parts.mailbox).mute(self.owner.id, threadId)
            elif action == "unmute":
                s = Mutes(self.parts.store, self.parts.mailbox).unmute(self.owner.id, threadId)
            else:
                s = self.parts.mailbox.apply(self.owner.id, threadId, action, label)
        except i.ProviderError as e:
            raise Reply(502, _said(e) or "The mail server refused that.") from None
        if action in ENDS_SNOOZE:
            self.parts.store.end_snooze(self.owner.id, threadId)
            s.snoozed_until = None
        self._publish("thread.updated", account_id=s.account_id, thread_id=threadId)
        self._json(200, convert.summary(s))

    def _snooze(self, thread_id, body):
        if self.parts.snoozer is None:
            raise validate.Bad("This home server can't snooze.")
        until = validate.snooze_until(body, _now())
        return self.parts.snoozer.snooze(self.owner.id, thread_id, until)

    def h_verdict(self, messageId):
        body = validate.obj(self._read_json())
        wanted = validate.string(body, "verdict", allowed=validate.VERDICTS)
        store, owner = self.parts.store, self.owner.id
        m = store.message(owner, messageId)
        old = store.mark(messageId)
        if wanted == "not_spam":
            new = KevinMark(Verdict.OK, "You said it isn't spam.")
            # Trust the address from now on only if it really sent this: a
            # spoofed bank mail carries the real bank's From. Never off the
            # back of a phishing mark.
            # Move first: if the mail server refuses, nothing else changes.
            if old.verdict in (Verdict.SPAM, Verdict.PHISHING) or KEVIN_SPAM_LABEL in m.labels:
                self._move(m.account_id, m.thread_id, "inbox", "INBOX")
            if old.verdict != Verdict.PHISHING and \
                    convert.sender_verified(m, self.parts.authserv_ids):
                store.trust_sender(owner, m.from_.email)
            # Else the sender's next mail would be in spam again.
            store.unblock_sender(owner, m.from_.email)
            store.end_unsubscribed(owner, m.account_id, m.from_.email)
        elif wanted == "safe":
            new = KevinMark(Verdict.SAFE, "You said it's safe.", list(old.signals))
        else:
            verdict = Verdict.SPAM if wanted == "spam" else Verdict.PHISHING
            new = KevinMark(verdict, "You marked it.", list(old.signals))
            self._move(m.account_id, m.thread_id, "kevin_spam", KEVIN_SPAM_LABEL)
        store.set_mark(messageId, new)
        if self.parts.memory is not None:
            # The old signals: a person's word does not make an order to an AI harmless.
            self.parts.memory.judged(owner, messageId, new.verdict, old.signals)
        self.parts.registry.inc("kevinmail_verdict_overruled_total",
                                from_verdict=old.verdict.value, to_verdict=wanted)
        log("verdict_set", message=hid(messageId), was=old.verdict.value, now=wanted)
        self._publish("mark.updated", account_id=m.account_id, thread_id=m.thread_id,
                      message_id=messageId, mark=new)
        self._json(200, convert.mark(new))

    def _move(self, account_id, thread_id, role, fallback):
        folders = self.parts.store.folders(self.owner.id, account_id)
        target = next((f.id for f in folders if f.role == role), fallback)
        try:
            self.parts.mailbox.apply(self.owner.id, thread_id, "move", target)
        except i.ProviderError as e:
            raise Reply(502, _said(e) or "The mail server refused the move.") from None
        self.parts.store.end_snooze(self.owner.id, thread_id)
        self._publish("thread.updated", account_id=account_id, thread_id=thread_id)

    def h_attachment(self, messageId, attachmentId):
        name, ctype, data = self.parts.store.attachment(self.owner.id, messageId, attachmentId)
        if not re.fullmatch(r"[\w.+\-]+/[\w.+\-]+", ctype or "", re.ASCII):
            ctype = "application/octet-stream"
        self.code = 200
        self.streaming = True
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", _disposition(name))
        # Opened by mistake in a browser, it still can't run anything.
        self.send_header("Content-Security-Policy", "sandbox; default-src 'none'")
        self._security_headers()
        self.end_headers()
        self.wfile.write(data)

    def h_message_image(self, messageId, index):
        store = self.parts.store
        m = store.message(self.owner.id, messageId)        # 404 if not theirs
        # Phishing is shown as text only (convert.message), so never its pictures.
        if store.mark(messageId).verdict == Verdict.PHISHING:
            raise Reply(403, "Pictures stay off in mail Kevin thinks is phishing.")
        refs = images.image_refs(m.body_html or "")
        if not re.fullmatch(r"[0-9]{1,4}", index) or int(index) >= len(refs):
            raise i.NotFound(index)
        ref = refs[int(index)]
        try:
            content_type, data = self._picture(m, ref)
        except images.ImageFetchFailed as e:
            self._count_image(messageId, ref.kind, e.reason)
            raise Reply(502, "Couldn't get that picture.") from None
        self._count_image(messageId, ref.kind, "ok")
        self._json(200, convert.image(content_type, data))

    def _picture(self, m, ref) -> tuple[str, bytes]:
        """(content type, bytes) of one picture: fetched by the home server
        for a remote one, from the message itself for an inline one."""
        if ref.kind == "remote":
            return images.fetch_remote_image(ref.source, self.parts.image_fence)
        _, declared_type, data = self.parts.store.attachment(self.owner.id, m.id, ref.source)
        declared_type = (declared_type or "").lower()
        if declared_type not in images.IMAGE_TYPES and declared_type not in images.VAGUE_TYPES:
            raise images.ImageFetchFailed("not_an_image")
        if len(data) > images.MAX_IMAGE_BYTES:
            raise images.ImageFetchFailed("too_large")
        return images.picture_type(data), data

    def _count_image(self, message_id, kind, result):
        """Metric and log line for one picture. Never its address."""
        self.parts.registry.inc("kevinmail_image_fetches_total", kind=kind, result=result)
        log("image_fetch", message=hid(message_id), kind=kind, result=result)

    def h_sender_images(self, messageId):
        always = validate.boolean(validate.obj(self._read_json()), "always")
        store = self.parts.store
        m = store.message(self.owner.id, messageId)        # 404 if not theirs
        if always and not convert.images_may_always_show(m, store.mark(messageId),
                                                         self.parts.authserv_ids):
            raise Reply(422, "Pictures can always show only for a sender the mail "
                             "server proved, and never for spam or phishing.")
        store.set_sender_images(self.owner.id, m.from_.email, always)
        log("sender_images_set", message=hid(messageId), always=always)
        self._publish("thread.updated", account_id=m.account_id, thread_id=m.thread_id)
        self._json(200, {"always": always})

    def _invitation_mail(self, message) -> dict | None:
        """The invitation in a message for the calendar, or None without one."""
        if self.parts.calendar is None:
            return None
        # A tap on Yes would tell a spammer that someone reads this address.
        if self.parts.store.mark(message.id).verdict in (Verdict.SPAM, Verdict.PHISHING):
            return None
        return find_invitation(self.parts.store, self.owner.id, message, self.parts.authserv_ids)

    def h_invitation(self, messageId):
        message = self.parts.store.message(self.owner.id, messageId)     # 404 if not theirs
        mail = self._invitation_mail(message)
        invitation = None
        if mail is not None:
            try:
                invitation = self.parts.calendar.look(self.owner.id, mail)
            except NotForCalendar:
                pass        # any .ics file comes here, and it stays an attachment
            except CalendarDown:
                raise Reply(502, CALENDAR_DOWN) from None
        self._json(200, {"invitation": invitation})

    def h_answer_invitation(self, messageId):
        answer, note = validate.invitation_answer(self._read_json())
        message = self.parts.store.message(self.owner.id, messageId)     # 404 if not theirs
        mail = self._invitation_mail(message)
        if mail is None:
            raise Reply(422, "This email has no invitation to answer.")
        try:
            reply = self.parts.calendar.answer(self.owner.id, mail, answer, note)
        except NotForCalendar as problem:
            raise Reply(422, str(problem)) from None
        except CalendarDown:
            raise Reply(502, CALENDAR_DOWN) from None
        outgoing = validate.outgoing({**reply, "account_id": message.account_id,
                                      "in_reply_to": message.id})
        sender.remember_name(self.parts.store, self._own_account(message.account_id), self.owner)
        self._json(200, self._send(outgoing, None))

    def h_upload(self):
        filename = self._q("filename")
        if not filename or len(filename) > 500:
            raise validate.Bad("filename is required")
        data = self._body(self.parts.uploads.max_file)
        try:
            up = self.parts.uploads.put(self.owner.id, filename, data)
        except TooLarge:
            raise Reply(413, "too large") from None
        self._json(201, up)

    def _outgoing(self, is_draft: bool = False) -> Outgoing:
        return self._checked_outgoing(self._read_json(), is_draft)

    def _checked_outgoing(self, body, is_draft: bool = False) -> Outgoing:
        o = validate.outgoing(body, is_draft)
        sender.remember_name(self.parts.store, self._own_account(o.account_id), self.owner)
        for uid in o.uploads:
            if self.parts.uploads.get(self.owner.id, uid) is None:
                raise validate.Bad("an attachment upload has expired; attach it again")
        if o.draft_id is not None and not self._owns_draft(o.draft_id):
            raise validate.Bad("draft_id is not one of your drafts")
        named = {"in_reply_to": o.in_reply_to, "forward_of": o.forward_of,
                 "quote": o.quote.message_id if o.quote else None}
        for name, mid in named.items():
            if mid is not None:
                try:
                    self.parts.store.message(self.owner.id, mid)
                except i.NotFound:
                    raise validate.Bad("%s is not one of your messages" % name) from None
        return o

    def _owns_draft(self, draft_id: str) -> bool:
        """Mailbox has no "whose draft is this" call; the draft is a message in
        the store's drafts view, which is scoped to the owner."""
        owns = getattr(self.parts.mailbox, "owns_draft", None)
        if owns is not None:
            return owns(self.owner.id, draft_id)
        try:
            self.parts.store.message(self.owner.id, draft_id)
            return True
        except i.NotFound:
            return False

    def _draft(self, code: int, draft_id: str, o: Outgoing):
        self._json(code, {"id": draft_id, "outgoing": _outgoing_json(o),
                          "saved_at": convert.when(_now())})

    def h_save_draft(self):
        o = self._outgoing(is_draft=True)
        o.draft_id = None
        draft_id = self.parts.mailbox.save_draft(self.owner.id, o)
        self._draft(201, draft_id, o)

    def h_replace_draft(self, draftId):
        o = self._outgoing(is_draft=True)
        o.draft_id = draftId
        new_id = self.parts.mailbox.save_draft(self.owner.id, o, draftId)
        self._draft(200, new_id, o)

    def h_delete_draft(self, draftId):
        self.parts.mailbox.delete_draft(self.owner.id, draftId)
        self._json(204, None)

    def h_send(self):
        o = self._outgoing()
        key = validate.idempotency_key(self.headers.get("Idempotency-Key"))
        self._json(200, self._send(o, key))

    def _send(self, o: Outgoing, key: str | None) -> dict:
        """Send it, unless an earlier call with this key did -> the ids for the app."""
        if key is not None:
            earlier = self.parts.store.start_send(self.owner.id, key)
            if earlier is not None:
                return self._earlier_send(earlier)
        try:
            message_id, thread_id = self.parts.mailbox.send(self.owner.id, o)
        except i.MaybeSent as e:
            log("send_unclear", account=o.account_id)
            raise Reply(409, _said(e), "maybe_sent") from None
        except i.ProviderError as e:
            if key is not None:
                self.parts.store.forget_send(self.owner.id, key)
            log("send_refused", account=o.account_id, error=type(e).__name__)
            raise Reply(502, _said(e) or "The mail server refused it. Nothing was sent.") from None
        except Exception:
            # The mailbox raises MaybeSent for all that can go wrong later.
            if key is not None:
                self.parts.store.forget_send(self.owner.id, key)
            raise
        if key is not None:
            self.parts.store.finish_send(self.owner.id, key, message_id, thread_id)
        for uid in o.uploads:
            self.parts.uploads.drop(self.owner.id, uid)
        log("sent", account=o.account_id, message=hid(message_id),
            recipients=len(o.to) + len(o.cc) + len(o.bcc))
        self._publish("thread.updated", account_id=o.account_id, thread_id=thread_id)
        return {"message_id": message_id, "thread_id": thread_id}

    @staticmethod
    def _earlier_send(earlier: dict) -> dict:
        """The answer when this key was used before. Nothing is sent now."""
        if earlier["state"] == "sent":
            return {"message_id": earlier["message_id"], "thread_id": earlier["thread_id"]}
        raise Reply(409, "It may have been sent already. Look in Sent.", "maybe_sent")

    def _outbox(self) -> Outbox:
        if self.parts.outbox is None:
            raise i.NotFound("outbox")
        return self.parts.outbox

    def h_outbox(self):
        self._outbox()
        waiting = self.parts.store.outbox(self.owner.id)
        self._json(200, {"mail": [convert.outbox_mail(mail, _now()) for mail in waiting]})

    def h_add_to_outbox(self):
        outbox = self._outbox()
        body = validate.obj(self._read_json())
        key = validate.idempotency_key(self.headers.get("Idempotency-Key"))
        if key is not None:
            # First: its draft and uploads are gone, so the checks would refuse it.
            earlier = outbox.added_before(self.owner.id, key)
            if earlier is not None:
                return self._json(201, convert.outbox_mail(earlier, _now()))
        outgoing = self._checked_outgoing(body.get("outgoing"))
        send_at = validate.send_at(body, _now())
        try:
            mail = outbox.add(self.owner.id, outgoing, send_at, key)
        except i.ProviderError as e:
            raise Reply(502, _said(e) or "It could not be sent.") from None
        for upload_id in outgoing.uploads:
            self.parts.uploads.drop(self.owner.id, upload_id)
        return self._json(201, convert.outbox_mail(mail, _now()))

    def h_reschedule(self, mailId):
        outbox = self._outbox()
        send_at = validate.send_at(validate.obj(self._read_json()), _now())
        try:
            mail = outbox.reschedule(self.owner.id, mailId, send_at)
        except TooLate:
            raise Reply(409, "It was already sent.", "already_sent") from None
        self._json(200, convert.outbox_mail(mail, _now()))

    def h_take_back(self, mailId):
        try:
            draft_id, thread_id = self._outbox().cancel(self.owner.id, mailId)
        except TooLate:
            raise Reply(409, "It was already sent.", "already_sent") from None
        except i.ProviderError:
            raise Reply(502, NOT_IN_DRAFTS) from None
        self._json(200, {"draft_id": draft_id, "thread_id": thread_id})

    def h_search(self):
        q = self._q("q") or ""
        if len(q) > 500:
            raise validate.Bad("q is up to 500 characters")
        filters = {}
        account = self._q("account")
        if account is not None:
            self._own_account(account)
            filters["account"] = account
        for name in ("from", "label"):
            v = self._q(name)
            if v is not None:
                if len(v) > 500:
                    raise validate.Bad("%s is too long" % name)
                filters[name] = v
        for name in ("after", "before"):
            d = validate.date(self._q(name), name)
            if d is not None:
                filters[name] = d
        ha = self._q("has_attachment")
        if ha is not None:
            if ha not in ("true", "false"):
                raise validate.Bad("has_attachment must be true or false")
            filters["has_attachment"] = ha == "true"
        if not q.strip() and not filters:
            raise validate.Bad("search needs words in q, or a filter")
        try:
            page = self.parts.store.search(self.owner.id, q, filters,
                                           cursor=self._cursor(), limit=self._limit())
        except i.NotFound:
            raise
        except ValueError:      # the store's BadCursor
            raise validate.Bad("that page isn't valid any more; search again") from None
        snip = getattr(self.parts.store, "snippet", None) or _store_snippet()
        self._json(200, {"hits": [convert.search_hit(h, q, snip) for h in page.items],
                         "next_cursor": page.next_cursor})

    def h_contacts(self):
        mailed = self.parts.store.contacts(self.owner.id, MAX_CONTACTS)
        contacts = merge_contacts(mailed, self._google_contacts())
        self._json(200, {"contacts": [convert.address(contact) for contact in contacts]})

    def _google_contacts(self) -> list[Address]:
        """The Google contacts of all of this person's accounts."""
        if self.parts.google_contacts is None:
            return []
        return self.parts.google_contacts.of(self._secrets_of_accounts())

    def h_google_contacts_shared(self):
        shared = False
        if self.parts.google_contacts is not None:
            shared = self.parts.google_contacts.are_shared(self._secrets_of_accounts())
        self._json(200, {"shared": shared})

    def _secrets_of_accounts(self) -> list[str]:
        """The app password or Google key of each of this person's accounts."""
        secrets_of_accounts = []
        for account in self.parts.store.accounts(self.owner.id):
            secrets_of_accounts.append(self.parts.store.password(account.id))
        return secrets_of_accounts

    def _thread_from_body(self):
        body = validate.obj(self._read_json())
        tid = validate.string(body, "thread_id", max_len=200)
        return self._shown_thread(tid)

    def h_kevin_summary(self):
        t = self._thread_from_body()
        s = self.parts.kevin.summarize(self.owner.id, t)
        with self.parts.summaries_lock:
            if len(self.parts.summaries) > 2000:
                self.parts.summaries.clear()
            self.parts.summaries[(self.owner.id, t.id)] = (len(t.messages), s)
        self._json(200, s)

    def h_kevin_replies(self):
        t = self._thread_from_body()
        replies = [r for r in self.parts.kevin.suggest_replies(self.owner.id, t)
                   if isinstance(r, str)][:3]
        self._json(200, {"replies": replies})

    def h_kevin_write(self):
        b = validate.write_request(self._read_json())
        thread = None
        if b["thread_id"]:
            try:
                thread = self.parts.store.thread(self.owner.id, b["thread_id"])
            except i.NotFound:
                raise validate.Bad("unknown thread") from None
        try:
            text = self.parts.kevin.write(self.owner.id, b["instruction"], b["prompt"],
                                          b["draft"], thread)
        except ValueError as e:     # Kevin's own "that request makes no sense"
            raise validate.Bad(_said(e) or "Kevin can't do that with this text.") from None
        self._json(200, {"text": text})

    def h_kevin_proofread(self):
        body = validate.obj(self._read_json())
        text = validate.string(body, "text", max_len=20000)
        try:
            fixes = self.parts.kevin.proofread(self.owner.id, text)
        except ValueError as e:
            raise validate.Bad(_said(e) or "Kevin can't proofread this text.") from None
        self._json(200, {"fixes": fixes})

    def h_kevin_ask(self):
        self._answer_question()

    def h_service_ask(self):
        """The same question, asked by Kevin's main chat for a person."""
        self.owner = self._service_owner()
        self._answer_question()

    def _service_owner(self) -> Owner:
        """The person that one of Kevin's services asks for."""
        if not needs_you.has_secret(self.headers.get("X-MCP-Secret", ""),
                                    self.parts.service_secret):
            raise Reply(401, "sign in again")
        address = self.headers.get("X-User-Email", "")
        return Owner(owner_id_for(address), address)

    def _answer_question(self):
        """Kevin's answer from the person's mail, with the emails it came from."""
        body = validate.obj(self._read_json())
        question = validate.string(body, "question", max_len=500)
        account_id = validate.string(body, "account", required=False, max_len=100)
        if account_id is not None:
            self._own_account(account_id)
        try:
            answer, messages = self.parts.kevin.ask(self.owner.id, question, account_id)
        except ValueError as e:
            raise validate.Bad(_said(e) or "Kevin can't answer that.") from None
        sources = [convert.message_ref(message) for message in messages]
        self._json(200, {"answer": answer, "sources": sources})

    def h_briefing(self):
        briefing = self.parts.todays_briefing(self.owner.id)
        if briefing is None:
            raise Reply(404, "No briefing yet.")
        self._json(200, convert.briefing(briefing))

    def h_nudges(self):
        found = []
        if self.parts.nudges is not None:
            found = self.parts.nudges.open_nudges(self.owner.id)
        self._json(200, {"nudges": [convert.nudge(n) for n in found]})

    def h_dismiss_nudge(self, messageId):
        if self.parts.nudges is None:
            raise i.NotFound(messageId)
        self.parts.nudges.dismiss(self.owner.id, messageId)
        self._json(204, None)

    def h_blocked_senders(self):
        blocked = self.parts.store.blocked_senders(self.owner.id)
        self._json(200, {"senders": [convert.blocked_sender(b) for b in blocked]})

    def h_block_sender(self):
        body = validate.obj(self._read_json())
        address = validate.email(body.get("email"), "email")
        store = self.parts.store
        if validate.boolean(body, "blocked"):
            if self._account_with_address(address) is not None:
                raise validate.Bad("That is your own address, so it can't be blocked.")
            store.block_sender(self.owner.id, address, _now())
        else:
            store.unblock_sender(self.owner.id, address)
        log("sender_block_changed", blocked=body["blocked"])
        self._json(204, None)

    def h_subscriptions(self):
        store = self.parts.store
        found = []
        for subscription in store.subscriptions(self.owner.id, _now() - RECENT):
            is_blocked = store.is_blocked(self.owner.id, subscription.sender.email)
            found.append(convert.subscription(subscription, is_blocked))
        self._json(200, {"subscriptions": found, "days": RECENT.days})

    def h_unsubscribe(self):
        body = validate.obj(self._read_json())
        address = validate.email(body.get("email"), "email")
        account = self._own_account(validate.string(body, "account_id", max_len=100))
        if self.parts.unsubscriber is None:
            raise Reply(404, "This server can't unsubscribe.")
        try:
            website = self.parts.unsubscriber.unsubscribe(self.owner.id, account.id, address)
        except NoWayOut:
            raise Reply(422, "This sender gives no safe way to unsubscribe. "
                             "You can block them instead.") from None
        except i.ProviderError as e:
            raise Reply(502, _said(e) or "The mail server refused that.") from None
        out = {"done": website is None}
        if website is not None:
            out["website"] = website
        self._json(200, out)

    def h_needs_you(self):
        owner_id = self._service_owner().id
        own_addresses = {account.email.lower() for account in self.parts.store.accounts(owner_id)}
        threads = self.parts.needs_you_now(owner_id)
        self._json(200, needs_you.answer(threads, own_addresses))

    def h_send_debug_report(self):
        """Keeps the app's log, then asks Kevin what went wrong. The report
        is kept even when Kevin can't answer."""
        reports = self._debug_reports()
        body = validate.debug_report(self._read_json())
        report = reports.save(self.owner.id, body)
        self.parts.registry.inc("kevinmail_debug_reports_total", reason=report["reason"])
        log("debug_report_saved", report=report["id"], owner=hid(self.owner.id),
            reason=report["reason"], lines=len(report["lines"]))
        analysis = None
        error = None
        try:
            analysis = self.parts.kevin.explain_crash(self.owner.id, report)
        except i.KevinBusy as e:
            error = str(e)
        except Exception as e:  # noqa: BLE001 -- the report is saved; say so
            log("debug_report_kevin_failed", report=report["id"], error=type(e).__name__)
            error = "Kevin couldn't look at it."
        report = reports.add_analysis(report, analysis, error)
        self._json(201, convert.debug_report(report))

    def h_debug_reports(self):
        reports = self._debug_reports()
        found = reports.newest(self.owner.id)
        self._json(200, {"reports": [convert.debug_report(r) for r in found]})

    def _debug_reports(self):
        if self.parts.debug_reports is None:
            raise Reply(501, "This server keeps no debug reports.")
        return self.parts.debug_reports

    def h_get_memory(self):
        memory = self.parts.memory
        if memory is None:
            return self._json(200, {"available": False, "on": False})
        try:
            is_on = memory.is_on(self.owner.id)
        except InboxDown:
            raise i.KevinBusy() from None
        return self._json(200, {"available": True, "on": is_on})

    def h_put_memory(self):
        wanted = validate.boolean(validate.obj(self._read_json()), "on")
        memory = self.parts.memory
        if memory is None:
            raise Reply(404, "This server has no memory for Kevin.")
        try:
            is_on = memory.switch(self.owner.id, wanted)
        except SharedLogin:
            raise Reply(403, "Several people use this login, so Kevin keeps nothing for it.") from None
        except InboxDown:
            raise i.KevinBusy() from None
        log("memory_switched", owner=hid(self.owner.id), on=is_on)
        self._json(200, {"available": True, "on": is_on})

    def h_get_settings(self):
        self._json(200, convert.settings(self.parts.store.settings(self.owner.id)))

    def h_put_settings(self):
        current = self.parts.store.settings(self.owner.id)
        s = validate.settings(self._read_json(), current)
        self.parts.store.save_settings(self.owner.id, s)
        log("settings_saved", owner=hid(self.owner.id))
        self._json(200, convert.settings(s))

    def h_events(self):
        """Server-sent events until the client goes or its login stops working."""
        p = self.parts
        last = self.headers.get("Last-Event-ID")
        if last is not None and len(last) > 40:
            last = "x"
        with p.summaries_lock:
            open_now = p.streams.get(self.owner.id, 0)
            if open_now >= p.max_streams_per_owner:
                raise Reply(503, "Too many live connections. Close the app somewhere else.")
            p.streams[self.owner.id] = open_now + 1
        try:
            self._stream(last)
        finally:
            with p.summaries_lock:
                p.streams[self.owner.id] -= 1

    def _stream(self, last):
        p = self.parts
        after, resync = p.bus.start(self.owner.id, last)
        self.code = 200
        self.streaming = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("X-Accel-Buffering", "no")      # nginx: don't hold events back
        self._security_headers()
        self.end_headers()
        self.close_connection = True
        token = self.headers.get("Authorization", "")[7:].strip()
        p.registry.add("kevinmail_event_streams", 1)
        try:
            self.wfile.write(b"retry: 5000\n\n")
            if resync:
                self._sse([resync])
            self.wfile.flush()
            while not p.stopping.is_set():
                got, after = p.bus.wait(self.owner.id, after, timeout=p.keepalive_s)
                if got:
                    self._sse(got)
                else:
                    # A revoked login ends the stream at the next keepalive;
                    # LibreChat being down for a moment does not.
                    try:
                        if p.auth.who(token) is None:
                            break
                    except AuthUnavailable:
                        pass
                    self.wfile.write(b": keepalive\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        finally:
            p.registry.add("kevinmail_event_streams", -1)

    def _sse(self, stamped):
        out = []
        for s in stamped:
            data = json.dumps(convert.event(s.id, s.at, s.event), separators=(",", ":"))
            out.append("id: %s\ndata: %s\n\n" % (s.id, data))
        self.wfile.write("".join(out).encode())


def _store_snippet():
    """the snippet(text, query) -> (snippet, highlight ranges), once it lands."""
    try:
        from .. import store
    except ImportError:
        return None
    return getattr(store, "snippet", None)


def _said(e: Exception) -> str:
    """A provider or Kevin message, made safe to show: one short line of
    printable text. The sync keeps passwords and protocol transcripts out of it."""
    text = " ".join(str(e).split())
    return "".join(c for c in text if c.isprintable())[:200]


def _outgoing_json(o: Outgoing) -> dict:
    out = {"account_id": o.account_id, "to": [convert.address(a) for a in o.to],
           "subject": o.subject, "body_text": o.body_text,
           "cc": [convert.address(a) for a in o.cc],
           "bcc": [convert.address(a) for a in o.bcc], "uploads": list(o.uploads)}
    for name in ("in_reply_to", "forward_of", "draft_id"):
        if getattr(o, name) is not None:
            out[name] = getattr(o, name)
    if o.formats is not None:
        out["formats"] = [convert.text_format(f) for f in o.formats]
    if o.quote is not None:
        out["quote"] = {"message_id": o.quote.message_id, "start": o.quote.start}
    return out


def _disposition(filename: str) -> str:
    ascii_name = "".join(c if 32 <= ord(c) < 127 and c not in '"\\;' else "_"
                         for c in filename)[:150] or "attachment"
    return "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (
        ascii_name, urllib.parse.quote(filename[:150], safe=""))


def _now():
    return dt.datetime.now(dt.timezone.utc)


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64
    max_connections = MAX_CONNECTIONS

    def server_activate(self):
        self._slots = threading.BoundedSemaphore(self.max_connections)
        super().server_activate()

    def process_request(self, request, client_address):
        # A thread per connection, but only so many: past that, close at once
        # rather than let a flood take the pod's memory.
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


def make_api(parts: Parts, host: str = "0.0.0.0", port: int = 8080) -> http.server.HTTPServer:
    # The post-quantum alert watches post_quantum="false" with increase().
    for post_quantum in ("true", "false", "unknown"):
        parts.registry.zero("kevinmail_client_pq_total", post_quantum=post_quantum)
    srv = _Server((host, port), Api)
    srv.parts = parts
    return srv


class _Metrics(http.server.BaseHTTPRequestHandler):
    server_version = "kevinmail"
    sys_version = ""
    timeout = 10

    def log_message(self, *a):
        pass

    def do_GET(self):
        if urllib.parse.urlsplit(self.path).path != "/metrics":
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        for collect in self.server.collectors:
            try:
                for name, value in collect().items():
                    self.server.registry.set(name, value)
            except Exception as e:  # noqa: BLE001 -- a broken gauge mustn't hide the rest
                log("metrics_collect_failed", error=type(e).__name__)
        raw = self.server.registry.text().encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def make_metrics(registry: Registry = REGISTRY, host: str = "0.0.0.0",
                 port: int = 9100, collectors=()) -> http.server.HTTPServer:
    """collectors: callables returning {gauge name: value} read at each
    scrape, such as the store.stats()."""
    srv = _Server((host, port), _Metrics)
    srv.registry = registry
    srv.collectors = list(collectors)
    return srv
