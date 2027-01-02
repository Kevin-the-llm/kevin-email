#!/usr/bin/env python3
"""providers/imap.py and guard.py against a real (test) IMAP server over TLS."""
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
from kevinmail import providers  # noqa: E402
from kevinmail.fakes import fake_account  # noqa: E402
from kevinmail.interfaces import LoginFailed, MailProvider, ProviderError, ProviderSession  # noqa: E402
from kevinmail.models import SyncState  # noqa: E402
from kevinmail.providers import imap  # noqa: E402
from kevinmail.providers.guard import LoginGuard  # noqa: E402
from kevinmail.sync.telemetry import Metrics  # noqa: E402


class Wire(unittest.TestCase):
    def test_modified_utf7(self):
        for name in ["INBOX", "Kevin/Spam", "Reçus", "日本語", "A&B", "Ünïcødé & more"]:
            with self.subTest(name=name):
                self.assertEqual(imap.mutf7_decode(imap.mutf7_encode(name)), name)
        self.assertEqual(imap.mutf7_encode("A&B"), "A&-B")
        self.assertEqual(imap.mutf7_decode("&ZeVnLIqe-"), "日本語")

    def test_tokenize(self):
        self.assertEqual(imap.tokenize(rb'(\HasNoChildren \All) "/" "[Gmail]/All Mail"'),
                         [["\\HasNoChildren", "\\All"], "/", "[Gmail]/All Mail"])
        self.assertEqual(imap.tokenize(rb'(UID 4 X-GM-LABELS ("\\Inbox" "a \"b\"") X NIL)'),
                         [["UID", "4", "X-GM-LABELS", ["\\Inbox", 'a "b"'], "X", None]])

    def test_parse_fetch_flags_after_literal(self):
        data = [(b"1 (UID 7 BODY[] {5}", b"hello"), b" FLAGS (\\Seen))"]
        [(attrs, body)] = imap.parse_fetch(data)
        self.assertEqual(attrs["UID"], "7")
        self.assertEqual(attrs["FLAGS"], ["\\Seen"])
        self.assertEqual(body, b"hello")

    def test_roles(self):
        self.assertEqual(imap.role_for("INBOX", [], "/"), "inbox")
        self.assertEqual(imap.role_for("Kevin/Spam", [], "/"), "kevin_spam")
        self.assertEqual(imap.role_for("Kevin.Spam", [], "."), "kevin_spam")
        self.assertEqual(imap.role_for("Whatever", ["\\Sent"], "/"), "sent")
        self.assertEqual(imap.role_for("INBOX.Sent Items", [], "."), "sent")
        self.assertEqual(imap.role_for("Trips", [], "/"), "label")

    def test_gmail_labels(self):
        self.assertEqual(imap.gmail_label_words(["\\Inbox", "\\Important", "\\Starred", "Kevin/Spam"]),
                         ["inbox", "important", "Kevin/Spam"])


class Registry(unittest.TestCase):
    def test_kinds(self):
        self.assertTrue(providers.provider_for("gmail").gmail)
        self.assertFalse(providers.provider_for("imap").gmail)
        self.assertIsInstance(providers.provider_for("imap"), MailProvider)
        with self.assertRaises(ProviderError):
            providers.provider_for("proton_bridge")


class Base(unittest.TestCase):
    GMAIL = True

    def setUp(self):
        self.srv = ImapServer(gmail=self.GMAIL, **getattr(self, "srv_kw", {}))
        self.metrics = Metrics()
        self.guard = LoginGuard()
        self.prov = imap.ImapProvider("gmail" if self.GMAIL else "imap",
                                      ssl_context=self.srv.client_context(),
                                      guard=self.guard, metrics=self.metrics,
                                      allow_hosts={"127.0.0.1"}, any_port=True)
        self.acc = dc.replace(fake_account(), imap_host="127.0.0.1", imap_port=self.srv.port)
        self.sessions = []

    def tearDown(self):
        for s in self.sessions:
            s.close()
        self.srv.close()

    def connect(self, password="app-password"):
        s = self.prov.connect(self.acc, password)
        self.sessions.append(s)
        return s


class GmailSession(Base):
    def test_connect_records_tls_and_metrics(self):
        s = self.connect()
        self.assertIsInstance(s, ProviderSession)
        self.assertIsNotNone(s.tls_group)
        self.assertEqual(self.metrics.get("kevinmail_imap_login_total",
                                          {"account": self.acc.id, "result": "ok"}), 1)
        self.assertEqual(self.metrics.get("kevinmail_tls_group_info",
                                          {"account": self.acc.id, "group": s.tls_group}), 1)

    def test_folders_and_sync_folder(self):
        s = self.connect()
        roles = {f.id: f.role for f in s.list_folders()}
        self.assertEqual(roles["INBOX"], "inbox")
        self.assertEqual(roles["[Gmail]/All Mail"], "archive")
        self.assertEqual(roles["[Gmail]/Drafts"], "drafts")
        self.assertNotIn("[Gmail]", roles)                 # \Noselect
        self.assertEqual([f.id for f in s.sync_folders()],
                         ["[Gmail]/All Mail", "[Gmail]/Trash"])

    def test_fetch_gmail_extras_oldest_first(self):
        mails = fixtures()
        for raw in mails.values():
            self.srv.deliver(raw)
        self.srv.main.msgs[0].labels.append("Trips")
        s = self.connect()
        got = list(s.fetch_since(s.sync_folders()[0], None))
        self.assertEqual([r.uid for r in got], list(range(1, len(mails) + 1)))
        self.assertEqual(got[0].gmail_labels, ("\\Inbox", "Trips"))
        self.assertTrue(got[0].gmail_thread_id)
        self.assertEqual(got[4].rfc822, self.srv.main.msgs[4].data)

    def test_fetch_since_state_and_limit(self):
        for _ in range(4):
            self.srv.deliver(fixture("plain.eml"))
        s = self.connect()
        f = s.sync_folders()[0]
        self.assertEqual([r.uid for r in s.fetch_since(f, None, limit=2)], [3, 4])
        uv = s.uidvalidity
        self.assertEqual([r.uid for r in s.fetch_since(f, SyncState(self.acc.id, f.id, uv, 3))], [4])
        self.assertEqual(list(s.fetch_since(f, SyncState(self.acc.id, f.id, uv, 4))), [])
        # A new UIDVALIDITY means the old UIDs mean nothing: start over.
        self.assertEqual(len(list(s.fetch_since(f, SyncState(self.acc.id, f.id, uv + 1, 4)))), 4)

    def test_big_mailbox_is_searched_in_windows(self):
        # A real mailbox can hold 200k UIDs; one SEARCH 1:* answer would pass
        # imaplib's 1 MB line limit, so the search is split into windows.
        for _ in range(7):
            self.srv.deliver(fixture("plain.eml"))
        s = self.connect()
        f = s.sync_folders()[0]
        with mock.patch.object(imap, "SEARCH_SPAN", 3):
            newest = [r.uid for r in s.fetch_since(f, None, limit=2)]
            self.assertEqual(newest, [6, 7])
            self.assertEqual(self.srv.searches, 1)      # only the top window
            everything = [r.uid for r in s.fetch_since(f, None)]
            self.assertEqual(everything, [1, 2, 3, 4, 5, 6, 7])
            self.assertEqual(self.srv.searches, 1 + 3)  # 1-3, 4-6, 7

    def test_new_mail_is_seen_while_the_folder_stays_open(self):
        s = self.connect()
        f = s.sync_folders()[0]
        self.assertEqual(list(s.fetch_since(f, None)), [])
        self.srv.deliver(fixture("plain.eml"))
        self.assertEqual([r.uid for r in s.fetch_since(f, None)], [1])

    def test_changed_since(self):
        first = self.srv.deliver(fixture("plain.eml"))
        self.srv.deliver(fixture("plain.eml"))
        s = self.connect()
        f = s.sync_folders()[0]
        start, nothing = s.changed_since(f, None)
        self.assertEqual(nothing, [])
        self.assertEqual(s.changed_since(f, start), (start, []))
        self.srv.change(first, flags={"\\Seen"})
        highest, changes = s.changed_since(f, start)
        self.assertEqual(changes, [(highest, 1)])
        [raw] = list(s.fetch_uids(f, [1, 99]))               # 99 is gone: skipped
        self.assertIn("\\Seen", raw.flags)

    def test_idle_wakes_on_new_mail_and_renews(self):
        s = self.connect()
        f = s.sync_folders()[0]
        t0 = time.monotonic()
        self.assertFalse(s.idle(f, 1))                      # renewal
        self.assertGreaterEqual(time.monotonic() - t0, 0.9)
        threading.Timer(0.3, lambda: self.srv.deliver(fixture("plain.eml"))).start()
        t0 = time.monotonic()
        self.assertTrue(s.idle(f, 10))
        self.assertLess(time.monotonic() - t0, 5)
        s.noop()                                            # connection still usable

    def test_the_log_says_how_long_each_step_took(self):
        with mock.patch.object(imap, "log") as log:
            self.connect()
        log.assert_called_once()
        self.assertEqual(log.call_args.args, ("imap_connected",))
        for step in ("address", "google_token", "connect", "login", "tls_check"):
            with self.subTest(step=step):
                self.assertGreaterEqual(log.call_args.kwargs[step + "_ms"], 0)

    def test_a_slow_command_is_logged_by_name_only(self):
        with mock.patch.object(imap, "SLOW_COMMAND_SECONDS", -1), \
                mock.patch.object(imap, "log") as log:
            session = self.connect()
            session.set_labels(session.sync_folders()[0], 1, {"Private label"}, set())
        slow = [call.kwargs for call in log.call_args_list if call.args == ("imap_slow_command",)]
        commands = [fields["command"] for fields in slow]
        self.assertIn("LOGIN", commands)
        self.assertIn("UID STORE", commands)
        for fields in slow:
            self.assertEqual(set(fields), {"command", "ms"})
        self.assertNotIn("Private label", str(slow))

    def test_labels_flags_and_folders(self):
        self.srv.deliver(fixture("plain.eml"))
        s = self.connect()
        f = s.sync_folders()[0]
        s.set_flags(f, 1, {"\\Seen", "\\Flagged"}, set())
        s.ensure_folder("Kevin/Spam")
        self.assertIn("Kevin/Spam", self.srv.boxes)
        s.set_labels(f, 1, {"Kevin/Spam"}, {"inbox"})
        m = self.srv.main.msgs[0]
        self.assertEqual(m.flags, {"\\Seen", "\\Flagged"})
        self.assertEqual(m.labels, ["Kevin/Spam"])
        s.set_labels(f, 1, {"inbox"}, {"Kevin/Spam"})
        self.assertEqual(m.labels, ["\\Inbox"])

    def test_huge_message_comes_with_headers_only(self):
        self.srv.deliver(fixture("plain.eml"))
        self.srv.deliver(fixture("newsletter.eml"))
        s = self.connect()
        f = s.sync_folders()[0]
        with mock.patch.object(imap, "MAX_MESSAGE_BYTES", 700), \
                mock.patch.object(imap, "FETCH_BYTES", 1):
            got = list(s.fetch_since(f, None))
        self.assertEqual([r.uid for r in got], [1, 2])
        big = [r for r in got if len(r.rfc822) < len(self.srv.main.msgs[r.uid - 1].data)]
        self.assertTrue(big)
        for r in big:
            self.assertIn(b"Message-ID:", r.rfc822)
            self.assertTrue(r.rfc822.endswith(b"\r\n\r\n"))

    def test_append_move_delete(self):
        s = self.connect()
        drafts = s.folder_for("drafts")
        uid = s.append(drafts, fixture("plain.eml"), {"\\Draft"})
        self.assertEqual(uid, 1)
        trash = s.folder_for("trash")
        self.assertEqual(s.move(drafts, uid, trash), 1)
        self.assertEqual(len(self.srv.boxes["[Gmail]/Drafts"].msgs), 0)
        s.delete(trash, 1)
        self.assertEqual(len(self.srv.boxes["[Gmail]/Trash"].msgs), 0)


class GoogleMailSession(Base):
    """Older UK and German accounts: "[Google Mail]/..." folders."""

    def setUp(self):
        self.srv_kw = {"gmail_prefix": "[Google Mail]"}
        super().setUp()

    def test_all_mail_found_by_flag(self):
        self.srv.deliver(fixture("plain.eml"))
        s = self.connect()
        [f, _trash] = s.sync_folders()
        self.assertEqual(f.id, "[Google Mail]/All Mail")
        self.assertEqual(f.name, "All Mail")
        self.assertEqual(s.folder_for("drafts").name, "Drafts")
        self.assertEqual(len(list(s.fetch_since(f, None))), 1)


class IdleBurst(Base):
    def test_exists_arriving_with_the_continuation_is_seen(self):
        s = self.connect()
        f = s.sync_folders()[0]
        self.srv.idle_burst = True
        t0 = time.monotonic()
        self.assertTrue(s.idle(f, 10))
        self.assertLess(time.monotonic() - t0, 3)


class PlainSession(Base):
    GMAIL = False

    def test_sync_folders_by_role(self):
        s = self.connect()
        self.assertEqual(sorted(f.role for f in s.sync_folders()),
                         ["archive", "drafts", "inbox", "sent", "trash"])
        s.ensure_folder("Kevin/Spam")
        s.list_folders()
        roles = [f.role for f in s.sync_folders()]
        self.assertIn("kevin_spam", roles)
        self.assertEqual(roles[-1], "trash")

    def test_no_gmail_fields(self):
        self.srv.deliver(fixture("plain.eml"), flags={"\\Seen"})
        s = self.connect()
        [raw] = list(s.fetch_since(s.folder_for("inbox"), None))
        self.assertIsNone(raw.gmail_thread_id)
        self.assertEqual(raw.flags, frozenset({"\\Seen"}))


class NoLoginStorm(Base):
    def test_refused_password_is_never_retried(self):
        with self.assertRaises(LoginFailed):
            self.connect("wrong")
        for _ in range(5):
            with self.assertRaises(LoginFailed):
                self.connect("wrong")
        self.assertEqual(self.srv.failed_logins, 1)
        self.assertEqual(self.metrics.get("kevinmail_imap_login_total",
                                          {"account": self.acc.id, "result": "refused"}), 1)
        self.connect("app-password")                       # a new password unlocks
        self.assertEqual(self.srv.logins, 1)

    def test_try_later_does_not_lock(self):
        self.srv.login_reply = "NO [UNAVAILABLE] Temporary authentication failure"
        with self.assertRaises(ProviderError) as cm:
            self.connect()
        self.assertNotIsInstance(cm.exception, LoginFailed)
        self.srv.login_reply = None
        self.connect()                                      # same password still works

    def test_dropped_mid_login_does_not_lock(self):
        self.srv.drop_on_login = True
        with self.assertRaises(ProviderError) as cm:
            self.connect()
        self.assertNotIsInstance(cm.exception, LoginFailed)
        self.srv.drop_on_login = False
        self.connect()

    def test_refusal_wording(self):
        self.assertTrue(imap.credentials_refused("[AUTHENTICATIONFAILED] Invalid credentials (Failure)"))
        self.assertTrue(imap.credentials_refused("LOGIN failed."))
        self.assertFalse(imap.credentials_refused("[UNAVAILABLE] Temporary authentication failure"))
        self.assertFalse(imap.credentials_refused("Too many login failures, try again later"))
        self.assertFalse(imap.credentials_refused("[ALERT] Please log in via your web browser"))

    def test_unreachable_costs_no_budget(self):
        acc = dc.replace(self.acc, imap_port=1)
        for _ in range(20):
            with self.assertRaises(ProviderError):
                self.prov.connect(acc, "app-password")
        self.connect()                                      # budget untouched

    def test_unreachable(self):
        acc = dc.replace(self.acc, imap_port=1)
        with self.assertRaises(ProviderError):
            self.prov.connect(acc, "app-password")


class Guard(unittest.TestCase):
    def test_rate_limit_window(self):
        now = [0.0]
        g = LoginGuard(budget={"imap": 3, "smtp": 5}, window=100, clock=lambda: now[0])
        for _ in range(3):
            g.before("a", "p")
        with self.assertRaises(ProviderError):
            g.before("a", "p")
        g.before("b", "p")                                  # per account
        for _ in range(5):
            g.before("a", "p", "smtp")                      # per leg
        with self.assertRaises(ProviderError):
            g.before("a", "p", "smtp")
        now[0] = 101
        g.before("a", "p")

    def test_lock_until_new_password(self):
        g = LoginGuard()
        g.refused("a", "old")
        self.assertTrue(g.is_locked("a", "old"))
        with self.assertRaises(LoginFailed):
            g.before("a", "old")
        g.before("a", "new")
        g.ok("a")
        self.assertFalse(g.is_locked("a", "old"))


if __name__ == "__main__":
    unittest.main()
