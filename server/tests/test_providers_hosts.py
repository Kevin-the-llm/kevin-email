#!/usr/bin/env python3
"""providers/hosts.py: no connecting into the home network or the cluster."""
import dataclasses as dc
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

from kevinmail.fakes import fake_account  # noqa: E402
from kevinmail.interfaces import ProviderError  # noqa: E402
from kevinmail.providers import hosts  # noqa: E402
from kevinmail.providers.guard import LoginGuard  # noqa: E402
from kevinmail.providers.imap import ImapProvider  # noqa: E402
from kevinmail.sync.telemetry import Metrics  # noqa: E402


def resolves_to(*ips):
    return mock.patch.object(hosts.socket, "getaddrinfo",
                             return_value=[(2, 1, 6, "", (ip, 993)) for ip in ips])


class Addresses(unittest.TestCase):
    def test_public_and_not(self):
        for ip in ["142.250.1.108", "2607:f8b0:4004:c1b::6c"]:
            self.assertTrue(hosts.is_public(ip), ip)
        for ip in ["127.0.0.1", "10.43.0.10", "192.168.1.5", "172.16.0.1", "169.254.169.254",
                   "100.64.1.1", "0.0.0.0", "::1", "fe80::1", "fc00::1", "::ffff:192.168.1.1",
                   "224.0.0.1", "240.0.0.1", "64:ff9b::c0a8:101", "2002:c0a8:101::1", "fec0::1"]:
            self.assertFalse(hosts.is_public(ip), ip)

    def test_refuses_home_addresses(self):
        with resolves_to("192.168.1.10"):
            with self.assertRaises(ProviderError):
                hosts.checked_address("router.example", 993, hosts.IMAP_PORTS, allow=set())

    def test_returns_the_checked_public_address(self):
        with resolves_to("10.0.0.1", "142.250.1.108"):
            self.assertEqual(hosts.checked_address("imap.example", 993, hosts.IMAP_PORTS, allow=set()),
                             "142.250.1.108")

    def test_ports(self):
        with resolves_to("142.250.1.108"):
            for port in (143, 25, 22, 8080):
                with self.assertRaises(ProviderError):
                    hosts.checked_address("imap.example", port, hosts.IMAP_PORTS | hosts.SMTP_PORTS,
                                          allow=set())
            hosts.checked_address("smtp.example", 587, hosts.SMTP_PORTS, allow=set())

    def test_allowlist_from_env(self):
        with resolves_to("10.43.7.7"), mock.patch.dict(os.environ, {hosts.ALLOWLIST_ENV: "qa-mail, x"}):
            self.assertEqual(hosts.checked_address("QA-Mail", 993, hosts.IMAP_PORTS), "10.43.7.7")
            with self.assertRaises(ProviderError):           # ports still apply
                hosts.checked_address("qa-mail", 143, hosts.IMAP_PORTS)
            with self.assertRaises(ProviderError):
                hosts.checked_address("other", 993, hosts.IMAP_PORTS)


class Provider(unittest.TestCase):
    def test_connect_and_send_check_first(self):
        prov = ImapProvider("imap", guard=LoginGuard(), metrics=Metrics(), allow_hosts=set())
        acc = dc.replace(fake_account(), imap_host="nas.example", smtp_host="nas.example")
        with resolves_to("192.168.1.2"), mock.patch("imaplib.IMAP4_SSL.__init__") as imap_init, \
                mock.patch("smtplib.SMTP_SSL.__init__") as smtp_init:
            with self.assertRaises(ProviderError):
                prov.connect(acc, "pw")
            with self.assertRaises(ProviderError):
                prov.send(acc, "pw", b"x", ["a@example.com"])
        imap_init.assert_not_called()
        smtp_init.assert_not_called()


if __name__ == "__main__":
    unittest.main()
