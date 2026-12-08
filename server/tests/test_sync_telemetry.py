#!/usr/bin/env python3
"""sync/telemetry.py: only metric names and labels from metrics.py."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kevinmail.sync.telemetry import Metrics  # noqa: E402


class Names(unittest.TestCase):
    def test_contract_names_only(self):
        m = Metrics()
        m.inc("kevinmail_imap_login_total", {"account": "a1", "result": "ok"})
        m.inc("kevinmail_imap_login_total", {"account": "a1", "result": "ok"})
        self.assertEqual(m.get("kevinmail_imap_login_total", {"account": "a1", "result": "ok"}), 2)
        with self.assertRaises(KeyError):
            m.inc("kevinmail_made_up_total")
        with self.assertRaises(ValueError):
            m.inc("kevinmail_imap_login_total", {"account": "a1"})

    def test_info_gauge_replaced(self):
        m = Metrics()
        m.set("kevinmail_tls_group_info", {"account": "a1", "group": "X25519"}, 1)
        m.clear("kevinmail_tls_group_info", account="a1")
        m.set("kevinmail_tls_group_info", {"account": "a1", "group": "X25519MLKEM768"}, 1)
        self.assertEqual(len(m.snapshot()), 1)


if __name__ == "__main__":
    unittest.main()
