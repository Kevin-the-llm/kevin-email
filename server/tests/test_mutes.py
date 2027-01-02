#!/usr/bin/env python3
"""mutes.py and its calls: threads whose new answers skip the inbox."""
import os
import tempfile
import unittest
from unittest import mock

from test_api_helpers import ApiCase, check
from test_store_sqlite import ALEX, SAM, Base, eml, make
from test_sync_mailbox import OWNER, Harness

from kevinmail.interfaces import NotFound, ProviderError
from kevinmail.mutes import Mutes
from kevinmail.store.crypto import Keyring
from kevinmail.store.rekey import rekey
from kevinmail.store.sqlite_store import SqliteStore


def mail(number, to, sender="dana@example.com", cc=""):
    """Message number 1 starts the thread, and the later ones answer it."""
    lines = ["From: %s" % sender, "To: %s" % to, "Subject: Picnic",
             "Date: Mon, 7 Dec 2026 10:0%d:00 +0000" % number,
             "Message-ID: <picnic-%d@example.com>" % number]
    if cc:
        lines.append("Cc: " + cc)
    if number > 1:
        lines.append("In-Reply-To: <picnic-1@example.com>")
        lines.append("References: <picnic-1@example.com>")
    return ("\r\n".join(lines) + "\r\n\r\nSee you there.\r\n").encode()


class MuteTest(Harness):
    def setUp(self):
        super().setUp()
        self.me = self.acc.email
        self.mutes = Mutes(self.store, self.mb)
        self.loop.mutes = self.mutes
        self.loop.bus = self.bus

    def make_store(self):
        """The real one, because it keeps answers together on every server."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = SqliteStore(os.path.join(folder.name, "kevinmail.db"), Keyring(bytes(32)))
        self.addCleanup(store.close)
        return store

    def start_thread(self, to):
        self.receive(mail(1, to))
        self.thread_id = self.only_thread()
        return self.mutes.mute(OWNER, self.thread_id)

    def receive(self, message):
        self.srv.deliver(message, thrid=7001)
        self.sync()

    def listed(self, view):
        return [thread.id for thread in self.store.threads(OWNER, view).items]

    def test_muting_archives_and_keeps_new_answers_out(self):
        summary = self.start_thread("%s, sam@example.com" % self.me)
        self.assertTrue(summary.muted)
        self.assertEqual(self.listed("inbox"), [])
        self.receive(mail(2, "%s, sam@example.com" % self.me))
        self.assertEqual(self.listed("inbox"), [])
        [thread] = self.store.threads(OWNER, "archived").items
        self.assertEqual((thread.message_count, thread.unread, thread.muted), (2, True, True))

    def test_the_answer_is_out_of_the_inbox_before_the_apps_hear_of_it(self):
        self.start_thread("%s, sam@example.com" % self.me)
        inbox_when_told = []
        with mock.patch.object(self.bus, "publish",
                               side_effect=lambda event: inbox_when_told.append(self.listed("inbox"))):
            self.receive(mail(2, "%s, sam@example.com" % self.me))
        self.assertTrue(inbox_when_told)
        self.assertNotIn([self.thread_id], inbox_when_told)

    def test_an_answer_only_to_the_person_reaches_the_inbox(self):
        self.start_thread("%s, sam@example.com" % self.me)
        self.receive(mail(2, self.me))
        self.assertEqual(self.listed("inbox"), [self.thread_id])

    def test_an_answer_that_brings_the_person_in_reaches_the_inbox(self):
        self.start_thread("club@example.com")
        self.receive(mail(2, "club@example.com"))
        self.assertEqual(self.listed("inbox"), [])
        self.receive(mail(3, "club@example.com", cc=self.me))
        self.assertEqual(self.listed("inbox"), [self.thread_id])

    def test_unmuting_leaves_the_thread_and_lets_answers_in(self):
        self.start_thread("%s, sam@example.com" % self.me)
        self.assertFalse(self.mutes.unmute(OWNER, self.thread_id).muted)
        self.assertEqual(self.listed("inbox"), [])
        self.receive(mail(2, "%s, sam@example.com" % self.me))
        self.assertEqual(self.listed("inbox"), [self.thread_id])

    def test_a_mail_server_that_refuses(self):
        self.receive(mail(1, "%s, sam@example.com" % self.me))
        self.thread_id = self.only_thread()
        refused = mock.patch.object(self.mb, "apply", side_effect=ProviderError("away"))
        with refused, self.assertRaises(ProviderError):
            self.mutes.mute(OWNER, self.thread_id)
        self.assertFalse(self.store.is_muted(OWNER, self.thread_id))
        self.mutes.mute(OWNER, self.thread_id)
        with refused:
            self.receive(mail(2, "%s, sam@example.com" % self.me))
        self.assertEqual(self.listed("inbox"), [self.thread_id])


class PlainImapMuteTest(MuteTest):
    """The same on a server with folders in place of labels."""
    GMAIL = False


class MuteStoreTest(Base):
    def setUp(self):
        super().setUp()
        self.message = self.add(eml("plain.eml"))
        self.thread_id = self.message.thread_id

    def test_owner_and_list(self):
        with self.assertRaises(NotFound):
            self.store.mute_thread(SAM, self.thread_id)
        self.store.mute_thread(ALEX, self.thread_id)
        self.assertTrue(self.store.threads(ALEX, "all").items[0].muted)
        self.assertFalse(self.store.is_muted(SAM, self.thread_id))
        self.store.unmute_thread(SAM, self.thread_id)
        self.assertTrue(self.store.is_muted(ALEX, self.thread_id))
        self.store.unmute_thread(ALEX, self.thread_id)
        self.assertFalse(self.store.is_muted(ALEX, self.thread_id))

    def test_it_goes_with_its_mail_and_its_account(self):
        self.store.mute_thread(ALEX, self.thread_id)
        self.store.remove_message("a_j", self.message.id)
        self.assertFalse(self.store.is_muted(ALEX, self.thread_id))
        again = self.add(eml("plain.eml"), uid=3)
        self.store.mute_thread(ALEX, again.thread_id)
        self.store.remove_account(ALEX, "a_j")
        self.assertFalse(self.store.is_muted(ALEX, again.thread_id))

    def test_a_new_owner_id_takes_it_along(self):
        other = self.add(make("later", "Newer mail", "dana@example.com"), uid=2)
        self.store.mute_thread(ALEX, self.thread_id)
        keys = Keyring(bytes(32))
        path = self.path + ".new"
        rekey(self.store, path, keys, {ALEX: "u_new"})
        moved = SqliteStore(path, keys)
        self.addCleanup(moved.close)
        self.assertTrue(moved.is_muted("u_new", self.thread_id))
        self.assertFalse(moved.is_muted("u_new", other.thread_id))


class MuteApiTest(ApiCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.thread_id = self.call("GET", "/v1/threads?view=inbox")[1]["threads"][0]["id"]

    def act(self, action, **extra):
        path = "/v1/threads/%s/actions" % self.thread_id
        code, body, _, _ = self.call("POST", path, {"action": action}, **extra)
        check(self, "/v1/threads/{threadId}/actions", "POST", code, body)
        return code, body

    def test_mute_and_unmute(self):
        code, body = self.act("mute")
        self.assertEqual((code, body["muted"]), (200, True))
        code, thread, _, _ = self.call("GET", "/v1/threads/" + self.thread_id)
        check(self, "/v1/threads/{threadId}", "GET", code, thread)
        self.assertTrue(thread["muted"])
        self.assertFalse(self.act("unmute")[1]["muted"])

    def test_someone_elses_thread(self):
        self.assertEqual(self.act("mute", token="dana-token")[0], 404)


if __name__ == "__main__":
    unittest.main()
