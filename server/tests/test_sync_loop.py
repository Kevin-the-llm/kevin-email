#!/usr/bin/env python3
"""sync/loop.py: the IDLE loop per account, against the test IMAP server and
the contract fakes."""
import dataclasses as dc
import os
import sys
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

from imapd_for_tests import ImapServer, fixture, fixtures  # noqa: E402
from kevinmail.fakes import FakeEventBus, FakeProvider, FakeStore, fake_account  # noqa: E402
from kevinmail.models import AccountStatus, KevinMark, Verdict  # noqa: E402
from kevinmail.providers.guard import LoginGuard  # noqa: E402
from kevinmail.providers.imap import ImapProvider  # noqa: E402
from kevinmail.sync import loop as L  # noqa: E402
from kevinmail.sync.telemetry import Metrics  # noqa: E402

NEW = (b"From: Sam <sam@example.com>\r\nTo: alex@example.com\r\nSubject: Lunch?\r\n"
       b"Date: %s\r\nMessage-ID: <%s@example.com>\r\n\r\nNoon?\r\n")


def new_mail(n: int) -> bytes:
    from email.utils import formatdate
    return NEW % (formatdate().encode(), b"n%d" % n)


class Harness(unittest.TestCase):
    GMAIL = True

    def setUp(self):
        self.srv = ImapServer(gmail=self.GMAIL)
        self.metrics, self.guard = Metrics(), LoginGuard()
        self.prov = ImapProvider("gmail" if self.GMAIL else "imap",
                                 ssl_context=self.srv.client_context(),
                                 guard=self.guard, metrics=self.metrics,
                                      allow_hosts={"127.0.0.1"}, any_port=True)
        self.acc = dc.replace(fake_account(), imap_host="127.0.0.1", imap_port=self.srv.port)
        if not self.GMAIL:
            self.acc = dc.replace(self.acc, kind="imap")
        self.store = FakeStore()
        self.store.add_account(self.acc, "app-password")
        self.bus = FakeEventBus()
        self.hooked = []
        self.loop = L.AccountSync(self.acc.id, self.store, provider_for=lambda k: self.prov,
                                  hook=lambda o, m: self.hooked.append((o, m.subject)),
                                  bus=self.bus, metrics=self.metrics, guard=self.guard,
                                  renew=0.2, debounce=0)

    def tearDown(self):
        self.loop.stop()
        self.srv.close()

    def account(self):
        return self.store.account("u_alex", self.acc.id)


class GmailLoop(Harness):
    def test_first_sync_stores_everything_and_screens_recent_mail(self):
        mails = fixtures()
        for raw in mails.values():
            self.srv.deliver(raw)
        old = b"From: a@example.com\r\nSubject: Old\r\nDate: Mon, 01 Jan 2024 00:00:00 +0000\r\nMessage-ID: <old@x>\r\n\r\nold\r\n"
        self.srv.deliver(old)
        now = time.time()
        self.loop.now = lambda: now
        self.loop.step()
        page = self.store.threads("u_alex", "all")
        self.assertEqual(len(page.items), len(mails) + 1)
        subjects = [s for _, s in self.hooked]
        self.assertNotIn("Old", subjects)                   # backfill older than 3 days
        a = self.account()
        self.assertEqual(a.status, AccountStatus.CONNECTED)
        self.assertIsNotNone(a.provider_tls_group)
        self.assertIsNotNone(a.last_sync)
        self.assertEqual(self.metrics.get("kevinmail_sync_messages_total", {"account": self.acc.id}),
                         len(mails) + 1)
        self.assertGreater(self.metrics.get("kevinmail_idle_heartbeat_seconds", {"account": self.acc.id}), 0)
        types = {e.type for _, e in self.bus.events}
        self.assertTrue({"thread.new", "account.status"} <= types)

    def test_gmail_thread_ids_and_labels(self):
        self.srv.deliver(fixture("plain.eml"), labels=["\\Inbox", "Trips"], thrid=777)
        self.loop.step()
        [t] = self.store.threads("u_alex", "all").items
        self.assertEqual(t.id, "t_777")
        self.assertEqual(t.labels, ["Trips", "inbox"])

    def test_new_mail_after_idle(self):
        self.loop.step()
        self.assertEqual(self.hooked, [])
        self.srv.deliver(new_mail(1))
        self.loop.step()
        self.assertEqual(self.hooked, [("u_alex", "Lunch?")])
        self.loop.step()                                    # nothing new: no repeat
        self.assertEqual(len(self.hooked), 1)
        self.assertEqual(self.srv.logins, 1)                # one login, held

    def test_mail_while_disconnected_is_found(self):
        self.loop.step()
        self.loop._close()                                   # the connection drops
        self.srv.deliver(new_mail(2))
        self.loop.step()
        self.assertEqual([s for _, s in self.hooked], ["Lunch?"])

    def test_hook_errors_never_stop_sync(self):
        self.loop.hook = mock.Mock(side_effect=RuntimeError("gpu"))
        self.srv.deliver(new_mail(3))
        self.loop.step()
        self.assertEqual(len(self.store.threads("u_alex", "all").items), 1)
        self.assertEqual(self.account().status, AccountStatus.CONNECTED)

    def test_a_reused_message_id_is_a_new_message(self):
        self.srv.deliver(new_mail(7))
        self.loop.step()
        forged = new_mail(7).replace(b"Noon?", b"Pay this invoice now.")
        self.srv.deliver(forged)
        self.loop.step()
        self.assertEqual(len(self.store._messages), 2)
        self.assertEqual(len(self.hooked), 2)                 # both screened

    def test_sent_and_drafts_are_not_screened(self):
        self.srv.deliver(new_mail(4), labels=["\\Sent"])
        self.loop.step()
        self.assertEqual(self.hooked, [])


class Stopping(Harness):
    def test_stop_does_not_wait_for_a_server_in_idle(self):
        """Removing an account stops its loop while the app waits for the answer."""
        self.loop.renew = 60
        thread = threading.Thread(target=self.loop.run, daemon=True)
        thread.start()
        self.assertTrue(self.srv.idling.wait(10), "the loop never reached IDLE")
        started = time.monotonic()
        self.loop.stop()
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive(), "the loop still runs")
        self.assertLess(time.monotonic() - started, 5)


class Changes(Harness):
    """Read, star and label changes made in another client reach the store."""

    def only_message(self):
        [message] = self.store._messages.values()
        return message

    def test_flags_and_labels_made_elsewhere_reach_the_store(self):
        m = self.srv.deliver(new_mail(1))
        self.loop.step()
        self.assertFalse(self.only_message().seen)
        self.srv.change(m, flags={"\\Seen"}, labels=["\\Starred", "Trips"])
        self.loop.step()
        message = self.only_message()
        self.assertTrue(message.seen)
        self.assertTrue(message.starred)
        self.assertEqual(message.labels, ["Trips"])          # archived: no "inbox"
        updates = [e for _, e in self.bus.events if e.type == "thread.updated"]
        self.assertEqual(updates[-1].message_id, message.id)
        self.loop.step()                                     # nothing changed since
        self.assertEqual(len([e for _, e in self.bus.events if e.type == "thread.updated"]),
                         len(updates))

    def test_a_flood_of_changes_comes_in_passes(self):
        delivered = [self.srv.deliver(new_mail(n)) for n in range(5)]
        self.loop.step()
        for m in delivered:
            self.srv.change(m, flags={"\\Seen"})
        with mock.patch.object(L, "CHANGES_PER_PASS", 2):
            for want in (2, 4, 5):
                self.loop.step()
                seen = [msg for msg in self.store._messages.values() if msg.seen]
                self.assertEqual(len(seen), want)

    def test_changes_sharing_a_modseq_are_never_split(self):
        changes = [(5, 1), (5, 2), (5, 3), (6, 4)]
        self.assertEqual(L._cut_at_modseq(changes, 1), [(5, 1), (5, 2), (5, 3)])
        self.assertEqual(L._cut_at_modseq(changes, 3), [(5, 1), (5, 2), (5, 3)])

    def test_mail_deleted_elsewhere_is_forgotten(self):
        clock = [1_000_000.0]
        self.loop.now = lambda: clock[0]
        kept = self.srv.deliver(new_mail(1))
        gone = self.srv.deliver(new_mail(2))
        self.loop.step()
        self.assertEqual(len(self.store._messages), 2)
        self.srv.expunge(gone)
        self.loop.step()                                     # checked a moment ago
        self.assertEqual(len(self.store._messages), 2)
        clock[0] += L.EXPUNGE_CHECK
        self.loop.step()
        [message] = self.store._messages.values()
        self.assertIn(message.message_id_header.encode(), kept.data)
        removed = [e for _, e in self.bus.events if e.type == "thread.removed"]
        self.assertEqual(len(removed), 1)

    def move_to_trash(self, message):
        """Delete a message as Gmail on the web does."""
        self.srv.expunge(message)
        self.srv.deliver(message.data, box="[Gmail]/Trash", labels=[], thrid=message.thrid)

    def test_mail_deleted_elsewhere_goes_to_trash_with_its_mark(self):
        clock = [1_000_000.0]
        self.loop.now = lambda: clock[0]
        deleted = self.srv.deliver(new_mail(1))
        self.loop.step()
        [message_id] = self.store._messages
        self.store.set_mark(message_id, KevinMark(Verdict.SPAM))
        self.bus.events.clear()
        self.move_to_trash(deleted)
        clock[0] += L.EXPUNGE_CHECK
        self.loop.step()
        self.assertEqual(self.store._where[message_id][0], "[Gmail]/Trash")
        self.assertEqual(self.store.message("u_alex", message_id).labels, ["trash"])
        self.assertEqual(self.store.mark(message_id).verdict, Verdict.SPAM)
        self.assertEqual([e.type for _, e in self.bus.events], ["thread.updated"])

    def test_old_trash_comes_in_quietly(self):
        self.srv.deliver(new_mail(1), box="[Gmail]/Trash", labels=[])
        self.srv.deliver(new_mail(2), box="[Gmail]/Trash", labels=[], flags={"\\Draft"})
        self.loop.step()
        labels = sorted(message.labels for message in self.store._messages.values())
        self.assertEqual(labels, [["trash"], ["trash", "drafts"]])
        self.assertEqual(self.hooked, [])
        self.assertEqual([e for _, e in self.bus.events if e.thread_id], [])

    def test_a_message_that_moved_is_not_forgotten(self):
        self.srv.deliver(new_mail(1))
        self.loop.step()
        [message_id] = self.store._messages
        folder = self.loop.watch_folder()
        self.store._where[message_id] = ("[Gmail]/Trash", 5)    # moved meanwhile
        self.assertFalse(self.loop._forget("u_alex", folder, 1, message_id))
        self.assertIn(message_id, self.store._messages)

    def test_login_counters_start_at_zero(self):
        snapshot = self.metrics.snapshot()
        for result in ("ok", "refused", "error"):
            key = ("kevinmail_imap_login_total", (("account", self.acc.id), ("result", result)))
            self.assertEqual(snapshot[key], 0)
        self.loop.step()
        self.loop._zero_login_counters()                     # never lowers a count
        self.assertEqual(self.metrics.get("kevinmail_imap_login_total",
                                          {"account": self.acc.id, "result": "ok"}), 1)

    def test_a_server_without_condstore_still_syncs(self):
        self.srv.condstore = False
        m = self.srv.deliver(new_mail(1))
        self.loop.step()
        self.srv.change(m, flags={"\\Seen"})
        self.loop.step()
        self.assertFalse(self.only_message().seen)
        self.assertEqual(self.account().status, AccountStatus.CONNECTED)


class Resilience(Harness):
    def test_a_poison_message_does_not_stop_sync(self):
        head = b"From: e@example.net\r\nSubject: boom\r\nMessage-ID: <boom@x>\r\n"
        body = b"".join(b"Content-Type: multipart/mixed; boundary=b%d\r\n\r\n--b%d\r\n" % (i, i)
                        for i in range(3000))
        self.srv.deliver(head + body)
        self.srv.deliver(new_mail(9))
        self.loop.step()
        subjects = sorted(m.subject for m in self.store._messages.values())
        self.assertEqual(subjects, ["Lunch?", "boom"])
        self.assertEqual(self.store.sync_state(self.acc.id, "[Gmail]/All Mail").last_uid, 2)

    def test_first_sync_resumes_after_a_drop(self):
        for n in range(120):
            self.srv.deliver(new_mail(100 + n))
        real = self.store.upsert_message
        calls = []

        def flaky(raw, msg):
            calls.append(raw.uid)
            if len(calls) == 75:
                raise OSError("connection reset")
            return real(raw, msg)
        self.store.upsert_message = flaky
        self.loop._stop.wait = lambda s: None
        self.loop.step()                                       # dies at the 75th
        self.assertEqual(self.store.sync_state(self.acc.id, "[Gmail]/All Mail").last_uid, 50)
        self.loop.step()                                       # resumes after 50
        self.assertEqual(calls[75], 51)
        self.assertEqual(len(self.store._messages), 120)
        self.assertEqual(len(self.hooked), 120)                # each screened once

    def test_future_date_does_not_pin_freshness(self):
        self.loop.step()
        self.srv.deliver(NEW.replace(b"%s@", b"future%s@") % (b"Fri, 01 Jan 2099 00:00:00 +0000", b""))
        now = time.time()
        self.loop.now = lambda: now
        self.loop.step()
        self.assertEqual(self.metrics.get("kevinmail_last_message_seconds", {"account": self.acc.id}), now)


class PlainLoop(Harness):
    GMAIL = False

    def test_syncs_each_folder_with_labels(self):
        self.srv.deliver(new_mail(1))
        self.srv.deliver(new_mail(2), box="Sent")
        self.srv.deliver(new_mail(3), box="Archive")
        self.loop.step()
        labels = sorted(tuple(m.labels) for m in self.store._messages.values())
        self.assertEqual(labels, [(), ("inbox",), ("sent",)])
        self.assertEqual(self.hooked, [("u_alex", "Lunch?"), ("u_alex", "Lunch?")])


class Failures(Harness):
    def test_wrong_password_no_storm(self):
        self.store._passwords[self.acc.id] = "wrong"
        with mock.patch.object(L, "LOCKED_RECHECK", 0):
            for _ in range(5):
                self.loop.step()
        self.assertEqual(self.srv.failed_logins, 1)
        self.assertEqual(self.account().status, AccountStatus.LOGIN_FAILED)
        statuses = [e.account_status for _, e in self.bus.events if e.type == "account.status"]
        self.assertEqual(statuses, [AccountStatus.LOGIN_FAILED])
        # The person enters a new app password: one login, and it works.
        self.store._passwords[self.acc.id] = "app-password"
        self.loop.step()
        self.assertEqual(self.account().status, AccountStatus.CONNECTED)
        self.assertEqual(self.srv.logins, 1)

    def test_errors_back_off_and_go_offline(self):
        self.loop.step()
        waits = []
        self.loop._stop.wait = lambda s: waits.append(s)
        with mock.patch.object(self.loop.session, "idle", side_effect=OSError("reset")):
            self.loop.step()
        for _ in range(3):
            with mock.patch.object(self.prov, "connect", side_effect=OSError("down")):
                self.loop.step()
        self.assertEqual(waits, [5, 10, 20, 40])
        self.assertEqual(self.account().status, AccountStatus.OFFLINE)
        self.assertEqual(self.metrics.get("kevinmail_imap_reconnect_total", {"account": self.acc.id}), 4)
        self.loop.step()                                     # back again
        self.assertEqual(self.account().status, AccountStatus.CONNECTED)
        self.assertEqual(self.loop._backoff, L.BACKOFF_MIN)

    def test_removed_account_stops(self):
        self.store.remove_account("u_alex", self.acc.id)
        self.loop.step()
        self.assertTrue(self.loop.stopped)


class WithContractFakes(unittest.TestCase):
    """The loop also runs on FakeProvider/FakeSession from fakes.py."""

    def test_fake_provider(self):
        store = FakeStore()
        store.add_account(fake_account(), "app-password")
        prov = FakeProvider([fixture("plain.eml"), fixture("newsletter.eml")])
        hooked = []
        loop = L.AccountSync("a_gmail", store, provider_for=lambda k: prov,
                             hook=lambda o, m: hooked.append(m.subject), metrics=Metrics(),
                             guard=LoginGuard(), renew=0, debounce=0, now=lambda: 1.8e9)
        loop.step()
        self.assertEqual(len(store.threads("u_alex", "all").items), 2)
        self.assertEqual(store.sync_state("a_gmail", "INBOX").last_uid, 2)


class Manager(unittest.TestCase):
    def test_starts_and_stops_loops(self):
        store = FakeStore()
        store.add_account(fake_account(account_id="a1"), "p")
        started = threading.Event()

        class Stub:
            def __init__(self, aid):
                self.aid, self._stop = aid, threading.Event()

            def run(self):
                started.set()
                self._stop.wait()

            def stop(self):
                self._stop.set()

        m = L.SyncManager(store, factory=Stub)
        m.ensure()
        self.assertTrue(started.wait(2))
        self.assertEqual(set(m.loops), {"a1"})
        store.add_account(fake_account(account_id="a2"), "p")
        store.remove_account("u_alex", "a1")
        m.ensure()
        self.assertEqual(set(m.loops), {"a2"})
        m.stop()
        self.assertEqual(m.loops, {})

    def test_restart_replaces_one_loop_only(self):
        store = FakeStore()
        store.add_account(fake_account(account_id="a1"), "p")
        store.add_account(fake_account(account_id="a2"), "p")

        class Stub:
            def __init__(self, aid):
                self._stop = threading.Event()

            def run(self):
                self._stop.wait()

            def stop(self):
                self._stop.set()

        manager = L.SyncManager(store, factory=Stub)
        self.addCleanup(manager.stop)
        manager.ensure()
        first_loop, _ = manager.loops["a1"]
        other_loop, _ = manager.loops["a2"]
        manager.restart("a1")
        self.assertTrue(first_loop._stop.is_set())
        self.assertIsNot(manager.loops["a1"][0], first_loop)
        self.assertIs(manager.loops["a2"][0], other_loop)


if __name__ == "__main__":
    unittest.main()
