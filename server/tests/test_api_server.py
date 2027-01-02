#!/usr/bin/env python3
"""The API end to end over real HTTP, on the fakes. Every JSON answer is
checked against shared/api/openapi.yaml.

Run: python3 -m unittest discover -s server/tests   (needs requirements-dev.txt)
"""
import dataclasses as dc
import datetime as dt
import http.client
import json
import socket
import time
import unittest
from unittest import mock

from test_api_helpers import DANA, ALEX, SPEC, ApiCase, check, message
from openapi_schema_validator import OAS30Validator

from kevinmail.api.auth import AuthUnavailable
from kevinmail.api.convert import same_mailbox_key
from kevinmail.api.server import ROUTES
from kevinmail import interfaces as i
from kevinmail.bookings.booking import Booking
from kevinmail.interfaces import KevinBusy, LoginFailed
from kevinmail.models import (
    Address, Briefing, Event, FollowUp, KevinMark, Nudge, ProviderKind, RawMessage, Verdict,
)
from kevinmail.providers.google import GoogleKey


class FakeGoogle:
    """Stands in for GoogleSignIn: one good code, one address."""
    client_id = "our-client"
    address = "alex@example.com"

    def exchange(self, code):
        if code != "good-code":
            raise LoginFailed("Google did not accept that login. Try again.")
        return GoogleKey(self.address, "lasting-key")


class RouteTableTest(unittest.TestCase):
    def test_every_path_in_openapi_is_served_and_nothing_else(self):
        spec = {(m.upper(), p) for p, ops in SPEC["paths"].items()
                for m in ops if m != "parameters"}
        served = {(m, t) for m, t, _ in ROUTES}
        self.assertEqual(spec, served)


class LoginTest(ApiCase, unittest.TestCase):
    def test_health_needs_no_login(self):
        code, body, _, _ = self.call("GET", "/v1/health", token=None)
        self.assertEqual((code, body), (200, {"ok": True}))
        check(self, "/v1/health", "GET", 200, body)

    def test_every_other_call_says_sign_in(self):
        for method, template, _ in ROUTES:
            if template == "/v1/health":
                continue
            path = template.replace("{", "x").replace("}", "")
            for token in (None, "not-a-login"):
                with self.subTest(route=template, method=method, token=token):
                    code, body, _, _ = self.call(method, path, token=token,
                                                 body={} if method in ("POST", "PUT") else None)
                    self.assertEqual(code, 401)
                    self.assertEqual(body, {"error": "sign in again"})
                    check(self, template, method, 401, body)

    def test_login_check_down_is_503_not_sign_out(self):
        def down(token):
            raise AuthUnavailable()
        self.auth.who = down
        code, body, r, _ = self.call("GET", "/v1/me")
        self.assertEqual(code, 503)
        self.assertEqual(body["code"], "login_check_down")
        self.assertEqual(r.getheader("Retry-After"), "30")
        check(self, "/v1/me", "GET", 503, body)

    def test_unknown_path_and_wrong_method(self):
        self.assertEqual(self.call("GET", "/v1/nope")[0], 404)
        code, _, r, _ = self.call("DELETE", "/v1/settings")
        self.assertEqual(code, 405)
        self.assertIn("GET", r.getheader("Allow"))

    def test_safe_headers(self):
        _, _, r, _ = self.call("GET", "/v1/me")
        self.assertEqual(r.getheader("Cache-Control"), "no-store")
        self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")
        self.assertNotIn("Python", r.getheader("Server"))


class AccountsTest(ApiCase, unittest.TestCase):
    def test_me(self):
        code, body, _, _ = self.call("GET", "/v1/me")
        self.assertEqual(code, 200)
        check(self, "/v1/me", "GET", 200, body)
        self.assertEqual(body["user"], {"id": "u_alex", "name": "Alex"})
        self.assertEqual([a["id"] for a in body["accounts"]], ["a_gmail"])
        self.assertNotIn("password", json.dumps(body))

    def test_add_gmail_fills_in_servers_and_never_returns_password(self):
        code, body, _, raw = self.call("POST", "/v1/accounts", {
            "kind": "gmail", "email": "alex2@example.com", "display_name": "Work",
            "username": "alex2@example.com", "password": "abcd efgh ijkl mnop"})
        self.assertEqual(code, 201)
        check(self, "/v1/accounts", "POST", 201, body)
        self.assertNotIn(b"abcd", raw)
        account = self.store.account("u_alex", body["id"])
        self.assertEqual((account.imap_host, account.smtp_host), ("imap.gmail.com", "smtp.gmail.com"))
        self.assertEqual(self.added, [account])
        self.assertEqual(self.store.password(body["id"]), "abcd efgh ijkl mnop")

    def test_add_refusals(self):
        good = {"kind": "imap", "email": "x@example.com", "display_name": "X",
                "username": "x", "password": "pw", "imap_host": "imap.example.com",
                "smtp_host": "smtp.example.com"}
        cases = [
            (dict(good, kind="proton_bridge"), 400),
            (dict(good, password="wrong"), 422),
            (dict(good, email="not an address"), 400),
            (dict(good, imap_host="bad host/"), 400),
            (dict(good, imap_port=70000), 400),
            (dict(good, imap_port=22), 400),
            (dict(good, smtp_port=25), 400),
            (dict(good, imap_host="localhost"), 400),
            (dict(good, imap_host="127.0.0.1"), 400),
            (dict(good, imap_host="10.43.0.1"), 400),
            (dict(good, imap_host="librechat.librechat.svc.cluster.local"), 400),
            (dict(good, smtp_host="intranet.example.com"), 400),
            (dict(good, imap_host="nowhere.example.com"), 422),
            (dict(good, email="alex@example.com"), 400),    # already added
            ([1, 2], 400),
        ]
        for body, want in cases:
            with self.subTest(body=body):
                code, out, _, _ = self.call("POST", "/v1/accounts", body)
                self.assertEqual(code, want)
                check(self, "/v1/accounts", "POST", want, out)
        self.assertEqual(self.call("POST", "/v1/accounts", good)[0], 201)
        qa = dict(good, email="qa@example.com", imap_host="qa-mail", smtp_host="qa-mail")
        self.assertEqual(self.call("POST", "/v1/accounts", qa)[0], 201, "allow-listed QA host")

    def sender_name(self):
        _, body, _, _ = self.call("GET", "/v1/me")
        return body["accounts"][0]["sender_name"]

    def test_the_name_is_the_one_on_earlier_mail(self):
        self.assertEqual(self.sender_name(), "Alex", "the login's name, before any sent mail")
        sent = message("m_sent", "t_sent", sender="alex@example.com", labels=("sent",))
        sent.from_ = Address("Alex@example.com", "Alex Rivera")
        self.store.upsert_message(RawMessage("a_gmail", "SENT", 90, b""), sent)
        self.assertEqual(self.sender_name(), "Alex Rivera")

    def test_sending_keeps_the_name_with_the_account(self):
        mail = {"account_id": "a_gmail", "to": [{"email": "dana@example.com"}], "subject": "Hi",
                "body_text": "Hi"}
        self.assertEqual(self.call("POST", "/v1/drafts", mail)[0], 201)
        self.assertEqual(self.store.account("u_alex", "a_gmail").sender_name, "Alex")

    def test_change_name_and_signature(self):
        path = "/v1/accounts/a_gmail/sender"
        wanted = {"sender_name": " Alex R. ", "signature": "Alex\n555-0100\n"}
        code, body, _, _ = self.call("PUT", path, wanted)
        check(self, "/v1/accounts/{accountId}/sender", "PUT", 200, body)
        self.assertEqual((code, body["sender_name"], body["signature"]),
                         (200, "Alex R.", "Alex\n555-0100"))
        self.assertEqual(self.sender_name(), "Alex R.")
        self.assertEqual(self.call("PUT", path, dict(wanted, sender_name="A\nBcc: x"))[0], 400)
        self.assertEqual(self.call("PUT", path, wanted, token=DANA)[0], 404)
        self.assertEqual(self.call("PUT", path, dict(wanted, sender_name=""))[0], 200)
        self.assertEqual(self.sender_name(), "", "an emptied name stays empty")

    def test_remove_only_your_own(self):
        code, body, _, _ = self.call("DELETE", "/v1/accounts/a_gmail", token=DANA)
        self.assertEqual(code, 404)
        check(self, "/v1/accounts/{accountId}", "DELETE", 404, body)
        self.assertEqual(self.call("DELETE", "/v1/accounts/a_gmail")[0], 204)
        self.assertEqual(self.store.accounts("u_alex"), [])

    def test_folders(self):
        code, body, _, _ = self.call("GET", "/v1/accounts/a_gmail/folders")
        self.assertEqual(code, 200)
        check(self, "/v1/accounts/{accountId}/folders", "GET", 200, body)
        self.assertEqual(self.call("GET", "/v1/accounts/a_dana/folders")[0], 404)


class GoogleSignInTest(ApiCase, unittest.TestCase):
    PATH = "/v1/google/sign-in"

    def setUp(self):
        super().setUp()
        self.google = FakeGoogle()
        self.parts.google = self.google
        self.switched = []
        self.parts.on_account_switched = self.switched.append

    def sign_in(self, code="good-code", **more):
        code, body, _, raw = self.call("POST", self.PATH, {"code": code, **more})
        check(self, self.PATH, "POST", code, body)
        self.assertNotIn(b"lasting-key", raw)
        self.assertNotIn("lasting-key", self.logs.getvalue())
        return code, body

    def test_client_id(self):
        code, body, _, _ = self.call("GET", self.PATH)
        self.assertEqual((code, body), (200, {"client_id": "our-client"}))
        check(self, self.PATH, "GET", 200, body)
        self.parts.google = None
        code, body, _, _ = self.call("GET", self.PATH)
        self.assertEqual((code, body), (200, {"client_id": None}))
        check(self, self.PATH, "GET", 200, body)
        self.assertEqual(self.sign_in()[0], 400)

    def test_whether_contacts_are_shared(self):
        path = "/v1/google/contacts"
        code, body, _, _ = self.call("GET", path)
        self.assertEqual((code, body), (200, {"shared": False}))
        self.parts.google_contacts = mock.Mock()
        self.parts.google_contacts.are_shared.return_value = True
        code, body, _, _ = self.call("GET", path)
        self.assertEqual((code, body), (200, {"shared": True}))
        check(self, path, "GET", 200, body)
        self.parts.google_contacts.are_shared.assert_called_once_with(["app-password"])

    def test_a_new_account_takes_its_address_from_google(self):
        self.google.address = "new@example.com"
        code, body = self.sign_in(display_name="Work")
        self.assertEqual(code, 201)
        self.assertEqual((body["email"], body["display_name"]), ("new@example.com", "Work"))
        account = self.store.account("u_alex", body["id"])
        self.assertEqual((account.username, account.imap_host),
                         ("new@example.com", "imap.gmail.com"))
        self.assertEqual(self.store.password(account.id), "google-oauth:lasting-key")
        self.assertEqual(self.added, [account])

    def test_an_account_that_is_there_switches_and_keeps_its_mail(self):
        code, body = self.sign_in(display_name="Not used")
        self.assertEqual((code, body["id"]), (200, "a_gmail"))
        self.assertNotEqual(body["display_name"], "Not used")
        self.assertEqual(len(self.store.accounts("u_alex")), 1)
        self.assertEqual(self.store.password("a_gmail"), "google-oauth:lasting-key")
        self.assertEqual(len(self.store.thread("u_alex", "t_cabin").messages), 2)
        self.assertEqual([account.id for account in self.switched], ["a_gmail"])
        self.assertEqual(self.added, [])

    def test_another_persons_account_is_never_switched(self):
        dana = self.store.account("u_dana", "a_dana")
        self.google.address = "only-dana@example.com"
        self.store.update_account(dc.replace(dana, email=self.google.address))
        self.assertEqual(self.sign_in()[0], 201)
        self.assertEqual(self.store.password("a_dana"), "pw")

    def test_the_old_password_stays_when_anything_fails(self):
        self.mailbox.refuse_password = "google-oauth:lasting-key"
        self.assertEqual(self.sign_in()[0], 422)
        self.assertEqual(self.sign_in(code="used-code")[0], 422)
        for body in ({}, {"code": ""}, {"code": 5}, {"code": "x" * 2001}, []):
            with self.subTest(body=body):
                self.assertEqual(self.call("POST", self.PATH, body)[0], 400)
        self.assertEqual(self.store.password("a_gmail"), "app-password")
        self.assertEqual(self.switched, [])

    def test_another_kind_of_account_is_not_switched(self):
        gmail = self.store.account("u_alex", "a_gmail")
        self.store.update_account(dc.replace(gmail, kind=ProviderKind.IMAP))
        self.assertEqual(self.sign_in()[0], 400)
        self.assertEqual(self.store.password("a_gmail"), "app-password")

    def test_gmail_addresses_written_differently_are_one_mailbox(self):
        self.assertEqual(same_mailbox_key("Alex.Doe@googlemail.com"),
                         same_mailbox_key("alexdoe@gmail.com"))
        self.assertNotEqual(same_mailbox_key("alex.doe@example.com"),
                            same_mailbox_key("alexdoe@example.com"))


class ThreadsTest(ApiCase, unittest.TestCase):
    def test_list_and_page(self):
        code, body, _, _ = self.call("GET", "/v1/threads?view=for_you&limit=1")
        self.assertEqual(code, 200)
        check(self, "/v1/threads", "GET", 200, body)
        self.assertEqual(len(body["threads"]), 1)
        self.assertTrue(body["next_cursor"])
        code, body2, _, _ = self.call("GET", "/v1/threads?view=for_you&limit=1&cursor="
                                      + body["next_cursor"])
        self.assertNotEqual(body["threads"][0]["id"], body2["threads"][0]["id"])

    def test_bad_queries(self):
        for q in ("", "view=nope", "view=folder", "view=all&folder=INBOX", "view=all&limit=0",
                  "view=all&limit=101", "view=all&limit=x", "view=all&limit=%C2%B2", "view=all&account=a_dana",
                  "view=all&view=unread"):
            with self.subTest(q=q):
                code, body, _, _ = self.call("GET", "/v1/threads?" + q)
                self.assertEqual(code, 400)
                check(self, "/v1/threads", "GET", 400, body)

    def test_people_only_see_their_own(self):
        _, body, _, _ = self.call("GET", "/v1/threads?view=all", token=DANA)
        self.assertEqual([t["id"] for t in body["threads"]], ["t_dana"])
        for path in ("/v1/threads/t_cabin", "/v1/messages/m1/attachments/att1"):
            self.assertEqual(self.call("GET", path, token=DANA)[0], 404)
        code, _, _, _ = self.call("POST", "/v1/threads/t_cabin/actions", {"action": "trash"},
                                  token=DANA)
        self.assertEqual(code, 404)
        self.assertEqual(self.call("POST", "/v1/messages/m1/verdict", {"verdict": "spam"},
                                   token=DANA)[0], 404)
        self.assertEqual(self.call("POST", "/v1/kevin/summary", {"thread_id": "t_cabin"},
                                   token=DANA)[0], 404)

    def test_thread(self):
        code, body, _, _ = self.call("GET", "/v1/threads/t_cabin")
        self.assertEqual(code, 200)
        check(self, "/v1/threads/{threadId}", "GET", 200, body)
        self.assertEqual([m["id"] for m in body["messages"]], ["m1", "m2"])
        self.assertNotIn("summary", body)
        self.assertTrue(body["messages"][0]["sender_verified"])
        self.assertEqual(self.call("GET", "/v1/threads/nope")[0], 404)

    def test_sender_verified_only_from_the_provider_for_the_from_domain(self):
        m = self.store.message("u_alex", "m1")
        cases = [
            ("mx.google.com; dmarc=pass header.from=example.com", True),
            ("mx.google.com; dmarc=fail (dmarc=pass) header.from=example.com", False),
            ("mx.evil.example; dmarc=pass header.from=example.com", False),
            ("mx.google.com; dmarc=pass header.from=other.example", False),
            ("mx.google.com; dmarc=fail header.from=example.com\n"
             "Authentication-Results: mx.google.com; dmarc=pass header.from=example.com", False),
            ("", False),
        ]
        for raw, want in cases:
            with self.subTest(raw=raw):
                m.auth_results = raw
                _, body, _, _ = self.call("GET", "/v1/threads/t_cabin")
                self.assertIs(body["messages"][0]["sender_verified"], want)

    def test_phishing_hides_html_until_safe(self):
        self.store.set_mark("m1", KevinMark(Verdict.PHISHING, "Odd link"))
        _, body, _, _ = self.call("GET", "/v1/threads/t_cabin")
        self.assertIsNone(body["messages"][0]["body_html"])
        self.assertEqual(body["messages"][1]["body_html"], "<p>hi</p>")
        code, mark, _, _ = self.call("POST", "/v1/messages/m1/verdict", {"verdict": "safe"})
        self.assertEqual((code, mark["verdict"]), (200, "safe"))
        _, body, _, _ = self.call("GET", "/v1/threads/t_cabin")
        self.assertEqual(body["messages"][0]["body_html"], "<p>hi</p>")

    def test_actions(self):
        code, body, _, _ = self.call("POST", "/v1/threads/t_cabin/actions", {"action": "star"})
        self.assertEqual(code, 200)
        check(self, "/v1/threads/{threadId}/actions", "POST", 200, body)
        self.assertTrue(body["starred"])
        for bad in ({"action": "explode"}, {"action": "move"}, {}):
            self.assertEqual(self.call("POST", "/v1/threads/t_cabin/actions", bad)[0], 400)
        got = [e for e in self.bus._log if e.event.type == "thread.updated"]
        self.assertEqual(len(got), 1)

    def test_reserved_names_are_no_labels(self):
        for name in ("Trash", "kevin/spam", "\\Inbox", "[Gmail]/Spam", "a*", "a//b", " "):
            with self.subTest(name=name):
                code, body, _, _ = self.call("POST", "/v1/threads/t_cabin/actions",
                                             {"action": "add_label", "label": name})
                self.assertEqual(code, 400)
        code, body, _, _ = self.call("POST", "/v1/threads/t_cabin/actions",
                                     {"action": "add_label", "label": "Trips"})
        self.assertEqual(code, 200)
        self.assertIn("Trips", body["labels"])

    def test_deleted_messages_are_left_out_of_a_thread(self):
        def shown(query=""):
            code, body, _, _ = self.call("GET", "/v1/threads/t_cabin" + query)
            check(self, "/v1/threads/{threadId}", "GET", 200, body)
            return [message["id"] for message in body["messages"]]

        self.store.set_flags("a_gmail", "m2", labels=["trash"])
        self.assertEqual(shown(), ["m1"])
        self.assertEqual(shown("?trash=true"), ["m2"])
        self.store.set_flags("a_gmail", "m1", labels=["trash"])
        self.assertEqual(shown(), ["m1", "m2"])
        code, _, _, _ = self.call("POST", "/v1/threads/t_cabin/actions", {"action": "restore"})
        self.assertEqual(code, 200)

    def test_json_only(self):
        code, _, _, _ = self.call("POST", "/v1/threads/t_cabin/actions",
                                  raw=b"action=star", ctype="application/x-www-form-urlencoded")
        self.assertEqual(code, 400)
        code, _, _, _ = self.call("POST", "/v1/threads/t_cabin/actions", raw=b"{nope")
        self.assertEqual(code, 400)


class VerdictTest(ApiCase, unittest.TestCase):
    def test_spam_moves_and_not_spam_brings_back(self):
        code, body, _, _ = self.call("POST", "/v1/messages/m3/verdict", {"verdict": "spam"})
        self.assertEqual(code, 200)
        check(self, "/v1/messages/{messageId}/verdict", "POST", 200, body)
        self.assertEqual(body["verdict"], "spam")
        self.assertEqual(self.store.message("u_alex", "m3").labels, ["Kevin/Spam"])
        self.assertEqual(self.registry.value("kevinmail_verdict_overruled_total",
                                             from_verdict="checking", to_verdict="spam"), 1)
        code, body, _, _ = self.call("POST", "/v1/messages/m3/verdict", {"verdict": "not_spam"})
        self.assertEqual(body["verdict"], "ok")
        self.assertEqual(self.store.message("u_alex", "m3").labels, ["INBOX"])
        self.assertTrue(self.store.is_known_sender("u_alex", "dana@example.com"))
        types = [e.event.type for e in self.bus._log]
        self.assertIn("mark.updated", types)

    def test_not_spam_trusts_only_a_real_sender(self):
        self.store.set_mark("m3", KevinMark(Verdict.PHISHING, "Odd link"))
        self.call("POST", "/v1/messages/m3/verdict", {"verdict": "not_spam"})
        self.assertFalse(self.store.is_known_sender("u_alex", "dana@example.com"))
        m = self.store.message("u_alex", "m2")
        m.auth_results = "mx.google.com; dmarc=fail header.from=example.com"
        self.store.set_mark("m2", KevinMark(Verdict.SPAM, "Prize"))
        self.call("POST", "/v1/messages/m2/verdict", {"verdict": "not_spam"})
        self.assertFalse(self.store.is_known_sender("u_alex", "dana@example.com"))

    def test_bad_verdict(self):
        self.assertEqual(self.call("POST", "/v1/messages/m3/verdict", {"verdict": "ok"})[0], 400)


class FilesTest(ApiCase, unittest.TestCase):
    def test_attachment_not_found(self):
        code, body, _, _ = self.call("GET", "/v1/messages/m1/attachments/att1")
        self.assertEqual(code, 404)    # the fake store keeps no attachment bytes

    def test_attachment_served_safely(self):
        self.store.attachment = lambda o, m, a: ('evil"\r\nX: y.html', "text/html", b"<script>")
        code, _, r, raw = self.call("GET", "/v1/messages/m1/attachments/att1")
        self.assertEqual((code, raw), (200, b"<script>"))
        self.assertTrue(r.getheader("Content-Disposition").startswith("attachment;"))
        self.assertNotIn("\r", r.getheader("Content-Disposition"))
        self.assertIn("sandbox", r.getheader("Content-Security-Policy"))

    def test_upload(self):
        code, body, _, _ = self.call("POST", "/v1/uploads?filename=../../map.pdf", raw=b"%PDF-",
                                     ctype="application/octet-stream")
        self.assertEqual(code, 201)
        check(self, "/v1/uploads", "POST", 201, body)
        self.assertEqual((body["filename"], body["size"]), ("map.pdf", 5))
        self.assertIsNone(self.parts.uploads.get("u_dana", body["id"]))
        self.assertEqual(self.call("POST", "/v1/uploads", raw=b"x",
                                   ctype="application/octet-stream")[0], 400)

    def test_upload_too_large(self):
        self.parts.uploads.max_file = 10
        code, _, _, _ = self.call("POST", "/v1/uploads?filename=a.bin", raw=b"x" * 11,
                                  ctype="application/octet-stream")
        self.assertEqual(code, 413)


class SendTest(ApiCase, unittest.TestCase):
    def mail(self, **kw):
        out = {"account_id": "a_gmail", "to": [{"email": "dana@example.com"}],
               "subject": "Dinner", "body_text": "Chili it is."}
        out.update(kw)
        return out

    def test_send_reply(self):
        code, body, _, _ = self.call("POST", "/v1/send", self.mail(in_reply_to="m2"))
        self.assertEqual(code, 200)
        check(self, "/v1/send", "POST", 200, body)
        self.assertEqual(body["thread_id"], "t_cabin")
        self.assertEqual(len(self.mailbox.sent), 1)

    def send_with_key(self, key="k1"):
        return self.call("POST", "/v1/send", self.mail(), headers={"Idempotency-Key": key})

    def test_the_same_key_sends_once(self):
        first, second = self.send_with_key(), self.send_with_key()
        self.assertEqual((first[0], second[0]), (200, 200))
        self.assertEqual(first[1], second[1])
        self.assertEqual(len(self.mailbox.sent), 1)
        self.assertEqual(self.send_with_key("k2")[0], 200)
        self.assertEqual(len(self.mailbox.sent), 2)

    def test_a_broken_line_is_never_tried_again(self):
        real_send = self.mailbox.send
        def breaks(owner_id, outgoing):
            raise i.MaybeSent("The connection broke while sending.")
        self.mailbox.send = breaks
        self.assertEqual(self.send_with_key()[1]["code"], "maybe_sent")
        self.mailbox.send = real_send
        self.assertEqual(self.send_with_key()[0], 409)
        self.assertEqual(self.mailbox.sent, [])

    def test_a_clean_refusal_can_be_tried_again(self):
        real_send = self.mailbox.send
        def refuses(owner_id, outgoing):
            raise i.ProviderError("No.")
        self.mailbox.send = refuses
        self.assertEqual(self.send_with_key()[0], 502)
        self.mailbox.send = real_send
        self.assertEqual(self.send_with_key()[0], 200)

    def test_a_fault_before_the_send_can_be_tried_again(self):
        real_send = self.mailbox.send
        def cannot_read_password(owner_id, outgoing):
            raise ValueError("wrong store key")
        self.mailbox.send = cannot_read_password
        self.assertEqual(self.send_with_key()[0], 500)
        self.mailbox.send = real_send
        self.assertEqual(self.send_with_key()[0], 200)

    def test_send_refusals(self):
        up = self.parts.uploads.put("u_dana", "a.txt", b"x")["id"]
        for bad in (self.mail(account_id="a_dana"), self.mail(to=[]),
                    self.mail(to=[{"email": "a@b"}, {"email": "no"}]),
                    self.mail(subject="a\r\nBcc: x@example.com"),
                    self.mail(to=[{"email": "dana@example.com\n"}]),
                    self.mail(cc=[{"email": "dana@example.com\r\nRCPT TO:<x@example.com>"}]),
                    self.mail(uploads=[up]), self.mail(in_reply_to="md"),
                    self.mail(body_text=None)):
            with self.subTest(body=bad):
                code, body, _, _ = self.call("POST", "/v1/send", bad)
                self.assertEqual(code, 400)
                check(self, "/v1/send", "POST", 400, body)
        self.assertEqual(self.mailbox.sent, [])

    def test_drafts(self):
        code, body, _, _ = self.call("POST", "/v1/drafts", self.mail())
        self.assertEqual(code, 201)
        check(self, "/v1/drafts", "POST", 201, body)
        did = body["id"]
        code, body, _, _ = self.call("PUT", "/v1/drafts/" + did, self.mail(subject="Dinner!"))
        self.assertEqual(code, 200)
        check(self, "/v1/drafts/{draftId}", "PUT", 200, body)
        self.assertEqual(self.call("PUT", "/v1/drafts/" + did, self.mail(), token=DANA)[0], 400)
        self.assertEqual(self.call("DELETE", "/v1/drafts/" + did, token=DANA)[0], 404)
        code, _, _, _ = self.call("POST", "/v1/send", dict(self.mail(), account_id="a_dana",
                                                           draft_id=did), token=DANA)
        self.assertEqual(code, 400)
        self.assertIn(did, self.mailbox.drafts, "someone else can't send away your draft")
        self.assertEqual(self.call("DELETE", "/v1/drafts/" + did)[0], 204)
        self.assertEqual(self.call("PUT", "/v1/drafts/" + did, self.mail())[0], 404)

    def test_a_formatted_draft_with_a_quote(self):
        mail = self.mail(formats=[{"start": 0, "end": 2, "style": "bold"}],
                         quote={"message_id": "m1", "start": 2})
        code, body, _, _ = self.call("POST", "/v1/drafts", mail)
        check(self, "/v1/drafts", "POST", 201, body)
        self.assertEqual((code, body["outgoing"]["formats"], body["outgoing"]["quote"]),
                         (201, mail["formats"], mail["quote"]))
        refused = [{"formats": [{"start": 0, "end": 9999, "style": "bold"}]},
                   {"formats": [{"start": 0, "end": 1, "style": "blink"}]},
                   {"quote": {"message_id": "m1", "start": 9999}},
                   {"quote": {"message_id": "m_dana", "start": 0}}]
        for change in refused:
            with self.subTest(change):
                self.assertEqual(self.call("POST", "/v1/drafts", dict(mail, **change))[0], 400)

    def test_a_draft_needs_no_recipient_but_a_sent_mail_does(self):
        unaddressed = self.mail(to=[])
        code, body, _, _ = self.call("POST", "/v1/drafts", unaddressed)
        self.assertEqual(code, 201)
        check(self, "/v1/drafts", "POST", 201, body)
        code, _, _, _ = self.call("PUT", "/v1/drafts/" + body["id"], unaddressed)
        self.assertEqual(code, 200)
        self.assertEqual(self.call("POST", "/v1/send", unaddressed)[0], 400)


class SearchTest(ApiCase, unittest.TestCase):
    def test_search(self):
        code, body, _, _ = self.call("GET", "/v1/search?q=bill&has_attachment=true&after=2026-01-01")
        self.assertEqual(code, 200)
        check(self, "/v1/search", "GET", 200, body)
        self.assertEqual([h["ref"]["message_id"] for h in body["hits"]], ["m3"])
        _, body, _, _ = self.call("GET", "/v1/search?q=bill", token=DANA)
        self.assertEqual(body["hits"], [])

    def test_store_snippet_and_bad_cursor(self):
        self.store.snippet = lambda text, q: ("bring dinner", [(6, 12)])
        _, body, _, _ = self.call("GET", "/v1/search?q=bill")
        self.assertEqual(body["hits"][0]["highlights"], [[6, 12]])

        class BadCursor(ValueError):
            pass

        def bad(*a, **k):
            raise BadCursor()
        self.store.search = bad
        self.store.threads = bad
        self.assertEqual(self.call("GET", "/v1/search?q=x&cursor=zz")[0], 400)
        self.assertEqual(self.call("GET", "/v1/threads?view=all&cursor=zz")[0], 400)

    def test_a_filter_needs_no_words(self):
        for query in ("has_attachment=true", "q=&label=Trips", "from=dana%40example.com",
                      "after=2026-01-01"):
            with self.subTest(query=query):
                code, body, _, _ = self.call("GET", "/v1/search?" + query)
                self.assertEqual(code, 200)
                check(self, "/v1/search", "GET", 200, body)

    def test_bad_search(self):
        for q in ("", "q=", "q=%20", "q=x&after=yesterday", "q=x&has_attachment=maybe",
                  "q=" + "x" * 501, "q=x&account=a_dana"):
            with self.subTest(q=q[:40]):
                self.assertEqual(self.call("GET", "/v1/search?" + q)[0], 400)


class ContactsTest(ApiCase, unittest.TestCase):
    def test_people_written_to_are_listed_for_their_own_person_only(self):
        sent = message("m9", "t_sent", labels=("sent",))
        self.store.upsert_message(RawMessage("a_gmail", "Sent", 9, b""), sent)
        code, body, _, _ = self.call("GET", "/v1/contacts")
        self.assertEqual(code, 200)
        check(self, "/v1/contacts", "GET", 200, body)
        self.assertEqual(body, {"contacts": [{"email": "alex@example.com", "name": "Alex"}]})
        _, body, _, _ = self.call("GET", "/v1/contacts", token=DANA)
        self.assertEqual(body, {"contacts": []})

    def test_google_contacts_come_from_the_persons_own_accounts(self):
        asked = []

        class OneContact:
            def of(self, secrets):
                asked.extend(secrets)
                return [Address("sam@example.com", "Sam")]
        self.parts.google_contacts = OneContact()
        _, body, _, _ = self.call("GET", "/v1/contacts")
        check(self, "/v1/contacts", "GET", 200, body)
        self.assertEqual(body, {"contacts": [{"email": "sam@example.com", "name": "Sam"}]})
        self.assertEqual(asked, ["app-password"])


class KevinTest(ApiCase, unittest.TestCase):
    def test_summary_is_kept_with_the_thread(self):
        code, body, _, _ = self.call("POST", "/v1/kevin/summary", {"thread_id": "t_cabin"})
        self.assertEqual(code, 200)
        check(self, "/v1/kevin/summary", "POST", 200, body)
        _, t, _, _ = self.call("GET", "/v1/threads/t_cabin")
        self.assertEqual(t["summary"], body)
        _, t, _, _ = self.call("GET", "/v1/threads/t_cabin", token=ALEX)
        self.assertIsNotNone(t["summary"])

    def test_replies_write_proofread(self):
        code, body, _, _ = self.call("POST", "/v1/kevin/replies", {"thread_id": "t_cabin"})
        check(self, "/v1/kevin/replies", "POST", code, body)
        self.assertEqual(len(body["replies"]), 3)
        code, body, _, _ = self.call("POST", "/v1/kevin/write",
                                     {"instruction": "shorter", "draft": " hi ", "thread_id": "t_cabin"})
        self.assertEqual((code, body), (200, {"text": "hi"}))
        self.assertEqual(self.call("POST", "/v1/kevin/write", {"instruction": "shorter"})[0], 400)
        self.assertEqual(self.call("POST", "/v1/kevin/write",
                                   {"instruction": "write", "prompt": "x", "thread_id": "md"})[0], 400)
        code, body, _, _ = self.call("POST", "/v1/kevin/proofread", {"text": "teh"})
        check(self, "/v1/kevin/proofread", "POST", code, body)
        self.assertEqual(self.call("POST", "/v1/kevin/proofread", {"text": "x" * 20001})[0], 400)

    def test_busy(self):
        self.kevin.busy = True
        for path, body in (("/v1/kevin/summary", {"thread_id": "t_cabin"}),
                           ("/v1/kevin/replies", {"thread_id": "t_cabin"}),
                           ("/v1/kevin/write", {"instruction": "write", "prompt": "x"}),
                           ("/v1/kevin/proofread", {"text": "x"})):
            with self.subTest(path=path):
                code, out, _, _ = self.call("POST", path, body)
                self.assertEqual(code, 503)
                self.assertEqual(out["code"], "kevin_busy")
                check(self, path, "POST", 503, out)

    def test_kevin_refuses_a_request_as_400(self):
        def bad(*a):
            raise ValueError("Nothing to proofread.")
        self.kevin.proofread = bad
        self.kevin.write = bad
        code, body, _, _ = self.call("POST", "/v1/kevin/proofread", {"text": " "})
        self.assertEqual((code, body), (400, {"error": "Nothing to proofread."}))
        self.assertEqual(self.call("POST", "/v1/kevin/write",
                                   {"instruction": "write", "prompt": "x"})[0], 400)

    def test_busy_subclasses_are_503(self):
        class KevinNotSetUp(KevinBusy):
            pass

        def down(*a):
            raise KevinNotSetUp("no entry")
        self.kevin.summarize = down
        self.assertEqual(self.call("POST", "/v1/kevin/summary", {"thread_id": "t_cabin"})[0], 503)

    def test_later_features(self):
        code, body, _, _ = self.call("GET", "/v1/briefing")
        self.assertEqual(code, 404)
        check(self, "/v1/briefing", "GET", 404, body)

    def test_todays_briefing(self):
        made_at = dt.datetime(2026, 12, 5, 14, tzinfo=dt.timezone.utc)
        self.parts.todays_briefing = lambda owner_id: Briefing(made_at, "Answer Dana first.", 1, 4, 2)
        code, body, _, _ = self.call("GET", "/v1/briefing")
        self.assertEqual(code, 200)
        check(self, "/v1/briefing", "GET", 200, body)
        self.assertEqual((body["text"], body["needs_you"]), ("Answer Dana first.", 1))


class BookingsTest(ApiCase, unittest.TestCase):
    PATH = "/v1/threads/t_cabin/bookings"
    SPEC_PATH = "/v1/threads/{threadId}/bookings"

    def find(self, *found):
        """Turns the calendar on, with a finder that finds these."""
        self.parts.calendar_address = "https://calendar.example.com"
        self.parts.bookings = mock.Mock()
        self.parts.bookings.find.return_value = list(found)

    def test_no_calendar(self):
        code, body, _, _ = self.call("GET", self.PATH)
        check(self, self.SPEC_PATH, "GET", code, body)
        self.assertEqual((code, body), (200, {"calendar_address": None, "bookings": []}))

    def test_times_and_whole_days(self):
        self.find(Booking("Flight", dt.datetime(2027, 3, 4, 20, 15), None, "America/Chicago", "America/New_York"),
                  Booking("Stay", dt.date(2027, 3, 4), dt.date(2027, 3, 7)))
        code, body, _, _ = self.call("GET", self.PATH)
        check(self, self.SPEC_PATH, "GET", code, body)
        flight, stay = body["bookings"]
        self.assertEqual((flight["start"], flight["end"]), ("2027-03-04T20:15", None))
        self.assertEqual((stay["start"], stay["end"]), ("2027-03-04", "2027-03-08"))

    def test_someone_elses_thread(self):
        self.find()
        self.assertEqual(self.call("GET", "/v1/threads/t_dana/bookings")[0], 404)
        self.parts.bookings.find.assert_not_called()

    def test_busy(self):
        self.find()
        self.parts.bookings.find.side_effect = KevinBusy("busy")
        code, body, _, _ = self.call("GET", self.PATH)
        self.assertEqual((code, body["code"]), (503, "kevin_busy"))


class NudgesTest(ApiCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        sent = message("m_sent", "t_fence", subject="Fence", sender="alex@example.com")
        self.parts.nudges = mock.Mock()
        self.parts.nudges.open_nudges.return_value = [
            Nudge(sent, FollowUp(True, "You asked Sam", "Any news on the fence?"))]

    def test_list(self):
        code, body, _, _ = self.call("GET", "/v1/nudges")
        check(self, "/v1/nudges", "GET", 200, body)
        self.assertEqual((code, body["nudges"][0]["text"]), (200, "Any news on the fence?"))
        self.parts.nudges.open_nudges.assert_called_once_with("u_alex")

    def test_dismiss(self):
        self.assertEqual(self.call("DELETE", "/v1/nudges/m_sent")[0], 204)
        self.parts.nudges.dismiss.assert_called_once_with("u_alex", "m_sent")
        self.parts.nudges.dismiss.side_effect = i.NotFound("m_sent")
        self.assertEqual(self.call("DELETE", "/v1/nudges/m_sent")[0], 404)

    def test_a_server_without_them_has_none(self):
        self.parts.nudges = None
        self.assertEqual(self.call("GET", "/v1/nudges")[1], {"nudges": []})
        self.assertEqual(self.call("DELETE", "/v1/nudges/m_sent")[0], 404)

    def test_an_older_app_keeps_the_switch(self):
        body = self.call("GET", "/v1/settings")[1]
        self.assertTrue(body["nudges"])
        self.call("PUT", "/v1/settings", dict(body, nudges=False))
        older_app = {name: value for name, value in body.items() if name != "nudges"}
        self.assertFalse(self.call("PUT", "/v1/settings", older_app)[1]["nudges"])

    def test_swipes_and_shortcuts(self):
        body = self.call("GET", "/v1/settings")[1]
        older_app = {name: value for name, value in body.items()
                     if not name.startswith("swipe") and name != "keyboard_shortcuts"}
        chosen = dict(body, swipe_left="delete", swipe_right="none", keyboard_shortcuts=False)
        self.assertEqual(self.call("PUT", "/v1/settings", chosen)[1], chosen)
        self.assertEqual(self.call("PUT", "/v1/settings", older_app)[1], chosen)
        self.assertEqual(self.call("PUT", "/v1/settings", dict(body, swipe_left="eat"))[0], 400)


class SettingsTest(ApiCase, unittest.TestCase):
    def test_get_put(self):
        code, body, _, _ = self.call("GET", "/v1/settings")
        check(self, "/v1/settings", "GET", code, body)
        body["theme"] = "dark"
        code, body2, _, _ = self.call("PUT", "/v1/settings", body)
        self.assertEqual((code, body2), (200, body))
        _, other, _, _ = self.call("GET", "/v1/settings", token=DANA)
        self.assertEqual(other["theme"], "system")

    def test_bad(self):
        good = {"background_reading": True, "spam_protection": True, "briefing": True,
                "briefing_time": "08:00", "theme": "system"}
        for bad in (dict(good, briefing_time="25:00"), dict(good, theme="pink"),
                    dict(good, briefing="yes"), dict(good, spam_level="loose"),
                    dict(good, phishing_level="loose"), {}):
            self.assertEqual(self.call("PUT", "/v1/settings", bad)[0], 400)

    def test_spam_level(self):
        body = self.call("GET", "/v1/settings")[1]
        self.assertEqual((body["spam_level"], body["spam_protection"]), ("normal", True))
        body["spam_level"] = "off"
        code, saved, _, _ = self.call("PUT", "/v1/settings", body)
        check(self, "/v1/settings", "PUT", code, saved)
        self.assertEqual((saved["spam_level"], saved["spam_protection"]), ("off", False))

    def test_phishing_level_is_apart_from_spam_level(self):
        body = self.call("GET", "/v1/settings")[1]
        self.assertEqual(body["phishing_level"], "normal")
        code, saved, _, _ = self.call("PUT", "/v1/settings", dict(body, phishing_level="off"))
        check(self, "/v1/settings", "PUT", code, saved)
        self.assertEqual((saved["phishing_level"], saved["spam_level"]), ("off", "normal"))
        older_app = dict(body, theme="dark")
        del older_app["phishing_level"]
        self.assertEqual(self.call("PUT", "/v1/settings", older_app)[1]["phishing_level"], "off")

    def test_an_older_app_switch_keeps_the_level(self):
        body = self.call("GET", "/v1/settings")[1]
        self.call("PUT", "/v1/settings", dict(body, spam_level="relaxed"))
        older_app = {"background_reading": True, "spam_protection": True, "briefing": True,
                     "briefing_time": "08:00", "theme": "system"}
        self.assertEqual(self.call("PUT", "/v1/settings", older_app)[1]["spam_level"], "relaxed")
        switched_off = dict(older_app, spam_protection=False)
        self.assertEqual(self.call("PUT", "/v1/settings", switched_off)[1]["spam_level"], "off")
        self.assertEqual(self.call("PUT", "/v1/settings", older_app)[1]["spam_level"], "normal")


class ConnectionTest(ApiCase, unittest.TestCase):
    def test_post_quantum_over_vpn(self):
        code, body, _, _ = self.call("GET", "/v1/connection", headers={
            "X-SSL-Curve": "X25519MLKEM768", "X-Real-IP": "10.13.13.5"})
        self.assertEqual(code, 200)
        check(self, "/v1/connection", "GET", 200, body)
        self.assertEqual(body, {"tls_group": "X25519MLKEM768", "post_quantum": True, "via": "vpn"})
        self.assertEqual(self.registry.value("kevinmail_client_pq_total", post_quantum="true"), 1)

    def test_classic_at_home(self):
        _, body, _, _ = self.call("GET", "/v1/connection", headers={
            "X-SSL-Curve": "X25519", "X-Real-IP": "192.168.1.20"})
        self.assertEqual(body, {"tls_group": "X25519", "post_quantum": False, "via": "home"})


class EventsTest(ApiCase, unittest.TestCase):
    def open_stream(self, token=ALEX, last=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Authorization": "Bearer " + token}
        if last:
            h["Last-Event-ID"] = last
        conn.request("GET", "/v1/events", headers=h)
        r = conn.getresponse()
        self.assertEqual(r.status, 200)
        self.assertEqual(r.getheader("Content-Type"), "text/event-stream")
        self.addCleanup(conn.close)
        return r

    def read_event(self, r):
        """The next event, skipping comments and the retry line."""
        lines = []
        while True:
            line = r.fp.readline().decode()
            if line == "\n":
                if any(x.startswith("data: ") for x in lines):
                    break
                lines = []
                continue
            lines.append(line.rstrip("\n"))
        eid = next(x[4:] for x in lines if x.startswith("id: "))
        data = json.loads(next(x[6:] for x in lines if x.startswith("data: ")))
        self.assertEqual(eid, data["id"])
        schema = dict(SPEC["components"]["schemas"]["Event"])
        OAS30Validator(dict(schema, components=SPEC["components"])).validate(data)
        return data

    def test_live_and_scoped(self):
        r = self.open_stream()
        time.sleep(0.1)
        self.bus.publish(Event(type="thread.new", owner_id="u_dana", thread_id="t_dana"))
        self.bus.publish(Event(type="mark.updated", owner_id="u_alex", account_id="a_gmail",
                               thread_id="t_bill", message_id="m3",
                               mark=KevinMark(Verdict.SPAM, "Prize")))
        e = self.read_event(r)
        self.assertEqual((e["type"], e["thread_id"], e["mark"]["verdict"]),
                         ("mark.updated", "t_bill", "spam"))
        self.assertEqual(self.registry.value("kevinmail_event_streams"), 1)

    def test_replay_and_resync(self):
        self.bus.publish(Event(type="thread.new", owner_id="u_alex", thread_id="t_a"))
        first = self.bus._log[-1].id
        self.bus.publish(Event(type="thread.new", owner_id="u_alex", thread_id="t_b"))
        e = self.read_event(self.open_stream(last=str(first)))
        self.assertEqual(e["thread_id"], "t_b")
        e = self.read_event(self.open_stream(last="12"))     # before this process started
        self.assertEqual(e["type"], "resync")

    def test_streams_per_person_are_capped(self):
        self.parts.max_streams_per_owner = 2
        self.open_stream()
        self.open_stream()
        time.sleep(0.1)
        code, body, _, _ = self.call("GET", "/v1/events")
        self.assertEqual(code, 503)
        self.open_stream(token=DANA)       # someone else is unaffected

    def test_keepalive_and_revoked_login_ends_stream(self):
        r = self.open_stream()
        self.assertEqual(r.fp.readline(), b"retry: 5000\n")
        r.fp.readline()
        self.assertEqual(r.fp.readline(), b": keepalive\n")
        real = self.auth.who
        self.auth.who = lambda t: (_ for _ in ()).throw(AuthUnavailable())
        self.assertEqual(r.fp.readline(), b"\n")
        self.assertEqual(r.fp.readline(), b": keepalive\n", "kept open while LibreChat is down")
        self.auth.who = real
        del self.auth.tokens[ALEX]
        deadline = time.time() + 3
        while r.fp.readline() and time.time() < deadline:
            pass
        self.assertLess(time.time(), deadline, "the stream should end")


class MetricsTest(ApiCase, unittest.TestCase):
    def test_pq_series_exist_from_the_start(self):
        text = self.registry.text()
        self.assertIn('kevinmail_client_pq_total{post_quantum="false"} 0', text)

    def test_route_metrics_use_templates(self):
        self.call("GET", "/v1/threads/t_cabin")
        self.call("GET", "/v1/threads/zzz")
        # Counted just after the answer goes out: give the handler a moment.
        deadline = time.time() + 2
        while time.time() < deadline and not self.registry.value(
                "kevinmail_http_requests_total", route="/v1/threads/{threadId}", code="404"):
            time.sleep(0.01)
        self.assertEqual(self.registry.value("kevinmail_http_requests_total",
                                             route="/v1/threads/{threadId}", code="200"), 1)
        self.assertEqual(self.registry.value("kevinmail_http_requests_total",
                                             route="/v1/threads/{threadId}", code="404"), 1)
        self.assertNotIn("t_cabin", self.registry.text())


class RobustnessTest(ApiCase, unittest.TestCase):
    def test_oversized_json_refused_without_reading(self):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        s.sendall(b"PUT /v1/settings HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer alex-token\r\n"
                  b"Content-Type: application/json\r\nContent-Length: 99999999\r\n\r\n")
        self.assertIn(b" 413 ", s.recv(200))
        s.close()

    def test_logs_hold_no_mail_words(self):
        self.call("POST", "/v1/send", {"account_id": "a_gmail", "subject": "Secret plans",
                                       "to": [{"email": "sam@example.com"}], "body_text": "Chili"})
        self.call("GET", "/v1/threads/t_cabin")
        self.call("POST", "/v1/messages/m1/verdict", {"verdict": "spam"})
        self.call("GET", "/v1/search?q=cabin")
        logs = self.logs.getvalue()
        self.assertIn('"event": "sent"', logs)
        for word in ("@example.com", "Secret", "Chili", "Cabin", "cabin", "alex-token", "m1"):
            self.assertNotIn(word, logs)

    def test_crash_mid_stream_writes_no_second_response(self):
        def boom(*a):
            raise RuntimeError("x")
        self.bus.wait = boom
        code, _, _, raw = self.call("GET", "/v1/events")
        self.assertEqual(code, 200)
        self.assertNotIn(b"HTTP/1", raw)
        self.assertNotIn(b"Something went wrong", raw)

    def test_account_password_is_never_logged_or_echoed(self):
        secret = "hunter2-app-password"
        for body in ({"kind": "gmail", "email": "j2@example.com", "display_name": "J",
                      "username": "j2", "password": secret},
                     {"kind": "imap", "email": "j3@example.com", "display_name": "J",
                      "username": "j3", "password": secret, "imap_host": "10.0.0.1",
                      "smtp_host": "smtp.example.com"},
                     {"kind": "gmail", "email": "j4@example.com", "display_name": "J",
                      "username": "j4", "password": "wrong"},
                     {"kind": "nope", "password": secret}):
            _, _, _, raw = self.call("POST", "/v1/accounts", body)
            self.assertNotIn(secret.encode(), raw)
        self.assertNotIn(secret, self.logs.getvalue())
        self.assertNotIn("wrong", self.logs.getvalue())

    def test_crash_answers_500_without_details(self):
        def boom(*a, **k):
            raise RuntimeError("Dear Alex, secret words")
        self.store.settings = boom
        code, body, _, raw = self.call("GET", "/v1/settings")
        self.assertEqual(code, 500)
        self.assertNotIn(b"secret", raw)
        self.assertNotIn("secret", self.logs.getvalue())


if __name__ == "__main__":
    unittest.main()
