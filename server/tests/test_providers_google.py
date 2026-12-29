#!/usr/bin/env python3
"""providers/google.py: codes, tokens, and XOAUTH2 at the mail servers."""
import base64
import dataclasses as dc
import io
import json
import os
import smtplib
import sys
import unittest
import urllib.error
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

from imapd_for_tests import ImapServer  # noqa: E402
from kevinmail import main  # noqa: E402
from kevinmail.fakes import fake_account  # noqa: E402
from kevinmail.interfaces import LoginFailed, ProviderError  # noqa: E402
from kevinmail.providers import google, smtp  # noqa: E402
from kevinmail.providers.guard import LoginGuard  # noqa: E402
from kevinmail.providers.imap import ImapProvider  # noqa: E402

SECRET = "google-oauth:lasting-key"


def id_token(**claims) -> str:
    """An unsigned id_token for alex@example.com, with some claims changed."""
    payload = {"aud": "our-client", "email": "alex@example.com", "email_verified": True, **claims}
    return "header.%s.signature" % base64.urlsafe_b64encode(
        json.dumps(payload).encode()).decode().rstrip("=")


class GoogleForTests:
    """Google's token address: remembers what was asked, gives set answers."""

    def __init__(self):
        self.asked = []
        self.refusal = None
        self.tokens_made = 0
        self.allowed = google.MAIL_SCOPE
        self.code_answer = {"access_token": "first", "expires_in": 3599,
                            "refresh_token": "lasting-key", "id_token": id_token(),
                            "scope": "openid email " + google.MAIL_SCOPE}

    def post(self, form):
        self.asked.append(form)
        if self.refusal:
            raise google.TokenRefused(self.refusal)
        if form["grant_type"] == "authorization_code":
            return self.code_answer
        self.tokens_made += 1
        return {"access_token": "access-%d" % self.tokens_made, "expires_in": 3599,
                "scope": self.allowed}


class Case(unittest.TestCase):
    def setUp(self):
        self.google = GoogleForTests()
        self.now = 0
        self.sign_in = google.GoogleSignIn("our-client", "our-secret", post=self.google.post,
                                           clock=lambda: self.now)


class Exchange(Case):
    def test_a_code_becomes_an_address_and_a_lasting_key(self):
        key = self.sign_in.exchange("one-time")
        self.assertEqual((key.email, key.secret), ("alex@example.com", SECRET))
        self.assertEqual(self.google.asked, [{
            "client_id": "our-client", "client_secret": "our-secret", "code": "one-time",
            "grant_type": "authorization_code", "redirect_uri": ""}])

    def test_answers_that_are_not_good_enough(self):
        cases = [
            {"scope": "openid email"},
            {"refresh_token": None},
            {"id_token": None},
            {"id_token": "a.b.c"},
            {"id_token": id_token(aud="someone-else")},
            {"id_token": id_token(email_verified=False)},
            {"id_token": id_token(email=None)},
        ]
        good_answer = self.google.code_answer
        for change in cases:
            with self.subTest(change=change):
                self.google.code_answer = {**good_answer, **change}
                with self.assertRaises(ProviderError):
                    self.sign_in.exchange("one-time")

    def test_a_used_code_and_a_wrong_server_secret_are_told_apart(self):
        self.google.refusal = "invalid_grant"
        with self.assertRaises(LoginFailed):
            self.sign_in.exchange("used")
        self.google.refusal = "invalid_client"
        with self.assertRaises(ProviderError) as caught:
            self.sign_in.exchange("one-time")
        self.assertNotIsInstance(caught.exception, LoginFailed)


class AccessToken(Case):
    def test_kept_until_shortly_before_it_ends(self):
        self.assertEqual(self.sign_in.access_token("lasting-key"), ("access-1", True))
        self.now = 3000
        self.assertEqual(self.sign_in.access_token("lasting-key"), ("access-1", False))
        self.now = 3400
        self.assertEqual(self.sign_in.access_token("lasting-key"), ("access-2", True))

    def test_each_account_has_its_own(self):
        self.sign_in.access_token("one")
        self.assertEqual(self.sign_in.access_token("two"), ("access-2", True))


    def test_whether_contacts_were_allowed(self):
        self.assertFalse(self.sign_in.allows_contacts("lasting-key"))
        self.google.allowed += " " + google.CONTACTS_SCOPE
        self.assertTrue(self.sign_in.allows_contacts("after-another-login"))
        self.assertTrue(self.sign_in.allows_contacts("after-another-login"))
        self.assertEqual(self.google.tokens_made, 2)


class Post(unittest.TestCase):
    """post_to_google, with only the network replaced."""

    def answer(self, outcome):
        opener = mock.Mock()
        opener.open.side_effect = [outcome]
        with mock.patch("urllib.request.build_opener", return_value=opener):
            return google.post_to_google({"code": "x"})

    def test_answers(self):
        self.assertEqual(self.answer(io.BytesIO(b'{"a": 1}')), {"a": 1})
        with self.assertRaises(google.TokenRefused):
            self.answer(self.http_error(400, b'{"error": "invalid_grant"}'))
        for outcome in (self.http_error(503, b"busy"), self.http_error(400, b"<html>"),
                        OSError("no route"), io.BytesIO(b"not json"), io.BytesIO(b"[]")):
            with self.subTest(outcome=outcome), self.assertRaises(ProviderError):
                self.answer(outcome)

    def http_error(self, code, body):
        return urllib.error.HTTPError(google.TOKEN_URL, code, "", {}, io.BytesIO(body))


class Imap(Case):
    def setUp(self):
        super().setUp()
        self.server = ImapServer(gmail=True)
        self.addCleanup(self.server.close)
        self.server.access_token = "access-1"
        self.guard = LoginGuard()
        self.provider = ImapProvider("gmail", ssl_context=self.server.client_context(),
                                     guard=self.guard, any_port=True,
                                     allow_hosts={"127.0.0.1"}, google=self.sign_in)
        self.account = dc.replace(fake_account(), imap_host="127.0.0.1",
                                  imap_port=self.server.port)

    def connect(self):
        self.provider.connect(self.account, SECRET).close()

    def test_signs_in_with_an_access_token(self):
        self.connect()
        self.assertEqual((self.server.logins, self.server.failed_logins), (1, 0))

    def test_an_app_password_still_works(self):
        self.provider.connect(self.account, "app-password").close()
        self.assertEqual((self.server.logins, self.google.asked), (1, []))

    def test_an_old_access_token_never_locks_the_account(self):
        self.connect()
        self.server.access_token = "access-2"        # Google ended the first one early
        with self.assertRaises(ProviderError) as caught:
            self.connect()
        self.assertNotIsInstance(caught.exception, LoginFailed)
        self.connect()
        self.assertEqual(self.server.logins, 2)

    def test_a_new_access_token_that_is_refused_locks(self):
        self.server.access_token = "another"
        for _ in range(2):
            with self.assertRaises(LoginFailed):
                self.connect()
        self.assertEqual(self.server.failed_logins, 1)

    def test_a_sign_in_ended_at_google_is_asked_for_once(self):
        self.google.refusal = "invalid_grant"
        for _ in range(2):
            with self.assertRaises(LoginFailed):
                self.connect()
        self.assertEqual(len(self.google.asked), 1)
        self.assertTrue(self.guard.is_locked(self.account.id, SECRET))

    def test_trouble_with_the_servers_own_key_does_not_lock(self):
        self.google.refusal = "invalid_client"
        with self.assertRaises(ProviderError):
            self.connect()
        self.assertFalse(self.guard.is_locked(self.account.id, SECRET))

    def test_a_server_without_a_google_client_says_so(self):
        self.provider.google = None
        with self.assertRaisesRegex(ProviderError, "not set up"):
            self.connect()


class SmtpServer(smtplib.SMTP):
    """smtplib's own AUTH code, with the network replaced by set answers."""
    access_token = "access-1"

    def __init__(self, *args, **kwargs):
        super().__init__()
        self.sock = mock.Mock()
        self.said = []
        self.delivered = []

    def ehlo_or_helo_if_needed(self):
        pass

    def docmd(self, cmd, args=""):
        self.said.append((cmd, args))
        if cmd != "AUTH":                              # the answer to the challenge
            return 535, b"5.7.8 refused"
        first = base64.b64decode(args.removeprefix("XOAUTH2 ")).decode()
        if first == "user=alex@example.com\x01auth=Bearer %s\x01\x01" % self.access_token:
            return 235, b"ok"
        return 334, base64.b64encode(b'{"status":"400"}')

    def sendmail(self, sender, recipients, data):
        self.delivered.append((sender, recipients))
        return {}

    def quit(self):
        self.sock = None


class Smtp(Case):
    def send(self, guard):
        servers = []

        def connect(*args, **kwargs):
            servers.append(SmtpServer())
            return servers[-1]
        account = fake_account()
        smtp.send(account, SECRET, b"x", ["dana@example.com"], guard=guard, smtp_ssl=connect,
                  google_login=google.GoogleLogin(self.sign_in, SECRET))
        return servers[0]

    def test_sends_with_an_access_token(self):
        server = self.send(LoginGuard())
        self.assertEqual(server.delivered, [("alex@example.com", ["dana@example.com"])])

    def test_an_old_access_token_gets_a_second_chance_and_a_new_one_locks(self):
        guard = LoginGuard()
        self.sign_in.access_token("lasting-key")
        with mock.patch.object(SmtpServer, "access_token", "another"):
            with self.assertRaises(ProviderError) as caught:
                self.send(guard)
            self.assertNotIsInstance(caught.exception, LoginFailed)
            with self.assertRaises(LoginFailed):
                self.send(guard)
        self.assertTrue(guard.is_locked("a_gmail", SECRET))


class Settings(unittest.TestCase):
    def test_both_or_none(self):
        both = {"KEVINMAIL_GOOGLE_CLIENT_ID": "id", "KEVINMAIL_GOOGLE_CLIENT_SECRET": "secret"}
        self.assertIsNone(main.build_google({}))
        self.assertEqual(main.build_google(both).client_id, "id")
        for name in both:
            with self.subTest(only=name), self.assertRaises(SystemExit):
                main.build_google({name: "x"})


if __name__ == "__main__":
    unittest.main()
