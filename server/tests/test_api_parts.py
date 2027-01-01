#!/usr/bin/env python3
"""The API's parts on their own: login checks, the event bus, the metrics
registry, uploads, and main.py's start-up rules."""
import base64
import io
import os
import tempfile
import types
import json
import ssl
import threading
import time
import unittest
from unittest import mock
import urllib.error

import test_api_helpers  # noqa: F401 -- puts server/ on sys.path

from kevinmail import main
from kevinmail.api.auth import (
    AuthUnavailable, LibreChatAuth, check_chat_url, old_owner_key, owner_moves, parse_owners,
)
from kevinmail.api.hosts import PrivateHost, check_mail_host
from kevinmail.api.connection import is_post_quantum
from kevinmail.api.events import MemoryEventBus
from kevinmail.api.prom import LabelDictMeter, Registry
from kevinmail.api.server import make_metrics
from kevinmail.api.uploads import TooLarge, Uploads, safe_filename
from kevinmail.interfaces import ProviderError
from kevinmail.kevin.service import MailKevin
from kevinmail.models import Event
from kevinmail.store.sqlite_store import SqliteStore
from kevinmail.sync.mailbox import ImapMailbox


class FakeChat:
    """Stands in for urllib.request.urlopen against LibreChat."""

    def __init__(self):
        self.users = {"good": {"email": "Alex@example.com", "name": "Alex"},
                      "kid": {"email": "kid@example.com", "name": "Kid"},
                      "namesake": {"email": "alex@evil.example", "name": "Alex"},
                      "underscore": {"email": "alex_@example.com", "name": "Alex"}}
        self.calls = 0
        self.down = False

    def __call__(self, req, timeout):
        self.calls += 1
        assert req.full_url == "https://chat.example/api/user"
        token = req.get_header("Authorization")[7:]
        if self.down:
            raise urllib.error.HTTPError(req.full_url, 502, "bad gateway", {}, None)
        if token not in self.users:
            raise urllib.error.HTTPError(req.full_url, 401, "no", {}, None)
        return io.BytesIO(json.dumps(self.users[token]).encode())


class AuthTest(unittest.TestCase):
    def setUp(self):
        self.chat = FakeChat()
        self.now = [1000.0]
        self.auth = LibreChatAuth("https://chat.example/", parse_owners(" alex@example.com, "),
                                  opener=self.chat, clock=lambda: self.now[0])

    def test_old_owner_key(self):
        self.assertEqual(old_owner_key("Alex.Morgan@x.com"), "alex-morgan")

    def test_only_an_old_id_with_one_owner_moves(self):
        moves = owner_moves({"alex.morgan@x.com", "sam@x.com", "sam@other.example"})
        self.assertEqual(moves, {"u_alex-morgan": "u_alex.morgan@x.com"})

    def test_listed_owner_gets_in_and_is_cached(self):
        owner = self.auth.who("good")
        self.assertEqual((owner.id, owner.name), ("u_alex@example.com", "Alex"))
        self.auth.who("good")
        self.assertEqual(self.chat.calls, 1)
        self.now[0] += 61
        self.auth.who("good")
        self.assertEqual(self.chat.calls, 2)

    def test_unlisted_and_bad_logins(self):
        self.assertIsNone(self.auth.who("kid"))       # valid login, not a mail owner
        self.assertIsNone(self.auth.who("nope"))
        self.assertIsNone(self.auth.who(""))
        self.assertIsNone(self.auth.who("x" * 5000))
        calls = self.chat.calls
        self.auth.who("nope")
        self.assertEqual(self.chat.calls, calls, "a refusal is remembered briefly")

    def test_chat_url_must_be_private(self):
        for ok in ("https://kevin.example.com", "http://librechat.librechat.svc.cluster.local:3080"):
            check_chat_url(ok)
        for bad in ("http://kevin.example.com", "http://librechat.evil.example/.svc", "ftp://x", ""):
            with self.assertRaises(ValueError):
                check_chat_url(bad)

    def test_namesakes_get_nothing(self):
        self.assertIsNone(self.auth.who("namesake"))
        self.assertIsNone(self.auth.who("underscore"))

    def test_owner_list(self):
        self.assertEqual(parse_owners(" Alex@Example.com ,dana@example.com"),
                         {"alex@example.com", "dana@example.com"})
        with self.assertRaises(ValueError):
            parse_owners("alex")
        # Namesakes at two domains are two people now.
        self.assertEqual(len(parse_owners("alex@a.example,alex@b.example")), 2)

    def test_chat_trouble_is_not_a_sign_out(self):
        self.chat.down = True
        with self.assertRaises(AuthUnavailable):
            self.auth.who("good")
        self.chat.down = False
        self.assertEqual(self.auth.who("good").id, "u_alex@example.com")

    def test_token_is_not_kept(self):
        self.auth.who("good")
        self.assertNotIn("good", repr(self.auth._cache))


class EventBusTest(unittest.TestCase):
    def setUp(self):
        self.now = [1_800_000_000.0]
        self.bus = MemoryEventBus(clock=lambda: self.now[0])

    def pub(self, owner="u_alex", **kw):
        self.bus.publish(Event(type="thread.new", owner_id=owner, **kw))
        return self.bus._log[-1].id

    def test_replay_keeps_the_events_own_time(self):
        import datetime as dt
        when = dt.datetime(2026, 12, 5, 9, 0, tzinfo=dt.timezone.utc)
        self.bus.publish(Event(type="thread.new", owner_id="u_alex", at=when))
        self.assertEqual(self.bus._log[-1].at, when)

    def test_ids_grow_even_in_the_same_millisecond(self):
        a, b = self.pub(), self.pub()
        self.assertGreater(b, a)

    def test_wait_is_scoped_and_times_out(self):
        start, _ = self.bus.start("u_alex", None)
        self.pub(owner="u_dana")
        got, after = self.bus.wait("u_alex", start, timeout=0.05)
        self.assertEqual(got, [])
        self.assertGreater(after, start)

    def test_wait_wakes_on_publish(self):
        start, _ = self.bus.start("u_alex", None)
        threading.Timer(0.05, lambda: self.pub(thread_id="t1")).start()
        t0 = time.monotonic()
        got, _ = self.bus.wait("u_alex", start, timeout=5)
        self.assertLess(time.monotonic() - t0, 2)
        self.assertEqual(got[0].event.thread_id, "t1")

    def test_replay_and_resync(self):
        a = self.pub(thread_id="t1")
        self.pub(thread_id="t2")
        after, resync = self.bus.start("u_alex", str(a))
        self.assertIsNone(resync)
        got, _ = self.bus.wait("u_alex", after, timeout=0)
        self.assertEqual([s.event.thread_id for s in got], ["t2"])
        for stale in ("5", "nonsense", str(10 ** 15)):
            _, resync = self.bus.start("u_alex", stale)
            self.assertEqual(resync.event.type, "resync")

    def test_kept_for_a_day(self):
        a = self.pub()
        self.now[0] += 25 * 3600
        self.pub()
        self.assertEqual(len(self.bus._log), 1)
        _, resync = self.bus.start("u_alex", str(a - 1))
        self.assertEqual(resync.event.type, "resync")

    def test_subscribe_protocol(self):
        self.pub(thread_id="t1")
        it = self.bus.subscribe("u_alex", str(self.bus._floor))
        eid, e = next(it)
        self.assertEqual(e.thread_id, "t1")


class RegistryTest(unittest.TestCase):
    def test_only_contract_names_and_labels(self):
        r = Registry()
        with self.assertRaises(KeyError):
            r.inc("kevinmail_made_up_total")
        with self.assertRaises(ValueError):
            r.inc("kevinmail_http_requests_total", route="/v1/me")
        with self.assertRaises(TypeError):
            r.set("kevinmail_http_requests_total", 1, route="/v1/me", code="200")
        with self.assertRaises(ValueError):
            r.inc("kevinmail_http_requests_total", route="dana@example.com hi", code="200")

    def test_zero_exports_a_series_before_its_first_event(self):
        registry = Registry()
        registry.zero("kevinmail_imap_login_total", account="a_x", result="refused")
        self.assertIn('kevinmail_imap_login_total{account="a_x",result="refused"} 0', registry.text())
        registry.inc("kevinmail_imap_login_total", account="a_x", result="refused")
        registry.zero("kevinmail_imap_login_total", account="a_x", result="refused")
        self.assertEqual(registry.value("kevinmail_imap_login_total",
                                        account="a_x", result="refused"), 1)

    def test_text_format(self):
        r = Registry()
        r.inc("kevinmail_http_requests_total", route="/v1/me", code="200")
        r.observe("kevinmail_http_request_seconds", 0.02, route="/v1/me")
        r.set("kevinmail_bridge_up", 0)
        r.inc("kevinmail_quarantined_total", by=2)     # the Meter style
        text = r.text()
        self.assertIn("kevinmail_quarantined_total 2", text)
        self.assertIn('kevinmail_http_requests_total{route="/v1/me",code="200"} 1', text)
        self.assertIn('kevinmail_http_request_seconds_bucket{route="/v1/me",le="0.025"} 1', text)
        self.assertIn('kevinmail_http_request_seconds_bucket{route="/v1/me",le="0.01"} 0', text)
        self.assertIn('kevinmail_http_request_seconds_count{route="/v1/me"} 1', text)
        self.assertIn("kevinmail_bridge_up 0", text)

    def test_metrics_listener(self):
        import http.client
        r = Registry()
        r.set("kevinmail_bridge_up", 0)
        srv = make_metrics(r, "127.0.0.1", 0,
                           collectors=[lambda: {"kevinmail_store_bytes": 4096},
                                       lambda: 1 / 0])
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
            conn.request("GET", "/metrics")
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            text = resp.read()
            self.assertIn(b"kevinmail_bridge_up 0", text)
            self.assertIn(b"kevinmail_store_bytes 4096", text)
            conn.request("GET", "/v1/me")
            self.assertEqual(conn.getresponse().status, 404)
        finally:
            srv.shutdown()
            srv.server_close()


class UploadsTest(unittest.TestCase):
    def test_scoped_capped_and_expiring(self):
        now = [0.0]
        u = Uploads(clock=lambda: now[0], max_file=10, max_total=15)
        a = u.put("u_alex", "a.txt", b"12345678")
        self.assertEqual(u.get("u_alex", a["id"])[1], "text/plain")
        self.assertIsNone(u.get("u_dana", a["id"]))
        with self.assertRaises(TooLarge):
            u.put("u_alex", "b", b"x" * 11)
        with self.assertRaises(TooLarge):
            u.put("u_alex", "b", b"x" * 8)
        now[0] += 25 * 3600
        self.assertIsNone(u.get("u_alex", a["id"]))

    def test_safe_filename(self):
        self.assertEqual(safe_filename("..\\..\\etc/passwd"), "passwd")
        self.assertEqual(safe_filename("a\x00b\n.pdf"), "ab.pdf")
        self.assertEqual(safe_filename("..."), "attachment")


class ConnectionTest(unittest.TestCase):
    def test_groups(self):
        for g in ("X25519MLKEM768", "SecP256r1MLKEM768", "x25519_kyber768", "0x11ec"):
            self.assertTrue(is_post_quantum(g), g)
        for g in ("X25519", "prime256v1", "", "unknown"):
            self.assertFalse(is_post_quantum(g), g)


class HostsTest(unittest.TestCase):
    def test_private_and_odd_hosts(self):
        def resolve(host, port, proto=0):
            return [(2, 1, 6, "", ({"v6.example.com": "::ffff:127.0.0.1",
                                    "mixed.example.com": "10.0.0.1"}[host], port))]
        for h in ("::1", "169.254.169.254", "fd00::1", "v6.example.com",
                  "mixed.example.com", "printer", "nas.lan", "x.home"):
            with self.subTest(host=h), self.assertRaises(PrivateHost):
                check_mail_host(h, 993, frozenset(), resolve)
        check_mail_host("8.8.8.8", 993, frozenset(), resolve)


class LabelDictMeterTest(unittest.TestCase):
    def test_sync_verbs_land_in_the_registry(self):
        registry = Registry()
        meter = LabelDictMeter(registry)
        meter.zero("kevinmail_imap_login_total", account="a_1", result="ok")
        meter.inc("kevinmail_imap_login_total", {"account": "a_1", "result": "ok"})
        meter.set("kevinmail_idle_heartbeat_seconds", {"account": "a_1"}, 5)
        self.assertEqual(meter.get("kevinmail_imap_login_total", {"account": "a_1", "result": "ok"}), 1)
        self.assertEqual(registry.value("kevinmail_idle_heartbeat_seconds", account="a_1"), 5)

    def test_clear_drops_only_the_matching_series(self):
        registry = Registry()
        meter = LabelDictMeter(registry)
        meter.set("kevinmail_idle_heartbeat_seconds", {"account": "a_1"}, 5)
        meter.set("kevinmail_idle_heartbeat_seconds", {"account": "a_2"}, 6)
        meter.clear("kevinmail_idle_heartbeat_seconds", account="a_1")
        self.assertNotIn('account="a_1"', registry.text())
        self.assertIn('account="a_2"', registry.text())


class MainTest(unittest.TestCase):
    def test_refuses_to_run_on_fakes_by_accident(self):
        with self.assertRaises(SystemExit):
            main.build_parts({})

    def test_fakes_mode_still_needs_the_real_login(self):
        with self.assertRaises(SystemExit):
            main.build_parts({"KEVINMAIL_FAKES": "1"})
        parts = main.build_parts({"KEVINMAIL_FAKES": "1", "KEVINMAIL_CHAT_URL": "https://kevin.example.com",
                                  "KEVINMAIL_OWNERS": "alex@example.com",
                                  "KEVINMAIL_HOST_ALLOWLIST": " qa-mail "})
        self.assertIsInstance(parts.auth, LibreChatAuth)
        self.assertEqual(parts.mail_host_allow, {"qa-mail"})

    def test_calendar_address(self):
        self.assertIsNone(main.calendar_address({}))
        env = {"KEVINMAIL_CALENDAR_WEB_URL": "https://calendar.example.com/"}
        self.assertEqual(main.calendar_address(env), "https://calendar.example.com")
        with self.assertRaises(SystemExit):
            main.calendar_address({"KEVINMAIL_CALENDAR_WEB_URL": "calendar.example.com"})

    def real_env(self, folder: str) -> dict:
        """The settings production sets, with a throwaway store."""
        return {"KEVINMAIL_CHAT_URL": "https://kevin.example.com",
                "KEVINMAIL_OWNERS": "alex@example.com",
                "KEVINMAIL_DB": os.path.join(folder, "kevinmail.db"),
                "KEVINMAIL_STORE_KEY": base64.b64encode(bytes(32)).decode()}

    def test_real_mode_wires_the_real_parts(self):
        with tempfile.TemporaryDirectory() as folder:
            service = main.build_service(self.real_env(folder))
            try:
                self.assertIsInstance(service.parts.store, SqliteStore)
                self.assertIsInstance(service.parts.mailbox, ImapMailbox)
                self.assertIsInstance(service.parts.kevin, MailKevin)
                self.assertIs(service.parts.mailbox.bus, service.parts.bus)
                provider = service.parts.mailbox.provider_for("gmail")
                self.assertIsInstance(provider.metrics, LabelDictMeter)
                self.assertEqual(service.collectors, [service.parts.store.stats])
            finally:
                service.close()

    def test_real_mode_needs_the_store_key(self):
        with tempfile.TemporaryDirectory() as folder:
            env = self.real_env(folder)
            del env["KEVINMAIL_STORE_KEY"]
            with self.assertRaises(Exception):
                main.build_service(env)

    def test_adding_or_removing_an_account_rechecks_sync(self):
        with tempfile.TemporaryDirectory() as folder:
            service = main.build_service(self.real_env(folder))
            calls = []
            service.sync.ensure = lambda: calls.append("ensure")
            try:
                account = types.SimpleNamespace(id="a_gone")
                service.parts.on_account_added(account)
                service.parts.on_account_removed(account)
                self.assertEqual(calls, ["ensure", "ensure"])
            finally:
                service.sync.ensure = lambda: None
                service.close()

    def test_a_failed_sync_check_keeps_the_loop_going(self):
        with tempfile.TemporaryDirectory() as folder:
            service = main.build_service(self.real_env(folder))
            calls = []

            def ensure():
                calls.append("ensure")
                if len(calls) == 1:
                    raise RuntimeError("database is locked")
                service.parts.stopping.set()

            service.sync.ensure = ensure
            try:
                with mock.patch.object(main, "SYNC_CHECK_S", 0):
                    service.run_sync()
                self.assertEqual(calls, ["ensure", "ensure"])
            finally:
                service.sync.ensure = lambda: None
                service.close()

    def test_a_removed_accounts_metrics_are_forgotten(self):
        registry = Registry()
        meter = LabelDictMeter(registry)
        meter.set("kevinmail_idle_heartbeat_seconds", {"account": "a_gone"}, 5)
        meter.set("kevinmail_tls_group_info", {"account": "a_gone", "group": "X25519MLKEM768"}, 1)
        meter.inc("kevinmail_imap_login_total", {"account": "a_gone", "result": "ok"})
        meter.set("kevinmail_idle_heartbeat_seconds", {"account": "a_kept"}, 6)
        main.forget_account_metrics(meter, "a_gone")
        self.assertNotIn("a_gone", registry.text())
        self.assertIn("a_kept", registry.text())

    def test_unknown_account_kinds_are_still_refused(self):
        provider_for = main.metered_provider_for(LabelDictMeter(Registry()))
        with self.assertRaises(ProviderError):
            provider_for("proton")

    def test_sending_a_missing_upload_is_refused(self):
        uploads = Uploads()
        read = main.upload_reader(uploads)
        with self.assertRaises(ProviderError):
            read("u_alex", "up_missing")

    @unittest.skipIf(ssl.OPENSSL_VERSION_INFO[:2] < (3, 5), "CI runner's OpenSSL is older")
    def test_openssl(self):
        main.check_openssl()     # the image checks this again at build time


if __name__ == "__main__":
    unittest.main()
