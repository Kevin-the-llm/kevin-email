#!/usr/bin/env python3
"""Tests for invitations/ (mail for Kevin Calendar) and its calls in the API.

Run: python3 -m unittest discover -s server/tests
"""
import dataclasses as dc
import email
import email.policy
import io
import json
import os
import sys
import unittest
import urllib.error
from email.message import EmailMessage
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from kevinmail import fakes  # noqa: E402
from kevinmail.invitations import CalendarDown, NotForCalendar  # noqa: E402
from kevinmail.invitations.calendar import KevinCalendar  # noqa: E402
from kevinmail.invitations.feed import InvitationFeed  # noqa: E402
from kevinmail.invitations.find import find_invitation  # noqa: E402
from kevinmail.kevin.hook import NewMail  # noqa: E402
from kevinmail.main import build_calendar  # noqa: E402
from kevinmail.models import (  # noqa: E402
    Address, Attachment, CalendarPart, KevinMark, Outgoing, RawMessage, SafetyReport, Verdict,
)
from kevinmail.sync import compose, parser  # noqa: E402
from test_api_helpers import ApiCase, check, message  # noqa: E402

OWNER = "u_alex"
CALENDAR_URL = "http://kevin-calendar.kevin.svc:8080"
AUTHSERV_IDS = frozenset({"mx.google.com"})
ICS = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nMETHOD:REQUEST\r\nBEGIN:VEVENT\r\nUID:dinner@example.com\r\n"
       "SUMMARY:Dîner\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
LOOK_PATH = "/v1/messages/{messageId}/invitation"
ANSWER_PATH = "/v1/messages/{messageId}/invitation/answer"
DINNER = {
    "method": "REQUEST", "title": "Dinner", "location": "Harbor Inn", "all_day": False,
    "start": "2027-01-08T19:00", "end": "2027-01-08T21:00", "time_zone": "America/Chicago",
    "rrule": None, "organizer": {"address": "dana@example.com", "name": "Dana", "is_me": False},
    "guests": [{"address": "alex@example.com", "name": "Alex", "is_optional": False,
                "answer": "needs_action", "note": ""}],
    "event_id": None, "my_answer": None, "is_outdated": False,
}
REPLY = {
    "to": [{"email": "dana@example.com", "name": "Dana"}], "subject": "Accepted: Dinner",
    "body_text": "Alex said yes.",
    "calendar": {"method": "REPLY", "ics": ICS.replace("REQUEST", "REPLY")},
}


class RecordingCalendar:
    """A calendar that remembers what came, and can be down or refuse."""

    def __init__(self):
        self.problem = None
        self.calls = []

    def _note(self, *call):
        if self.problem is not None:
            raise self.problem
        self.calls.append(call)

    def receive(self, owner_id, mail):
        self._note("receive", owner_id, mail)
        return "added"

    def look(self, owner_id, mail):
        self._note("look", owner_id, mail)
        return DINNER

    def answer(self, owner_id, mail, answer, note):
        self._note("answer", owner_id, mail, answer, note)
        return REPLY


class InvitationCase(ApiCase):
    """The API on the fakes, with one invitation from Dana in the mail."""

    def setUp(self):
        super().setUp()
        self.calendar = RecordingCalendar()
        self.parts.calendar = self.calendar
        self.feed = InvitationFeed(self.store, self.calendar, AUTHSERV_IDS)
        self.store.attachment = mock.Mock(return_value=("invite.ics", "text/calendar", ICS.encode()))
        self.invitation = self.add_mail("m_invite")

    def add_mail(self, message_id, **changes):
        invite = Attachment("part-3", "invite.ics", "text/calendar", len(ICS))
        mail = dc.replace(message(message_id, "t_" + message_id), attachments=[invite], **changes)
        self.store.upsert_message(RawMessage("a_gmail", "INBOX", 9, b""), mail)
        return mail


class FindTest(InvitationCase, unittest.TestCase):
    def find(self, mail):
        return find_invitation(self.store, OWNER, mail, AUTHSERV_IDS)

    def test_what_the_calendar_gets(self):
        self.assertEqual(self.find(self.invitation), {
            "ics": ICS, "sender": "dana@example.com", "my_address": "alex@example.com",
            "is_verified": True, "is_known_sender": False})

    def test_a_forged_sender_is_not_verified(self):
        forged = self.add_mail("m_forged")
        forged.auth_results = "mx.google.com; dmarc=fail header.from=example.com"
        self.assertFalse(self.find(forged)["is_verified"])

    def test_mail_without_a_calendar_file_and_own_mail_have_none(self):
        self.assertIsNone(self.find(message("m1", "t_cabin")))
        own = self.add_mail("m_own", from_=Address("alex@example.com", "Alex"))
        self.assertIsNone(self.find(own))


class FeedTest(InvitationCase, unittest.TestCase):
    def told(self):
        self.feed.send_waiting()
        return len(self.calendar.calls)

    def test_checked_mail_goes_once(self):
        self.feed.checked(OWNER, self.invitation, Verdict.OK)
        self.assertEqual(self.told(), 1)
        self.assertEqual(self.told(), 1)

    def test_bad_mail_and_mail_without_a_file_stay_out(self):
        self.feed.checked(OWNER, self.invitation, Verdict.SPAM)
        self.feed.checked(OWNER, self.invitation, Verdict.PHISHING)
        self.feed.checked(OWNER, message("m1", "t_cabin"), Verdict.OK)
        self.assertEqual(self.store.calendar_queue(), [])

    def test_mail_waits_while_the_calendar_is_down(self):
        self.calendar.problem = CalendarDown("down")
        self.feed.checked(OWNER, self.invitation, Verdict.NONE)
        self.assertEqual(self.told(), 0)
        self.calendar.problem = None
        self.assertEqual(self.told(), 1)

    def test_what_the_calendar_refuses_and_deleted_mail_leave_the_list(self):
        self.calendar.problem = NotForCalendar("no")
        self.feed.checked(OWNER, self.invitation, Verdict.OK)
        self.store.queue_for_calendar(OWNER, "gone")
        self.assertEqual(self.told(), 0)
        self.assertEqual(self.store.calendar_queue(), [])

    def test_the_log_holds_no_mail_words(self):
        self.calendar.problem = ValueError("Dinner")
        self.feed.checked(OWNER, self.invitation, Verdict.OK)
        self.feed.send_waiting()
        self.assertIn("calendar_tell_failed", self.logs.getvalue())
        self.assertNotIn("Dinner", self.logs.getvalue())


class HookTest(InvitationCase, unittest.TestCase):
    """New mail reaches the feed after the spam check, with its verdict."""

    def process(self, verdict):
        safety = mock.Mock()
        safety.check.return_value = SafetyReport([], 0.0, "", False)
        kevin = mock.Mock()
        kevin.screen.return_value = KevinMark(verdict)
        new_mail = NewMail(self.store, safety, kevin, self.mailbox, mock.Mock(),
                           invitations=self.feed)
        new_mail.process(OWNER, self.invitation)
        return self.store.calendar_queue()

    def test_good_mail_goes(self):
        self.assertEqual(self.process(Verdict.OK), [(OWNER, "m_invite")])

    def test_spam_does_not(self):
        self.assertEqual(self.process(Verdict.SPAM), [])


class CallsTest(InvitationCase, unittest.TestCase):
    PATH = "/v1/messages/m_invite/invitation"

    def look(self, expected_status=200, path=PATH):
        status, body, _response, _raw = self.call("GET", path)
        self.assertEqual(status, expected_status)
        check(self, LOOK_PATH, "GET", status, body)
        return body

    def answer(self, body, expected_status=200):
        status, answer, _response, _raw = self.call("POST", self.PATH + "/answer", body)
        self.assertEqual(status, expected_status)
        check(self, ANSWER_PATH, "POST", status, answer)
        return answer

    def test_look(self):
        self.assertEqual(self.look()["invitation"], DINNER)

    def test_no_invitation(self):
        self.assertIsNone(self.look(path="/v1/messages/m1/invitation")["invitation"])
        self.calendar.problem = NotForCalendar("not an invitation")
        self.assertIsNone(self.look()["invitation"])
        self.parts.calendar = None
        self.assertIsNone(self.look()["invitation"])

    def test_someone_elses_mail(self):
        self.look(404, "/v1/messages/md/invitation")

    def test_spam_shows_and_answers_nothing(self):
        self.store.set_mark("m_invite", KevinMark(Verdict.SPAM))
        self.assertIsNone(self.look()["invitation"])
        self.answer({"answer": "accepted"}, 422)
        self.assertEqual(self.calendar.calls, [])

    def test_an_answer_goes_to_the_organizer(self):
        self.answer({"answer": "accepted", "note": "I bring wine"})
        [call] = self.calendar.calls
        self.assertEqual(call[3:], ("accepted", "I bring wine"))
        [sent] = self.mailbox.sent
        self.assertEqual(sent.to, [Address("dana@example.com", "Dana")])
        self.assertEqual(sent.in_reply_to, "m_invite")
        self.assertEqual(sent.calendar.method, "REPLY")

    def test_answers_that_make_no_sense(self):
        self.answer({"answer": "perhaps"}, 400)
        self.answer({"answer": "accepted", "note": "x" * 501}, 400)

    def test_nothing_is_sent_when_the_calendar_is_down_or_refuses(self):
        self.calendar.problem = CalendarDown("down")
        self.look(502)
        self.answer({"answer": "accepted"}, 502)
        self.calendar.problem = NotForCalendar("Open Kevin Calendar once first.")
        self.assertEqual(self.answer({"answer": "accepted"}, 422)["error"],
                         "Open Kevin Calendar once first.")
        self.assertEqual(self.mailbox.sent, [])

    def test_the_calendar_sends_an_invitation(self):
        body = {"account_id": "a_gmail", "to": [{"email": "dana@example.com"}],
                "subject": "Invitation", "body_text": "Dinner",
                "calendar": {"method": "REQUEST", "ics": ICS}}
        status, answer, _response, _raw = self.call("POST", "/v1/send", body)
        self.assertEqual(status, 200, answer)
        self.assertEqual(self.mailbox.sent[0].calendar, CalendarPart("REQUEST", ICS))
        body["calendar"]["method"] = "PUBLISH"
        self.assertEqual(self.call("POST", "/v1/send", body)[0], 400)


class MailTest(unittest.TestCase):
    """Calendar parts in mail that comes in and goes out."""

    def attachments(self, mail):
        raw = mail.as_bytes()
        return [(part.filename, part.content_type, content)
                for part, content, _cid in parser.attachment_parts(raw)]

    def outlook_mail(self):
        mail = EmailMessage()
        mail["From"] = "dana@example.com"
        mail.set_content("Dinner?")
        mail.add_alternative(ICS.encode(), maintype="text", subtype="calendar",
                             params={"method": "REQUEST", "charset": "utf-8"})
        return mail

    def test_a_part_beside_the_text_is_kept(self):
        self.assertEqual(self.attachments(self.outlook_mail()),
                         [("invite.ics", "text/calendar", ICS.encode())])

    def test_an_invitation_that_is_also_a_file_shows_once(self):
        mail = self.outlook_mail()
        mail.add_attachment(ICS.encode(), maintype="application", subtype="ics",
                            filename="invite.ics")
        self.assertEqual(self.attachments(mail),
                         [("invite.ics", "application/ics", ICS.encode())])

    def test_what_goes_out(self):
        outgoing = Outgoing("a_gmail", [Address("dana@example.com")], "Dinner", "Dinner?",
                            calendar=CalendarPart("REQUEST", ICS))
        built = compose.build(fakes.fake_account(), OWNER, outgoing, fakes.FakeStore())
        mail = email.message_from_bytes(built.rfc822, policy=email.policy.default)
        self.assertEqual([part.get_content_type() for part in mail.walk()],
                         ["multipart/mixed", "multipart/alternative", "text/plain",
                          "text/calendar", "application/ics"])
        beside_the_text = list(mail.walk())[3]
        self.assertEqual(beside_the_text.get_param("method"), "REQUEST")
        self.assertEqual(beside_the_text.get_content(), ICS)
        self.assertEqual(self.attachments(mail),
                         [("invite.ics", "application/ics", ICS.encode())])


class CalendarClientTest(unittest.TestCase):
    MAIL = {"ics": ICS}

    def setUp(self):
        self.open_url = mock.Mock()
        self.calendar = KevinCalendar(CALENDAR_URL, "s3cret", self.open_url)

    def answer_with(self, body):
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = body
        self.open_url.return_value = response

    def refuse_with(self, status):
        self.open_url.side_effect = urllib.error.HTTPError("u", status, "", {}, io.BytesIO())

    def test_who_calls_for_whom(self):
        self.answer_with(json.dumps(REPLY).encode())
        self.assertEqual(self.calendar.answer("u_alex@example.com", self.MAIL, "accepted", None), REPLY)
        request = self.open_url.call_args.args[0]
        self.assertEqual(request.full_url, CALENDAR_URL + "/v1/service/invitations/answer")
        self.assertEqual(request.get_header("X-mcp-secret"), "s3cret")
        self.assertEqual(request.get_header("X-user-email"), "alex@example.com")
        self.assertEqual(json.loads(request.data), {"ics": ICS, "answer": "accepted"})

    def test_problems(self):
        for status in (401, 500, 503):
            self.refuse_with(status)
            with self.subTest(status=status), mock.patch("sys.stdout", io.StringIO()), \
                    self.assertRaises(CalendarDown):
                self.calendar.look(OWNER, self.MAIL)
        for status in (400, 404, 422):
            self.refuse_with(status)
            with self.subTest(status=status), self.assertRaises(NotForCalendar):
                self.calendar.look(OWNER, self.MAIL)
        self.open_url.side_effect = OSError()
        with self.assertRaises(CalendarDown):
            self.calendar.receive(OWNER, self.MAIL)

    def test_an_answer_that_is_not_json(self):
        for body in (b"<html>", b"[]"):
            self.answer_with(body)
            with self.subTest(body=body), self.assertRaises(CalendarDown):
                self.calendar.look(OWNER, self.MAIL)

    def test_settings(self):
        self.assertIsNone(build_calendar({}))
        with self.assertRaises(SystemExit):
            build_calendar({"KEVINMAIL_CALENDAR_URL": CALENDAR_URL})


if __name__ == "__main__":
    unittest.main()
