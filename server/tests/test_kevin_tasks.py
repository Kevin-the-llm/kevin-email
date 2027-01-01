#!/usr/bin/env python3
"""Tests for kevin_tasks.py (a task from an email) and its calls in the API.

Run: python3 -m unittest discover -s server/tests
"""
import io
import json
import unittest
import urllib.error

from test_api_helpers import DANA, ApiCase, check, message

from kevinmail.kevin_tasks import KevinTasks, title_for
from kevinmail.main import build_kevin_tasks
from kevinmail.models import RawMessage

TASKS_URL = "http://kevin-tasks.kevin.svc:8080"
WEBSITE = "https://mail.example.com"
TASK_ID = "6f1c0d52-3b7e-4a55-9a0e-2f4b8c7d1e90"
OTHER_TASK_ID = "0c4f3f6e-54a5-4a0e-8d0a-7f4f9a2b6c11"
TASK_ROUTE = "/v1/threads/{threadId}/task"


class FakeTasksServer:
    """Plays Kevin Tasks: keeps each request and the open tasks."""

    def __init__(self):
        self.requests = []
        self.tasks = []
        self.refuses_with = None
        self.is_down = False

    def open(self, request, timeout):
        self.requests.append(request)
        if self.is_down:
            raise OSError("no route to host")
        if self.refuses_with and request.get_method() != "GET":
            raise urllib.error.HTTPError(request.full_url, self.refuses_with, "", {}, io.BytesIO())
        if request.get_method() == "GET":
            return io.BytesIO(json.dumps({"tasks": self.tasks}).encode())
        if request.get_method() == "DELETE":
            return io.BytesIO(b'{"id": "gone"}')
        task = {"id": TASK_ID, **json.loads(request.data)}
        self.tasks.append(task)
        return io.BytesIO(json.dumps(task).encode())


class TaskCase(ApiCase):
    """The API on the fakes, with Kevin Tasks played by FakeTasksServer."""

    def setUp(self):
        super().setUp()
        self.tasks_server = FakeTasksServer()
        self.parts.kevin_tasks = KevinTasks(TASKS_URL, "shared", WEBSITE, self.tasks_server.open)

    def make_task(self, thread_id="t_cabin", again=False, **options):
        code, body, _, _ = self.call("POST", "/v1/threads/%s/task" % thread_id,
                                     {"again": again}, **options)
        check(self, TASK_ROUTE, "POST", code, body)
        return code, body


class MakeTaskTest(TaskCase, unittest.TestCase):
    def test_a_task_links_back_to_the_newest_message(self):
        code, body = self.make_task()
        self.assertEqual((code, body), (201, {"id": TASK_ID, "title": "Cabin", "is_new": True}))
        request = self.tasks_server.requests[-1]
        self.assertEqual(request.full_url, TASKS_URL + "/v1/service/tasks")
        self.assertEqual(request.get_header("X-mcp-secret"), "shared")
        self.assertEqual(request.get_header("X-user-email"), "alex")
        self.assertTrue(request.get_header("Idempotency-key"))
        self.assertEqual(json.loads(request.data), {
            "title": "Cabin",
            "links": [{"url": WEBSITE + "/#/email/m2", "title": "Email from Dana"}]})
        self.assertNotIn("Cabin", self.logs.getvalue())

    def test_the_persons_own_answer_is_not_what_the_task_is_about(self):
        answer = message("m9", "t_cabin", sender="alex@example.com", minute=30)
        self.store.upsert_message(RawMessage("a_gmail", "INBOX", 9, b""), answer)
        self.make_task()
        self.assertEqual(self.tasks_server.tasks[0]["links"][0]["url"], WEBSITE + "/#/email/m2")

    def test_a_thread_with_a_task_gets_no_second_one_unless_asked(self):
        # Kevin found this one himself, in the older message.
        found = {"id": OTHER_TASK_ID, "title": "Bring dinner",
                 "links": [{"url": WEBSITE + "/#/email/m1", "title": "Email"}]}
        self.tasks_server.tasks.append(found)
        code, body = self.make_task()
        self.assertEqual((code, body), (200, {"id": OTHER_TASK_ID, "title": "Bring dinner",
                                              "is_new": False}))
        self.assertEqual(self.make_task(again=True)[0], 201)
        self.assertEqual(self.make_task("t_bill")[0], 201)

    def test_kevin_tasks_without_links_still_gets_the_task(self):
        self.tasks_server.tasks.append({"id": OTHER_TASK_ID, "title": "Milk"})
        self.assertEqual(self.make_task()[0], 201)

    def test_what_goes_wrong_is_said(self):
        self.tasks_server.refuses_with = 404
        code, body = self.make_task()
        self.assertEqual((code, body["error"]), (422, "Open Kevin Tasks once, then try again."))
        self.tasks_server.is_down = True
        self.assertEqual(self.make_task()[0], 502)

    def test_somebody_elses_thread_is_not_found(self):
        self.assertEqual(self.make_task(token=DANA)[0], 404)
        self.assertEqual(self.tasks_server.requests, [])

    def test_without_kevin_tasks_there_is_no_button(self):
        self.assertTrue(self.call("GET", "/v1/threads/t_cabin")[1]["can_make_task"])
        self.parts.kevin_tasks = None
        self.assertFalse(self.call("GET", "/v1/threads/t_cabin")[1]["can_make_task"])
        self.assertEqual(self.make_task()[0], 404)


class UndoTest(TaskCase, unittest.TestCase):
    def test_undo_deletes_the_task(self):
        code, _, _, _ = self.call("DELETE", "/v1/tasks/" + TASK_ID)
        self.assertEqual(code, 204)
        request = self.tasks_server.requests[0]
        self.assertEqual((request.get_method(), request.full_url),
                         ("DELETE", TASKS_URL + "/v1/service/tasks/" + TASK_ID))

    def test_a_task_that_is_gone_already_is_fine(self):
        self.tasks_server.refuses_with = 404
        self.assertEqual(self.call("DELETE", "/v1/tasks/" + TASK_ID)[0], 204)

    def test_only_a_task_id_gets_through(self):
        code, _, _, _ = self.call("DELETE", "/v1/tasks/..%2F..%2Flists")
        self.assertEqual((code, self.tasks_server.requests), (404, []))


class LinkTest(ApiCase, unittest.TestCase):
    def test_a_link_finds_the_thread_of_its_message(self):
        code, body, _, _ = self.call("GET", "/v1/messages/m1/thread")
        self.assertEqual((code, body), (200, {"thread_id": "t_cabin"}))
        check(self, "/v1/messages/{messageId}/thread", "GET", code, body)
        self.assertEqual(self.call("GET", "/v1/messages/m1/thread", token=DANA)[0], 404)


class TitleTest(unittest.TestCase):
    def test_the_title_is_the_subject_without_reply_marks(self):
        for subject, title in (("Re: FWD: Re:  School\n form", "School form"),
                               ("Regarding: the form", "Regarding: the form"),
                               ("Re:", "Email from Dana"), ("", "Email from Dana")):
            with self.subTest(subject=subject):
                self.assertEqual(title_for(message("m1", "t1", subject=subject)), title)


class SettingsTest(unittest.TestCase):
    def test_all_three_settings_go_together(self):
        self.assertIsNone(build_kevin_tasks({}))
        settings = {"KEVINMAIL_TASKS_URL": TASKS_URL, "KEVINMAIL_TASKS_SECRET": "shared",
                    "KEVINMAIL_WEBSITE": WEBSITE + "/"}
        self.assertEqual(build_kevin_tasks(settings).link_to("m1"), WEBSITE + "/#/email/m1")
        for name in ("KEVINMAIL_TASKS_SECRET", "KEVINMAIL_WEBSITE"):
            with self.subTest(missing=name), self.assertRaises(SystemExit):
                build_kevin_tasks({**settings, name: ""})


if __name__ == "__main__":
    unittest.main()
