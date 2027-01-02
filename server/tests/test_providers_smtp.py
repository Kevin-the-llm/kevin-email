#!/usr/bin/env python3
"""providers/smtp.py: TLS always, the login guard, and size limits."""
import os
import smtplib
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

from kevinmail.fakes import fake_account  # noqa: E402
from kevinmail.interfaces import LoginFailed, MaybeSent, ProviderError, Refused  # noqa: E402
from kevinmail.providers import smtp  # noqa: E402
from kevinmail.providers.guard import LoginGuard  # noqa: E402


class Sock:
    def group(self):            # as Python 3.15's SSLSocket: no network probe
        return "X25519MLKEM768"


class FakeSMTP:
    instances = []

    def __init__(self, host, port, context=None, timeout=None):
        self.host, self.port, self.context = host, port, context
        self.starttls_called = False
        self.sent = []
        self.password_ok = "app-password"
        self.offers_starttls = True
        self.sock = Sock()
        FakeSMTP.instances.append(self)

    def ehlo(self):
        pass

    def has_extn(self, name):
        return self.offers_starttls

    def starttls(self, context=None):
        self.starttls_called = True

    def login(self, user, password):
        if password != self.password_ok:
            raise smtplib.SMTPAuthenticationError(535, b"bad")

    def sendmail(self, frm, to, data):
        self.sent.append((frm, to, data))
        return {}

    def quit(self):
        pass

    def close(self):
        pass


class NoStartTLS(FakeSMTP):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.offers_starttls = False


class Send(unittest.TestCase):
    def setUp(self):
        FakeSMTP.instances = []
        self.acc = fake_account()
        self.guard = LoginGuard()

    def send(self, acc=None, password="app-password", data=b"x", plain=FakeSMTP, **kw):
        groups = []
        smtp.send(acc or self.acc, password, data, ["a@example.com"], guard=self.guard,
                  smtp_ssl=FakeSMTP, smtp_plain=plain, on_group=groups.append, **kw)
        return FakeSMTP.instances[-1], groups

    def test_port_465_is_tls_from_the_start(self):
        s, groups = self.send()
        self.assertEqual(s.port, 465)
        self.assertEqual(s.sent, [("alex@example.com", ["a@example.com"], b"x")])
        self.assertEqual(groups, ["X25519MLKEM768"])

    def test_587_needs_starttls(self):
        import dataclasses as dc
        acc = dc.replace(self.acc, smtp_port=587)
        s, _ = self.send(acc)
        self.assertTrue(s.starttls_called)
        with self.assertRaises(ProviderError):
            self.send(acc, plain=NoStartTLS)
        self.assertEqual(FakeSMTP.instances[-1].sent, [])

    def test_refused_password_locks(self):
        with self.assertRaises(LoginFailed):
            self.send(password="wrong")
        n = len(FakeSMTP.instances)
        with self.assertRaises(LoginFailed):
            self.send(password="wrong")
        self.assertEqual(len(FakeSMTP.instances), n)       # never reached the server

    def test_too_many_attempts_does_not_lock(self):
        class Busy(FakeSMTP):
            def login(self, user, password):
                raise smtplib.SMTPAuthenticationError(454, b"4.7.0 Too many login attempts")
        with self.assertRaises(ProviderError) as cm:
            smtp.send(self.acc, "app-password", b"x", ["a@example.com"], guard=self.guard,
                      smtp_ssl=Busy)
        self.assertNotIsInstance(cm.exception, LoginFailed)
        self.assertFalse(self.guard.is_locked(self.acc.id, "app-password"))

    def test_a_busy_hour_of_sending(self):
        for _ in range(30):
            self.send()
        self.guard.before(self.acc.id, "app-password", "imap")   # IMAP budget untouched

    def test_a_line_that_breaks_while_sending_is_not_a_refusal(self):
        class Breaks(FakeSMTP):
            problem = None

            def sendmail(self, frm, to, data):
                raise self.problem
        refused = smtplib.SMTPSenderRefused(550, b"no", "alex@example.com")
        for problem, is_unclear in ((smtplib.SMTPServerDisconnected("gone"), True),
                                    (TimeoutError(), True), (refused, False)):
            with self.subTest(problem=problem):
                Breaks.problem = problem
                with self.assertRaises(ProviderError) as caught:
                    smtp.send(self.acc, "app-password", b"x", ["a@example.com"],
                              guard=self.guard, smtp_ssl=Breaks)
                self.assertEqual(isinstance(caught.exception, MaybeSent), is_unclear)

    def test_a_no_for_now_is_not_a_no_for_good(self):
        class SaysNo(FakeSMTP):
            problem = None

            def sendmail(self, frm, to, data):
                raise self.problem
        cases = ((smtplib.SMTPDataError(552, b"no"), True),
                 (smtplib.SMTPDataError(451, b"later"), False),
                 (smtplib.SMTPRecipientsRefused({"a@example.com": (550, b"no")}), True),
                 (smtplib.SMTPRecipientsRefused({"a@example.com": (450, b"later")}), False))
        for problem, is_final in cases:
            with self.subTest(problem=problem):
                SaysNo.problem = problem
                with self.assertRaises(ProviderError) as caught:
                    smtp.send(self.acc, "app-password", b"x", ["a@example.com"],
                              guard=self.guard, smtp_ssl=SaysNo)
                self.assertEqual(isinstance(caught.exception, Refused), is_final)

    def test_too_large(self):
        with self.assertRaises(smtp.TooLarge):
            self.send(data=b"x" * (smtp.MAX_BYTES + 1))

    def test_gmail_app_password_spaces(self):
        class Spacey(FakeSMTP):
            def login(self, user, password):
                if password != "abcdabcdabcdabcd":
                    raise smtplib.SMTPAuthenticationError(535, b"bad")
        FakeSMTP.instances = []
        smtp.send(self.acc, "abcd abcd abcd abcd", b"x", ["a@example.com"], guard=self.guard,
                  smtp_ssl=Spacey, gmail=True)


if __name__ == "__main__":
    unittest.main()
