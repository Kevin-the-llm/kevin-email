#!/usr/bin/env python3
"""providers/google_contacts.py: reading, keeping and merging Google's contacts."""
import os
import sys
import threading
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kevinmail.interfaces import ProviderError  # noqa: E402
from kevinmail.models import Address  # noqa: E402
from kevinmail.providers import google_contacts  # noqa: E402
from kevinmail.providers.google_contacts import GoogleContacts, merge_contacts  # noqa: E402

SECRET = "google-oauth:lasting-key"
DANA = Address("dana@example.com", "Dana Whitfield")
SAM = Address("sam@example.com", "")

PAGES = {
    None: {"nextPageToken": "second", "connections": [
        {"names": [{"displayName": "Dana Whitfield"}],
         "emailAddresses": [{"value": "dana@example.com"}, {"value": "not an address"}]},
        {"names": [{"displayName": "Only A Phone"}]}]},
    "second": {"connections": [{"emailAddresses": [{"value": "sam@example.com"}]}]},
}


class GoogleContactsTest(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.asked = []
        self.failure = None
        self.sign_in = mock.Mock()
        self.sign_in.access_token.return_value = ("access", True)
        self.contacts = GoogleContacts(self.sign_in, get=self.get, clock=lambda: self.now)
        patcher = mock.patch.object(google_contacts, "log")
        patcher.start()
        self.addCleanup(patcher.stop)

    def get(self, access_token, page_token):
        self.asked.append((access_token, page_token))
        if self.failure:
            raise self.failure
        return PAGES[page_token]

    def test_every_page_is_read_and_kept_for_an_hour(self):
        self.assertEqual(self.contacts.of([SECRET]), [DANA, SAM])
        self.assertEqual(self.asked, [("access", None), ("access", "second")])
        self.contacts.of([SECRET])
        self.assertEqual(len(self.asked), 2)
        self.now = google_contacts.FRESH_FOR
        self.contacts.of([SECRET])
        self.assertEqual(len(self.asked), 4)

    def test_an_app_password_never_asks_google(self):
        self.assertEqual(self.contacts.of(["app-password"]), [])
        self.assertEqual(self.asked, [])

    def test_shared_when_one_account_allowed_it(self):
        self.sign_in.allows_contacts.side_effect = [ProviderError("no route"), False, True]
        self.assertTrue(self.contacts.are_shared(["app-password", SECRET, SECRET, SECRET]))
        self.sign_in.allows_contacts.side_effect = [False]
        self.assertFalse(self.contacts.are_shared(["app-password", SECRET]))

    def test_a_refusal_gives_none_and_is_not_repeated_at_once(self):
        self.failure = urllib.error.HTTPError("url", 403, "Forbidden", {}, None)
        self.assertEqual(self.contacts.of([SECRET]), [])
        self.assertEqual(self.contacts.of([SECRET]), [])
        self.assertEqual(len(self.asked), 1)

    def test_a_later_failure_keeps_the_contacts_from_before(self):
        self.contacts.of([SECRET])
        self.now = google_contacts.FRESH_FOR
        self.failure = OSError("no network")
        self.assertEqual(self.contacts.of([SECRET]), [DANA, SAM])

    def test_a_hanging_google_is_not_waited_for_and_asked_only_once(self):
        may_answer = threading.Event()
        self.addCleanup(may_answer.set)

        def hang(access_token, page_token):
            self.asked.append((access_token, page_token))
            may_answer.wait(10)
            return PAGES["second"]
        self.contacts._get = hang
        with mock.patch.object(google_contacts, "MAX_WAIT", 0.05):
            self.assertEqual(self.contacts.of([SECRET, "google-oauth:other-key"]), [])
            self.assertEqual(self.contacts.of([SECRET]), [])
        self.assertEqual(len(self.asked), 2)
        may_answer.set()
        self.assertEqual(self.contacts.of([SECRET]), [SAM])

    def test_people_written_to_come_first_and_get_googles_name(self):
        merged = merge_contacts([Address("Dana@example.com", "")], [SAM, DANA])
        self.assertEqual(merged, [Address("Dana@example.com", "Dana Whitfield"), SAM])


if __name__ == "__main__":
    unittest.main()
