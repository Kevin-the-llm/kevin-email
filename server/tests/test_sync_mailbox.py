#!/usr/bin/env python3
"""sync/mailbox.py and compose.py: a person's taps, sending and drafts."""
import dataclasses as dc
import datetime as dt
import email
import email.policy
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

from imapd_for_tests import ImapServer, fixture  # noqa: E402
from kevinmail.fakes import FakeEventBus, FakeStore, fake_account  # noqa: E402
from kevinmail.interfaces import LoginFailed, Mailbox, MaybeSent, NotFound  # noqa: E402
from kevinmail.models import KEVIN_SPAM_LABEL, Address, Message, Outgoing  # noqa: E402
from kevinmail.providers import imap  # noqa: E402
from kevinmail.providers.guard import LoginGuard  # noqa: E402
from kevinmail.providers.imap import ImapProvider  # noqa: E402
from kevinmail.store.crypto import Keyring  # noqa: E402
from kevinmail.store.sqlite_store import SqliteStore  # noqa: E402
from kevinmail.sync import compose, mailbox  # noqa: E402
from kevinmail.sync.loop import AccountSync  # noqa: E402
from kevinmail.sync.mailbox import ImapMailbox  # noqa: E402
from kevinmail.sync.telemetry import Metrics  # noqa: E402

OWNER = "u_alex"
MESSAGE = Message(
    id="m1", thread_id="t1", account_id="a1", message_id_header="<m1@example.com>",
    from_=Address("dana@example.com"), to=[], cc=[],
    date=dt.datetime(2026, 12, 5, tzinfo=dt.timezone.utc), subject="Lunch", body_text="Noon?")


class PartlyInTrash(unittest.TestCase):
    """Which messages of a thread an action touches."""

    def message(self, *labels):
        return dc.replace(MESSAGE, labels=list(labels))

    def test_trashed_messages_are_left_alone(self):
        live, gone = self.message("inbox"), self.message("trash")
        old_draft = self.message("trash", "drafts")
        messages = [gone, live, old_draft]
        self.assertEqual(mailbox._touched_by("archive", messages), [live])
        self.assertEqual(mailbox._touched_by("trash", messages), [live])
        self.assertEqual(mailbox._touched_by("restore", messages), [gone])

    def test_undo_finds_a_thread_that_is_all_in_trash(self):
        gone, old_draft = self.message("trash"), self.message("trash", "drafts")
        self.assertEqual(mailbox._touched_by("move", [gone, old_draft]), [gone])
        self.assertEqual(mailbox._touched_by("trash", [gone]), [])


class RecordingProvider(ImapProvider):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.outbox = []

    def send(self, account, password, rfc822, recipients):
        self.outbox.append((rfc822, recipients))


class Harness(unittest.TestCase):
    GMAIL = True

    def setUp(self):
        self.srv = ImapServer(gmail=self.GMAIL)
        self.guard = LoginGuard()
        self.prov = RecordingProvider("gmail" if self.GMAIL else "imap",
                                      ssl_context=self.srv.client_context(),
                                      guard=self.guard, metrics=Metrics(),
                                      allow_hosts={"127.0.0.1"}, any_port=True)
        self.acc = dc.replace(fake_account(), imap_host="127.0.0.1", imap_port=self.srv.port)
        if not self.GMAIL:
            self.acc = dc.replace(self.acc, kind="imap")
        self.store = self.make_store()
        self.store.add_account(self.acc, "app-password")
        self.bus = FakeEventBus()
        self.mb = ImapMailbox(self.store, provider_for=lambda k: self.prov, bus=self.bus)
        self.loop = AccountSync(self.acc.id, self.store, provider_for=lambda k: self.prov,
                                metrics=Metrics(), guard=self.guard, renew=0, debounce=0)

    def make_store(self):
        return FakeStore()

    def tearDown(self):
        self.mb.close()
        self.loop.stop()
        self.srv.close()

    def sync(self):
        self.loop.step()

    def only_thread(self):
        [t] = self.store.threads(OWNER, "all").items
        return t.id


class GmailActions(Harness):
    def setUp(self):
        super().setUp()
        self.srv.deliver(fixture("plain.eml"))
        self.sync()
        self.tid = self.only_thread()
        self.msg = self.srv.main.msgs[0]

    def test_is_a_mailbox(self):
        self.assertIsInstance(self.mb, Mailbox)

    def test_archive_is_a_label_edit(self):
        s = self.mb.apply(OWNER, self.tid, "archive")
        self.assertEqual(self.msg.labels, [])
        self.assertEqual(s.labels, [])
        self.assertEqual(len(self.srv.main.msgs), 1)           # still in All Mail

    def test_spam_rule_move_and_back(self):
        s = self.mb.apply(OWNER, self.tid, "move", KEVIN_SPAM_LABEL)
        self.assertIn(KEVIN_SPAM_LABEL, self.srv.boxes)         # made on first use
        self.assertEqual(self.msg.labels, [KEVIN_SPAM_LABEL])
        self.assertEqual(s.labels, [KEVIN_SPAM_LABEL])
        s = self.mb.apply(OWNER, self.tid, "move", "inbox")    # "Not spam"
        self.assertEqual(self.msg.labels, ["\\Inbox"])
        self.assertEqual(s.labels, ["inbox"])

    def test_archive_then_back_to_inbox_by_folder_name(self):
        self.mb.apply(OWNER, self.tid, "archive")
        s = self.mb.apply(OWNER, self.tid, "move", "INBOX")    # the app's "Move to Inbox"
        self.assertEqual(self.msg.labels, ["\\Inbox"])
        self.assertEqual(s.labels, ["inbox"])

    def test_flags(self):
        self.assertTrue(self.mb.apply(OWNER, self.tid, "star").starred)
        self.assertIn("\\Flagged", self.msg.flags)
        self.assertFalse(self.mb.apply(OWNER, self.tid, "read").unread)
        self.assertIn("\\Seen", self.msg.flags)
        self.assertTrue(self.mb.apply(OWNER, self.tid, "unread").unread)
        self.assertFalse(self.mb.apply(OWNER, self.tid, "unstar").starred)
        self.assertEqual(self.msg.flags, set())

    def test_labels(self):
        self.mb.apply(OWNER, self.tid, "add_label", "Trips")
        self.assertEqual(self.msg.labels, ["\\Inbox", "Trips"])
        s = self.mb.apply(OWNER, self.tid, "remove_label", "Trips")
        self.assertEqual(s.labels, ["inbox"])

    def test_trash(self):
        s = self.mb.apply(OWNER, self.tid, "trash")
        self.assertEqual(len(self.srv.boxes["[Gmail]/Trash"].msgs), 1)
        self.assertEqual(s.labels, ["trash"])
        self.assertEqual(self.bus.events[-1][1].type, "thread.removed")

    def test_undo_takes_mail_out_of_trash(self):
        self.mb.apply(OWNER, self.tid, "trash")
        s = self.mb.apply(OWNER, self.tid, "move", "INBOX")
        self.assertEqual(s.labels, ["inbox"])
        self.assertEqual(self.srv.boxes["[Gmail]/Trash"].msgs, [])
        self.assertEqual(len(self.srv.boxes["INBOX"].msgs), 1)

    def test_archived_mail_goes_back_to_the_archive(self):
        self.mb.apply(OWNER, self.tid, "trash")
        s = self.mb.apply(OWNER, self.tid, "archive")
        self.assertEqual(s.labels, [])
        self.assertEqual(len(self.srv.boxes["[Gmail]/All Mail"].msgs), 1)

    def test_restore_leaves_old_drafts_in_trash(self):
        draft_id = self.mb.save_draft(OWNER, Outgoing(self.acc.id, [], "s", "first"))
        self.mb.delete_draft(OWNER, draft_id)
        self.assertFalse(self.mb.owns_draft(OWNER, draft_id))
        draft_thread = self.store.message(OWNER, draft_id).thread_id
        self.mb.apply(OWNER, draft_thread, "restore")
        self.assertEqual(self.store.message(OWNER, draft_id).labels, ["trash", "drafts"])

    def test_a_new_label_is_listed_at_once(self):
        self.mb.apply(OWNER, self.tid, "add_label", "Trips")
        names = [folder.name for folder in self.store.folders(OWNER, self.acc.id)]
        self.assertIn("Trips", names)

    def test_one_login_for_many_taps(self):
        for action in ("read", "unread", "star", "unstar", "archive"):
            self.mb.apply(OWNER, self.tid, action)
        self.assertEqual(self.srv.logins, 2)                     # sync + actions

    def test_bad_requests(self):
        with self.assertRaises(ValueError):
            self.mb.apply(OWNER, self.tid, "explode")
        with self.assertRaises(ValueError):
            self.mb.apply(OWNER, self.tid, "move")
        with self.assertRaises(NotFound):
            self.mb.apply("u_someone_else", self.tid, "archive")

    def test_reconnects_after_a_drop(self):
        self.mb.apply(OWNER, self.tid, "read")
        s, _ = self.mb._sessions[self.acc.id]
        s.M.shutdown()                                           # the server went away
        self.mb.apply(OWNER, self.tid, "star")
        self.assertIn("\\Flagged", self.msg.flags)

    def archive_on_a_silent_connection(self, unused_for: int) -> float:
        """Archive when the kept connection, unused for unused_for seconds,
        no longer answers. Returns the seconds it took."""
        now = 0.0
        self.mb.clock = lambda: now
        self.mb.apply(OWNER, self.tid, "read")
        old_session, _ = self.mb._sessions[self.acc.id]
        now += unused_for
        self.srv.silent_on = {"NOOP", "LOGOUT"}
        started = time.monotonic()
        self.mb.apply(OWNER, self.tid, "archive")
        took = time.monotonic() - started
        self.assertNotIn("\\Inbox", self.msg.labels)
        self.assertEqual(old_session.M.sock.fileno(), -1)        # hung up, not leaked
        return took

    def test_an_old_connection_does_not_hold_up_a_tap(self):
        with mock.patch.object(imap, "GOODBYE_TIMEOUT", 0.2):
            took = self.archive_on_a_silent_connection(mailbox.IDLE_CLOSE + 1)
        self.assertLess(took, 5)

    def test_a_check_that_gets_no_answer_does_not_hold_up_a_tap(self):
        with mock.patch.object(imap, "GOODBYE_TIMEOUT", 0.2), \
                mock.patch.object(imap, "CHECK_TIMEOUT", 0.2):
            took = self.archive_on_a_silent_connection(mailbox.IDLE_CHECK + 1)
        self.assertLess(took, 5)


class GmailActionsWithTheRealStore(Harness):
    """The real store keeps Gmail's raw label names ("\\Inbox") beside the
    words; the fake store doesn't, which once hid an archive that didn't stick."""

    def setUp(self):
        super().setUp()
        self.folder = tempfile.TemporaryDirectory()
        self.store = SqliteStore(os.path.join(self.folder.name, "kevinmail.db"),
                                 Keyring(bytes(range(32))))
        self.store.add_account(self.acc, "app-password")
        self.mb = ImapMailbox(self.store, provider_for=lambda k: self.prov, bus=self.bus)
        self.loop = AccountSync(self.acc.id, self.store, provider_for=lambda k: self.prov,
                                metrics=Metrics(), guard=self.guard, renew=0, debounce=0)
        self.srv.deliver(fixture("plain.eml"))
        self.sync()
        self.tid = self.only_thread()

    def tearDown(self):
        super().tearDown()
        self.folder.cleanup()

    def thread_ids(self, view):
        return [thread.id for thread in self.store.threads(OWNER, view).items]

    def test_archive_leaves_the_inbox_right_away(self):
        self.assertEqual(self.thread_ids("inbox"), [self.tid])
        self.mb.apply(OWNER, self.tid, "archive")
        self.assertEqual(self.thread_ids("inbox"), [])
        self.assertEqual(self.thread_ids("archived"), [self.tid])

    def test_move_to_inbox_comes_back_right_away(self):
        self.mb.apply(OWNER, self.tid, "archive")
        self.mb.apply(OWNER, self.tid, "move", "INBOX")
        self.assertEqual(self.thread_ids("inbox"), [self.tid])
        self.assertEqual(self.thread_ids("archived"), [])


class PlainActions(Harness):
    GMAIL = False

    def setUp(self):
        super().setUp()
        self.srv.deliver(fixture("plain.eml"))
        self.sync()
        self.tid = self.only_thread()

    def test_a_move_fetches_one_message(self):
        for n in range(5):
            self.srv.deliver(fixture("newsletter.eml"), box="Trash")
        before = self.srv.bodies_served
        self.mb.apply(OWNER, self.tid, "trash")
        self.assertEqual(self.srv.bodies_served - before, 1)

    def test_archive_moves_and_store_follows(self):
        s = self.mb.apply(OWNER, self.tid, "archive")
        self.assertEqual(len(self.srv.boxes["INBOX"].msgs), 0)
        self.assertEqual(len(self.srv.boxes["Archive"].msgs), 1)
        self.assertEqual(s.labels, [])
        # The store knows the new place, so the next tap works at once.
        self.mb.apply(OWNER, self.tid, "star")
        self.assertIn("\\Flagged", self.srv.boxes["Archive"].msgs[0].flags)

    def test_spam_folder_made_on_first_use(self):
        s = self.mb.apply(OWNER, self.tid, "move", KEVIN_SPAM_LABEL)
        self.assertEqual(len(self.srv.boxes["Kevin/Spam"].msgs), 1)
        self.assertEqual(s.labels, [KEVIN_SPAM_LABEL])
        s = self.mb.apply(OWNER, self.tid, "move", "inbox")
        self.assertEqual(len(self.srv.boxes["INBOX"].msgs), 1)
        self.assertEqual(s.labels, ["inbox"])


class Sending(Harness):
    def setUp(self):
        super().setUp()
        self.srv.deliver(fixture("plain.eml"))
        self.sync()
        self.tid = self.only_thread()
        self.parent = self.store.thread(OWNER, self.tid).messages[0]

    def out(self, **kw):
        base = dict(account_id=self.acc.id, to=[Address("dana@example.com", "Dana")],
                    subject="Re: Cabin", body_text="Chili it is.")
        base.update(kw)
        return Outgoing(**base)

    def test_reply_threads_and_bcc_stays_hidden(self):
        mid, tid = self.mb.send(OWNER, self.out(in_reply_to=self.parent.id,
                                                bcc=[Address("me@example.com")]))
        [(raw, rcpts)] = self.prov.outbox
        m = email.message_from_bytes(raw, policy=email.policy.default)
        self.assertEqual(m["In-Reply-To"], "<cabin-6@example.com>")
        self.assertEqual(m["References"],
                         "<cabin-1@example.com> <cabin-5@example.com> <cabin-6@example.com>")
        self.assertIsNone(m["Bcc"])
        self.assertEqual(rcpts, ["dana@example.com", "me@example.com"])
        self.assertEqual(tid, self.tid)
        self.assertTrue(mid.startswith("m_"))
        self.assertEqual(self.srv.boxes["[Gmail]/Sent Mail"].msgs, [])   # Gmail files it

    def test_header_injection_is_impossible(self):
        self.mb.send(OWNER, self.out(subject="Hi\r\nBcc: evil@example.net"))
        raw, rcpts = self.prov.outbox[0]
        self.assertNotIn(b"\r\nBcc:", raw)
        self.assertEqual(rcpts, ["dana@example.com"])
        with self.assertRaises(ValueError):
            self.mb.send(OWNER, self.out(to=[Address("a@example.com\r\nBcc: x@y")]))

    def test_only_a_fault_before_the_send_says_not_sent(self):
        def breaks(*args):
            raise RuntimeError("broken")
        cases = ((self.store, "password", False), (self.prov, "send", True),
                 (self.store, "thread_id_for", True))
        for part, step, can_be_out in cases:
            with self.subTest(step=step), mock.patch.object(part, step, breaks):
                with self.assertRaises(Exception) as caught:
                    self.mb.send(OWNER, self.out())
                self.assertEqual(isinstance(caught.exception, MaybeSent), can_be_out)

    def test_drafts_save_replace_delete_and_send(self):
        d1 = self.mb.save_draft(OWNER, self.out())
        self.assertTrue(self.mb.owns_draft(OWNER, d1))
        self.assertFalse(self.mb.owns_draft("u_someone_else", d1))
        self.assertFalse(self.mb.owns_draft(OWNER, self.parent.id))
        box = self.srv.boxes["[Gmail]/Drafts"]
        self.assertEqual(len(box.msgs), 1)
        self.assertIn("drafts", self.store.message(OWNER, d1).labels)
        d2 = self.mb.save_draft(OWNER, self.out(body_text="Chili and cornbread."), d1)
        self.assertNotEqual(d1, d2)
        self.assertEqual(len(box.msgs), 1)
        self.assertIn(b"cornbread", box.msgs[0].data)
        self.mb.send(OWNER, self.out(draft_id=d2))
        self.assertEqual(len(box.msgs), 0)
        with self.assertRaises(NotFound):
            self.mb.delete_draft(OWNER, self.parent.id)        # not a draft

    def test_forward_brings_attachments(self):
        self.store.attachment = lambda o, m, a: ("trip.pdf", "application/pdf", b"%PDF")
        self.parent.attachments = [__import__("kevinmail.models", fromlist=["Attachment"]).Attachment(
            "a3", "trip.pdf", "application/pdf", 4)]
        self.mb.send(OWNER, self.out(forward_of=self.parent.id))
        m = email.message_from_bytes(self.prov.outbox[0][0], policy=email.policy.default)
        [att] = list(m.iter_attachments())
        self.assertEqual(att.get_filename(), "trip.pdf")
        self.assertEqual(att.get_content(), b"%PDF")

    def test_a_saved_forward_keeps_its_attachments_when_saved_again_and_sent(self):
        """The app goes on with a saved forward by forwarding the draft itself."""
        def attachment(owner_id, message_id, attachment_id):
            self.store.message(owner_id, message_id)
            return "trip.pdf", "application/pdf", b"%PDF"

        self.store.attachment = attachment
        self.parent.attachments = [__import__("kevinmail.models", fromlist=["Attachment"]).Attachment(
            "a3", "trip.pdf", "application/pdf", 4)]
        first_draft = self.mb.save_draft(OWNER, self.out(forward_of=self.parent.id))
        second_draft = self.mb.save_draft(OWNER, self.out(forward_of=first_draft), first_draft)
        self.mb.send(OWNER, self.out(forward_of=second_draft, draft_id=second_draft))
        sent = email.message_from_bytes(self.prov.outbox[0][0], policy=email.policy.default)
        [attached] = list(sent.iter_attachments())
        self.assertEqual(attached.get_filename(), "trip.pdf")
        self.assertEqual(len(self.srv.boxes["[Gmail]/Drafts"].msgs), 0)

    def test_test_login(self):
        self.mb.test_login(self.acc, "app-password")
        with self.assertRaises(LoginFailed):
            self.mb.test_login(self.acc, "wrong")


class PlainSending(Harness):
    GMAIL = False

    def test_sent_copy_is_filed(self):
        mid, tid = self.mb.send(OWNER, Outgoing(self.acc.id, [Address("dana@example.com")],
                                                "Hello", "Hi Dana"))
        self.assertEqual(len(self.srv.boxes["Sent"].msgs), 1)
        self.assertIn("sent", self.store.message(OWNER, mid).labels)


class Compose(unittest.TestCase):
    def test_uploads_need_a_reader(self):
        store = FakeStore()
        acc = fake_account()
        out = Outgoing(acc.id, [Address("a@example.com")], "s", "b", uploads=["u1"])
        with self.assertRaises(Exception):
            compose.build(acc, OWNER, out, store)
        c = compose.build(acc, OWNER, out, store,
                          uploads=lambda o, u: ("notes.txt", "text/plain", b"hello"))
        m = email.message_from_bytes(c.rfc822, policy=email.policy.default)
        self.assertEqual([a.get_filename() for a in m.iter_attachments()], ["notes.txt"])
        self.assertTrue(c.message_id_header.endswith("@example.com>"))


if __name__ == "__main__":
    unittest.main()
