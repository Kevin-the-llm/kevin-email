#!/usr/bin/env python3
"""SqliteStore: the Store contract, owner scoping, sealing at rest, views,
threads, search and snapshots.

Run: python3 -m unittest discover -s server/tests
"""
import dataclasses as dc
import datetime as dt
import email
import email.message
import email.policy
import email.utils
import inspect
import os
import sqlite3
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from kevinmail import interfaces  # noqa: E402
from kevinmail.fakes import fake_account  # noqa: E402
from kevinmail.models import (  # noqa: E402
    Address, Attachment, Folder, FollowUp, KevinMark, Message, Priority, RawMessage, Settings,
    Signal, SyncState, Triage, Verdict,
)
from kevinmail.store import BadCursor, Keyring, SqliteStore, StoreKeyError, snippet  # noqa: E402
from kevinmail.store.snapshot import snapshot_file  # noqa: E402
from kevinmail.sync import parser  # noqa: E402

MAIL = os.path.join(ROOT, "..", "shared", "fixtures", "mail")
KEY = bytes(range(32))
ALEX, SAM = "u_alex", "u_sam"


def parse(raw: bytes, store, account_id, folder="INBOX", uid=1, gmail_thread=None,
          labels=(), mid=None):
    """A tiny stand-in for the parser, enough to feed the store."""
    m = email.message_from_bytes(raw, policy=email.policy.default)
    rawmsg = RawMessage(account_id, folder, uid, raw, gmail_thread_id=gmail_thread,
                        gmail_labels=tuple(labels))
    refs = (m["References"] or "").split()
    irt = m["In-Reply-To"]
    tid = store.thread_id_for(account_id, rawmsg, irt, refs)
    body = m.get_body(("plain", "html"))
    atts = []
    for i, part in enumerate(m.iter_attachments()):
        atts.append(Attachment("att%d" % i, part.get_filename() or "", part.get_content_type(),
                               len(part.get_payload(decode=True) or b"")))
    frm = m["From"].addresses[0]
    msg = Message(
        id=mid or "m_%s_%d" % (account_id, uid), thread_id=tid, account_id=account_id,
        message_id_header=m["Message-ID"] or "",
        from_=Address(frm.addr_spec, frm.display_name),
        to=[Address(a.addr_spec, a.display_name) for a in (m["To"].addresses if m["To"] else [])],
        cc=[], date=email.utils.parsedate_to_datetime(m["Date"]),
        subject=m["Subject"] or "", body_text=body.get_content() if body else "",
        in_reply_to=irt, references=refs, attachments=atts, labels=list(labels))
    return rawmsg, msg


def eml(name):
    with open(os.path.join(MAIL, name), "rb") as f:
        return f.read()


def make(subject, body, msgid, frm="dana@example.com", date="Sat, 05 Dec 2026 09:00:00 +0000",
         irt=None, refs=None, to="alex@example.com", attachment=None):
    lines = ["From: %s <%s>" % (frm.split("@")[0].title(), frm), "To: %s" % to, "Subject: %s" % subject,
             "Date: %s" % date, "Message-ID: <%s>" % msgid]
    if irt:
        lines.append("In-Reply-To: <%s>" % irt)
    if refs:
        lines.append("References: " + " ".join("<%s>" % r for r in refs))
    if attachment:
        b = "BOUNDARY"
        lines += ["MIME-Version: 1.0", 'Content-Type: multipart/mixed; boundary="%s"' % b, "",
                  "--" + b, "Content-Type: text/plain; charset=utf-8", "", body,
                  "--" + b, "Content-Type: application/pdf",
                  'Content-Disposition: attachment; filename="%s"' % attachment[0],
                  "Content-Transfer-Encoding: base64", "",
                  __import__("base64").b64encode(attachment[1]).decode(), "--" + b + "--", ""]
    else:
        lines += ["Content-Type: text/plain; charset=utf-8", "", body, ""]
    return "\r\n".join(lines).encode()


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "kevinmail.db")
        self.store = SqliteStore(self.path, Keyring(KEY))
        self.store.add_account(fake_account(ALEX, "a_j"), "alex-app-password-123")
        self.store.add_account(fake_account(SAM, "a_s"), "sam-app-password-456")
        self.store.save_folders("a_j", [
            Folder("INBOX", "a_j", "Inbox", "inbox"),
            Folder("[Gmail]/Sent Mail", "a_j", "Sent", "sent"),
            Folder("[Gmail]/Trash", "a_j", "Trash", "trash"),
            Folder("Kevin/Spam", "a_j", "Kevin/Spam", "kevin_spam"),
            Folder("Cabin", "a_j", "Cabin", "label")])
        self.uid = 0

    def tearDown(self):
        self.store.close()
        self.dir.cleanup()

    def add(self, raw, account="a_j", **kw):
        self.uid += 1
        rawmsg, msg = parse(raw, self.store, account, uid=kw.pop("uid", self.uid), **kw)
        self.store.upsert_message(rawmsg, msg)
        return msg


class QuickActionTest(Base):
    def button(self):
        return self.store.threads(ALEX, "inbox").items[0].quick_action

    def test_checked_mail_has_its_button_and_phishing_has_none(self):
        shipped = self.add(make("Shipped", "UPS 1Z5R89390357567127", "ship@x"), labels=["inbox"])
        self.assertIsNone(self.button())         # not checked yet
        self.store.set_mark(shipped.id, KevinMark(Verdict.OK))
        self.assertEqual(self.button().kind, "track_package")
        self.store.set_mark(shipped.id, KevinMark(Verdict.PHISHING))
        self.assertIsNone(self.button())

    def test_a_low_phishing_level_gives_suspect_mail_no_button(self):
        shipped = self.add(make("Shipped", "UPS 1Z5R89390357567127", "ship@x"), labels=["inbox"])
        held = [Signal.INJECTION_SUSPECTED]
        found_by_rules = [Signal.LOOKALIKE_DOMAIN, Signal.LINK_MISMATCH]
        for signals in (held, found_by_rules):
            with self.subTest(signals=signals):
                self.store.set_mark(shipped.id, KevinMark(Verdict.NONE, "", signals))
                self.assertIsNone(self.button())
        self.store.set_mark(shipped.id, KevinMark(Verdict.NONE))
        self.assertEqual(self.button().kind, "track_package")


class MemoryQueueTest(Base):
    def test_the_newest_change_counts_and_survives_a_restart(self):
        self.store.queue_for_memory(ALEX, "m1", "new")
        self.store.queue_for_memory(SAM, "m2", "new")
        self.store.queue_for_memory(ALEX, "m1", "deleted")
        self.store.close()
        self.store = SqliteStore(self.path, Keyring(KEY))
        self.assertEqual(self.store.memory_queue(), [(SAM, "m2", "new"), (ALEX, "m1", "deleted")])
        self.store.leave_memory_queue("m1", "new")
        self.store.leave_memory_queue("m2", "new")
        self.assertEqual(self.store.memory_queue(), [(ALEX, "m1", "deleted")])


class UnansweredTest(Base):
    FROM = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)
    UNTIL = dt.datetime(2026, 12, 10, tzinfo=dt.timezone.utc)

    def send(self, msgid, day, labels=("\\Sent",), **fields):
        raw = make("dinner", "Can you take Saturday?", msgid, frm="alex@example.com",
                   to="dana@example.com", date="%02d Dec 2026 09:00:00 +0000" % day, **fields)
        return self.add(raw, labels=list(labels))

    def unanswered(self, owner_id=ALEX):
        return [m.id for m in self.store.unanswered(owner_id, self.FROM, self.UNTIL)]

    def test_sent_mail_that_is_still_the_last_word(self):
        waiting = self.send("q1@example.com", 5)
        self.send("q2@example.com", 6)
        self.add(make("Re: dinner", "Yes", "a2@example.com", irt="q2@example.com",
                      date="07 Dec 2026 09:00:00 +0000"), labels=["\\Inbox"])
        self.send("late@example.com", 20)
        self.add(make("hello", "From Dana", "in@example.com"), labels=["\\Inbox"])
        self.assertEqual(self.unanswered(), [waiting.id])
        self.assertEqual(self.unanswered(SAM), [])

    def test_a_draft_or_a_deleted_reply_is_no_answer(self):
        waiting = self.send("q1@example.com", 5)
        self.send("d1@example.com", 6, labels=["\\Draft"], irt="q1@example.com")
        self.add(make("Re: dinner", "Yes", "a1@example.com", irt="q1@example.com",
                      date="07 Dec 2026 09:00:00 +0000"), labels=["\\Trash"])
        self.assertEqual(self.unanswered(), [waiting.id])

    def test_a_reply_in_a_trash_or_spam_folder_has_no_label_to_tell(self):
        waiting = self.send("q1@example.com", 5)
        for number, folder in enumerate(("[Gmail]/Trash", "Kevin/Spam")):
            self.add(make("Re: dinner", "Yes", "a%d@example.com" % number, irt="q1@example.com",
                          date="07 Dec 2026 09:00:00 +0000"), folder=folder)
        self.assertEqual(self.unanswered(), [waiting.id])
        conversation = self.store.conversation(ALEX, waiting.thread_id)
        self.assertEqual([m.id for m in conversation.messages], [waiting.id])
        self.assertEqual(len(self.store.thread(ALEX, waiting.thread_id).messages), 3)
        with self.assertRaises(interfaces.NotFound):
            self.store.conversation(SAM, waiting.thread_id)

    def test_follow_ups_are_sealed_scoped_and_go_with_the_message(self):
        sent = self.send("q1@example.com", 5)
        wanted = FollowUp(True, "You asked Dana", "Did you decide on Saturday?")
        self.store.save_follow_up(ALEX, sent.id, wanted)
        self.assertEqual(self.store.follow_up(ALEX, sent.id), wanted)
        self.assertIsNone(self.store.follow_up(SAM, sent.id))
        for name in ("save_follow_up", "dismiss_follow_up"):
            args = (wanted,) if name == "save_follow_up" else ()
            with self.subTest(name=name), self.assertRaises(interfaces.NotFound):
                getattr(self.store, name)(SAM, sent.id, *args)
        stored = self.store._row("SELECT data FROM follow_ups")["data"]
        self.assertNotIn(b"Saturday", stored)
        self.store.dismiss_follow_up(ALEX, sent.id)
        self.assertTrue(self.store.follow_up(ALEX, sent.id).is_dismissed)
        self.store.remove_message("a_j", sent.id)
        self.assertIsNone(self.store._row("SELECT 1 FROM follow_ups"))


class CalendarQueueTest(Base):
    def test_waiting_mail_survives_a_restart(self):
        self.store.queue_for_calendar(ALEX, "m1")
        self.store.queue_for_calendar(SAM, "m2")
        self.store.queue_for_calendar(ALEX, "m1")
        self.store.close()
        self.store = SqliteStore(self.path, Keyring(KEY))
        self.assertEqual(self.store.calendar_queue(), [(SAM, "m2"), (ALEX, "m1")])
        self.store.leave_calendar_queue("m2")
        self.assertEqual(self.store.calendar_queue(), [(ALEX, "m1")])


class SendsTest(Base):
    def test_a_key_is_started_once_for_each_person(self):
        self.assertIsNone(self.store.start_send(ALEX, "k1"))
        self.assertEqual(self.store.start_send(ALEX, "k1")["state"], "started")
        self.assertIsNone(self.store.start_send(SAM, "k1"))
        self.store.finish_send(ALEX, "k1", "m1", "t1")
        self.assertEqual(self.store.start_send(ALEX, "k1"),
                         {"state": "sent", "message_id": "m1", "thread_id": "t1"})

    def test_a_forgotten_send_can_start_again(self):
        self.store.start_send(ALEX, "k1")
        self.store.forget_send(ALEX, "k1")
        self.assertIsNone(self.store.start_send(ALEX, "k1"))


class ContractTest(Base):
    def test_has_every_store_method_with_the_same_names(self):
        for name, fn in vars(interfaces.Store).items():
            if not inspect.isfunction(fn) or name.startswith("_"):
                continue
            with self.subTest(method=name):
                mine = getattr(SqliteStore, name)
                want = list(inspect.signature(fn).parameters)
                got = list(inspect.signature(mine).parameters)
                self.assertEqual(got, want)


class AccountsTest(Base):
    def test_scoped_by_owner(self):
        self.assertEqual([a.id for a in self.store.accounts(ALEX)], ["a_j"])
        self.assertEqual(len(self.store.all_accounts()), 2)
        with self.assertRaises(interfaces.NotFound):
            self.store.account(SAM, "a_j")
        with self.assertRaises(interfaces.NotFound):
            self.store.remove_account(SAM, "a_j")
        with self.assertRaises(interfaces.NotFound):
            self.store.folders(SAM, "a_j")

    def test_password_and_update(self):
        self.assertEqual(self.store.password("a_j"), "alex-app-password-123")
        a = self.store.account(ALEX, "a_j")
        a.last_sync = dt.datetime(2026, 12, 5, tzinfo=dt.timezone.utc)
        a.provider_tls_group = "X25519MLKEM768"
        self.store.update_account(a)
        self.assertEqual(self.store.account(ALEX, "a_j").provider_tls_group, "X25519MLKEM768")
        a.owner_id = SAM
        with self.assertRaises(ValueError):
            self.store.update_account(a)
        self.store.set_password(ALEX, "a_j", "new-pass")
        self.assertEqual(self.store.password("a_j"), "new-pass")

    def test_folders_and_sync_state(self):
        self.assertEqual([f.name for f in self.store.folders(ALEX, "a_j")][:2], ["Inbox", "Sent"])
        self.assertIsNone(self.store.sync_state("a_j", "INBOX"))
        self.store.save_sync_state(SyncState("a_j", "INBOX", 7, 42))
        self.assertEqual(self.store.sync_state("a_j", "INBOX").last_uid, 42)

    def test_remove_account_removes_mail(self):
        self.add(eml("plain.eml"))
        self.store.remove_account(ALEX, "a_j")
        self.assertEqual(self.store.threads(ALEX, "all").items, [])
        self.assertEqual(self.store.search(ALEX, "chili", {}).items, [])
        db = sqlite3.connect(self.path)
        n = db.execute("SELECT count(*) FROM messages").fetchone()[0]
        db.close()
        self.assertEqual(n, 0)


class AtRestTest(Base):
    def test_no_mail_words_or_secrets_in_the_file(self):
        self.add(eml("plain.eml"), labels=["Cabin"])
        self.store.set_mark(self.store.search(ALEX, "chili", {}).items[0].id,
                            KevinMark(Verdict.OK, "Looks like Dana as usual"))
        self.store.trust_sender(ALEX, "dana@example.com")
        self.store.set_sender_images(ALEX, "dana@example.com", True)
        self.store.close()
        blob = b""
        for suffix in ("", "-wal"):
            if os.path.exists(self.path + suffix):
                with open(self.path + suffix, "rb") as f:
                    blob += f.read()
        for secret in (b"alex-app-password-123", b"chili", b"Chili", b"firewood", b"Cabin",
                       b"dana@example.com", b"Whitfield", b"cabin-6@example.com",
                       b"imap.gmail.com", b"Dana as usual", b"breakfast"):
            self.assertNotIn(secret, blob, secret)

    def test_sender_images_on_and_off(self):
        self.store.set_sender_images(ALEX, "Dana@Example.com", True)
        self.assertTrue(self.store.sender_images_allowed(ALEX, "dana@example.com"))
        self.assertFalse(self.store.sender_images_allowed(SAM, "dana@example.com"))
        # Pictures on is not the same as trusted: the spam check must not see it.
        self.assertFalse(self.store.is_known_sender(ALEX, "dana@example.com"))
        self.store.set_sender_images(ALEX, "dana@example.com", False)
        self.assertFalse(self.store.sender_images_allowed(ALEX, "dana@example.com"))

    def test_wrong_key_refuses_to_open(self):
        self.store.close()
        with self.assertRaises(StoreKeyError):
            SqliteStore(self.path, Keyring(bytes(32)))
        self.store = SqliteStore(self.path, Keyring(KEY))   # reopen: migrations are idempotent
        self.assertEqual(self.store.password("a_s"), "sam-app-password-456")

    def test_ciphertext_moved_to_another_row_does_not_open(self):
        self.add(make("one", "first body", "x1@example.com"))
        self.add(make("two", "second body", "x2@example.com"))
        db = sqlite3.connect(self.path)
        db.execute("UPDATE messages SET body=(SELECT body FROM messages WHERE uid=1) WHERE uid=2")
        db.commit()
        db.close()
        with self.assertRaises(Exception):
            self.store.message(ALEX, "m_a_j_2")

    def test_file_is_owner_only(self):
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)


class ThreadTest(Base):
    def test_gmail_thread_id_wins(self):
        a = self.add(make("hi", "one", "g1@example.com"), gmail_thread="777")
        b = self.add(make("other", "two", "g2@example.com"), gmail_thread="777")
        self.assertEqual(a.thread_id, b.thread_id)
        self.assertEqual(a.thread_id, "t_a_j_777")

    def test_references_and_in_reply_to(self):
        a = self.add(make("Cabin", "plan", "c1@example.com"))
        b = self.add(make("Re: Cabin", "ok", "c2@example.com", irt="c1@example.com"))
        c = self.add(make("Re: Cabin", "sure", "c3@example.com", refs=["c1@example.com"]))
        self.assertEqual({a.thread_id, b.thread_id, c.thread_id}, {a.thread_id})
        t = self.store.thread(ALEX, a.thread_id)
        self.assertEqual([m.body_text.strip() for m in t.messages], ["plan", "ok", "sure"])

    def test_reply_before_parent(self):
        child = self.add(make("Re: x", "child", "k2@example.com", irt="k1@example.com"))
        parent = self.add(make("x", "parent", "k1@example.com"))
        self.assertEqual(child.thread_id, parent.thread_id)

    def test_threads_never_cross_accounts(self):
        a = self.add(make("hi", "one", "same@example.com"), gmail_thread="1")
        b = self.add(make("hi", "one", "same@example.com"), account="a_s", gmail_thread="1",
                     mid="m_s_1")
        self.assertNotEqual(a.thread_id, b.thread_id)
        with self.assertRaises(interfaces.NotFound):
            self.store.thread(SAM, a.thread_id)
        with self.assertRaises(interfaces.NotFound):
            self.store.message(SAM, a.id)
        with self.assertRaises(interfaces.NotFound):
            self.store.locate(SAM, a.id)

    def test_message_id_of_another_account_is_refused(self):
        a = self.add(make("hi", "one", "z@example.com"))
        rawmsg, msg = parse(make("hi", "two", "z2@example.com"), self.store, "a_s", mid=a.id)
        with self.assertRaises(ValueError):
            self.store.upsert_message(rawmsg, msg)

    def test_locate_and_move(self):
        m = self.add(make("hi", "one", "l@example.com"))
        acct, folder, uid = self.store.locate(ALEX, m.id)
        self.assertEqual((acct.id, folder, uid), ("a_j", "INBOX", 1))
        rawmsg, msg = parse(make("hi", "one", "l@example.com"), self.store, "a_j",
                            folder="[Gmail]/Trash", uid=9, mid=m.id)
        self.assertFalse(self.store.upsert_message(rawmsg, msg))
        self.assertEqual(self.store.locate(ALEX, m.id)[1:], ("[Gmail]/Trash", 9))
        self.assertEqual(self.store.threads(ALEX, "all").items, [])

    def test_messages_at_and_remove_message(self):
        first = self.add(make("hi", "one", "e1@example.com"))
        second = self.add(make("hi", "two", "e2@example.com"))
        self.add(make("hi", "sam", "e3@example.com"), account="a_s")
        self.assertEqual(self.store.messages_at("a_j", "INBOX"), {1: first.id, 2: second.id})
        self.assertEqual(self.store.messages_at("a_j", "Cabin"), {})
        self.store.remove_message("a_j", first.id)
        self.assertEqual(self.store.messages_at("a_j", "INBOX"), {2: second.id})
        with self.assertRaises(interfaces.NotFound):
            self.store.message(ALEX, first.id)
        with self.assertRaises(interfaces.NotFound):
            self.store.remove_message("a_j", first.id)

    def test_raw_message(self):
        raw = make("bill", "see pdf", "a@example.com")
        m = self.add(raw)
        self.assertEqual(self.store.raw_message(ALEX, m.id), raw)
        with self.assertRaises(interfaces.NotFound):
            self.store.raw_message(SAM, m.id)

    def test_attachment(self):
        m = self.add(make("bill", "see pdf", "a@example.com", attachment=("bill.pdf", b"%PDF-1")))
        self.assertEqual(self.store.attachment(ALEX, m.id, "att0"),
                         ("bill.pdf", "application/pdf", b"%PDF-1"))
        with self.assertRaises(interfaces.NotFound):
            self.store.attachment(SAM, m.id, "att0")
        with self.assertRaises(interfaces.NotFound):
            self.store.attachment(ALEX, m.id, "nope")
        self.assertTrue(self.store.threads(ALEX, "all").items[0].has_attachment)


class ReviewFixesTest(Base):
    def test_no_from_and_no_date(self):
        rawmsg, msg = parse(make("draft", "half written", "d1@example.com"), self.store, "a_j")
        msg.from_, msg.date = None, None
        self.store.upsert_message(rawmsg, msg)
        s = self.store.threads(ALEX, "all").items[0]
        self.assertEqual((s.subject, s.participants), ("draft", []))
        self.assertEqual(self.store.message(ALEX, msg.id).from_.email, "")
        self.assertEqual([m.id for m in self.store.search(ALEX, "written", {}).items], [msg.id])

    def test_cursor_from_before_background_reading_changed(self):
        for i in range(3):
            self.add(make("m%d" % i, "b", "bg%d@example.com" % i), labels=["\\Inbox"])
        self.store.save_settings(ALEX, Settings(background_reading=False))
        cur = self.store.threads(ALEX, "for_you", limit=1).next_cursor
        self.store.save_settings(ALEX, Settings(background_reading=True))
        with self.assertRaises(BadCursor):
            self.store.threads(ALEX, "for_you", cursor=cur)

    def test_account_removed_during_sync(self):
        rawmsg, msg = parse(make("late", "late", "late@example.com"), self.store, "a_j")
        self.store.remove_account(ALEX, "a_j")
        with self.assertRaises(interfaces.NotFound):
            self.store.upsert_message(rawmsg, msg)
        with self.assertRaises(interfaces.NotFound):
            self.store.save_folders("a_j", [])

    def test_two_replies_before_their_parent_end_in_one_thread(self):
        r1 = self.add(make("Re: p", "one", "r1@example.com", irt="p@example.com"))
        r2 = self.add(make("Re: p", "two", "r2@example.com", irt="p@example.com"))
        self.assertNotEqual(r1.thread_id, r2.thread_id)
        p = self.add(make("p", "parent", "p@example.com"))
        self.assertEqual(len(self.store.threads(ALEX, "all").items), 1)
        self.assertEqual(len(self.store.thread(ALEX, p.thread_id).messages), 3)

    def test_thread_id_must_be_this_accounts(self):
        rawmsg, msg = parse(make("x", "x", "x@example.com"), self.store, "a_j")
        msg.thread_id = "t_a_s_1"
        with self.assertRaises(ValueError):
            self.store.upsert_message(rawmsg, msg)

    def test_message_ids_with_comments_and_lists(self):
        p = self.add(make("p", "parent", "abc@example.com"))
        raw = make("Re: p", "child", "c@example.com").replace(
            b"Message-ID:", b"In-Reply-To: <abc@example.com> (Dana's message of Sat)\r\nMessage-ID:")
        c = self.add(raw)
        self.assertEqual(c.thread_id, p.thread_id)
        raw = make("Re: p", "child2", "c2@example.com").replace(
            b"Message-ID:", b"In-Reply-To: <zzz@example.com> <abc@example.com>\r\nMessage-ID:")
        self.assertEqual(self.add(raw).thread_id, p.thread_id)

    def test_attachments_with_the_same_name(self):
        b = "B"
        raw = "\r\n".join([
            "From: a@example.com", "To: j@example.com", "Subject: scans",
            "Date: Sat, 05 Dec 2026 09:00:00 +0000", "Message-ID: <scans@example.com>",
            "MIME-Version: 1.0", 'Content-Type: multipart/mixed; boundary="%s"' % b, "",
            "--" + b, "Content-Type: text/plain", "", "two scans",
            "--" + b, "Content-Type: application/pdf",
            'Content-Disposition: attachment; filename="scan.pdf"', "", "FIRST",
            "--" + b, "Content-Type: application/pdf",
            'Content-Disposition: attachment; filename="scan.pdf"', "", "SECOND",
            "--" + b + "--", ""]).encode()
        m = self.add(raw)
        self.assertEqual(self.store.attachment(ALEX, m.id, "att1")[2].strip(), b"SECOND")
        self.assertEqual(self.store.attachment(ALEX, m.id, "att0")[2].strip(), b"FIRST")
        rawmsg, msg = parse(raw, self.store, "a_j", uid=99, mid="m_parts")
        msg.attachments = [dc.replace(a, id="part-%d" % i)
                           for a, i in zip(msg.attachments, (3, 2))]
        self.store.upsert_message(rawmsg, msg)
        self.assertEqual(self.store.attachment(ALEX, "m_parts", "part-3")[2].strip(), b"SECOND")
        with self.assertRaises(interfaces.NotFound):
            self.store.attachment(ALEX, "m_parts", "part-0")    # multipart, not a file

    def test_attached_eml_by_part_id(self):
        b = "B"
        raw = "\r\n".join([
            "From: a@example.com", "To: j@example.com", "Subject: fwd",
            "Date: Sat, 05 Dec 2026 09:00:00 +0000", "Message-ID: <fwd@example.com>",
            "MIME-Version: 1.0", 'Content-Type: multipart/mixed; boundary="%s"' % b, "",
            "--" + b, "Content-Type: text/plain", "", "see attached",
            "--" + b, "Content-Type: message/rfc822",
            'Content-Disposition: attachment; filename="orig.eml"', "",
            "From: x@example.com", "Subject: inner", "", "inner body",
            "--" + b + "--", ""]).encode()
        rawmsg, msg = parse(raw, self.store, "a_j", mid="m_fwd")
        msg.attachments = [Attachment("part-2", "orig.eml", "message/rfc822", 10)]
        self.store.upsert_message(rawmsg, msg)
        name, ctype, data = self.store.attachment(ALEX, "m_fwd", "part-2")
        self.assertEqual(name, "orig.eml")
        self.assertIn(b"Subject: inner", data)
        self.assertIn(b"inner body", data)

    def test_japanese_search(self):
        m = self.add(make("=?utf-8?b?6KuL5rGC5pu444KS6YCB5LuY44GX44G+44GZ?=", "body",
                          "jp@example.com"))
        self.assertEqual(m.subject, "請求書を送付します")
        self.assertEqual([x.id for x in self.store.search(ALEX, "請求書", {}).items], [m.id])
        self.assertEqual(self.store.search(ALEX, "請書", {}).items, [])
        text, ranges = snippet(m.subject, "請求書")
        self.assertEqual([text[a:b] for a, b in ranges], ["請求書"])


class ViewsTest(Base):
    def day(self, d):
        return "%s, %02d Dec 2026 09:00:00 +0000" % (("Tue", "Wed", "Thu", "Fri", "Sat")[d % 5], d)

    def test_views(self):
        inbox = self.add(make("in", "a", "v1@example.com", date=self.day(1)), labels=["\\Inbox"])
        sent = self.add(make("out", "b", "v2@example.com", date=self.day(2),
                             frm="alex@example.com", to="pat@example.com"),
                        folder="[Gmail]/Sent Mail")
        spam = self.add(make("win", "c", "v3@example.com", date=self.day(3)), labels=["Kevin/Spam"])
        label = self.add(make("cabin", "d", "v4@example.com", date=self.day(4)),
                         labels=["\\Inbox", "Cabin"])
        self.store.set_flags("a_j", label.id, starred=True, seen=True)

        def ids(view, **kw):
            return [t.id for t in self.store.threads(ALEX, view, **kw).items]

        self.assertEqual(ids("for_you"), [label.thread_id, inbox.thread_id])
        self.assertEqual(ids("all"), [label.thread_id, sent.thread_id, inbox.thread_id])
        self.assertEqual(ids("unread"), [sent.thread_id, inbox.thread_id])
        self.assertEqual(ids("starred"), [label.thread_id])
        self.assertEqual(ids("sent"), [sent.thread_id])
        self.assertEqual(ids("kevin_spam"), [spam.thread_id])
        self.assertEqual(ids("folder", account_id="a_j", folder_id="Cabin"), [label.thread_id])
        self.assertEqual(ids("folder", folder_id="[Gmail]/Sent Mail"), [sent.thread_id])
        self.assertEqual(ids("drafts"), [])
        self.assertEqual(self.store.threads(SAM, "all").items, [])
        self.assertTrue(self.store.is_known_sender(ALEX, "Pat@example.com"))
        self.assertFalse(self.store.is_known_sender(SAM, "pat@example.com"))
        with self.assertRaises(ValueError):
            self.store.threads(ALEX, "folder")
        with self.assertRaises(ValueError):
            self.store.threads(ALEX, "everything")

        # moving out of spam (labels change) brings it back to the inbox
        self.store.set_flags("a_j", spam.id, labels=["\\Inbox"])
        self.assertIn(spam.thread_id, ids("for_you"))
        self.assertEqual(ids("kevin_spam"), [])

    def test_trash(self):
        self.add(make("lunch", "a", "w1@example.com", date=self.day(1)))
        answer = self.add(make("lunch", "b", "w2@example.com", date=self.day(2),
                               irt="w1@example.com"))
        gone = self.add(make("sale", "c", "w3@example.com", date=self.day(3)), labels=["Cabin"])
        draft = self.add(make("later", "d", "w4@example.com", date=self.day(4)))
        self.store.set_flags("a_j", answer.id, labels=["trash"])
        self.store.set_flags("a_j", gone.id, labels=["trash", "Cabin"])
        self.store.set_flags("a_j", draft.id, labels=["trash", "drafts"])

        def threads(view, **kw):
            return {t.id: t for t in self.store.threads(ALEX, view, **kw).items}

        self.assertEqual(set(threads("trash")), {answer.thread_id, gone.thread_id})
        self.assertEqual(threads("folder", folder_id="Cabin"), {})
        # The list shows a thread without what was deleted from it.
        lunch = threads("all")[answer.thread_id]
        self.assertEqual((lunch.message_count, lunch.snippet, lunch.labels), (1, "a", []))

    def test_sent_and_drafts_say_who_the_mail_goes_to(self):
        self.add(make("dinner", "a", "r1@example.com", date=self.day(1)))
        self.add(make("dinner", "b", "r2@example.com", date=self.day(2), irt="r1@example.com",
                      frm="alex@example.com", to="pat@example.com, kim@example.com"),
                 folder="[Gmail]/Sent Mail")
        draft = self.add(make("later", "c", "r3@example.com", date=self.day(3),
                              frm="alex@example.com", to="lee@example.com"))
        self.store.set_flags("a_j", draft.id, labels=["drafts"])

        def recipients(view):
            [summary] = self.store.threads(ALEX, view).items
            return [person.email for person in summary.recipients]

        self.assertEqual(recipients("sent"), ["pat@example.com", "kim@example.com"])
        self.assertEqual(recipients("drafts"), ["lee@example.com"])
        for summary in self.store.threads(ALEX, "inbox").items:
            self.assertIsNone(summary.recipients)

    def test_sent_mail_with_only_hidden_recipients_keeps_its_sender(self):
        self.add(make("party", "a", "r4@example.com", frm="alex@example.com",
                      to="undisclosed-recipients:;"), folder="[Gmail]/Sent Mail")
        [summary] = self.store.threads(ALEX, "sent").items
        self.assertIsNone(summary.recipients)

    def test_has_mail_from(self):
        first = self.add(make("hello", "b", "h1@example.com", frm="news@shop.example"))
        self.assertFalse(self.store.has_mail_from(ALEX, "news@shop.example", first.id))
        second = self.add(make("again", "b", "h2@example.com", frm="news@shop.example"))
        # Neither is screened yet, so they can't vouch for each other.
        self.assertFalse(self.store.has_mail_from(ALEX, "news@shop.example", second.id))
        self.store.set_mark(first.id, KevinMark(Verdict.OK))
        self.assertTrue(self.store.has_mail_from(ALEX, "News@Shop.example", second.id))
        self.assertFalse(self.store.has_mail_from(SAM, "news@shop.example", second.id))
        self.assertFalse(self.store.has_mail_from(ALEX, "other@shop.example", second.id))
        # Mail marked spam leaves the index, so it no longer counts.
        self.store.set_mark(first.id, KevinMark(Verdict.SPAM))
        self.assertFalse(self.store.has_mail_from(ALEX, "news@shop.example", second.id))

    def test_sync_label_words(self):
        """the parser names system labels with plain words; Gmail syncs All Mail."""
        self.store.save_folders("a_j", [Folder("[Gmail]/All Mail", "a_j", "All", "archive")])
        kw = dict(folder="[Gmail]/All Mail")
        a = self.add(make("a", "x", "w1@example.com", date=self.day(1)), labels=["inbox"], **kw)
        b = self.add(make("b", "x", "w2@example.com", date=self.day(2)), labels=["sent"], **kw)
        c = self.add(make("c", "x", "w3@example.com", date=self.day(3)), labels=["trash"], **kw)
        d = self.add(make("d", "x", "w4@example.com", date=self.day(4)), labels=[], **kw)
        ids = lambda v: [t.id for t in self.store.threads(ALEX, v).items]  # noqa: E731
        self.assertEqual(ids("for_you"), [a.thread_id])
        self.assertEqual(ids("sent"), [b.thread_id])
        self.assertEqual(ids("all"), [d.thread_id, b.thread_id, a.thread_id])
        self.assertNotIn(c.thread_id, ids("all"))
        self.assertEqual(ids("inbox"), [a.thread_id])
        self.assertEqual(ids("archived"), [d.thread_id])

    def test_inbox_and_archived_follow_the_gmail_inbox_label(self):
        """Archiving in Gmail (or here) moves a thread from Inbox to Archived, and back."""
        self.store.save_folders("a_j", [Folder("[Gmail]/All Mail", "a_j", "All", "archive")])
        kw = dict(folder="[Gmail]/All Mail")
        received = self.add(make("hi", "x", "g1@example.com", date=self.day(1)),
                            labels=["inbox"], **kw)
        reply = self.add(make("re: hi", "x", "g2@example.com", date=self.day(2),
                              frm="alex@example.com", to="pat@example.com",
                              irt="g1@example.com", refs=["g1@example.com"]),
                         labels=["sent"], **kw)
        only_mine = self.add(make("note", "x", "g3@example.com", date=self.day(3),
                                  frm="alex@example.com", to="pat@example.com"),
                             labels=["sent"], **kw)
        labelled = self.add(make("cabin", "x", "g4@example.com", date=self.day(4)),
                            labels=["Cabin"], **kw)
        ids = lambda v: [t.id for t in self.store.threads(ALEX, v).items]  # noqa: E731
        self.assertEqual(reply.thread_id, received.thread_id)
        self.assertEqual(ids("inbox"), [received.thread_id])
        self.assertEqual(ids("archived"), [labelled.thread_id])
        self.assertNotIn(only_mine.thread_id, ids("archived"))

        self.store.set_flags("a_j", received.id, labels=[])
        self.assertEqual(ids("inbox"), [])
        self.assertEqual(ids("archived"), [labelled.thread_id, received.thread_id])

        self.store.set_flags("a_j", labelled.id, labels=["inbox", "Cabin"])
        self.assertEqual(ids("inbox"), [labelled.thread_id])
        self.assertEqual(ids("archived"), [received.thread_id])

    def test_for_you_puts_needs_you_first_and_pages(self):
        ms = [self.add(make("m%d" % i, "body", "p%d@example.com" % i, date=self.day(i)),
                       labels=["\\Inbox"]) for i in range(1, 8)]
        self.store.set_triage(ms[0].thread_id, Triage(Priority.NEEDS_YOU, "asks you", "reply"))
        self.store.set_triage(ms[1].thread_id, Triage(Priority.CAN_WAIT))
        want = [ms[0].thread_id] + [m.thread_id for m in reversed(ms[1:])]
        got, cursor = [], None
        while True:
            page = self.store.threads(ALEX, "for_you", cursor=cursor, limit=3)
            got += [t.id for t in page.items]
            cursor = page.next_cursor
            if not cursor:
                break
        self.assertEqual(got, want)
        first = self.store.threads(ALEX, "for_you", limit=1).items[0]
        self.assertEqual(first.triage.why, "asks you")

        self.store.save_settings(ALEX, Settings(background_reading=False))
        plain = [t.id for t in self.store.threads(ALEX, "for_you", limit=50).items]
        self.assertEqual(plain, [m.thread_id for m in reversed(ms)])

        page = self.store.threads(ALEX, "all", limit=2)
        with self.assertRaises(BadCursor):
            self.store.threads(ALEX, "unread", cursor=page.next_cursor)
        with self.assertRaises(BadCursor):
            self.store.threads(ALEX, "all", cursor=page.next_cursor[:-2] + "AA")

    def test_summary_and_marks(self):
        a = self.add(make("Prize", "you won", "s1@example.com", date=self.day(1)))
        b = self.add(make("Re: Prize", "claim now", "s2@example.com", date=self.day(2),
                          irt="s1@example.com"))
        self.store.set_mark(a.id, KevinMark(Verdict.PHISHING, "fake bank",
                                            [Signal.DMARC_FAIL, Signal.LINK_MISMATCH]))
        self.store.set_mark(b.id, KevinMark(Verdict.OK))
        s = self.store.threads(ALEX, "all").items[0]
        self.assertEqual((s.message_count, s.subject, s.snippet), (2, "Re: Prize", "claim now"))
        self.assertEqual(s.kevin.verdict, Verdict.PHISHING)
        self.assertEqual(s.kevin.signals, [Signal.DMARC_FAIL, Signal.LINK_MISMATCH])
        self.assertEqual(self.store.mark(b.id).verdict, Verdict.OK)
        self.assertEqual(self.store.mark("unknown").verdict, Verdict.CHECKING)
        with self.assertRaises(interfaces.NotFound):
            self.store.set_triage("t_nope", Triage(Priority.CAN_WAIT))


class SearchTest(Base):
    def setUp(self):
        super().setUp()
        self.plain = self.add(eml("plain.eml"))
        self.bill = self.add(make("Your invoice", "Invoice 42 is due on Friday. Café open.",
                                  "b1@example.com", frm="billing@shop.example.net",
                                  date="Mon, 30 Nov 2026 10:00:00 +0000",
                                  attachment=("invoice.pdf", b"%PDF")), labels=["Cabin"])
        self.other = self.add(make("chili recipe", "Sam's chili", "o1@example.com"),
                              account="a_s", mid="m_s_1")

    def ids(self, q, owner=ALEX, **filters):
        return [m.id for m in self.store.search(owner, q, filters).items]

    def test_words_prefixes_phrases_accents(self):
        self.assertEqual(self.ids("chili"), [self.plain.id])
        self.assertEqual(self.ids("CHILI"), [self.plain.id])
        self.assertEqual(self.ids("invo"), [self.bill.id])
        self.assertEqual(self.ids("cafe"), [self.bill.id])
        self.assertEqual(self.ids('"saturday dinner"'), [self.plain.id])
        self.assertEqual(self.ids('"dinner saturday"'), [])
        self.assertEqual(self.ids("chili invoice"), [])
        self.assertEqual(self.ids("nothing-here-zzz"), [])
        self.assertEqual(self.ids(""), [])
        self.assertEqual(self.ids("???"), [])

    def test_owner_scoping(self):
        self.assertEqual(self.ids("chili", owner=SAM), [self.other.id])
        self.assertEqual(self.ids("invoice", owner=SAM), [])

    def test_filters(self):
        self.assertEqual(self.ids("", **{"from": "shop.example.net"}), [self.bill.id])
        self.assertEqual(self.ids("", **{"from": "billing@shop.example.net"}), [self.bill.id])
        self.assertEqual(self.ids("", **{"from": "example.net"}), [self.bill.id])
        self.assertEqual(self.ids("", **{"from": "dana"}), [self.plain.id])
        self.assertEqual(self.ids("", has_attachment=True), [self.bill.id])
        self.assertEqual(self.ids("", label="cabin"), [self.bill.id])
        self.assertEqual(self.ids("", after="2026-12-01"), [self.plain.id])
        self.assertEqual(self.ids("", before="2026-12-01"), [self.bill.id])
        self.assertEqual(self.ids("", account="a_s"), [])
        self.assertEqual(self.ids("due", account="a_j", before=dt.date(2026, 12, 1)),
                         [self.bill.id])

    def test_paging(self):
        for i in range(5):
            self.add(make("lamp %d" % i, "lamp", "lamp%d@example.com" % i,
                          date="Tue, 0%d Dec 2026 09:00:00 +0000" % (i + 1)))
        page = self.store.search(ALEX, "lamp", {}, limit=2)
        seen = [m.id for m in page.items]
        while page.next_cursor:
            page = self.store.search(ALEX, "lamp", {}, cursor=page.next_cursor, limit=2)
            seen += [m.id for m in page.items]
        self.assertEqual(len(seen), 5)
        self.assertEqual(len(set(seen)), 5)
        with self.assertRaises(BadCursor):
            self.store.search(ALEX, "other", {}, cursor=self.store.search(
                ALEX, "lamp", {}, limit=2).next_cursor)

    def test_snippet_highlights(self):
        m = self.store.search(ALEX, "chili", {}).items[0]
        text, ranges = snippet(m.body_text, "chili")
        self.assertEqual([text[a:b] for a, b in ranges], ["chili"])
        text, ranges = snippet("x " * 200 + "the Invoice is late", "invo")
        self.assertTrue(text.startswith("…"))
        self.assertEqual([text[a:b] for a, b in ranges], ["Invoice"])


class SnapshotTest(Base):
    def test_snapshot_from_store_and_from_file(self):
        self.add(eml("plain.eml"))
        out = self.store.snapshot(os.path.join(self.dir.name, "backup", "a.db"))
        out2 = snapshot_file(self.path, os.path.join(self.dir.name, "backup", "b.db"))
        for path in (out, out2):
            copy = SqliteStore(path, Keyring(KEY))
            self.assertEqual(copy.search(ALEX, "chili", {}).items[0].subject,
                             "Re: Cabin weekend, who's bringing what")
            copy.close()
        self.assertFalse(os.path.exists(out + ".tmp"))
        self.assertGreater(self.store.stats()["kevinmail_store_bytes"], 0)


class SecurityReviewTest(Base):
    def test_index_keeps_no_positions_and_phrases_still_work(self):
        self.add(make("a", "red green blue", "o1@example.com"))
        self.add(make("b", "blue green red", "o2@example.com"))
        db = sqlite3.connect(":memory:")
        db.execute("ATTACH ? AS s", (self.path,))
        db.execute("CREATE VIRTUAL TABLE temp.v USING fts5vocab(s, fts, 'instance')")
        rows = db.execute("SELECT term, col, offset FROM temp.v").fetchall()
        db.close()
        self.assertTrue(rows)
        self.assertEqual({(c, o) for _, c, o in rows}, {(None, None)})   # no positions
        self.assertEqual(len(self.store.search(ALEX, '"green red"', {}).items), 1)
        self.assertEqual(len(self.store.search(ALEX, "green red", {}).items), 2)

    def test_phrase_paging_skips_non_matches(self):
        for i in range(12):
            body = "alpha beta" if i % 3 == 0 else "beta alpha"
            self.add(make("s%d" % i, body, "ph%d@example.com" % i,
                          date="Tue, %02d Dec 2026 09:00:00 +0000" % (i + 1)))
        page, got = self.store.search(ALEX, '"alpha beta"', {}, limit=2), []
        got += page.items
        while page.next_cursor:
            page = self.store.search(ALEX, '"alpha beta"', {}, cursor=page.next_cursor, limit=2)
            got += page.items
        self.assertEqual(len(got), 4)

    def test_spam_and_phishing_leave_the_index(self):
        m = self.add(make("prize", "claim your prize", "pz@example.com"))
        self.store.set_mark(m.id, KevinMark(Verdict.SPAM))
        self.assertEqual(self.store.search(ALEX, "prize", {}).items, [])
        self.store.set_mark(m.id, KevinMark(Verdict.SAFE))
        self.assertEqual([x.id for x in self.store.search(ALEX, "prize", {}).items], [m.id])
        self.store.set_mark(m.id, KevinMark(Verdict.PHISHING))
        rawmsg, msg = parse(make("prize", "claim your prize", "pz@example.com"), self.store,
                            "a_j", mid=m.id)
        self.store.upsert_message(rawmsg, msg)        # a re-sync keeps it out
        self.assertEqual(self.store.search(ALEX, "prize", {}).items, [])

    def test_same_id_new_content_is_screened_again(self):
        m = self.add(make("bank", "real statement", "bank@example.com"))
        self.store.set_mark(m.id, KevinMark(Verdict.OK))
        rawmsg, msg = parse(make("bank", "real statement", "bank@example.com"), self.store,
                            "a_j", folder="Archive", uid=50, mid=m.id)
        self.assertFalse(self.store.upsert_message(rawmsg, msg))     # a move, same bytes
        self.assertEqual(self.store.mark(m.id).verdict, Verdict.OK)
        rawmsg, msg = parse(make("bank", "click here now", "bank@example.com"), self.store,
                            "a_j", uid=51, mid=m.id)
        self.assertTrue(self.store.upsert_message(rawmsg, msg))      # new bytes: new mail
        self.assertEqual(self.store.mark(m.id).verdict, Verdict.CHECKING)

    def test_rekey(self):
        from kevinmail.store.rekey import rekey
        m = self.add(eml("plain.eml"), labels=["\\Inbox", "Cabin"])
        self.store.set_flags("a_j", m.id, starred=True)
        self.store.set_mark(m.id, KevinMark(Verdict.OK, "fine"))
        self.store.set_triage(m.thread_id, Triage(Priority.NEEDS_YOU, "asks"))
        self.store.trust_sender(ALEX, "dana@example.com")
        self.store.set_sender_images(ALEX, "dana@example.com", True)
        self.store.save_sync_state(SyncState("a_j", "INBOX", 3, 9))
        self.store.save_settings(ALEX, Settings(briefing_time="06:00"))
        follow_up = FollowUp(True, "asked", "Any news?", is_dismissed=True)
        self.store.save_follow_up(ALEX, m.id, follow_up)
        new_key = os.urandom(32)
        out = os.path.join(self.dir.name, "new.db")
        rekey(self.store, out, Keyring(new_key))
        with self.assertRaises(StoreKeyError):
            SqliteStore(out, Keyring(KEY))
        new = SqliteStore(out, Keyring(new_key))
        try:
            self.assertEqual(new.password("a_j"), "alex-app-password-123")
            self.assertEqual(new.sync_state("a_j", "INBOX").last_uid, 9)
            s = new.threads(ALEX, "for_you").items[0]
            self.assertEqual((s.id, s.starred, s.triage.why, s.kevin.reason),
                             (m.thread_id, True, "asks", "fine"))
            self.assertEqual([x.id for x in new.search(ALEX, "chili", {"label": "Cabin"}).items],
                             [m.id])
            self.assertTrue(new.is_known_sender(ALEX, "dana@example.com"))
            self.assertTrue(new.sender_images_allowed(ALEX, "dana@example.com"))
            self.assertEqual(new.settings(ALEX).briefing_time, "06:00")
            self.assertEqual(new.follow_up(ALEX, m.id), follow_up)
        finally:
            new.close()


class OwnerMoveTest(Base):
    NEW_ALEX = "u_alex@example.com"

    def move(self):
        """Run the move as the service does at start, then open the result."""
        from kevinmail.store.owner_move import move_owners
        self.store.close()
        counts = move_owners(self.path, Keyring(KEY), {ALEX: self.NEW_ALEX})
        self.store = SqliteStore(self.path, Keyring(KEY))
        return counts

    def test_mail_under_an_old_id_goes_to_the_new_one(self):
        m = self.add(eml("plain.eml"), labels=["\\Inbox", "Cabin"])
        self.store.trust_sender(ALEX, "dana@example.com")
        self.store.save_settings(ALEX, Settings(briefing_time="06:00"))
        self.store.queue_for_memory(ALEX, m.id, "deleted")
        self.store.queue_for_calendar(ALEX, m.id)
        counts = self.move()
        self.assertEqual((counts["accounts"], counts["messages"]), (2, 1))
        self.assertEqual(self.store.memory_queue(), [(self.NEW_ALEX, m.id, "deleted")])
        self.assertEqual(self.store.calendar_queue(), [(self.NEW_ALEX, m.id)])
        self.assertEqual(self.store.password("a_j"), "alex-app-password-123")
        self.assertEqual(self.store.accounts(ALEX), [])
        self.assertEqual([a.id for a in self.store.accounts(self.NEW_ALEX)], ["a_j"])
        self.assertEqual([a.id for a in self.store.accounts(SAM)], ["a_s"])
        found = self.store.search(self.NEW_ALEX, "chili", {"label": "Cabin"}).items
        self.assertEqual([x.id for x in found], [m.id])
        self.assertEqual(self.store.search(ALEX, "chili", {}).items, [])
        self.assertTrue(self.store.is_known_sender(self.NEW_ALEX, "dana@example.com"))
        self.assertEqual(self.store.settings(self.NEW_ALEX).briefing_time, "06:00")
        self.assertTrue(os.path.exists(self.path + ".before-owner-move"))

    def test_a_moved_store_is_left_alone(self):
        self.move()
        self.assertIsNone(self.move())

    def test_a_new_store_is_left_alone(self):
        from kevinmail.store.owner_move import move_owners
        missing = os.path.join(self.dir.name, "none.db")
        self.assertIsNone(move_owners(missing, Keyring(KEY), {ALEX: self.NEW_ALEX}))
        self.assertFalse(os.path.exists(missing))


class ThreadIdStabilityTest(Base):
    def test_lone_message_keeps_its_thread_after_a_move_and_a_rekey(self):
        from kevinmail.store.rekey import rekey
        raw = make("alone", "no parent", "alone@example.com")
        m = self.add(raw)
        self.store.set_triage(m.thread_id, Triage(Priority.NEEDS_YOU, "asks"))
        new_key = os.urandom(32)
        out = os.path.join(self.dir.name, "rekeyed.db")
        rekey(self.store, out, Keyring(new_key))
        new = SqliteStore(out, Keyring(new_key))
        try:
            rawmsg, msg = parse(raw, new, "a_j", folder="[Gmail]/Trash", uid=77, mid=m.id)
            self.assertEqual(msg.thread_id, m.thread_id)
            new.upsert_message(rawmsg, msg)
            self.assertEqual(new.thread(ALEX, m.thread_id).messages[0].id, m.id)
            self.assertEqual(new._triage(m.thread_id).why, "asks")
        finally:
            new.close()

    def test_message_without_message_id_keeps_its_thread_when_moved(self):
        raw = b"From: a@example.com\r\nSubject: x\r\nDate: Sat, 05 Dec 2026 09:00:00 +0000\r\n\r\nhi\r\n"
        m = self.add(raw)
        rawmsg, msg = parse(raw, self.store, "a_j", folder="Archive", uid=99, mid=m.id)
        self.assertEqual(msg.thread_id, m.thread_id)


class RecleanHtmlTest(Base):
    def html_raw(self):
        mail = email.message.EmailMessage()
        mail["From"] = "Shop <news@shop.example.org>"
        mail["To"] = "jordan@example.com"
        mail["Subject"] = "Sale"
        mail["Date"] = "Mon, 21 Dec 2026 06:00:00 +0000"
        mail["Message-ID"] = "<sale@shop.example.org>"
        mail.set_content("Sale on now")
        mail.add_alternative('<td style="font-size:0"><a href="https://shop.example.org/sale">'
                             '<img src="https://shop.example.org/hero.png"></a></td>', subtype="html")
        return mail.as_bytes()

    def test_stored_html_is_cleaned_again_once(self):
        old = self.add(self.html_raw())
        before = self.store.message(ALEX, old.id)
        self.assertIsNone(before.body_html)          # as an older cleaner left it

        self.assertEqual(self.store.reclean_html(2, parser.clean_html), 1)
        after = self.store.message(ALEX, old.id)
        self.assertIn("hero.png", after.body_html)
        self.assertEqual(after.remote_images, 1)
        # The link around the picture is in the link list too, as fresh mail has it.
        self.assertEqual([link.href for link in after.links], ["https://shop.example.org/sale"])
        self.assertEqual(after.body_text, before.body_text)
        # Done for this version: a second start changes nothing.
        self.assertEqual(self.store.reclean_html(2, parser.clean_html), 0)

    def test_plain_text_mail_is_left_alone(self):
        message = self.add(b"From: a@example.com\r\nTo: b@example.com\r\nSubject: Hi\r\n"
                           b"Date: Mon, 21 Dec 2026 06:00:00 +0000\r\n\r\nSee https://x.example.org\r\n")
        before = self.store.message(ALEX, message.id)
        self.assertEqual(self.store.reclean_html(2, parser.clean_html), 0)
        self.assertEqual(self.store.message(ALEX, message.id), before)

    def test_a_message_the_cleaner_fails_on_keeps_its_html(self):
        message = self.add(self.html_raw())

        def broken(rfc822):
            raise ValueError("bad mail")

        self.assertEqual(self.store.reclean_html(2, broken), 0)
        self.assertIsNone(self.store.message(ALEX, message.id).body_html)


class ContactsTest(Base):
    """The people the To field suggests."""

    def send(self, msgid, to, date):
        return self.add(make("Hi", "Hello", msgid, to=to, date=date, frm="alex@example.com"),
                        folder="[Gmail]/Sent Mail")

    def contacts(self, store=None):
        found = (store or self.store).contacts(ALEX, 10)
        return [(contact.name, contact.email) for contact in found]

    def test_people_written_to_come_newest_first(self):
        self.send("1@x", "Dana Whitfield <Dana@example.com>", "Sat, 05 Dec 2026 09:00:00 +0000")
        self.send("2@x", "sam@example.com", "Sun, 06 Dec 2026 09:00:00 +0000")
        self.add(make("Hi", "Hello", "3@x", frm="stranger@example.com"))
        self.assertEqual(self.contacts(),
                         [("", "sam@example.com"), ("Dana Whitfield", "dana@example.com")])
        self.assertEqual(len(self.store.contacts(ALEX, 1)), 1)
        self.assertEqual(self.store.contacts(SAM, 10), [])

    def test_the_newest_name_is_kept_when_older_mail_syncs_later(self):
        self.send("1@x", "Dana Whitfield <dana@example.com>", "Sun, 06 Dec 2026 09:00:00 +0000")
        self.send("2@x", "Dana Old <dana@example.com>", "Sat, 05 Dec 2026 09:00:00 +0000")
        self.send("3@x", "dana@example.com", "Mon, 07 Dec 2026 09:00:00 +0000")
        self.assertEqual(self.contacts(), [("Dana Whitfield", "dana@example.com")])

    def test_a_trusted_sender_is_not_suggested(self):
        self.store.trust_sender(ALEX, "news@example.com")
        self.assertEqual(self.contacts(), [])

    def test_names_are_sealed_and_survive_a_new_key(self):
        self.send("1@x", "Dana Whitfield <dana@example.com>", "Sat, 05 Dec 2026 09:00:00 +0000")
        row = self.store._row("SELECT name FROM contacts")
        self.assertNotIn(b"Whitfield", row["name"])
        from kevinmail.store.rekey import rekey
        out = os.path.join(self.dir.name, "new.db")
        new_keys = Keyring(bytes(32))
        rekey(self.store, out, new_keys)
        new = SqliteStore(out, new_keys)
        self.addCleanup(new.close)
        self.assertEqual(self.contacts(new), [("Dana Whitfield", "dana@example.com")])

    def test_mail_sent_before_there_were_suggestions_is_collected_once(self):
        self.send("1@x", "Dana Whitfield <dana@example.com>", "Sat, 05 Dec 2026 09:00:00 +0000")
        # As an upgraded store: the address is known, its name and date are not.
        self.store.db.execute("UPDATE contacts SET name=NULL, last_sent=0")
        self.assertEqual(self.contacts(), [])
        self.assertEqual(self.store.collect_contacts(), 1)
        self.assertEqual(self.contacts(), [("Dana Whitfield", "dana@example.com")])
        self.assertEqual(self.store.collect_contacts(), 0)


class SettingsTest(Base):
    def test_settings(self):
        self.assertEqual(self.store.settings(ALEX), Settings())
        self.store.save_settings(ALEX, dc.replace(Settings(), briefing_time="07:30"))
        self.assertEqual(self.store.settings(ALEX).briefing_time, "07:30")
        self.assertEqual(self.store.settings(SAM), Settings())


if __name__ == "__main__":
    unittest.main()
