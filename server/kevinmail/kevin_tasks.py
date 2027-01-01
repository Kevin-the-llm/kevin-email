"""kevin_tasks.py -- makes a task in Kevin Tasks from an email.

Kevin Tasks runs in the same cluster. A shared secret says that this service is
one of Kevin's, and a header says whose task it is. The task links back to its
email, and that link also tells which emails have a task already.
"""
from __future__ import annotations

import http.client
import json
import re
import urllib.error
import urllib.request
import uuid
from typing import Callable

from .api.auth import check_service_url
from .logjson import log
from .models import Message

PATH = "/v1/service/tasks"
MAX_ANSWER_BYTES = 4 * 1024 * 1024
# Short, because a person waits for the answer.
REQUEST_TIMEOUT_S = 8
MAX_TITLE = 1024
# "Re:", "Fwd:" and the like in front of a subject say nothing about the task.
_REPLY_MARKS = re.compile(r"^(?:(?:re|fw|fwd)\s*:\s*)+", re.IGNORECASE)


class TasksDown(Exception):
    """Kevin Tasks can't be asked now."""


class NoTasksAccount(Exception):
    """The person never opened Kevin Tasks, so they have no lists there."""


class KevinTasks:
    """Finds, makes and deletes the tasks of one person at a time."""

    def __init__(self, url: str, secret: str, website: str, open_url: Callable):
        """`website` is where a browser opens this mail service."""
        check_service_url(url, "KEVINMAIL_TASKS_URL")
        self.url = url.rstrip("/")
        self.secret = secret
        self.website = website.rstrip("/")
        self._open_url = open_url

    def link_to(self, message_id: str) -> str:
        """The address that opens an email. The app reads it in
        lib/platform/emails_to_open.dart, and kevin-server makes the same one."""
        return "%s/#/email/%s" % (self.website, message_id)

    def find(self, owner_id: str, messages: list[Message]) -> dict | None:
        """The open task that links to one of the messages, or None."""
        wanted_links = {self.link_to(message.id) for message in messages}
        answer = self._ask("GET", PATH + "?open=true", owner_id)
        try:
            for task in answer["tasks"]:
                # An older Kevin Tasks sends no links.
                for link in task.get("links", []):
                    if link["url"] in wanted_links:
                        return _short(task)
        except (AttributeError, KeyError, TypeError):
            raise _unreadable() from None
        return None

    def add(self, owner_id: str, message: Message) -> dict:
        """Makes a task from a message, on top of the person's default list."""
        link = {"url": self.link_to(message.id), "title": "Email from " + _sender(message)}
        task = self._ask("POST", PATH, owner_id, {"title": title_for(message), "links": [link]})
        try:
            return _short(task)
        except (KeyError, TypeError):
            raise _unreadable() from None

    def remove(self, owner_id: str, task_id: uuid.UUID) -> None:
        """Deletes a task, unless the person did that already."""
        try:
            self._ask("DELETE", "%s/%s" % (PATH, task_id), owner_id)
        except NoTasksAccount:
            pass

    def _ask(self, method: str, path: str, owner_id: str, body: dict | None = None):
        """One call for one person -> the JSON answer."""
        headers = {"X-MCP-Secret": self.secret, "X-User-Email": owner_id.removeprefix("u_")}
        if method != "GET":
            headers["Idempotency-Key"] = str(uuid.uuid4())
        content = None
        if body is not None:
            content = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.url + path, content, headers, method=method)
        try:
            with self._open_url(request, timeout=REQUEST_TIMEOUT_S) as response:
                return json.loads(response.read(MAX_ANSWER_BYTES))
        except urllib.error.HTTPError as error:
            with error:
                log("tasks_refused", status=error.code)
            if error.code == 404:
                raise NoTasksAccount() from None
            raise TasksDown("Kevin Tasks answered %d" % error.code) from None
        except (OSError, ValueError, http.client.HTTPException):
            log("tasks_down")
            raise TasksDown("Kevin Tasks can't be reached") from None


def title_for(message: Message) -> str:
    """The subject without "Re:", or who wrote when there is none."""
    subject = " ".join((message.subject or "").split())
    title = _REPLY_MARKS.sub("", subject)
    return (title or "Email from " + _sender(message))[:MAX_TITLE]


def _sender(message: Message) -> str:
    """Who wrote a message, on one line."""
    sender = " ".join((message.from_.name or message.from_.email).split())
    return sender[:200] or "nobody"


def _short(task: dict) -> dict:
    """What the app needs to know about a task."""
    return {"id": str(task["id"]), "title": str(task["title"])}


def _unreadable() -> TasksDown:
    log("tasks_unreadable")
    return TasksDown("Kevin Tasks sent something else")
