#!/usr/bin/env python3
"""Tests for nudges.py: which unanswered mail gets a nudge, with a scripted
Kevin and the store in memory.

Run: python3 -m unittest discover -s server/tests
"""
import datetime as dt
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kevinmail.fakes import FakeEventBus, FakeStore, fake_account  # noqa: E402
from kevinmail.interfaces import KevinBusy, NotFound  # noqa: E402
from kevinmail.kevin.client import ScriptedKevin  # noqa: E402
from kevinmail.kevin.gpu import GpuQueue  # noqa: E402
from kevinmail.kevin.service import MailKevin  # noqa: E402
from kevinmail.models import Address, KevinMark, Message, Settings, Verdict  # noqa: E402
from kevinmail.nudges import Nudges  # noqa: E402
from kevinmail.safety import RuleSafety  # noqa: E402

OWNER = "u_alex"
ALEX = fake_account().email
DANA = "dana@example.com"
NOW = dt.datetime(2026, 12, 20, 12, 0, tzinfo=dt.timezone.utc)
WAITING = "WAITING\nWHY: You asked Dana about dinner\nFOLLOW_UP: Did you decide on dinner yet?"


class Base(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        self.store.add_account(fake_account(), "pw")
        self.safety = RuleSafety(self.store)
        self.gpu = GpuQueue(threads=0)
        self.events = FakeEventBus()
        self.now = NOW
        self.next_id = 0
        for module in ("nudges", "kevin.service", "kevin.gpu", "safety.check"):
            patch = mock.patch("kevinmail.%s.log" % module)
            patch.start()
            self.addCleanup(patch.stop)
        self.kevin_says(WAITING)

    def kevin_says(self, answer):
        self.transport = ScriptedKevin(lambda prompt: answer)
        kevin = MailKevin(self.transport, self.safety, self.store, self.gpu, clock=lambda: self.now)
        self.nudges = Nudges(self.store, self.safety, kevin, self.gpu, self.events,
                             clock=lambda: self.now)

    def add(self, days_ago, sender=ALEX, to=DANA, thread="t_1", labels=None, **fields):
        """Store one message. Mail from Alex is in Sent."""
        self.next_id += 1
        if labels is None:
            labels = ["sent"] if sender == ALEX else ["inbox"]
        message = Message(
            id="m_%d" % self.next_id, thread_id=thread, account_id=fake_account().id,
            message_id_header="<%d@example.com>" % self.next_id, from_=Address(sender),
            to=[Address(to)], cc=[], date=NOW - dt.timedelta(days=days_ago),
            subject="Dinner", body_text="Can you take Saturday dinner?", labels=labels, **fields)
        self.store.upsert_message(mock.Mock(folder_id="Sent", uid=self.next_id), message)
        return message

    def look(self):
        """One look, with Kevin's line worked through. -> ids of the open nudges."""
        self.nudges.look()
        self.gpu.run_pending()
        return [nudge.message.id for nudge in self.nudges.open_nudges(OWNER)]


class WhichMail(Base):
    def test_a_question_without_an_answer(self):
        sent = self.add(days_ago=5)
        self.assertEqual(self.look(), [sent.id])
        nudge = self.nudges.open_nudges(OWNER)[0]
        self.assertEqual(nudge.follow_up.why, "You asked Dana about dinner")
        self.assertEqual(nudge.follow_up.text, "Did you decide on dinner yet?")
        self.assertIn("nobody has answered it for 5 days", self.transport.prompts[0])

    def test_only_from_4_to_14_days(self):
        self.add(days_ago=3, thread="t_new")
        self.add(days_ago=15, thread="t_old")
        self.assertEqual(self.look(), [])
        self.assertEqual(self.transport.prompts, [])

    def test_mail_that_kevin_says_is_done(self):
        self.kevin_says("DONE\nWHY: You said thanks\nFOLLOW_UP: none")
        self.add(days_ago=5)
        self.assertEqual(self.look(), [])
        self.look()
        self.assertEqual(len(self.transport.prompts), 1)

    def test_answered_mail(self):
        self.add(days_ago=6)
        self.add(days_ago=5, sender=DANA, to=ALEX)
        self.assertEqual(self.look(), [])
        self.assertEqual(self.transport.prompts, [])

    def test_a_draft_is_not_an_answer(self):
        sent = self.add(days_ago=6)
        self.add(days_ago=1, labels=["drafts"])
        self.assertEqual(self.look(), [sent.id])

    def test_mail_that_kevin_never_reads(self):
        self.add(days_ago=5, to="No-Reply@shop.example.com", thread="t_robot")
        self.add(days_ago=5, to=ALEX, thread="t_self")
        self.add(days_ago=6, sender="news@shop.example.com", to=ALEX, thread="t_list",
                 list_unsubscribe="<https://shop.example.com/u>")
        self.add(days_ago=5, to="news@shop.example.com", thread="t_list")
        scam = self.add(days_ago=6, sender="bank@example.net", to=ALEX, thread="t_scam")
        self.store.set_mark(scam.id, KevinMark(Verdict.PHISHING))
        self.add(days_ago=5, to="bank@example.net", thread="t_scam")
        self.assertEqual(self.look(), [])
        self.assertEqual(self.transport.prompts, [])

    def test_an_address_that_only_starts_like_a_robot(self):
        sent = self.add(days_ago=5, to="nora.reply@example.com")
        self.assertEqual(self.look(), [sent.id])

    def test_a_follow_up_without_an_answer_brings_no_second_nudge(self):
        self.add(days_ago=10)
        self.assertEqual(len(self.look()), 1)
        self.add(days_ago=5)
        self.assertEqual(self.look(), [])

    def test_a_new_question_after_an_answer_brings_a_new_nudge(self):
        self.add(days_ago=12)
        self.look()
        self.add(days_ago=8, sender=DANA, to=ALEX)
        newest = self.add(days_ago=5)
        self.assertEqual(self.look(), [newest.id])


class Living(Base):
    def test_an_answer_takes_the_nudge_away(self):
        self.add(days_ago=5)
        self.look()
        self.add(days_ago=0, sender=DANA, to=ALEX)
        self.assertEqual(self.nudges.open_nudges(OWNER), [])

    def test_an_answer_that_comes_while_it_waits_in_line(self):
        sent = self.add(days_ago=5)
        self.nudges.look()
        self.add(days_ago=0, sender=DANA, to=ALEX)
        self.gpu.run_pending()
        self.assertEqual(self.transport.prompts, [])
        self.assertIsNone(self.store.follow_up(OWNER, sent.id))

    def test_dismissed_for_good(self):
        sent = self.add(days_ago=5)
        self.look()
        self.nudges.dismiss(OWNER, sent.id)
        self.assertEqual(self.look(), [])
        with self.assertRaises(NotFound):
            self.nudges.dismiss("u_someone_else", sent.id)

    def test_goes_away_after_14_days(self):
        self.add(days_ago=5)
        self.look()
        self.now = NOW + dt.timedelta(days=10)
        self.assertEqual(self.nudges.open_nudges(OWNER), [])

    def test_either_switch_turns_them_off(self):
        self.add(days_ago=5)
        for settings in (Settings(nudges=False), Settings(background_reading=False)):
            self.store.save_settings(OWNER, settings)
            self.assertEqual(self.look(), [])
        self.assertEqual(self.transport.prompts, [])

    def test_waits_in_line_only_once(self):
        self.add(days_ago=5)
        self.nudges.look()
        self.nudges.look()
        self.assertEqual(self.gpu.background_waiting, 1)

    def test_a_busy_kevin_is_asked_again_later(self):
        sent = self.add(days_ago=5)
        with mock.patch.object(self.nudges.kevin, "follow_up", side_effect=KevinBusy()):
            self.assertEqual(self.look(), [])
        self.assertEqual(self.look(), [sent.id])

    def test_an_answer_that_makes_no_sense_ends_it(self):
        self.kevin_says("Maybe?")
        self.add(days_ago=5)
        self.look()
        self.look()
        self.assertEqual(len(self.transport.prompts), 2)    # asked twice in one go, then never


if __name__ == "__main__":
    unittest.main()
