#!/usr/bin/env python3
"""unwanted.py, unsubscribe.py and their calls: blocked senders, and lists the
person left."""
import datetime as dt
import unittest
from unittest import mock

from test_api_helpers import ApiCase, check, message
from test_store_sqlite import ALEX, SAM, Base, make
from test_sync_loop import Harness as LoopHarness
from test_sync_loop import new_mail

from kevinmail import unsubscribe
from kevinmail.interfaces import NotFound, ProviderError
from kevinmail.logos.fetch import FetchError
from kevinmail.models import KEVIN_SPAM_LABEL, KevinMark, RawMessage, Signal, Verdict
from kevinmail.store.crypto import Keyring
from kevinmail.store.rekey import rekey
from kevinmail.store.sqlite_store import SqliteStore
from kevinmail.sync.mailbox import ImapMailbox
from kevinmail.unsubscribe import NoWayOut, Unsubscriber
from kevinmail.unwanted import BLOCKED, UNSUBSCRIBED, UnwantedMail

NOW = dt.datetime(2026, 12, 6, tzinfo=dt.timezone.utc)
PAGE = "https://loaf.example.com/u/1"
LIST_HEADER = "<%s>, <mailto:stop@loaf.example.com>" % PAGE
SIGNED = (b"DKIM-Signature: v=1; a=rsa-sha256; d=example.com;\r\n"
          b" h=From:Subject:List-Unsubscribe:\r\n List-Unsubscribe-Post; b=abc\r\n"
          b"List-Unsubscribe-Post: List-Unsubscribe=One-Click\r\n\r\nhi\r\n")


class TurnAwayTest(LoopHarness):
    """New mail from Sam, through the sync loop and a test mail server."""

    def setUp(self):
        super().setUp()
        self.mailbox = ImapMailbox(self.store, provider_for=lambda kind: self.prov, bus=self.bus)
        self.addCleanup(self.mailbox.close)
        self.loop.turn_away = UnwantedMail(self.store, self.mailbox, self.bus).turn_away
        # The first sync is old mail, which stays where it is.
        self.srv.deliver(new_mail(0).replace(b"sam@", b"dana@"), labels=["\\Sent"])
        self.loop.step()
        self.hooked.clear()
        self.bus.events.clear()

    def deliver(self, raw, **kw):
        self.srv.deliver(raw, **kw)
        self.loop.step()

    def spam(self):
        return self.store.threads("u_alex", "kevin_spam").items

    def test_a_blocked_sender(self):
        self.store.block_sender("u_alex", "SAM@example.com", NOW)
        self.deliver(new_mail(1))
        [thread] = self.spam()
        self.assertEqual((thread.kevin.verdict, thread.kevin.reason), (Verdict.SPAM, BLOCKED))
        self.assertNotIn("\\Inbox", self.srv.main.msgs[1].labels)
        self.assertIn(KEVIN_SPAM_LABEL, self.srv.main.msgs[1].labels)
        self.assertEqual(self.hooked, [])
        self.assertNotIn("thread.new", [event.type for _, event in self.bus.events])

    def test_other_mail_comes_in(self):
        self.store.block_sender("u_alex", "pest@example.com", NOW)
        self.deliver(new_mail(1))
        self.assertEqual(self.spam(), [])
        self.assertEqual(self.hooked, [("u_alex", "Lunch?")])

    def test_only_list_mail_after_unsubscribing(self):
        self.store.set_unsubscribed("u_alex", self.acc.id, "sam@example.com", NOW)
        self.deliver(new_mail(1))
        self.assertEqual(self.spam(), [])
        self.deliver(b"List-Unsubscribe: <https://example.com/u>\r\n" + new_mail(2))
        self.assertEqual([thread.kevin.reason for thread in self.spam()], [UNSUBSCRIBED])

    def test_a_refused_move_keeps_the_mark(self):
        self.store.block_sender("u_alex", "sam@example.com", NOW)
        with mock.patch.object(self.mailbox, "move_message", side_effect=ProviderError("away")):
            self.deliver(new_mail(1))
        verdicts = [self.store.mark(message_id).verdict for message_id in self.store._messages]
        self.assertIn(Verdict.SPAM, verdicts)
        self.assertEqual(self.spam(), [])

    def test_trouble_with_the_store_lets_mail_in(self):
        with mock.patch.object(self.store, "is_blocked", side_effect=RuntimeError("locked")):
            self.deliver(new_mail(1))
        self.assertEqual(self.hooked, [("u_alex", "Lunch?")])

    def test_old_mail_of_a_new_account_stays(self):
        self.store.block_sender("u_alex", "sam@example.com", NOW)
        self.srv.deliver(new_mail(1))
        self.store._sync.clear()                 # as for an account that was just added
        self.loop.step()
        self.assertEqual(self.spam(), [])


class ImapTurnAwayTest(TurnAwayTest):
    """On a plain IMAP server the message moves to a folder."""
    GMAIL = False

    def test_a_blocked_sender(self):
        self.store.block_sender("u_alex", "sam@example.com", NOW)
        self.deliver(new_mail(1))
        [thread] = self.spam()
        self.assertEqual(thread.participants[0].email, "sam@example.com")
        self.assertEqual(self.hooked, [])


class StoreTest(Base):
    def list_mail(self, number, sender="news@loaf.example.com", day=5, header=LIST_HEADER):
        raw = make("Loaf", "Bread", "l%d@x" % number, sender,
                   date="Sat, %02d Dec 2026 09:00:00 +0000" % day)
        return self.add(raw.replace(b"Subject:", b"List-Unsubscribe: %s\r\nSubject:"
                                    % header.encode()))

    def add(self, raw, account="a_j", **kw):
        import email
        from test_store_sqlite import parse
        self.uid += 1
        kw.setdefault("labels", ["inbox"])
        raw_message, parsed = parse(raw, self.store, account, uid=self.uid, **kw)
        parsed.list_unsubscribe = email.message_from_bytes(raw)["List-Unsubscribe"]
        self.store.upsert_message(raw_message, parsed)
        self.store.set_mark(parsed.id, KevinMark(Verdict.OK))
        return parsed

    def listed(self, since=NOW - dt.timedelta(days=90)):
        return [(subscription.sender.email, subscription.recent_count)
                for subscription in self.store.subscriptions(ALEX, since)]

    def test_block_and_unblock(self):
        self.store.block_sender(ALEX, "Pest@Example.com ", NOW)
        self.store.block_sender(ALEX, "other@example.com", NOW + dt.timedelta(hours=1))
        self.assertTrue(self.store.is_blocked(ALEX, "pest@example.COM"))
        self.assertFalse(self.store.is_blocked(SAM, "pest@example.com"))
        self.assertEqual([blocked.address for blocked in self.store.blocked_senders(ALEX)],
                         ["other@example.com", "pest@example.com"])
        self.store.unblock_sender(ALEX, "pest@example.com")
        self.assertFalse(self.store.is_blocked(ALEX, "pest@example.com"))
        self.store.close()
        with open(self.path, "rb") as file:
            self.assertNotIn(b"other@example.com", file.read())
        self.store = SqliteStore(self.path, self.store.keys)

    def test_subscriptions_by_frequency(self):
        self.list_mail(1, day=1)
        self.list_mail(2, "offers@shop.example.com", day=2)
        newest = self.list_mail(3, "News@loaf.example.com", day=3)
        self.add(make("Hi", "Lunch?", "p@x"))
        self.store.set_flags("a_j", newest.id, labels=["trash"])
        self.assertEqual(self.listed(), [("News@loaf.example.com", 2),
                                         ("offers@shop.example.com", 1)])
        self.assertEqual(self.listed(dt.datetime(2026, 12, 3, tzinfo=dt.timezone.utc)),
                         [("News@loaf.example.com", 1)])
        self.assertEqual(self.store.subscriptions(SAM, NOW - dt.timedelta(days=90)), [])

    def test_spam_and_tricks_are_no_subscriptions(self):
        spam = self.list_mail(1)
        trick = self.list_mail(2, "trick@example.com")
        self.store.set_mark(spam.id, KevinMark(Verdict.SPAM))
        self.store.set_mark(trick.id, KevinMark(Verdict.NONE, "", [Signal.INJECTION_SUSPECTED]))
        self.assertEqual(self.listed(), [])
        for sender in ("news@loaf.example.com", "trick@example.com"):
            with self.assertRaises(NotFound):
                self.store.newest_list_mail(ALEX, "a_j", sender)

    def test_the_newest_list_mail(self):
        self.list_mail(1, day=1)
        newest = self.list_mail(2, day=2)
        self.add(make("Receipt", "Paid", "r@x", "news@loaf.example.com",
                      date="Sat, 05 Dec 2026 09:00:00 +0000"))
        found = self.store.newest_list_mail(ALEX, "a_j", "NEWS@loaf.example.com")
        self.assertEqual(found.id, newest.id)
        with self.assertRaises(NotFound):
            self.store.newest_list_mail(SAM, "a_s", "news@loaf.example.com")

    def test_unsubscribed_is_per_account(self):
        self.list_mail(1)
        self.store.set_unsubscribed(ALEX, "a_j", "news@loaf.example.com", NOW)
        [subscription] = self.store.subscriptions(ALEX, NOW - dt.timedelta(days=90))
        self.assertEqual(subscription.unsubscribed_at, NOW)
        self.assertFalse(self.store.is_unsubscribed(ALEX, "a_s", "news@loaf.example.com"))
        self.store.remove_account(ALEX, "a_j")
        self.assertFalse(self.store.is_unsubscribed(ALEX, "a_j", "news@loaf.example.com"))

    def test_mail_from_before_the_store_noted_lists(self):
        self.list_mail(1)
        self.store.db.execute("UPDATE messages SET is_list_mail=NULL")
        self.assertEqual(self.listed(), [])
        self.assertEqual(self.store.note_list_mail(NOW - dt.timedelta(days=90)), 1)
        self.assertEqual(self.listed(), [("news@loaf.example.com", 1)])
        self.assertEqual(self.store.note_list_mail(NOW - dt.timedelta(days=90)), 0)

    def test_one_message_put_away_leaves_its_thread(self):
        first = self.add(make("Trip", "Saturday?", "one@x"))
        second = self.add(make("Re: Trip", "You owe me", "two@x", "pest@example.com",
                               irt="one@x", date="Sun, 06 Dec 2026 09:00:00 +0000"))
        self.assertEqual(first.thread_id, second.thread_id)
        self.store.set_mark(second.id, KevinMark(Verdict.SPAM, BLOCKED))
        self.store.set_flags("a_j", second.id, labels=[KEVIN_SPAM_LABEL])
        [thread] = self.store.threads(ALEX, "inbox").items
        self.assertEqual((thread.subject, thread.message_count, thread.kevin.verdict),
                         ("Trip", 1, Verdict.OK))
        self.store.set_flags("a_j", first.id, labels=[KEVIN_SPAM_LABEL])
        [thread] = self.store.threads(ALEX, "kevin_spam").items
        self.assertEqual((thread.message_count, thread.kevin.verdict), (2, Verdict.SPAM))

    def test_a_new_owner_id_takes_them_along(self):
        self.store.block_sender(ALEX, "pest@example.com", NOW)
        self.store.set_unsubscribed(ALEX, "a_j", "news@loaf.example.com", NOW)
        keys = Keyring(bytes(32))
        path = self.path + ".new"
        rekey(self.store, path, keys, {ALEX: "u_new"})
        moved = SqliteStore(path, keys)
        self.addCleanup(moved.close)
        [blocked] = moved.blocked_senders("u_new")
        self.assertEqual((blocked.address, blocked.blocked_at), ("pest@example.com", NOW))
        self.assertTrue(moved.is_unsubscribed("u_new", "a_j", "news@loaf.example.com"))


class HeaderTest(unittest.TestCase):
    def test_one_click_needs_a_signature_over_both_headers(self):
        self.assertTrue(unsubscribe.offers_one_click(SIGNED))
        self.assertFalse(unsubscribe.offers_one_click(SIGNED.replace(b"One-Click", b"Maybe")))
        self.assertFalse(unsubscribe.offers_one_click(SIGNED.replace(b"DKIM-", b"X-")))
        half_signed = SIGNED.replace(b"List-Unsubscribe:\r\n List-", b"List-")
        self.assertFalse(unsubscribe.offers_one_click(half_signed))

    def test_the_mail_to_send(self):
        mail = unsubscribe.unsubscribe_mail(
            "<https://x.example/u>, <mailto:stop+1@x.example?subject=stop%20a+b&body=I%20quit&cc=me@y.example>",
            "a", "news@x.example")
        self.assertEqual([to.email for to in mail.to], ["stop+1@x.example"])
        self.assertEqual((mail.subject, mail.body_text, mail.cc), ("stop a+b", "unsubscribe", []))

    def test_odd_mail_addresses_are_refused(self):
        for link in ("mailto:a@x.example,b@x.example", "mailto:", "mailto:a%0d%0aBcc:b@x.example",
                     "mailto:nobody", "https://x.example/u"):
            with self.subTest(link=link):
                self.assertIsNone(unsubscribe.unsubscribe_mail("<%s>" % link, "a", "news@x.example"))
        mail = unsubscribe.unsubscribe_mail("<mailto:a@x.example?subject=a%0d%0aBcc:%20b@y.example>", "a",
                                            "news@x.example")
        self.assertEqual(mail.subject, "a Bcc: b@y.example")

    def test_only_an_address_of_the_sender_gets_mail(self):
        cases = [
            ("stop@shop.example", "news@shop.example", True),
            ("stop@lists.shop.example", "news@shop.example", True),
            ("stop@SHOP.example", "news@mail.shop.example", True),
            ("me@gmail.com", "me@gmail.com", True),
            ("boss@gmail.com", "me@gmail.com", False),
            ("boss@work.example", "news@shop.example", False),
            ("boss@bank.co.id", "news@shop.co.id", False),
            ("boss@notshop.example", "news@shop.example", False),
        ]
        for address, sender, is_own in cases:
            with self.subTest(address=address, sender=sender):
                mail = unsubscribe.unsubscribe_mail("<mailto:%s>" % address, "a", sender)
                self.assertEqual(mail is not None, is_own)


class PostTest(unittest.TestCase):
    def post(self, status, page=PAGE + "?a=1"):
        with mock.patch.object(unsubscribe, "PinnedHTTPSConnection") as connection:
            connection.return_value.getresponse.return_value.status = status
            unsubscribe.post_one_click(page, find_address=lambda host: "93.184.215.14")
        return connection

    def test_the_request(self):
        connection = self.post(202)
        self.assertEqual(connection.call_args.args[:2], ("loaf.example.com", "93.184.215.14"))
        request = connection.return_value.request.call_args
        self.assertEqual(request.args, ("POST", "/u/1?a=1"))
        self.assertEqual(request.kwargs["body"], "List-Unsubscribe=One-Click")
        self.assertNotIn("Cookie", request.kwargs["headers"])

    def test_no_yes(self):
        for status in (302, 404, 500):
            with self.subTest(status=status), self.assertRaises(FetchError):
                self.post(status)

    def test_addresses_at_home_are_refused(self):
        for page in ("https://127.0.0.1/u", "https://localhost/u", "http://93.184.215.14/u",
                     "https://93.184.215.14:8443/u", "https://x.example:bad/u"):
            with self.subTest(page=page), self.assertRaises(FetchError):
                unsubscribe.post_one_click(page)


class UnwantedApiTest(ApiCase, unittest.TestCase):
    SENDER = "news@example.com"

    def setUp(self):
        super().setUp()
        self.posted = []
        self.parts.unsubscriber = Unsubscriber(self.store, self.mailbox, post=self.posted.append)
        self.add_list_mail()

    def add_list_mail(self, rfc822=SIGNED, header=LIST_HEADER, **kw):
        mail = message("m_list", "t_list", sender=self.SENDER, list_unsubscribe=header)
        mail.date = dt.datetime.now(dt.timezone.utc)
        for name, value in kw.items():
            setattr(mail, name, value)
        self.store.upsert_message(RawMessage("a_gmail", "INBOX", 9, rfc822), mail)
        self.store.set_mark("m_list", KevinMark(Verdict.OK))

    def ask(self, method, path, body=None, **kw):
        code, answer, _, _ = self.call(method, path, body, **kw)
        check(self, path, method, code, answer)
        return code, answer

    def unsubscribe(self, **kw):
        body = {"account_id": "a_gmail", "email": self.SENDER}
        return self.ask("POST", "/v1/subscriptions/unsubscribe", body, **kw)

    def block(self, email, blocked=True):
        return self.ask("PUT", "/v1/blocked-senders", {"email": email, "blocked": blocked})[0]

    def blocked(self):
        return [sender["email"] for sender in self.ask("GET", "/v1/blocked-senders")[1]["senders"]]

    def test_block_and_unblock(self):
        self.assertEqual(self.block("dana@example.com"), 204)
        self.assertEqual(self.blocked(), ["dana@example.com"])
        _, thread, _, _ = self.call("GET", "/v1/threads/t_cabin")
        self.assertTrue(thread["messages"][0]["sender_blocked"])
        self.assertEqual(self.block("dana@example.com", False), 204)
        self.assertEqual(self.blocked(), [])
        self.assertNotIn("dana@example.com", self.logs.getvalue())

    def test_bad_blocks(self):
        own_address = self.store.accounts("u_alex")[0].email
        for email in (own_address, "nobody"):
            with self.subTest(email=email):
                self.assertEqual(self.block(email), 400)

    def test_one_click(self):
        self.assertEqual(self.unsubscribe(), (200, {"done": True}))
        self.assertEqual((self.posted, self.mailbox.sent), ([PAGE], []))
        [subscription] = self.ask("GET", "/v1/subscriptions")[1]["subscriptions"]
        self.assertIn("unsubscribed_at", subscription)

    def test_by_mail_when_one_click_is_not_signed_or_fails(self):
        self.add_list_mail(rfc822=b"\r\nhi")
        self.assertEqual(self.unsubscribe(), (200, {"done": True}))
        self.assertEqual(self.posted, [])
        self.add_list_mail()
        self.parts.unsubscriber.post = mock.Mock(side_effect=FetchError("status 500"))
        self.assertEqual(self.unsubscribe(), (200, {"done": True}))
        self.assertEqual([sent.to[0].email for sent in self.mailbox.sent],
                         ["stop@loaf.example.com"] * 2)

    def test_the_website_for_a_sender_without_proof(self):
        self.add_list_mail(auth_results="")
        self.assertEqual(self.unsubscribe(), (200, {"done": False, "website": PAGE}))
        self.assertEqual((self.posted, self.mailbox.sent), ([], []))
        [subscription] = self.ask("GET", "/v1/subscriptions")[1]["subscriptions"]
        self.assertNotIn("unsubscribed_at", subscription)

    def test_no_way_out(self):
        self.add_list_mail(auth_results="", header="<mailto:stop@loaf.example.com>")
        self.assertEqual(self.unsubscribe()[0], 422)
        with self.assertRaises(NoWayOut):
            self.parts.unsubscriber.unsubscribe("u_alex", "a_gmail", self.SENDER)

    def test_no_mail_to_somebody_else(self):
        self.add_list_mail(header="<mailto:boss@work.example?subject=I%20quit>")
        self.assertEqual(self.unsubscribe()[0], 422)
        self.assertEqual(self.mailbox.sent, [])

    def test_a_mail_server_that_is_away(self):
        self.add_list_mail(rfc822=b"\r\nhi")
        with mock.patch.object(self.mailbox, "send", side_effect=ProviderError("Away.")):
            self.assertEqual(self.unsubscribe(), (502, {"error": "Away."}))
        self.assertFalse(self.store.is_unsubscribed("u_alex", "a_gmail", self.SENDER))

    def test_someone_else_s_account(self):
        self.assertEqual(self.unsubscribe(token="dana-token")[0], 400)

    def test_not_spam_lets_the_sender_in_again(self):
        self.block(self.SENDER)
        self.store.set_unsubscribed("u_alex", "a_gmail", self.SENDER, NOW)
        self.call("POST", "/v1/messages/m_list/verdict", {"verdict": "not_spam"})
        self.assertEqual(self.blocked(), [])
        self.assertFalse(self.store.is_unsubscribed("u_alex", "a_gmail", self.SENDER))


if __name__ == "__main__":
    unittest.main()
