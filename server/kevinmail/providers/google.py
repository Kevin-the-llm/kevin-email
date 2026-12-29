"""google.py -- Gmail with Google's own sign-in instead of an app password.

The phone gets a one-time code from Google. exchange() swaps it for a refresh
token, which lasts until the person ends it at Google. The store keeps that
token where an app password would be, sealed the same way, with SECRET_PREFIX
in front so the two can be told apart.

Google's mail servers take an access token instead (XOAUTH2). It lasts about
an hour, so it is asked for when needed and only ever held in memory.
"""
from __future__ import annotations

import base64
import dataclasses as dc
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable

from ..interfaces import LoginFailed, ProviderError
from ..logjson import log
from . import tls

TOKEN_URL = "https://oauth2.googleapis.com/token"
MAIL_SCOPE = "https://mail.google.com/"
CONTACTS_SCOPE = "https://www.googleapis.com/auth/contacts.readonly"
SECRET_PREFIX = "google-oauth:"
TIMEOUT = 20
MAX_ANSWER = 64 * 1024
# An access token is replaced this long before it ends.
EARLY = 5 * 60


@dc.dataclass(frozen=True)
class GoogleKey:
    """What a one-time code was swapped for."""
    email: str
    refresh_token: str

    @property
    def secret(self) -> str:
        """What the store keeps in place of an app password."""
        return SECRET_PREFIX + self.refresh_token


class TokenRefused(Exception):
    """Google answered with an error, such as invalid_grant."""

    def __init__(self, error: str):
        super().__init__(error)
        self.error = error


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """The secrets in a request must never follow a redirect elsewhere."""

    def redirect_request(self, *args, **kwargs):
        return None


def is_google_secret(secret: str) -> bool:
    """Whether the stored secret is Google's, not an app password."""
    return secret.startswith(SECRET_PREFIX)


def post_to_google(form: dict[str, str]) -> dict:
    """POST a form to Google's token address. -> its JSON answer."""
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=tls.context()), NoRedirect)
    request = urllib.request.Request(TOKEN_URL, data=urllib.parse.urlencode(form).encode())
    try:
        with opener.open(request, timeout=TIMEOUT) as response:
            answer = json.loads(response.read(MAX_ANSWER))
    except urllib.error.HTTPError as error:
        raise _refusal(error) from None
    except (OSError, ValueError) as error:
        log("google_unreachable", error=type(error).__name__)
        raise ProviderError("Could not reach Google. Try again in a minute.") from None
    if not isinstance(answer, dict):
        raise ProviderError("Google gave an answer that makes no sense.")
    return answer


def _refusal(error: urllib.error.HTTPError) -> Exception:
    """The exception for an HTTP error: TokenRefused when Google says why."""
    try:
        answer = json.loads(error.read(MAX_ANSWER))
    except (OSError, ValueError):
        answer = None
    if 400 <= error.code < 500 and isinstance(answer, dict) and answer.get("error"):
        return TokenRefused(str(answer["error"])[:60])
    log("google_unavailable", code=error.code)
    return ProviderError("Google can't sign in right now. Try again in a minute.")


class GoogleSignIn:
    """This server's own client at Google (KEVINMAIL_GOOGLE_CLIENT_ID)."""

    def __init__(self, client_id: str, client_secret: str,
                 post: Callable[[dict[str, str]], dict] = post_to_google,
                 clock: Callable[[], float] = time.monotonic):
        self.client_id = client_id
        self._client_secret = client_secret
        self._post, self._clock = post, clock
        self._lock = threading.Lock()
        # refresh token -> (access token, when to replace it)
        self._access: dict[str, tuple[str, float]] = {}
        # refresh token -> what the person allowed at Google
        self._scopes: dict[str, list[str]] = {}

    def exchange(self, code: str) -> GoogleKey:
        """Swap the phone's one-time code for a lasting key."""
        # The phone's code has no redirect address, and Google wants that said.
        form = {"grant_type": "authorization_code", "code": code, "redirect_uri": ""}
        try:
            answer = self._ask(form)
        except TokenRefused as refused:
            if refused.error == "invalid_grant":
                raise LoginFailed("Google did not accept that login. Try again.") from None
            raise self._setup_trouble(refused) from None
        if MAIL_SCOPE not in str(answer.get("scope", "")).split():
            raise LoginFailed("Google gave no access to Gmail. Log into Google again and allow it.")
        refresh_token = answer.get("refresh_token")
        if not isinstance(refresh_token, str) or not refresh_token:
            raise ProviderError("Google gave no lasting key. Log into Google again.")
        return GoogleKey(self._address(answer.get("id_token")), refresh_token)

    def access_token(self, refresh_token: str) -> tuple[str, bool]:
        """An access token, and whether Google made it just now."""
        with self._lock:
            token, replace_at = self._access.get(refresh_token, ("", 0.0))
            if token and self._clock() < replace_at:
                return token, False
            token, lifetime = self._new_access_token(refresh_token)
            self._access[refresh_token] = (token, self._clock() + lifetime - EARLY)
            return token, True

    def allows_contacts(self, refresh_token: str) -> bool:
        """Whether the person allowed contacts when they logged into Google."""
        self.access_token(refresh_token)
        with self._lock:
            return CONTACTS_SCOPE in self._scopes.get(refresh_token, [])

    def forget_access_token(self, refresh_token: str) -> None:
        """Ask Google for a new access token next time."""
        with self._lock:
            self._access.pop(refresh_token, None)

    def _new_access_token(self, refresh_token: str) -> tuple[str, int]:
        """-> (access token, seconds it lasts)"""
        try:
            answer = self._ask({"grant_type": "refresh_token", "refresh_token": refresh_token})
        except TokenRefused as refused:
            self._access.pop(refresh_token, None)
            if refused.error == "invalid_grant":
                raise LoginFailed("Google ended this login. Log into Google again.") from None
            raise self._setup_trouble(refused) from None
        token, lifetime = answer.get("access_token"), answer.get("expires_in")
        if not isinstance(token, str) or not token or not isinstance(lifetime, int):
            raise ProviderError("Google gave an answer that makes no sense.")
        self._scopes[refresh_token] = str(answer.get("scope", "")).split()
        return token, lifetime

    def _ask(self, form: dict[str, str]) -> dict:
        return self._post({"client_id": self.client_id,
                           "client_secret": self._client_secret, **form})

    def _setup_trouble(self, refused: TokenRefused) -> ProviderError:
        """Any other refusal is about this server's client, not the person."""
        log("google_refused", error=refused.error)
        return ProviderError("Google refused this server's own key. Check its Google settings.")

    def _address(self, id_token) -> str:
        """The address in an id_token. It came straight from Google over TLS,
        so its signature needs no check (OpenID Connect Core 3.1.3.7)."""
        try:
            payload = str(id_token).split(".")[1]
            padding = "=" * (-len(payload) % 4)
            claims = json.loads(base64.urlsafe_b64decode(payload + padding))
            address, audience = claims["email"], claims["aud"]
            verified = claims["email_verified"]
        except (IndexError, KeyError, TypeError, ValueError):
            raise ProviderError("Google did not say whose mailbox this is.") from None
        if audience != self.client_id or verified is not True or not isinstance(address, str):
            raise ProviderError("Google did not say whose mailbox this is.")
        return address


class GoogleLogin:
    """One login to a Google mail server, over IMAP or SMTP."""

    def __init__(self, sign_in: GoogleSignIn | None, secret: str):
        if sign_in is None:
            raise ProviderError("This server is not set up for logging into Google.")
        self._sign_in = sign_in
        self._refresh_token = secret.removeprefix(SECRET_PREFIX)
        self._access_token, self._is_new = sign_in.access_token(self._refresh_token)

    def xoauth2(self, username: str) -> str:
        """The XOAUTH2 first message, before base64."""
        return "user=%s\x01auth=Bearer %s\x01\x01" % (username, self._access_token)

    def refused_for_good(self) -> bool:
        """The mail server refused the access token. False when it was an older
        one that may just have ended early; the next login gets a new one."""
        self._sign_in.forget_access_token(self._refresh_token)
        return self._is_new
