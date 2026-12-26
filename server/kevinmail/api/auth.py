"""auth.py -- who is calling, asked of LibreChat, as errand-runner does.

The app sends the same login it uses for Kevin's chat (Authorization: Bearer
<chat token>). We ask LibreChat GET /api/user whose login it is. No signing
secret is shared with this service, and the token is never stored or logged:
the cache is keyed by its SHA-256.

Who may use mail: KEVINMAIL_OWNERS, whole email addresses, comma-separated.
The login's whole address must be listed (case aside): a namesake at another
domain, or alex_@ for alex@, gets nothing. Empty means nobody, so a new
LibreChat account gets nothing until it is listed.

The owner id is u_<the whole address, lower case>, so sam@old.example and
sam@new.example never share a mailbox. Before 0.2.0 it was the part before
the @ as a slug; owner_moves() says which old ids move to which new ones.

If LibreChat can't be asked (down, slow, 5xx), who() raises AuthUnavailable
and the API answers 503, not 401: a hiccup must not sign the app out.
"""
from __future__ import annotations

import hashlib
import json
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from ..logjson import log
from ..models import Owner

# A plain browser agent: LibreChat's limiter refuses some bare clients.
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/130.0.0.0 Safari/537.36")


CLUSTER_SUFFIXES = (".svc", ".svc.cluster.local")


def check_chat_url(url: str) -> None:
    """The person's chat token goes to this URL."""
    check_service_url(url, "KEVINMAIL_CHAT_URL")


def check_service_url(url: str, setting: str) -> None:
    """A login or mail goes to this URL, so it must be https. The one
    exception is a Service name inside the cluster (http://librechat.x.svc...),
    which never leaves the home server; say so explicitly by using that name."""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme == "https" and host:
        return
    if parts.scheme == "http" and host.endswith(CLUSTER_SUFFIXES):
        return
    raise ValueError("%s must be https:// (or http:// to a "
                     "*.svc.cluster.local Service name)" % setting)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuses every redirect, so a login never follows one to another host."""

    def redirect_request(self, *args, **kwargs):
        return None


def open_without_redirects(ca_file: str | None = None):
    """A function like urlopen, over TLS 1.3, that never follows a redirect:
    urllib would send a login or mail on to wherever the answer points."""
    context = ssl.create_default_context(cafile=ca_file)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    direct = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context), NoRedirect)
    return direct.open


class AuthUnavailable(Exception):
    """LibreChat could not say whose login this is. Not the same as "no one's"."""


def parse_owners(text: str) -> frozenset[str]:
    owners = frozenset(o.strip().lower() for o in text.split(",") if o.strip())
    for o in owners:
        if "@" not in o:
            raise ValueError("KEVINMAIL_OWNERS lists whole email addresses")
    return owners


def owner_id_for(email: str) -> str:
    """A person's owner id: u_ and their whole address, lower case."""
    return "u_" + (email or "").strip().lower()


def old_owner_key(email: str) -> str:
    """The key before 0.2.0: the local part as a slug, alex.morgan@x ->
    alex-morgan. Only for moving old mail to the new id."""
    local = (email or "").split("@")[0]
    return re.sub(r"[^a-z0-9]+", "-", local.strip().lower()).strip("-")[:64]


def owner_moves(owners) -> dict:
    """{old owner id: new owner id} for every owner whose old id is theirs
    alone. Two owners with the same old id cannot be told apart, so neither
    is moved."""
    owners_by_old_id: dict[str, list[str]] = {}
    for address in owners:
        old_owner_id = "u_" + old_owner_key(address)
        owners_by_old_id.setdefault(old_owner_id, []).append(address)
    moves = {}
    for old_owner_id, addresses in owners_by_old_id.items():
        if len(addresses) == 1:
            moves[old_owner_id] = owner_id_for(addresses[0])
    return moves


class LibreChatAuth:
    """Implements interfaces.Auth."""

    OK_TTL = 60          # a good login is trusted for a minute, as in errand-runner
    BAD_TTL = 10         # a bad one is refused for ten seconds without asking again
    MAX_ENTRIES = 500

    def __init__(self, chat_url: str, owners: frozenset[str], timeout: float = 10,
                 opener=None, clock=time.monotonic, ca_file: str | None = None):
        check_chat_url(chat_url)
        if opener is None:
            # check_chat_url above allows only https, or http to a cluster Service.
            opener = open_without_redirects(ca_file)
        self.chat_url = chat_url.rstrip("/")
        self.owners = owners
        self.timeout = timeout
        self._open = opener
        self._clock = clock
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[Owner | None, float]] = {}

    def who(self, bearer_token: str) -> Owner | None:
        """The listed owner behind this login, None for no one, or raises
        AuthUnavailable when LibreChat can't be asked."""
        if not bearer_token or not self.chat_url or len(bearer_token) > 4096:
            return None
        key = hashlib.sha256(bearer_token.encode()).hexdigest()
        now = self._clock()
        with self._lock:
            hit = self._cache.get(key)
        if hit:
            owner, at = hit
            if now - at < (self.OK_TTL if owner else self.BAD_TTL):
                return owner
        owner = self._ask(bearer_token)
        with self._lock:
            if len(self._cache) >= self.MAX_ENTRIES:
                self._make_room()
            self._cache[key] = (owner, now)
        return owner

    def _make_room(self) -> None:
        """Drop the logins that were refused. A flood of made-up tokens then
        costs only its own entries, and the people signed in stay cached."""
        refused_keys = []
        for key, (owner, _at) in self._cache.items():
            if owner is None:
                refused_keys.append(key)
        for key in refused_keys:
            del self._cache[key]
        if len(self._cache) >= self.MAX_ENTRIES:
            self._cache.clear()

    def _ask(self, token: str) -> Owner | None:
        req = urllib.request.Request(self.chat_url + "/api/user", headers={
            "Authorization": "Bearer " + token, "User-Agent": UA,
            "Accept": "application/json"})
        try:
            with self._open(req, timeout=self.timeout) as r:
                body = json.load(r)
        except urllib.error.HTTPError as e:
            # 401/403: LibreChat says the login is bad. Anything else: it is
            # having trouble, which is not a sign-out.
            log("auth_check_failed", status=e.code)
            if e.code in (401, 403):
                return None
            raise AuthUnavailable() from None
        except (OSError, ValueError) as e:
            log("auth_check_failed", error=type(e).__name__)
            raise AuthUnavailable() from None
        if not isinstance(body, dict):
            raise AuthUnavailable()
        address = str(body.get("email") or "").strip().lower()
        if not address or address not in self.owners:
            if address:
                log("auth_not_listed")
            return None
        name = str(body.get("name") or body.get("username") or address)[:100]
        return Owner(owner_id_for(address), name)
