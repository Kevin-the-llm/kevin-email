"""calendar.py -- calls Kevin Calendar, which understands invitations.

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
from . import CalendarDown, NotForCalendar

MAX_ANSWER_BYTES = 4 * 1024 * 1024
REQUEST_TIMEOUT_S = 10
NO_CALENDAR = 404


class KevinCalendar:
    """Makes calls for one person at a time. A mail is what find.py makes.

    Every call raises CalendarDown or NotForCalendar."""

    def __init__(self, url: str, secret: str, open_url: Callable):
        check_service_url(url, "KEVINMAIL_CALENDAR_URL")
        self.url = url.rstrip("/")
        self.secret = secret
        self._open_url = open_url

    def receive(self, owner_id: str, mail: dict) -> str:
        """Give it a new message -> the word for what it did with it."""
        answer = self._call("/v1/service/invitations", owner_id, mail)
        return str(answer.get("did"))

    def look(self, owner_id: str, mail: dict) -> dict:
        """What an invitation says. InvitationInMail in the calendar's API."""
        return self._call("/v1/service/invitations/look", owner_id, mail)

    def answer(self, owner_id: str, mail: dict, answer: str, note: str | None) -> dict:
        """Keep the person's answer -> the fields of the mail for the organizer."""
        body = {**mail, "answer": answer}
        if note:
            body["note"] = note
        return self._call("/v1/service/invitations/answer", owner_id, body)

    def _call(self, path: str, owner_id: str, body: dict) -> dict:
        """One call for one person -> the JSON of the answer."""
        headers = {"X-MCP-Secret": self.secret, "X-User-Email": owner_id.removeprefix("u_"),
                   "Content-Type": "application/json"}
        request = urllib.request.Request(self.url + path, json.dumps(body).encode(), headers,
                                         method="POST")
        try:
            with self._open_url(request, timeout=REQUEST_TIMEOUT_S) as response:
                answer = json.loads(response.read(MAX_ANSWER_BYTES))
        except urllib.error.HTTPError as error:
            with error:
                raise _refusal(error) from error
        except (OSError, ValueError, http.client.HTTPException) as error:
            raise CalendarDown("the calendar can't be reached") from error
        if not isinstance(answer, dict):
            raise CalendarDown("the calendar sent something else")
        return answer


def _refusal(error: urllib.error.HTTPError) -> Exception:
    """What an answer that is not a 200 means."""
    if error.code == NO_CALENDAR:
        return NotForCalendar("Open Kevin Calendar once first, so you have a calendar.")
    if error.code not in (400, 422):
        log("calendar_refused", status=error.code)
        return CalendarDown("the calendar answered %d" % error.code)
    return NotForCalendar("Kevin Calendar can't read this invitation.")
