#!/usr/bin/env python3
"""sync/older.py: the mail that the first sync left behind."""
import unittest
from unittest import mock

from test_sync_loop import Harness

from kevinmail.sync import older

OLD_MAIL = (b"From: sam@example.com\r\nSubject: Old %d\r\nDate: Mon, 01 Jan 2024 00:00:00 +0000\r\n"
            b"Message-ID: <%s@example.com>\r\n\r\nold\r\n")


class OlderMailTest(Harness):
    def setUp(self):
        super().setUp()
        self.clock = 1_800_000_000.0
        self.loop.backfill = 2
        self.loop.older_mail.batch = 2
        self.loop.older_mail.now = lambda: self.clock
        for number in range(1, 7):
            self.srv.deliver(OLD_MAIL % (number, b"old%d" % number))

    def subjects(self):
        found = set()
        for thread in self.store.threads("u_alex", "all").items:
            found.add(thread.subject)
        return found

    def step_later(self):
        self.clock += older.NO_ROOM_WAIT
        self.loop.step()

    def test_comes_in_newest_first_and_in_batches(self):
        self.loop.step()
        self.assertEqual(self.subjects(), {"Old 6", "Old 5", "Old 4", "Old 3"})
        self.step_later()
        self.assertEqual(len(self.subjects()), 6)
        bodies = self.srv.bodies_served
        self.step_later()
        self.step_later()
        self.assertEqual(self.srv.bodies_served, bodies)

    def test_waits_between_batches(self):
        self.loop.step()
        self.loop.step()
        self.assertEqual(len(self.subjects()), 4)

    def test_the_wait_keeps_a_day_under_gmails_limit(self):
        self.loop.connect()
        self.loop.sync_all()
        folders = self.loop.session.sync_folders()
        wait = self.loop.older_mail.bring_some(self.loop.session, folders)
        batch_bytes = 2 * len(OLD_MAIL % (1, b"old1"))
        self.assertAlmostEqual(batch_bytes * 86400 / wait, older.BYTES_PER_DAY, delta=1)

    def test_big_messages_end_a_batch_early(self):
        self.loop.older_mail.batch = 4
        with mock.patch.object(older, "BATCH_BYTES", 1):
            self.loop.step()
            self.assertEqual(len(self.subjects()), 3)
            for _ in range(3):
                self.step_later()
        self.assertEqual(len(self.subjects()), 6)

    def test_is_quiet(self):
        self.loop.step()
        told = {event.message_id for _, event in self.bus.events if event.message_id}
        self.assertEqual(len(told), 2)
        self.assertEqual(self.hooked, [])

    def test_two_copies_of_one_message_are_not_fetched_forever(self):
        self.srv.deliver(OLD_MAIL % (1, b"old1"))
        for _ in range(8):
            self.step_later()
        bodies = self.srv.bodies_served
        self.step_later()
        self.assertEqual(self.srv.bodies_served, bodies)
        self.assertEqual(len(self.subjects()), 6)

    def test_waits_while_the_volume_is_full(self):
        self.loop.older_mail.has_room = lambda: False
        self.loop.step()
        self.assertEqual(len(self.subjects()), 2)
        self.loop.older_mail.has_room = lambda: True
        self.step_later()
        self.assertEqual(len(self.subjects()), 4)

    def test_new_mail_still_comes_first(self):
        self.loop.step()
        self.srv.deliver(OLD_MAIL % (7, b"new7"))
        self.loop.step()
        self.assertIn("Old 7", self.subjects())


if __name__ == "__main__":
    unittest.main()
