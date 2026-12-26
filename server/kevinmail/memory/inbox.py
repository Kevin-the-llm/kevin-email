"""inbox.py -- calls Kevin's inbox, the one door for what he reads by himself.

It runs in the same cluster. A shared secret says that this service is one of
Kevin's, and a header says whose mail it is.
"""
from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from typing import Callable

from ..api.auth import check_service_url
from ..logjson import log
from . import InboxDown, SharedLogin

SOURCE = "email"
MAX_ANSWER_BYTES = 64 * 1024
REQUEST_TIMEOUT_S = 10


class Inbox:
    """Sends mail, and reads and changes a person's switch."""

    def __init__(self, url: str, secret: str, open_url: Callable):
        check_service_url(url, "KEVINMAIL_INBOX_URL")
        self.url = url.rstrip("/")
        self.secret = secret
        self._open_url = open_url

    def send(self, owner_id: str, item: dict) -> None:
        """Send one item. One the inbox can't take is dropped, because
        sending it again would end the same way."""
        status, _answer = self._call("POST", "/api/items", owner_id, {"source": SOURCE, **item})
        if status == 400:
            log("memory_item_refused")
            return
        if status != 200:
            raise InboxDown("the inbox answered %d" % status)

    def is_on(self, owner_id: str) -> bool:
        """May Kevin remember things from this person's mail?"""
        status, answer = self._call("GET", "/api/switches", owner_id)
        return _switch_in(status, answer)

    def switch(self, owner_id: str, is_on: bool) -> bool:
        """Turn the memory on or off -> how it is now."""
        status, answer = self._call("POST", "/api/switches", owner_id,
                                    {"source": SOURCE, "on": is_on})
        if status == 403:
            raise SharedLogin()
        return _switch_in(status, answer)

    def _call(self, method: str, path: str, owner_id: str, body: dict | None = None):
        """One call for one person -> (status, JSON or None)."""
        headers = {"X-MCP-Secret": self.secret, "X-User-Email": owner_id.removeprefix("u_")}
        content = None
        if body is not None:
            content = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.url + path, content, headers, method=method)
        try:
            with self._open_url(request, timeout=REQUEST_TIMEOUT_S) as response:
                return response.status, json.loads(response.read(MAX_ANSWER_BYTES))
        except urllib.error.HTTPError as error:
            with error:
                return error.code, None
        except (OSError, ValueError, http.client.HTTPException) as error:
            raise InboxDown("the inbox can't be reached") from error


def _switch_in(status: int, answer) -> bool:
    """The email switch in the inbox's answer, or InboxDown."""
    if status != 200 or not isinstance(answer, dict):
        raise InboxDown("the inbox answered %d" % status)
    is_on = answer.get(SOURCE)
    if not isinstance(is_on, bool):
        raise InboxDown("the inbox sent something else")
    return is_on
