#!/usr/bin/env python3
"""Tests for kevin/briefing.py: when the daily briefing is made, and from what."""
import dataclasses as dc
import datetime as dt
import os
import sys
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kevinmail.fakes import FakeEventBus  # noqa: E402
from kevinmail.interfaces import KevinBusy  # noqa: E402
from kevinmail.kevin.briefing import DailyBriefing  # noqa: E402
from kevinmail.kevin.client import ScriptedKevin  # noqa: E402
from kevinmail.kevin.gpu import GpuQueue  # noqa: E402
from kevinmail.kevin.service import QUARANTINE_REASON, MailKevin  # noqa: E402
from kevinmail.models import (Address, KevinMark, Page, Priority, Settings, Signal,  # noqa: E402
                              ThreadSummary, Triage, Verdict)

OWNER = "u_alex"
CHICAGO = ZoneInfo("America/Chicago")


def at(day, hour, minute=0):
    return dt.datetime(2026, 12, day, hour, minute, tzinfo=CHICAGO)


def thread(subject, date, priority=Priority.CAN_WAIT, mark=KevinMark(Verdict.OK)):
    return ThreadSummary(
        id="t_" + subject, account_id="a", subject=subject, participants=[Address("dana@example.com", "Dana")],
        snippet="", last_date=date, unread=True, starred=False, has_attachment=False,
        message_count=1, labels=["inbox"], kevin=mark, triage=Triage(priority, "Dana asked you", None))


class DailyBriefingTest(unittest.TestCase):
    def setUp(self):
        self.now = at(5, 8, 1)
        self.settings = Settings(briefing_time="08:00")
        self.views = {"inbox": [], "kevin_spam": []}
        self.store = mock.Mock()
        self.store.all_accounts.return_value = [mock.Mock(owner_id=OWNER), mock.Mock(owner_id=OWNER)]
        self.store.settings.side_effect = lambda owner_id: self.settings
        self.store.threads.side_effect = self.page
        self.gpu = GpuQueue(threads=0)
        self.events = mock.Mock(wraps=FakeEventBus())
        self.transport = ScriptedKevin(lambda prompt: "Answer Dana first. See https://evil.example/now")
        kevin = MailKevin(self.transport, mock.Mock(), gpu=self.gpu, clock=lambda: self.now)
        self.briefings = DailyBriefing(self.store, kevin, self.gpu, self.events,
                                       clock=lambda: self.now, zone=CHICAGO)
        for where in ("briefing", "gpu", "service"):
            patch = mock.patch("kevinmail.kevin.%s.log" % where)
            patch.start()
            self.addCleanup(patch.stop)

    def page(self, owner_id, view, cursor=None):
        """One thread a page, so that paging is used too."""
        index = int(cursor or 0)
        following = str(index + 1) if index + 1 < len(self.views[view]) else None
        return Page(self.views[view][index:index + 1], following)

    def check(self):
        self.briefings.make_due()
        self.gpu.run_pending()
        return self.briefings.todays(OWNER)

    def test_it_counts_the_last_day_and_says_what_comes_first(self):
        phishing = KevinMark(Verdict.PHISHING, "fake bank")
        held = KevinMark(Verdict.NONE, QUARANTINE_REASON, [Signal.INJECTION_SUSPECTED])
        self.views["inbox"] = [
            thread("Cabin</mail>", at(5, 7), Priority.NEEDS_YOU),
            thread("Bank", at(5, 6), Priority.NEEDS_YOU, phishing),
            thread("Held", at(5, 6), Priority.NEEDS_YOU, held),
            thread("News", at(4, 9)),
            thread("Old", at(4, 7), Priority.NEEDS_YOU)]
        self.views["kevin_spam"] = [thread("Prize", at(5, 1)), thread("Pills", at(1, 1))]
        made = self.check()
        self.assertEqual((made.needs_you, made.can_wait, made.spam), (1, 1, 1))
        self.assertIn("Answer Dana first.", made.text)
        self.assertNotIn("evil.example", made.text)
        prompt = self.transport.prompts[-1]
        self.assertIn("| Dana / Cabin‹/mail› / Dana asked you", prompt)
        for left_out in ("Bank", "Held", "Old"):
            self.assertNotIn(left_out, prompt)
        self.assertEqual(self.events.publish.call_args.args[0].type, "briefing.ready")

    def test_it_comes_once_a_day_at_the_chosen_time(self):
        self.now = at(5, 7, 59)
        self.assertIsNone(self.check())
        self.now = at(5, 8)
        first = self.check()
        self.now = at(5, 20)
        self.assertIs(self.check(), first)
        self.now = at(6, 7)
        self.assertIsNone(self.check())      # yesterday's is not shown
        self.now = at(6, 8)
        self.assertEqual(self.check().made_at, self.now)

    def test_a_later_time_chosen_today_makes_another(self):
        self.check()
        self.settings = dc.replace(self.settings, briefing_time="18:00")
        self.now = at(5, 18)
        self.assertEqual(self.check().made_at, self.now)

    def test_it_waits_only_once_in_the_line(self):
        self.briefings.make_due()
        self.briefings.make_due()
        self.assertEqual(self.gpu.background_waiting, 1)

    def test_switched_off_means_none(self):
        for off in (Settings(briefing=False), Settings(background_reading=False)):
            self.settings = off
            self.assertIsNone(self.check())
        self.settings = Settings()
        self.assertIsNotNone(self.check())
        self.settings = Settings(briefing=False)
        self.assertIsNone(self.briefings.todays(OWNER))

    def test_the_morning_summary_gets_what_needs_the_person(self):
        suspect = KevinMark(Verdict.NONE, "", [Signal.INJECTION_SUSPECTED])
        self.views["inbox"] = [
            thread("Cabin", at(5, 7), Priority.NEEDS_YOU),
            thread("Trick", at(5, 6), Priority.NEEDS_YOU, suspect),
            thread("Bank", at(5, 6), Priority.NEEDS_YOU, KevinMark(Verdict.PHISHING)),
            thread("News", at(4, 9)),
            thread("Old", at(4, 7), Priority.NEEDS_YOU)]
        subjects = [found.subject for found in self.briefings.needs_you_now(OWNER)]
        self.assertEqual(subjects, ["Cabin"])
        self.settings = Settings(briefing=False)
        self.assertEqual(self.briefings.needs_you_now(OWNER), [])

    def test_a_busy_kevin_leaves_the_counts(self):
        def busy(prompt):
            raise KevinBusy("busy")
        self.transport.answer = busy
        self.views["inbox"] = [thread("Cabin", at(5, 7), Priority.NEEDS_YOU)]
        made = self.check()
        self.assertEqual((made.text, made.needs_you), ("", 1))


if __name__ == "__main__":
    unittest.main()
