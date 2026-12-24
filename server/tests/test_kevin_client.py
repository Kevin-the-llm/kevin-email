#!/usr/bin/env python3
"""Tests for kevin/client.py (LibreChat's mail-helper entry) and kevin/gpu.py
(one line for the GPU, taps first). A fake LibreChat answers in memory.

Run: python3 -m unittest discover -s server/tests
"""
import email.message
import io
import json
import os
import sys
import threading
import time
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kevinmail.interfaces import KevinBusy  # noqa: E402
from kevinmail.kevin.client import KevinFailed, KevinNotSetUp, LibreChat  # noqa: E402
from kevinmail.kevin.gpu import GpuQueue  # noqa: E402
from kevinmail.kevin.meter import RecordingMeter  # noqa: E402

HELPER = {"name": "mail-helper", "preset": {"endpoint": "Ollama", "model": "gemma4:26b"}}
CHAT = {"name": "kevin", "default": True, "mcpServers": ["home"], "preset": {"endpoint": "Ollama"}}


class _Res:
    def __init__(self, status, doc, cookies=()):
        self.status = status
        self.headers = email.message.Message()
        for c in cookies:
            self.headers["Set-Cookie"] = c
        self._body = json.dumps(doc).encode()

    def read(self, n=-1):
        return self._body if n < 0 else self._body[:n]


class FakeLibreChat:
    """Just enough of LibreChat's API, as kevin-texts uses it."""

    def __init__(self, specs=(HELPER, CHAT), answer="OK", busy_polls=1, error=False):
        self.specs, self.answer, self.busy_polls, self.error = list(specs), answer, busy_polls, error
        self.requests = []
        self.token_ok = "t1"
        self.logins = 0

    def open(self, req, data=None, timeout=None):
        path = req.full_url.split("kevin.test", 1)[1]
        body = json.loads(data) if data else None
        self.requests.append((req.get_method(), path, body, dict(req.header_items())))
        auth = req.get_header("Authorization")
        if path == "/api/auth/login":
            self.logins += 1
            if body["password"] != "pw":
                raise urllib.error.HTTPError(req.full_url, 401, "no", email.message.Message(), io.BytesIO(b"{}"))
            return _Res(200, {"token": self.token_ok}, ["refreshToken=r1; Path=/; HttpOnly"])
        if path == "/api/auth/refresh":
            return _Res(200, {"token": self.token_ok})
        if auth != "Bearer " + self.token_ok:
            raise urllib.error.HTTPError(req.full_url, 401, "no", email.message.Message(), io.BytesIO(b"{}"))
        if path == "/api/config":
            return _Res(200, {"modelSpecs": {"list": self.specs}})
        if path.startswith("/api/agents/chat/status/"):
            self.busy_polls -= 1
            return _Res(200, {"active": self.busy_polls >= 0})
        if path.startswith("/api/agents/chat/"):
            return _Res(200, {"conversationId": "c1"})
        if path == "/api/messages/c1":
            content = [{"type": "error", "text": "model crashed"}] if self.error else \
                [{"type": "text", "text": self.answer}]
            return _Res(200, [{"isCreatedByUser": True, "text": "q"},
                              {"isCreatedByUser": False, "content": content}])
        raise AssertionError(path)


def client(fake, password="pw"):
    return LibreChat("https://kevin.test", "mail@home", password, opener=fake.open, sleep=lambda s: None)


class LibreChatClient(unittest.TestCase):

    def test_the_login_never_goes_out_in_plain_http(self):
        with self.assertRaises(ValueError):
            LibreChat("http://kevin.example.com", "mail@home", "pw")
        LibreChat("http://librechat.kevin.svc.cluster.local:3080", "mail@home", "pw")

    def test_asks_the_tool_less_entry_as_a_temporary_chat(self):
        fake = FakeLibreChat(answer="SPAM\nWHY: a prize")
        self.assertEqual(client(fake).ask("prompt"), "SPAM\nWHY: a prize")
        post = [r for r in fake.requests if r[1] == "/api/agents/chat/Ollama"][0]
        body, headers = post[2], post[3]
        self.assertEqual(body["spec"], "mail-helper")
        self.assertTrue(body["isTemporary"])
        self.assertEqual(body["ephemeralAgent"], {"mcp": []})
        self.assertIn("Mozilla", headers["User-agent"])

    def test_never_falls_back_to_an_entry_with_tools(self):
        fake = FakeLibreChat(specs=[CHAT, dict(HELPER, mcpServers=["home"])])
        with self.assertRaises(KevinNotSetUp):
            client(fake).ask("prompt")
        self.assertFalse(any(r[1].startswith("/api/agents/chat/") for r in fake.requests))

    def test_an_error_in_place_of_the_answer_is_a_failure(self):
        with self.assertRaises(KevinFailed):
            client(FakeLibreChat(error=True)).ask("prompt")

    def test_renews_an_expired_token(self):
        fake = FakeLibreChat()
        c = client(fake)
        c.ask("one")
        fake.token_ok = "t2"
        c.ask("two")
        self.assertEqual(fake.logins, 1)
        self.assertTrue(any(r[1] == "/api/auth/refresh" for r in fake.requests))

    def test_wrong_login_is_not_set_up(self):
        with self.assertRaises(KevinNotSetUp):
            client(FakeLibreChat(), password="bad").ask("x")
        with self.assertRaises(KevinNotSetUp):
            LibreChat("https://kevin.test", "", "", opener=FakeLibreChat().open).ask("x")

    def test_unreachable_is_busy(self):
        def down(req, data=None, timeout=None):
            raise urllib.error.URLError("no route")
        with self.assertRaises(KevinBusy):
            LibreChat("https://kevin.test", "a", "pw", opener=down).ask("x")

    def test_an_oversized_answer_is_refused(self):
        with self.assertRaises(KevinBusy):
            client(FakeLibreChat(answer="x" * (5 * 1024 * 1024))).ask("prompt")

    def test_from_env(self):
        c = LibreChat.from_env({"KEVINMAIL_LIBRECHAT_URL": "https://kevin.test/", "KEVINMAIL_LIBRECHAT_EMAIL": "e",
                                "KEVINMAIL_LIBRECHAT_PASSWORD": "p"})
        self.assertEqual((c.base, c.email, c.spec_name), ("https://kevin.test", "e", "mail-helper"))


class Gpu(unittest.TestCase):

    def test_taps_go_before_background(self):
        q = GpuQueue(threads=0)
        order = []
        q.submit(lambda: order.append("bg1"))
        q.submit(lambda: order.append("bg2"))
        q._threads = [None]          # make run() queue instead of running inline
        t = threading.Thread(target=lambda: q.run(lambda: order.append("tap"), timeout_s=5))
        t.start()
        while q._waiting[0] == 0:
            time.sleep(0.001)
        q.run_pending()
        t.join()
        self.assertEqual(order, ["tap", "bg1", "bg2"])

    def test_with_a_worker(self):
        meter = RecordingMeter()
        q = GpuQueue(threads=1, meter=meter)
        try:
            self.assertEqual(q.run(lambda: 42), 42)
            with self.assertRaises(ValueError):
                q.run(lambda: (_ for _ in ()).throw(ValueError("x")))
            done = threading.Event()
            self.assertTrue(q.submit(done.set))
            self.assertTrue(done.wait(5))
        finally:
            q.stop()
        self.assertIn("kevinmail_kevin_queue_depth", {c[1] for c in meter.calls})

    def test_the_log_tells_background_work_from_a_tap(self):
        q = GpuQueue(threads=0)
        q.submit(lambda: None, feature="screen")
        with mock.patch("kevinmail.kevin.gpu.log") as log:
            q.run(lambda: None, feature="summary")
            log.assert_not_called()
            q.run_pending()
        log.assert_called_once_with("kevin_background_done", feature="screen", seconds=mock.ANY)

    def test_full_lines(self):
        q = GpuQueue(threads=0, max_background=1)
        self.assertTrue(q.submit(lambda: None))
        self.assertFalse(q.submit(lambda: None))
        q = GpuQueue(threads=1, max_taps_waiting=0)
        try:
            with self.assertRaises(KevinBusy):
                q.run(lambda: 1)
        finally:
            q.stop()

    def test_a_tap_that_waits_too_long_is_busy_and_never_runs(self):
        q = GpuQueue(threads=1)
        gate, started = threading.Event(), threading.Event()
        ran = []
        try:
            q.submit(lambda: (started.set(), gate.wait()))
            self.assertTrue(started.wait(5))
            with self.assertRaises(KevinBusy):
                q.run(lambda: ran.append(1), timeout_s=0.05)
            gate.set()
            time.sleep(0.05)
        finally:
            q.stop()
        self.assertEqual(ran, [])


if __name__ == "__main__":
    unittest.main()
