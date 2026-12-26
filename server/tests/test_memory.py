#!/usr/bin/env python3
"""Tests for memory/ (mail for Kevin's inbox) and its switch in the API.

Run: python3 -m unittest discover -s server/tests
"""
import dataclasses as dc
import datetime as dt
import io
import json
import os
import sys
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from kevinmail.main import build_memory_feed  # noqa: E402
from kevinmail.memory import InboxDown, SharedLogin  # noqa: E402
from kevinmail.memory.feed import DELETED, NEW, MemoryFeed, make_item  # noqa: E402
from kevinmail.memory.inbox import Inbox  # noqa: E402
from kevinmail.models import Settings, Signal, Verdict  # noqa: E402
from test_api_helpers import ApiCase, check, message  # noqa: E402

OWNER = "u_alex"
NOW = dt.datetime(2026, 12, 26, 12, 0, tzinfo=dt.timezone.utc)
INBOX_URL = "http://kevin-inbox.kevin.svc:9650"


class RecordingInbox:
    """An inbox that remembers what came, and can be off, down or shared."""

    def __init__(self):
        self.switched_on = True
        self.is_down = False
        self.is_shared_login = False
        self.items = []

    def is_on(self, owner_id):
        if self.is_down:
            raise InboxDown("down")
        return self.switched_on

    def switch(self, owner_id, is_on):
        if self.is_shared_login:
            raise SharedLogin()
        self.switched_on = is_on
        return self.is_on(owner_id)

    def send(self, owner_id, item):
        if self.is_down:
            raise InboxDown("down")
        self.items.append(item)


class FeedCase(ApiCase):
    """The API on the fakes, with a feed to a recording inbox."""

    def setUp(self):
        super().setUp()
        self.inbox = RecordingInbox()
        self.feed = MemoryFeed(self.store, self.inbox, clock=lambda: NOW)
        self.parts.memory = self.feed


class FeedTest(FeedCase, unittest.TestCase):
    def sent(self):
        self.feed.send_waiting()
        return [(item["source_id"], item["change"]) for item in self.inbox.items]

    def test_good_mail_goes_once(self):
        self.feed.judged(OWNER, "m1", Verdict.OK, [])
        self.assertEqual(self.sent(), [("m1", NEW)])
        self.assertEqual(self.sent(), [("m1", NEW)])

    def test_unread_and_ordering_mail_never_goes(self):
        self.feed.judged(OWNER, "m1", Verdict.NONE, [])
        self.feed.judged(OWNER, "m2", Verdict.OK, [Signal.INJECTION_SUSPECTED])
        self.feed.judged(OWNER, "m3", Verdict.SAFE, [Signal.INJECTION_SUSPECTED])
        self.assertEqual(self.sent(), [])

    def test_bad_mail_is_taken_back(self):
        self.feed.judged(OWNER, "m1", Verdict.OK, [])
        self.feed.judged(OWNER, "m1", Verdict.PHISHING, [])
        self.assertEqual(self.sent(), [("m1", DELETED)])

    def test_nothing_goes_while_the_person_has_it_off(self):
        self.inbox.switched_on = False
        self.feed.judged(OWNER, "m1", Verdict.OK, [])
        self.assertEqual(self.sent(), [])
        self.inbox.switched_on = True
        self.assertEqual(self.sent(), [])

    def test_nothing_goes_without_background_reading(self):
        self.store.save_settings(OWNER, Settings(background_reading=False))
        self.feed.judged(OWNER, "m1", Verdict.SAFE, [])
        self.assertEqual(self.sent(), [])

    def test_mail_waits_while_the_inbox_is_down(self):
        self.inbox.is_down = True
        self.feed.judged(OWNER, "m1", Verdict.OK, [])
        self.assertEqual(self.sent(), [])
        self.inbox.is_down = False
        self.assertEqual(self.sent(), [("m1", NEW)])

    def test_deleted_mail_does_not_hold_up_the_rest(self):
        self.feed.judged(OWNER, "gone", Verdict.OK, [])
        self.feed.judged(OWNER, "m1", Verdict.OK, [])
        self.assertEqual(self.sent(), [("m1", NEW)])
        self.assertEqual(self.store.memory_queue(), [])

    def test_a_change_during_the_send_stays_on_the_list(self):
        self.store.queue_for_memory(OWNER, "m1", NEW)
        self.store.queue_for_memory(OWNER, "m1", DELETED)
        self.store.leave_memory_queue("m1", NEW)
        self.assertEqual(self.store.memory_queue(), [(OWNER, "m1", DELETED)])

    def test_the_log_holds_no_mail_words(self):
        self.inbox.send = mock.Mock(side_effect=ValueError("Cabin dinner"))
        self.feed.judged(OWNER, "m1", Verdict.OK, [])
        self.feed.send_waiting()
        self.assertIn("memory_send_failed", self.logs.getvalue())
        self.assertNotIn("Cabin", self.logs.getvalue())


class ItemTest(unittest.TestCase):
    def test_what_goes(self):
        item = make_item(message("m1", "t1", subject="Cabin\nweekend"), NOW)
        self.assertEqual(item["written_by"], "others")
        self.assertEqual(item["sent_at"], "2026-12-05T15:00:00+00:00")
        self.assertEqual(item["text"], "From: Dana\nSubject: Cabin weekend\n\n"
                                       "Could you bring dinner on Saturday?")

    def test_links_and_older_replies_stay_out(self):
        text = "See https://pay.example.net/x?id=7\n\nOn Friday Sam wrote:\n> old words"
        item = make_item(dc.replace(message("m1", "t1"), body_text=text, links=[]), NOW)
        self.assertIn("[link to pay.example.net]", item["text"])
        self.assertNotIn("https:", item["text"])
        self.assertNotIn("old words", item["text"])

    def test_a_date_in_the_future_becomes_now(self):
        late = dc.replace(message("m1", "t1"), date=NOW + dt.timedelta(days=400))
        self.assertEqual(make_item(late, NOW)["sent_at"], NOW.isoformat())


class SwitchTest(FeedCase, unittest.TestCase):
    PATH = "/v1/kevin/memory"

    def ask(self, method, expected_status, body=None):
        status, answer, _, _ = self.call(method, self.PATH, body)
        self.assertEqual(status, expected_status)
        check(self, self.PATH, method, status, answer)
        return answer

    def test_read_and_change(self):
        self.assertEqual(self.ask("GET", 200), {"available": True, "on": True})
        self.assertEqual(self.ask("PUT", 200, {"on": False}), {"available": True, "on": False})
        self.assertEqual(self.ask("GET", 200)["on"], False)
        self.ask("PUT", 400, {"on": "yes"})

    def test_a_shared_login_is_refused(self):
        self.inbox.is_shared_login = True
        self.assertIn("Several people", self.ask("PUT", 403, {"on": True})["error"])

    def test_the_inbox_is_down(self):
        self.inbox.is_down = True
        self.assertEqual(self.ask("GET", 503)["code"], "kevin_busy")
        self.assertEqual(self.ask("PUT", 503, {"on": True})["code"], "kevin_busy")

    def test_a_server_without_an_inbox(self):
        self.parts.memory = None
        self.assertEqual(self.ask("GET", 200), {"available": False, "on": False})
        self.ask("PUT", 404, {"on": True})

    def test_the_persons_verdict_counts(self):
        self.call("POST", "/v1/messages/m3/verdict", {"verdict": "spam"})
        self.assertEqual(self.store.memory_queue(), [(OWNER, "m3", DELETED)])
        self.call("POST", "/v1/messages/m3/verdict", {"verdict": "not_spam"})
        self.assertEqual(self.store.memory_queue(), [(OWNER, "m3", NEW)])


class InboxTest(unittest.TestCase):
    """The calls to kevin-server's inbox."""

    def inbox(self, status=200, body=b"{}"):
        self.requests = []

        def open_url(request, timeout):
            self.requests.append(request)
            if status >= 400:
                raise urllib.error.HTTPError(request.full_url, status, "no", {}, io.BytesIO(body))
            answer = mock.MagicMock(status=status)
            answer.__enter__.return_value = answer
            answer.read.return_value = body
            return answer
        return Inbox(INBOX_URL, "s3cret", open_url)

    def test_send_says_whose_mail_it_is(self):
        self.inbox().send("u_alex@example.com", {"source_id": "m1", "change": NEW})
        request = self.requests[0]
        self.assertEqual(request.full_url, INBOX_URL + "/api/items")
        self.assertEqual(request.get_header("X-user-email"), "alex@example.com")
        self.assertEqual(request.get_header("X-mcp-secret"), "s3cret")
        self.assertEqual(json.loads(request.data),
                         {"source": "email", "source_id": "m1", "change": NEW})

    def test_an_item_it_refuses_is_dropped_and_other_errors_are_tried_again(self):
        with mock.patch("kevinmail.memory.inbox.log"):
            for status in (400, 404, 413):
                self.inbox(status).send(OWNER, {})
        for status in (429, 500, 503):
            with self.subTest(status=status), self.assertRaises(InboxDown):
                self.inbox(status).send(OWNER, {})

    def test_an_odd_answer_to_an_item_still_counts_as_sent(self):
        self.inbox(200, b"no json").send(OWNER, {})
        self.inbox(204, b"").send(OWNER, {})

    def test_switch(self):
        self.assertTrue(self.inbox(200, b'{"email": true}').switch(OWNER, True))
        with self.assertRaises(SharedLogin):
            self.inbox(403).switch(OWNER, True)
        for body in (b"[]", b"{}", b'{"email": "yes"}', b"no json"):
            with self.subTest(body=body), self.assertRaises(InboxDown):
                self.inbox(200, body).is_on(OWNER)

    def test_settings(self):
        self.assertIsNone(build_memory_feed({}, None))
        with self.assertRaises(SystemExit):
            build_memory_feed({"KEVINMAIL_INBOX_URL": INBOX_URL}, None)
        with self.assertRaises(ValueError):
            build_memory_feed({"KEVINMAIL_INBOX_URL": "http://elsewhere.example.com",
                               "KEVINMAIL_INBOX_SECRET": "x"}, None)


if __name__ == "__main__":
    unittest.main()
