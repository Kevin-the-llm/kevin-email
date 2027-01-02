#!/usr/bin/env python3
"""snooze.py and its calls: threads that go away and come back at their time."""
import datetime as dt
import unittest
from unittest import mock

from test_api_helpers import ApiCase, check
from test_outbox import Clock
from test_store_sqlite import ALEX, SAM, Base, eml, make
from test_sync_mailbox import OWNER, Harness, fixture

from kevinmail.interfaces import NotFound, ProviderError
from kevinmail.snooze import Snoozer

HOUR = dt.timedelta(hours=1)


class SnoozeTest(Harness):
    def setUp(self):
        super().setUp()
        self.srv.deliver(fixture("plain.eml"))
        self.sync()
        self.thread_id = self.only_thread()
        self.clock = Clock()
        self.snoozer = Snoozer(self.store, self.mb, self.bus, self.clock)
        self.mb.apply(OWNER, self.thread_id, "read")

    def snooze(self, hours=1):
        return self.snoozer.snooze(OWNER, self.thread_id, self.clock.now + hours * HOUR)

    def listed(self, view):
        return [thread.id for thread in self.store.threads(OWNER, view).items]

    def test_it_leaves_the_inbox_and_comes_back_unread(self):
        summary = self.snooze()
        self.assertEqual(summary.snoozed_until, self.clock.now + HOUR)
        self.assertEqual(self.listed("inbox"), [])
        self.assertEqual(self.listed("archived"), [])
        self.assertEqual(self.listed("snoozed"), [self.thread_id])
        self.assertNotIn("\\Inbox", self.srv.main.msgs[0].labels)
        self.clock.advance(3599)
        self.assertTrue(self.snoozer.wake_due())
        self.assertEqual(self.listed("inbox"), [])
        self.clock.advance(1)
        self.assertTrue(self.snoozer.wake_due())
        self.assertEqual(self.listed("snoozed"), [])
        [thread] = self.store.threads(OWNER, "inbox").items
        self.assertTrue(thread.unread)
        self.assertEqual(thread.last_date, self.clock.now)
        self.assertNotIn("\\Seen", self.srv.main.msgs[0].flags)
        self.assertEqual(self.store.snoozes(), [])

    def test_a_new_time_replaces_the_old_one(self):
        self.snooze(1)
        self.snooze(3)
        self.clock.advance(7200)
        self.snoozer.wake_due()
        self.assertEqual(self.listed("snoozed"), [self.thread_id])

    def test_back_in_the_inbox_already_or_deleted(self):
        for action, label in (("move", "inbox"), ("trash", None)):
            with self.subTest(action=action):
                self.snooze()
                self.mb.apply(OWNER, self.thread_id, action, label)
                self.clock.advance(3600)
                with mock.patch.object(self.mb, "apply") as apply:
                    self.assertTrue(self.snoozer.wake_due())
                apply.assert_not_called()
                self.assertEqual(self.store.snoozes(), [])

    def test_a_mail_server_that_is_away(self):
        with mock.patch.object(self.mb, "apply", side_effect=ProviderError("away")):
            with self.assertRaises(ProviderError):
                self.snooze()
        self.assertEqual(self.store.snoozes(), [])
        self.assertEqual(self.listed("inbox"), [self.thread_id])
        self.snooze()
        self.clock.advance(3600)
        with mock.patch.object(self.mb, "apply", side_effect=ProviderError("away")):
            self.assertFalse(self.snoozer.wake_due())
        self.assertEqual(self.listed("snoozed"), [self.thread_id])
        self.assertTrue(self.snoozer.wake_due())
        self.assertEqual(self.listed("inbox"), [self.thread_id])

    def test_the_worker_wakes_on_its_own(self):
        snoozer = Snoozer(self.store, self.mb, self.bus)
        snoozer.start()
        self.addCleanup(snoozer.stop)
        now = dt.datetime.now(dt.timezone.utc)
        snoozer.snooze(OWNER, self.thread_id, now + dt.timedelta(seconds=0.3))
        for _ in self.bus.subscribe(OWNER, None):
            if not self.store.snoozes():
                break
        self.assertEqual(self.listed("inbox"), [self.thread_id])


class SnoozeStoreTest(Base):
    UNTIL = dt.datetime(2026, 12, 7, 8, 0, tzinfo=dt.timezone.utc)

    def setUp(self):
        super().setUp()
        self.message = self.add(eml("plain.eml"), folder="[Gmail]/All Mail", labels=["Cabin"])
        self.thread_id = self.message.thread_id

    def listed(self, view):
        return [thread.id for thread in self.store.threads(ALEX, view).items]

    def test_views_and_owner(self):
        with self.assertRaises(NotFound):
            self.store.snooze_thread(SAM, self.thread_id, self.UNTIL)
        self.assertEqual(self.listed("archived"), [self.thread_id])
        self.store.snooze_thread(ALEX, self.thread_id, self.UNTIL)
        self.assertEqual((self.listed("archived"), self.listed("snoozed")), ([], [self.thread_id]))
        self.assertEqual(self.store.threads(ALEX, "snoozed").items[0].snoozed_until, self.UNTIL)
        self.assertEqual(self.store.snoozes(), [(ALEX, self.thread_id, self.UNTIL)])
        self.assertIsNone(self.store.snoozed_until(SAM, self.thread_id))
        self.store.end_snooze(SAM, self.thread_id)
        self.assertEqual(self.listed("snoozed"), [self.thread_id])
        self.store.end_snooze(ALEX, self.thread_id)
        self.assertEqual((self.listed("archived"), self.listed("snoozed")), ([self.thread_id], []))

    def test_mail_back_in_the_inbox_is_not_listed_as_snoozed(self):
        self.store.snooze_thread(ALEX, self.thread_id, self.UNTIL)
        self.store.set_flags("a_j", self.message.id, labels=["inbox"])
        self.assertEqual((self.listed("inbox"), self.listed("snoozed")), ([self.thread_id], []))
        # The app would offer to put it back to this time.
        self.assertIsNone(self.store.threads(ALEX, "inbox").items[0].snoozed_until)
        self.assertEqual(len(self.store.snoozes()), 1)

    def test_it_comes_back_on_top_and_stays_there(self):
        newer = self.add(make("later", "Newer mail", "dana@example.com"), uid=2)
        self.store.snooze_thread(ALEX, self.thread_id, self.UNTIL)
        woke_at = dt.datetime(2099, 1, 1, tzinfo=dt.timezone.utc)
        self.store.wake_thread(ALEX, self.thread_id, woke_at)
        self.store.set_flags("a_j", self.message.id, seen=True)
        self.assertEqual(self.listed("all"), [self.thread_id, newer.thread_id])
        self.assertEqual(self.store.threads(ALEX, "all").items[0].last_date, woke_at)
        self.assertEqual(self.store.snoozes(), [])

    def test_it_goes_with_its_mail_and_its_account(self):
        self.store.snooze_thread(ALEX, self.thread_id, self.UNTIL)
        self.store.remove_message("a_j", self.message.id)
        self.assertEqual(self.store.snoozes(), [])
        again = self.add(eml("plain.eml"), uid=3)
        self.store.snooze_thread(ALEX, again.thread_id, self.UNTIL)
        self.store.remove_account(ALEX, "a_j")
        self.assertEqual(self.store.snoozes(), [])

    def test_a_new_owner_id_takes_it_along(self):
        from kevinmail.store.crypto import Keyring
        from kevinmail.store.rekey import rekey
        from kevinmail.store.sqlite_store import SqliteStore
        woken = self.add(make("later", "Newer mail", "dana@example.com"), uid=2)
        woke_at = dt.datetime(2099, 1, 1, tzinfo=dt.timezone.utc)
        self.store.snooze_thread(ALEX, self.thread_id, self.UNTIL)
        self.store.snooze_thread(ALEX, woken.thread_id, self.UNTIL)
        self.store.wake_thread(ALEX, woken.thread_id, woke_at)
        keys = Keyring(bytes(32))
        path = self.path + ".new"
        rekey(self.store, path, keys, {ALEX: "u_new"})
        moved = SqliteStore(path, keys)
        self.addCleanup(moved.close)
        self.assertEqual(moved.snoozes(), [("u_new", self.thread_id, self.UNTIL)])
        self.assertEqual(moved.threads("u_new", "all").items[0].last_date, woke_at)


class SnoozeApiTest(ApiCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.parts.snoozer = Snoozer(self.store, self.mailbox, self.bus)
        self.thread_id = self.call("GET", "/v1/threads?view=inbox")[1]["threads"][0]["id"]
        self.path = "/v1/threads/%s/actions" % self.thread_id
        self.until = (dt.datetime.now(dt.timezone.utc) + 2 * HOUR).isoformat()

    def act(self, action, token=None, **more):
        extra = {"token": token} if token else {}
        code, body, _, _ = self.call("POST", self.path, {"action": action, **more}, **extra)
        check(self, "/v1/threads/{threadId}/actions", "POST", code, body)
        return code, body

    def snoozed(self):
        code, body, _, _ = self.call("GET", "/v1/threads?view=snoozed")
        check(self, "/v1/threads", "GET", code, body)
        return [thread["id"] for thread in body["threads"]]

    def test_snooze_and_open_it(self):
        code, body = self.act("snooze", until=self.until)
        self.assertEqual(code, 200)
        self.assertIn("snoozed_until", body)
        self.assertEqual(self.snoozed(), [self.thread_id])
        code, thread, _, _ = self.call("GET", "/v1/threads/" + self.thread_id)
        check(self, "/v1/threads/{threadId}", "GET", code, thread)
        self.assertEqual(thread["snoozed_until"], body["snoozed_until"])

    def test_what_ends_it(self):
        for action, label in (("move", "INBOX"), ("archive", None), ("trash", None)):
            with self.subTest(action=action):
                self.act("snooze", until=self.until)
                more = {"label": label} if label else {}
                _, body = self.act(action, **more)
                self.assertNotIn("snoozed_until", body)
                self.assertEqual(self.store.snoozes(), [])

    def test_reading_it_does_not_end_it(self):
        self.act("snooze", until=self.until)
        self.assertIn("snoozed_until", self.act("read")[1])
        self.assertEqual(self.snoozed(), [self.thread_id])

    def test_bad_calls(self):
        self.assertEqual(self.act("snooze")[0], 400)
        for until in ("soon", "2020-01-01T08:00:00Z", "2099-01-01T08:00:00Z", "2030-01-01T08:00:00"):
            with self.subTest(until=until):
                self.assertEqual(self.act("snooze", until=until)[0], 400)
        self.assertEqual(self.act("snooze", token="dana-token", until=self.until)[0], 404)
        self.assertEqual(self.store.snoozes(), [])


if __name__ == "__main__":
    unittest.main()
