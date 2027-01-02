#!/usr/bin/env python3
"""outbox.py and its calls: what is sent later, taken back, and tried again."""
import datetime as dt
import email
import email.policy
import unittest
from unittest import mock

from test_api_helpers import ApiCase, check
from test_store_sqlite import ALEX as STORE_ALEX
from test_store_sqlite import SAM, Base
from test_sync_mailbox import OWNER, Harness

from kevinmail.interfaces import LoginFailed, MaybeSent, NotFound, ProviderError, Refused
from kevinmail.models import Address, Outgoing, OutboxMail, OutboxState, RawMessage, Settings
from kevinmail.outbox import SECONDS_BETWEEN_TRIES, Outbox, TooLate
from kevinmail.sync.parser import MailParser

START = dt.datetime(2026, 12, 5, 15, 0, tzinfo=dt.timezone.utc)


class Clock:
    """A clock that only moves when a test moves it."""

    def __init__(self):
        self.now = START

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += dt.timedelta(seconds=seconds)


class OutboxTest(Harness):
    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.outbox = Outbox(self.store, self.mb, self.bus, self.clock)

    def write(self, **changes):
        fields = {"account_id": self.acc.id, "to": [Address("dana@example.com", "Jönes, Dana")],
                  "cc": [Address("sam@example.com")], "bcc": [Address("kim@example.com")],
                  "subject": "Cabin", "body_text": "Dinner is on me. Grüße"}
        fields.update(changes)
        return Outgoing(**fields)

    def state(self, mail):
        return self.store.outbox_mail(OWNER, mail.id).state

    def send_raises(self, error):
        return mock.patch.object(self.prov, "send", side_effect=error)

    def drafts(self):
        return [m for box in self.srv.boxes.values() for m in box.msgs if "\\Draft" in m.flags]

    def test_it_goes_out_after_the_time_to_take_it_back(self):
        self.store.save_settings(OWNER, Settings(undo_send_s=10))
        mail = self.outbox.add(OWNER, self.write())
        self.clock.advance(10)
        self.outbox.send_due()
        self.assertEqual(self.prov.outbox, [])
        self.clock.advance(3)
        self.outbox.send_due()
        [(rfc822, recipients)] = self.prov.outbox
        self.assertEqual(recipients, ["dana@example.com", "sam@example.com", "kim@example.com"])
        sent = email.message_from_bytes(rfc822, policy=email.policy.default)
        self.assertIsNone(sent["Bcc"])
        self.assertNotIn(b"kim@example.com", rfc822)
        self.assertEqual(sent["To"].addresses[0].display_name, "Jönes, Dana")
        self.assertEqual(sent.get_content().strip(), "Dinner is on me. Grüße")
        self.assertEqual(self.state(mail), OutboxState.SENT)
        self.outbox.send_due()
        self.assertEqual(len(self.prov.outbox), 1)

    def test_only_bcc(self):
        mail = self.write(to=[], cc=[])
        self.outbox.add(OWNER, mail)
        self.clock.advance(60)
        self.outbox.send_due()
        self.mb.send(OWNER, mail)
        for rfc822, recipients in self.prov.outbox:
            self.assertEqual(recipients, ["kim@example.com"])
            self.assertNotIn(b"kim@example.com", rfc822)
            self.assertIn(b"To: undisclosed-recipients:;", rfc822)
            stored = MailParser().parse(RawMessage(self.acc.id, "", 0, rfc822), "m", "t")
            self.assertEqual(stored.to, [])

    def test_attachments_stay_whole(self):
        photo = bytes(range(256)) * 40
        self.mb.uploads = lambda owner, upload_id: ("photo.jpg", "image/jpeg", photo)
        self.outbox.add(OWNER, self.write(uploads=["up_1"]))
        self.clock.advance(60)
        self.outbox.send_due()
        sent = email.message_from_bytes(self.prov.outbox[0][0], policy=email.policy.default)
        [attachment] = sent.iter_attachments()
        self.assertEqual((attachment.get_filename(), attachment.get_content()),
                         ("photo.jpg", photo))

    def test_scheduled_mail_waits_for_its_time(self):
        mail = self.outbox.add(OWNER, self.write(), START + dt.timedelta(hours=3))
        self.assertTrue(mail.is_scheduled)
        self.clock.advance(3600)
        self.outbox.send_due()
        self.assertEqual(self.prov.outbox, [])
        self.clock.advance(7200)
        self.outbox.send_due()
        sent = email.message_from_bytes(self.prov.outbox[0][0], policy=email.policy.default)
        self.assertGreater(sent["Date"].datetime, START)

    def test_taken_back_it_is_a_draft_with_its_bcc(self):
        mail = self.outbox.add(OWNER, self.write())
        draft_id, thread_id = self.outbox.cancel(OWNER, mail.id)
        draft = self.store.message(OWNER, draft_id)
        self.assertEqual((draft.thread_id, draft.subject), (thread_id, "Cabin"))
        self.assertEqual([a.email for a in draft.bcc], ["kim@example.com"])
        self.assertEqual(len(self.drafts()), 1)
        self.clock.advance(3600)
        self.outbox.send_due()
        self.assertEqual(self.prov.outbox, [])
        with self.assertRaises(TooLate):
            self.outbox.cancel(OWNER, mail.id)

    def test_taken_back_it_is_never_sent_also_without_drafts(self):
        mail = self.outbox.add(OWNER, self.write())
        with mock.patch.object(self.mb, "save_composed", side_effect=ProviderError("down")):
            with self.assertRaises(ProviderError):
                self.outbox.cancel(OWNER, mail.id)
        self.clock.advance(3600)
        self.outbox.send_due()
        self.assertEqual(self.prov.outbox, [])
        self.assertEqual(self.state(mail), OutboxState.FAILED)
        self.outbox.cancel(OWNER, mail.id)
        self.assertEqual(len(self.drafts()), 1)

    def test_too_late_to_take_back(self):
        mail = self.outbox.add(OWNER, self.write())
        self.clock.advance(60)
        self.outbox.send_due()
        for change in (self.outbox.cancel, lambda o, m: self.outbox.reschedule(o, m, None)):
            with self.assertRaises(TooLate):
                change(OWNER, mail.id)

    def test_the_draft_it_was_written_in_goes(self):
        draft_id = self.mb.save_draft(OWNER, self.write())
        self.outbox.add(OWNER, self.write(draft_id=draft_id))
        self.assertNotIn("drafts", self.store.message(OWNER, draft_id).labels)

    def test_a_draft_that_would_not_go_goes_after_the_send(self):
        draft_id = self.mb.save_draft(OWNER, self.write())
        with mock.patch.object(self.mb, "delete_draft", side_effect=ProviderError("down")):
            self.outbox.add(OWNER, self.write(draft_id=draft_id))
        self.assertIn("drafts", self.store.message(OWNER, draft_id).labels)
        self.clock.advance(60)
        self.outbox.send_due()
        self.assertNotIn("drafts", self.store.message(OWNER, draft_id).labels)

    def test_the_same_key_adds_it_once(self):
        first = self.outbox.add(OWNER, self.write(), key="k1")
        again = self.outbox.add(OWNER, self.write(), key="k1")
        self.assertEqual(first.id, again.id)
        self.assertEqual(len(self.store.outbox(OWNER)), 1)
        self.assertEqual(self.outbox.added_before(OWNER, "k1").id, first.id)
        self.assertIsNone(self.outbox.added_before("u_dana", "k1"))

    def test_it_tries_again_and_then_gives_up(self):
        mail = self.outbox.add(OWNER, self.write())
        self.clock.advance(60)
        with self.send_raises(ProviderError("Could not reach it.")) as send:
            for seconds in SECONDS_BETWEEN_TRIES:
                self.outbox.send_due()
                waiting = self.store.outbox_mail(OWNER, mail.id)
                self.assertEqual((waiting.state, waiting.problem),
                                 (OutboxState.WAITING, "Could not reach it."))
                self.clock.advance(seconds)
            self.outbox.send_due()
            self.clock.advance(99999)
            self.outbox.send_due()
        self.assertEqual(send.call_count, len(SECONDS_BETWEEN_TRIES) + 1)
        self.assertEqual(self.state(mail), OutboxState.FAILED)
        self.outbox.reschedule(OWNER, mail.id, None)
        self.outbox.send_due()
        self.assertEqual(self.state(mail), OutboxState.SENT)

    def test_what_is_not_tried_again(self):
        cases = ((Refused("No such address."), OutboxState.FAILED),
                 (LoginFailed("Wrong password."), OutboxState.FAILED),
                 (MaybeSent("Look in Sent."), OutboxState.UNCLEAR),
                 (RuntimeError("line broke"), OutboxState.UNCLEAR))
        for error, state in cases:
            with self.subTest(error=error), self.send_raises(error) as send:
                mail = self.outbox.add(OWNER, self.write())
                self.clock.advance(60)
                self.outbox.send_due()
                self.clock.advance(99999)
                self.outbox.send_due()
                self.assertEqual((self.state(mail), send.call_count), (state, 1))

    def test_a_restart_half_way_never_sends_twice(self):
        for left_in, settled in ((OutboxState.SENDING, OutboxState.UNCLEAR),
                                 (OutboxState.CANCELLING, OutboxState.FAILED)):
            mail = self.outbox.add(OWNER, self.write())
            self.outbox._claim(OWNER, mail.id, left_in)
            restarted = Outbox(self.store, self.mb, self.bus, self.clock)
            restarted.start()
            restarted.stop()
            self.assertEqual(self.state(mail), settled)
        self.assertEqual(self.prov.outbox, [])

    def test_the_worker_sends_on_its_own(self):
        outbox = Outbox(self.store, self.mb, self.bus)
        outbox.start()
        self.addCleanup(outbox.stop)
        with mock.patch("kevinmail.outbox.SECONDS_TO_SPARE", -5):
            mail = outbox.add(OWNER, self.write())
        for _ in self.bus.subscribe(OWNER, None):
            if self.state(mail) == OutboxState.SENT:
                break
        self.assertEqual(len(self.prov.outbox), 1)


class OutboxStoreTest(Base):
    def mail(self, mail_id="o_1", **changes):
        fields = {"id": mail_id, "owner_id": STORE_ALEX, "account_id": "a_j", "send_at": START,
                  "to": [Address("dana@example.com", "Dana")], "subject": "Cabin trip",
                  "snippet": "Dinner", "draft_id": "m_9"}
        fields.update(changes)
        return OutboxMail(**fields)

    def test_sealed_scoped_and_emptied_when_it_is_out(self):
        mail = self.mail()
        self.assertTrue(self.store.add_to_outbox(mail, b"Subject: Cabin trip\r\n\r\nDinner"))
        self.assertFalse(self.store.add_to_outbox(mail, b"other"))
        self.assertEqual(self.store.outbox(STORE_ALEX), [mail])
        self.assertEqual(self.store.outbox(SAM), [])
        for read in (self.store.outbox_mail, self.store.outbox_content):
            with self.assertRaises(NotFound):
                read(SAM, "o_1")
        row = self.store._row("SELECT * FROM outbox")
        self.assertNotIn(b"Cabin", row["details"] + row["content"])
        sent = self.mail(state=OutboxState.SENT)
        self.assertFalse(self.store.change_outbox(sent, was=OutboxState.SENDING))
        self.assertTrue(self.store.change_outbox(sent, was=OutboxState.WAITING))
        self.assertEqual(self.store.outbox(STORE_ALEX), [])
        self.assertEqual(self.store.outbox_mail(STORE_ALEX, "o_1").subject, "")
        with self.assertRaises(NotFound):
            self.store.outbox_content(STORE_ALEX, "o_1")

    def test_it_goes_with_its_account(self):
        self.store.add_to_outbox(self.mail(), b"x")
        self.store.remove_account(STORE_ALEX, "a_j")
        self.assertEqual(self.store.outbox(STORE_ALEX), [])

    def test_a_new_owner_id_takes_it_along(self):
        from kevinmail.store.crypto import Keyring
        from kevinmail.store.rekey import rekey
        from kevinmail.store.sqlite_store import SqliteStore
        self.store.add_to_outbox(self.mail(problem="later", tries=2), b"Dinner")
        keys = Keyring(bytes(32))
        path = self.path + ".new"
        rekey(self.store, path, keys, {STORE_ALEX: "u_new"})
        moved = SqliteStore(path, keys)
        self.addCleanup(moved.close)
        [mail] = moved.outbox("u_new")
        self.assertEqual((mail.problem, mail.tries), ("later", 2))
        self.assertEqual(moved.outbox_content("u_new", "o_1"), b"Dinner")


class OutboxApiTest(ApiCase, unittest.TestCase):
    OUTGOING = {"account_id": "a_gmail", "to": [{"email": "dana@example.com"}],
                "bcc": [{"email": "kim@example.com"}], "subject": "Cabin", "body_text": "Hi"}

    def setUp(self):
        super().setUp()
        self.parts.outbox = Outbox(self.store, self.mailbox, self.bus)

    def add(self, headers=None, **body):
        return self.call("POST", "/v1/outbox", {"outgoing": self.OUTGOING, **body},
                         headers=headers)

    def test_add_list_and_take_back(self):
        code, mail, _, _ = self.add()
        check(self, "/v1/outbox", "POST", code, mail)
        self.assertEqual((code, mail["state"], mail["scheduled"]), (201, "waiting", False))
        code, body, _, _ = self.call("GET", "/v1/outbox")
        check(self, "/v1/outbox", "GET", code, body)
        self.assertEqual([m["id"] for m in body["mail"]], [mail["id"]])
        self.assertEqual(self.call("GET", "/v1/outbox", token="dana-token")[1], {"mail": []})
        path = "/v1/outbox/" + mail["id"]
        self.assertEqual(self.call("DELETE", path, token="dana-token")[0], 404)
        code, body, _, _ = self.call("DELETE", path)
        check(self, "/v1/outbox/{mailId}", "DELETE", code, body)
        self.assertTrue(self.mailbox.owns_draft("u_alex", body["draft_id"]))
        code, body, _, _ = self.call("DELETE", path)
        check(self, "/v1/outbox/{mailId}", "DELETE", code, body)
        self.assertEqual((code, body["code"]), (409, "already_sent"))

    def test_schedule_and_change_the_time(self):
        code, mail, _, _ = self.add(send_at="2099-01-01T08:00:00Z")
        self.assertEqual(code, 400)
        soon = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)
        code, mail, _, _ = self.add(send_at=soon.isoformat())
        self.assertEqual((code, mail["scheduled"]), (201, True))
        path = "/v1/outbox/" + mail["id"]
        later = (soon + dt.timedelta(hours=1)).isoformat()
        code, body, _, _ = self.call("PUT", path, {"send_at": later})
        check(self, "/v1/outbox/{mailId}", "PUT", code, body)
        self.assertGreater(body["send_at"], mail["send_at"])
        self.call("PUT", path, {})
        self.parts.outbox.send_due()
        self.assertEqual(len(self.mailbox.sent), 1)
        self.assertEqual(self.call("PUT", path, {})[0], 409)

    def test_bad_times(self):
        for send_at in ("soon", "2026-12-05", "2030-01-01T08:00:00", "2020-01-01T08:00:00Z", 5):
            with self.subTest(send_at=send_at):
                self.assertEqual(self.add(send_at=send_at)[0], 400)

    def test_a_second_try_after_the_draft_and_uploads_are_gone(self):
        draft = self.call("POST", "/v1/drafts", self.OUTGOING)[1]["id"]
        outgoing = {**self.OUTGOING, "draft_id": draft}
        headers = {"Idempotency-Key": "k1"}
        first = self.call("POST", "/v1/outbox", {"outgoing": outgoing}, headers=headers)
        again = self.call("POST", "/v1/outbox", {"outgoing": outgoing}, headers=headers)
        self.assertEqual((first[0], again[0]), (201, 201))
        self.assertEqual(first[1]["id"], again[1]["id"])

    def test_how_long_it_can_be_taken_back(self):
        self.assertIn(self.add()[1]["seconds_left"], (4, 5))

    def test_no_recipient(self):
        self.assertEqual(self.call("POST", "/v1/outbox", {
            "outgoing": {**self.OUTGOING, "to": [], "bcc": []}})[0], 400)
        self.assertEqual(self.call("POST", "/v1/outbox", {})[0], 400)

    def test_a_server_without_one(self):
        self.parts.outbox = None
        self.assertEqual(self.call("GET", "/v1/outbox")[0], 404)
        self.assertEqual(self.add()[0], 404)

    def test_the_undo_setting(self):
        body = self.call("GET", "/v1/settings")[1]
        self.assertEqual(body["undo_send_s"], 5)
        self.assertEqual(self.call("PUT", "/v1/settings", dict(body, undo_send_s=30))[0], 200)
        del body["undo_send_s"]
        self.assertEqual(self.call("PUT", "/v1/settings", body)[1]["undo_send_s"], 30)
        self.assertEqual(self.call("PUT", "/v1/settings", dict(body, undo_send_s=7))[0], 400)

    def test_no_mail_words_in_the_log(self):
        self.add()
        for word in ("Cabin", "dana@example.com", "kim@example.com"):
            self.assertNotIn(word, self.logs.getvalue())


del Harness, Base       # or their own tests would run here again

if __name__ == "__main__":
    unittest.main()
