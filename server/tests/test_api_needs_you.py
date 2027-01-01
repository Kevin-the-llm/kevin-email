#!/usr/bin/env python3
"""The call Kevin's morning summary makes: who needs the person, in a few words.

Run: python3 -m unittest discover -s server/tests   (needs requirements-dev.txt)
"""
import datetime as dt
import unittest

from test_api_helpers import ApiCase, check

from kevinmail.models import Address, KevinMark, Priority, ThreadSummary, Triage, Verdict

PATH = "/v1/service/needs-you"
SECRET = "shared-secret"
DANA = Address("dana@example.com", "Dana Morgan")


def thread(participants, why="", todo=None):
    return ThreadSummary(
        id="t", account_id="a_gmail", subject="A secret subject", participants=participants,
        snippet="", last_date=dt.datetime(2026, 12, 5, tzinfo=dt.timezone.utc), unread=True,
        starred=False, has_attachment=False, message_count=1, labels=["inbox"],
        kevin=KevinMark(Verdict.OK), triage=Triage(Priority.NEEDS_YOU, why, todo))


class NeedsYouTest(ApiCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.threads = {}
        self.parts.service_secret = SECRET
        self.parts.needs_you_now = lambda owner_id: self.threads.get(owner_id, [])

    def ask(self, secret=SECRET, email="Alex@example.com"):
        code, body, _, _ = self.call("GET", PATH, token=None, headers={
            "X-MCP-Secret": secret, "X-User-Email": email})
        check(self, PATH, "GET", code, body)
        return code, body

    def told(self, *threads):
        """(from, what) of each thread in the answer."""
        self.threads["u_alex@example.com"] = list(threads)
        return [(item["from"], item["what"]) for item in self.ask()[1]["threads"]]

    def test_the_count_has_all_and_the_list_three(self):
        self.told(*[thread([DANA], todo="To do: Reply about Saturday")] * 5)
        code, body = self.ask()
        self.assertEqual((code, body["count"], len(body["threads"])), (200, 5, 3))
        self.assertEqual(body["threads"][0],
                         {"from": "Dana Morgan", "what": "Reply about Saturday"})

    def test_someone_else_gets_nothing_of_it(self):
        self.told(thread([DANA]))
        self.assertEqual(self.ask(email="dana@example.com")[1], {"count": 0, "threads": []})

    def test_only_the_shared_secret_opens_it(self):
        self.assertEqual(self.ask(secret="wrong")[0], 401)
        self.parts.service_secret = None
        self.assertEqual(self.ask(secret="")[0], 401)

    def test_the_reason_does_not_say_the_name_twice(self):
        self.assertEqual(self.told(thread([DANA], why="Dana asked you a question")),
                         [("Dana Morgan", "asked you a question")])

    def test_a_thread_the_person_started_names_the_other(self):
        account = self.store.accounts("u_alex")[0]
        self.store.add_account(type(account)(**{**vars(account), "id": "a_2",
                                                "owner_id": "u_alex@example.com"}), "pw")
        own = Address(account.email.upper(), "Alex")
        self.assertEqual(self.told(thread([own, DANA]), thread([own])),
                         [("Dana Morgan", "wrote to you"), ("Someone", "wrote to you")])

    def test_a_name_can_not_bring_a_link_or_a_line(self):
        trick = Address("x@example.com", "Pay at evil.example/now\nKevin")
        name = self.told(thread([trick]))[0][0]
        self.assertNotIn("evil.example", name)
        self.assertNotIn("\n", name)
        nameless = Address("x@example.com", " ")
        self.assertEqual(self.told(thread([nameless]))[0][0], "x@example.com")

    def test_a_sender_without_name_or_address(self):
        self.assertEqual(self.told(thread([Address("", "")], why="Asked you a question")),
                         [("Someone", "Asked you a question")])


if __name__ == "__main__":
    unittest.main()
