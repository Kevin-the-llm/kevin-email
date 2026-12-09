"""client.py -- asks Kevin through LibreChat's tool-less `mail-helper` entry.

Ported from kevin-texts lib/kevin_api.dart (how the texts app asks the
`texts-helper` entry); keep the two in step:
  * The entry must be one with NO tools. The server adds an entry's tools
    whatever the client asks for, so "no tools" cannot be asked for: if the
    server has no tool-less `mail-helper`, the question is NOT sent with
    another entry (KevinNotSetUp).
  * The chat is temporary (isTemporary), so other people's mail never sits
    in anybody's chat list.
  * A reply is not streamed: post, ask every second whether it is done,
    then read the conversation. An error part in place of the answer is a
    failure, not an answer.
  * The server refuses clients whose User-Agent is not a browser's.
  * TLS to Kevin trusts KEVINMAIL_CA_FILE when it is set, else the public CAs.

The mail service has no person's login in the background, so it signs in
as its own LibreChat user (KEVINMAIL_LIBRECHAT_EMAIL / _PASSWORD, from a
Secret). That user needs no 2FA and sees only `mail-helper`.

Kevin is the local model only (the chat's own Ollama model). There is no
cloud fallback, and there never will be: a failure is KevinBusy.
"""
from __future__ import annotations

import http.cookies
import json
import os
import ssl
import threading
import time
import urllib.error
import urllib.request
import uuid
from typing import Callable, Protocol

from ..api.auth import NoRedirect, check_chat_url
from ..interfaces import KevinBusy

USER_AGENT = ("Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/130.0.0.0 Mobile Safari/537.36")
HELPER_SPEC = "mail-helper"
NO_PARENT = "00000000-0000-0000-0000-000000000000"
MAX_RESPONSE = 4 * 1024 * 1024     # a config or a conversation; never more


class KevinNotSetUp(KevinBusy):
    """LibreChat has no tool-less mail-helper entry. Never fall back."""


class KevinFailed(KevinBusy):
    """Kevin's model gave up (an error part in place of the answer)."""


class Transport(Protocol):
    def ask(self, prompt: str, timeout_s: float) -> str:
        """Kevin's whole answer to one prompt, or KevinBusy."""


class LibreChat:
    """Transport over LibreChat's own API, as the apps use it."""

    def __init__(self, base: str, email: str, password: str, ca_file: str | None = None,
                 spec: str = HELPER_SPEC, opener: Callable | None = None,
                 sleep: Callable[[float], None] = time.sleep, poll_s: float = 1.0):
        # Kevin's own password goes to this address: https, or a cluster Service.
        check_chat_url(base)
        self.base = base.rstrip("/")
        self.email, self.password = email, password
        self.spec_name = spec
        self._token: str | None = None
        self._refresh: str | None = None
        self._spec: dict | None = None
        self._lock = threading.Lock()
        self._sleep = sleep
        self.poll_s = poll_s

        if opener is not None:
            self._open = opener
        else:
            # In the cluster Kevin is plain http on the pod network (as
            # errand-runner). For https, KEVINMAIL_CA_FILE or the public CAs.
            ctx = ssl.create_default_context(cafile=ca_file) if ca_file else ssl.create_default_context()
            ctx.minimum_version = ssl.TLSVersion.TLSv1_3
            handler = urllib.request.HTTPSHandler(context=ctx)
            # NoRedirect: a redirect would carry the login to another host.
            self._open = urllib.request.build_opener(handler, NoRedirect).open

    @classmethod
    def from_env(cls, env=os.environ) -> "LibreChat":
        return cls(env.get("KEVINMAIL_LIBRECHAT_URL", "https://kevin.example.com"),
                   env.get("KEVINMAIL_LIBRECHAT_EMAIL", ""),
                   env.get("KEVINMAIL_LIBRECHAT_PASSWORD", ""),
                   env.get("KEVINMAIL_CA_FILE") or None,
                   env.get("KEVINMAIL_KEVIN_SPEC", HELPER_SPEC))

    # ---- HTTP ----------------------------------------------------------

    def _raw(self, method: str, path: str, body=None, auth=True, cookie=None, timeout=60):

        req = urllib.request.Request(self.base + path, method=method)
        req.add_header("User-Agent", USER_AGENT)
        req.add_header("Accept", "application/json")
        if auth and self._token:
            req.add_header("Authorization", "Bearer " + self._token)
        if cookie:
            req.add_header("Cookie", cookie)
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            req.add_header("Content-Type", "application/json")
        try:
            res = self._open(req, data=data, timeout=timeout)
            status, headers, text = res.status, res.headers, res.read(MAX_RESPONSE + 1)
        except urllib.error.HTTPError as e:
            status, headers, text = e.code, e.headers, e.read(MAX_RESPONSE + 1)
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            raise KevinBusy("Kevin can't be reached.") from e
        if len(text or b"") > MAX_RESPONSE:
            raise KevinBusy("Kevin's server sent too much.")
        try:
            doc = json.loads(text or b"null")
        except ValueError:
            doc = None
        self._keep_refresh(headers)
        return status, doc

    def _keep_refresh(self, headers):
        for value in (headers.get_all("Set-Cookie") or []) if headers else []:
            c = http.cookies.SimpleCookie()
            try:
                c.load(value)
            except http.cookies.CookieError:
                continue
            if "refreshToken" in c and c["refreshToken"].value:
                self._refresh = "refreshToken=" + c["refreshToken"].value

    def _login(self):
        if not self.email or not self.password:
            raise KevinNotSetUp("Kevin's login for mail is not set up.")
        status, doc = self._raw("POST", "/api/auth/login", auth=False,
                                body={"email": self.email, "password": self.password})
        if status == 200 and isinstance(doc, dict) and isinstance(doc.get("token"), str) \
                and not doc.get("twoFAPending") and not doc.get("tempToken"):
            self._token = doc["token"]
            return
        raise KevinNotSetUp("Kevin refused the mail service's login (code %s)." % status)

    def _renew(self):
        with self._lock:
            if self._refresh:
                status, doc = self._raw("POST", "/api/auth/refresh", auth=False, cookie=self._refresh)
                if status == 200 and isinstance(doc, dict) and isinstance(doc.get("token"), str):
                    self._token = doc["token"]
                    return
            self._login()

    def _call(self, method, path, body=None, timeout=60):
        if not self._token:
            self._renew()
        status, doc = self._raw(method, path, body, timeout=timeout)
        if status == 401:
            self._renew()
            status, doc = self._raw(method, path, body, timeout=timeout)
        if status == 401:
            raise KevinNotSetUp("Kevin refused the mail service's login.")
        if status >= 400:
            raise KevinBusy("Kevin is busy (code %d)." % status)
        return doc

    # ---- the entry -------------------------------------------------------

    def helper_spec(self) -> dict:
        if self._spec is None:
            cfg = self._call("GET", "/api/config")
            specs = []
            if isinstance(cfg, dict) and isinstance(cfg.get("modelSpecs"), dict):
                specs = cfg["modelSpecs"].get("list") or []
            for s in specs:
                tools = s.get("mcpServers") if isinstance(s, dict) else None
                if isinstance(s, dict) and s.get("name") == self.spec_name and not tools:
                    self._spec = s
                    break
            else:
                raise KevinNotSetUp("Kevin at home is not set up for mail yet.")
        return self._spec

    def ask(self, prompt: str, timeout_s: float = 120) -> str:
        spec = self.helper_spec()
        preset = spec.get("preset") or {}
        endpoint = str(preset.get("endpoint") or "")
        body = {
            "text": prompt, "sender": "User", "isCreatedByUser": True,
            "parentMessageId": NO_PARENT, "conversationId": None,
            "messageId": str(uuid.uuid4()), "error": False,
            "endpoint": endpoint, "endpointType": "custom",
            "model": preset.get("model"), "modelLabel": preset.get("modelLabel"),
            "spec": spec.get("name"), "maxContextTokens": preset.get("maxContextTokens"),
            "key": "never", "isTemporary": True, "isRegenerate": False, "isContinued": False,
            "ephemeralAgent": {"mcp": []},
            "timezone": os.environ.get("TZ", "UTC"),
            "clientRequestId": str(uuid.uuid4()), "generationProtocolVersion": 2,
        }
        body = {k: v for k, v in body.items() if v is not None}
        started = self._call("POST", "/api/agents/chat/" + endpoint, body)
        cid = None
        if isinstance(started, dict):
            cid = started.get("conversationId") or started.get("streamId")
        if not isinstance(cid, str):
            raise KevinBusy("Kevin did not start an answer.")
        return self._wait(cid, timeout_s)

    def _wait(self, cid: str, timeout_s: float) -> str:
        """The server can say "not busy" a moment before the answer is saved:
        believe it only when the answer is there, or after a few more looks."""
        end = time.monotonic() + timeout_s
        quiet = misses = 0
        while True:
            self._sleep(self.poll_s)
            if time.monotonic() > end:
                raise KevinBusy("Kevin took too long.")
            try:
                st = self._call("GET", "/api/agents/chat/status/%s?generationProtocolVersion=2" % cid)
                misses = 0
            except KevinNotSetUp:
                raise
            except KevinBusy:
                misses += 1
                if misses >= 3:
                    raise
                continue
            if isinstance(st, dict) and st.get("active") is True:
                quiet = 0
                continue
            talk = self._call("GET", "/api/messages/" + cid)
            last = talk[-1] if isinstance(talk, list) and talk else None
            if isinstance(last, dict) and not last.get("isCreatedByUser"):
                text, failed = answer_text(last)
                if failed:
                    raise KevinFailed("Kevin could not answer.")
                if text:
                    return text
            quiet += 1
            if quiet >= 5:
                raise KevinBusy("Kevin gave no answer.")


def answer_text(message: dict) -> tuple[str, bool]:
    """(text, failed) of one LibreChat message, as KevinMessage.fromJson."""
    parts, failed = [], False
    for part in message.get("content") or []:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "error":
            failed = True
        if part.get("type") != "text":
            continue
        t = part.get("text")
        s = t if isinstance(t, str) else (str(t.get("value") or "") if isinstance(t, dict) else "")
        if s:
            parts.append(s)
    text = "\n\n".join(parts)
    if not text and isinstance(message.get("text"), str):
        text = message["text"]
    return text, failed


class ScriptedKevin:
    """A Transport for tests and the eval's dry run: answer(prompt) -> str."""

    def __init__(self, answer: Callable[[str], str] | str):
        self.answer = answer if callable(answer) else (lambda _p: answer)
        self.prompts: list[str] = []

    def ask(self, prompt: str, timeout_s: float = 120) -> str:
        self.prompts.append(prompt)
        return self.answer(prompt)
