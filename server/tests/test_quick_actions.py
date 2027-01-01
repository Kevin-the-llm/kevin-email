#!/usr/bin/env python3
"""Tests for quick_actions.py: the Track package and Unsubscribe buttons."""
import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kevinmail.models import Address, Message, QuickAction  # noqa: E402
from kevinmail.quick_actions import (  # noqa: E402
    FEDEX_PAGE, UPS_PAGE, USPS_PAGE, find_tracking_page, find_unsubscribe_page, quick_action_for)


def mail(body="", unsubscribe=None):
    return Message(id="m", thread_id="t", account_id="a", message_id_header="",
                   from_=Address("shop@example.com"), to=[], cc=[],
                   date=dt.datetime(2026, 12, 5, tzinfo=dt.timezone.utc),
                   subject="Your order", body_text=body, list_unsubscribe=unsubscribe)


class Tracking(unittest.TestCase):
    def test_each_carrier_gets_its_own_page(self):
        self.assertEqual(find_tracking_page("UPS 1Z5R89390357567127."), UPS_PAGE + "1Z5R89390357567127")
        self.assertEqual(find_tracking_page("No. 9205 5901 6491 7312 7510 89"),
                         USPS_PAGE + "9205590164917312751089")
        self.assertEqual(find_tracking_page("FedEx: 986578788855"), FEDEX_PAGE + "986578788855")

    def test_numbers_that_only_look_right_are_left_alone(self):
        for text in ("1Z5R89390357567128", "9205590164917312751088", "FedEx 986578788856",
                     "Order 986578788855", "call 555 0100"):
            self.assertIsNone(find_tracking_page(text), text)


class Unsubscribe(unittest.TestCase):
    def test_the_https_address_is_used(self):
        header = "<mailto:off@example.com>,\r\n <https://example.com/off?u=1,2>"
        self.assertEqual(find_unsubscribe_page(header), "https://example.com/off?u=1,2")

    def test_other_addresses_get_no_button(self):
        for header in ("", "<mailto:off@example.com>", "<http://example.com/off>",
                       "<https://bank.example@evil.example/>", "<javascript:alert(1)>",
                       "<https://>", "<https://[bad>", "<https://example.com/%s>" % ("a" * 2000)):
            self.assertIsNone(find_unsubscribe_page(header), header)


class Button(unittest.TestCase):
    def test_a_package_goes_before_unsubscribing(self):
        both = mail("1Z5R89390357567127", "<https://example.com/off>")
        self.assertEqual(quick_action_for(both).kind, "track_package")
        self.assertEqual(quick_action_for(mail("Hi", "<https://example.com/off>")),
                         QuickAction("unsubscribe", "Unsubscribe", "https://example.com/off"))
        self.assertIsNone(quick_action_for(mail("Hi")))


if __name__ == "__main__":
    unittest.main()
