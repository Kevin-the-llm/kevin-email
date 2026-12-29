"""google_contacts.py -- the person's Google contacts, for the To suggestions.

Only for accounts that use Google's own sign-in, and only when the person
allowed contacts there. They are kept in memory and never stored.
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable

from ..interfaces import ProviderError
from ..logjson import log
from ..models import Address
from . import tls
from .google import SECRET_PREFIX, GoogleSignIn, NoRedirect, is_google_secret

CONTACTS_URL = "https://people.googleapis.com/v1/people/me/connections"
TIMEOUT = 10
# The suggestions from the person's own mail wait this long for Google.
MAX_WAIT = 3
MAX_ANSWER = 8 * 1024 * 1024
PAGE_SIZE = 1000            # Google's most
MAX_PAGES = 3
FRESH_FOR = 60 * 60
RETRY_AFTER = 5 * 60

# The same rule as for a recipient (api/validate.py).
_EMAIL = re.compile(r"[^\s@<>,;\"]+@[^\s@<>,;\"]+")


def get_page(access_token: str, page_token: str | None) -> dict:
    """One page of contacts from Google's People API. -> its JSON answer."""
    query = {"personFields": "names,emailAddresses", "pageSize": str(PAGE_SIZE),
             "sortOrder": "FIRST_NAME_ASCENDING",
             "fields": "nextPageToken,connections(names/displayName,emailAddresses/value)"}
    if page_token:
        query["pageToken"] = page_token
    request = urllib.request.Request(CONTACTS_URL + "?" + urllib.parse.urlencode(query),
                                     headers={"Authorization": "Bearer " + access_token})
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=tls.context()), NoRedirect)
    with opener.open(request, timeout=TIMEOUT) as response:
        return json.loads(response.read(MAX_ANSWER))


def addresses_in(page: dict) -> list[Address]:
    """Each email address on a page, with its person's name."""
    found = []
    for person in page.get("connections", []):
        name = ""
        for person_name in person.get("names", [])[:1]:
            name = " ".join(person_name.get("displayName", "").split())
        for email in person.get("emailAddresses", []):
            address = email.get("value", "").strip()
            if _EMAIL.fullmatch(address):
                found.append(Address(address, name))
    return found


def _refresh_tokens_in(secrets: list[str]) -> list[str]:
    """Google's lasting keys among these secrets. App passwords are left out."""
    refresh_tokens = []
    for secret in secrets:
        if is_google_secret(secret):
            refresh_tokens.append(secret.removeprefix(SECRET_PREFIX))
    return refresh_tokens


class GoogleContacts:
    """Reads contacts with the lasting keys the store keeps, about once an hour."""

    def __init__(self, sign_in: GoogleSignIn,
                 get: Callable[[str, str | None], dict] = get_page,
                 clock: Callable[[], float] = time.monotonic):
        self._sign_in = sign_in
        self._get, self._clock = get, clock
        self._lock = threading.Lock()
        # refresh token -> (contacts, when to ask again)
        self._kept: dict[str, tuple[list[Address], float]] = {}
        self._refreshes: dict[str, threading.Thread] = {}

    def of(self, secrets: list[str]) -> list[Address]:
        """The contacts of the accounts with these secrets. None for an app
        password, or when the person did not allow contacts. Google gets
        MAX_WAIT in all; what comes later is there the next time."""
        refresh_tokens = _refresh_tokens_in(secrets)
        refreshes = [self._start_refresh(token) for token in refresh_tokens]
        deadline = time.monotonic() + MAX_WAIT
        for refresh in refreshes:
            if refresh is not None:
                refresh.join(max(0, deadline - time.monotonic()))
        contacts = []
        with self._lock:
            for token in refresh_tokens:
                kept, _ask_again_at = self._kept.get(token, ([], 0))
                contacts.extend(kept)
        return contacts

    def are_shared(self, secrets: list[str]) -> bool:
        """Whether one of the accounts with these secrets shares its contacts."""
        for refresh_token in _refresh_tokens_in(secrets):
            try:
                if self._sign_in.allows_contacts(refresh_token):
                    return True
            except ProviderError as error:
                log("google_contacts_unknown", error=type(error).__name__)
        return False

    def _start_refresh(self, refresh_token: str) -> threading.Thread | None:
        """The thread that asks Google now, one per account at a time. None
        while the kept contacts are fresh."""
        with self._lock:
            running = self._refreshes.get(refresh_token)
            if running is not None:
                return running
            kept = self._kept.get(refresh_token)
            if kept is not None and self._clock() < kept[1]:
                return None
            refresh = threading.Thread(target=self._refresh, args=(refresh_token,),
                                       name="google-contacts", daemon=True)
            self._refreshes[refresh_token] = refresh
            refresh.start()
            return refresh

    def _refresh(self, refresh_token: str) -> None:
        """Ask Google and keep the answer. After a failure the contacts from
        before stay."""
        contacts = None
        wait = RETRY_AFTER
        try:
            contacts = self._fetch(refresh_token)
            wait = FRESH_FOR
        except Exception as error:  # noqa: BLE001 -- the other suggestions still work
            # 403 also means that contacts were not allowed, or that the
            # People API is off in this server's Google project.
            log("google_contacts_failed", error=type(error).__name__,
                code=getattr(error, "code", None))
        with self._lock:
            if contacts is None:
                contacts, _ask_again_at = self._kept.get(refresh_token, ([], 0))
            self._kept[refresh_token] = (contacts, self._clock() + wait)
            del self._refreshes[refresh_token]

    def _fetch(self, refresh_token: str) -> list[Address]:
        """Every contact with an address, up to MAX_PAGES pages."""
        access_token, _is_new = self._sign_in.access_token(refresh_token)
        contacts = []
        page_token = None
        for _ in range(MAX_PAGES):
            page = self._get(access_token, page_token)
            contacts.extend(addresses_in(page))
            page_token = page.get("nextPageToken")
            if not page_token:
                break
        return contacts


def merge_contacts(mailed: list[Address], in_google: list[Address]) -> list[Address]:
    """Each address once, people written to first. Google fills in a missing name."""
    merged = {}
    for contact in [*mailed, *in_google]:
        key = contact.email.lower()
        known = merged.get(key)
        if known is None:
            merged[key] = contact
        elif not known.name:
            merged[key] = Address(known.email, contact.name)
    return list(merged.values())
