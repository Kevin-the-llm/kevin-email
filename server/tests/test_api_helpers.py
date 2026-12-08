"""Shared set-up for the test_api_* tests: a real API server on a free port,
running on the fakes, and a checker that holds every answer up against the
response schema in shared/api/openapi.yaml.
"""
import datetime as dt
import http.client
import io
import json
import os
import sys
import threading
from unittest import mock

# server/. The API contract and the test mail are in ../shared.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import yaml  # noqa: E402
from openapi_schema_validator import OAS30Validator  # noqa: E402

from kevinmail import fakes  # noqa: E402
from kevinmail.api.devparts import StoreOnlyMailbox  # noqa: E402
from kevinmail.api.events import MemoryEventBus  # noqa: E402
from kevinmail.api.prom import Registry  # noqa: E402
from kevinmail.api.server import Parts, make_api  # noqa: E402
from kevinmail.models import (  # noqa: E402
    Address, Attachment, Folder, Link, Message, Owner, RawMessage,
)

with open(os.path.join(ROOT, "..", "shared", "api", "openapi.yaml")) as f:
    SPEC = yaml.safe_load(f)

ALEX = "alex-token"
DANA = "dana-token"


def message(mid, tid, account="a_gmail", subject="Cabin weekend", sender="dana@example.com",
            minute=0, labels=("INBOX",), html="<p>hi</p>", **kw):
    return Message(
        id=mid, thread_id=tid, account_id=account, message_id_header="<%s@example.com>" % mid,
        from_=Address(sender, "Dana"), to=[Address("alex@example.com", "Alex")], cc=[],
        date=dt.datetime(2026, 12, 5, 15, minute, tzinfo=dt.timezone.utc),
        subject=subject, body_text="Could you bring dinner on Saturday?", body_html=html,
        links=[Link("the map", "https://maps.example.com/x", "maps.example.com", False)],
        attachments=[Attachment("att1", "map.pdf", "application/pdf", 1200)],
        labels=list(labels), auth_results="mx.google.com; dkim=pass header.i=@example.com; "
        "dmarc=pass (p=NONE) header.from=example.com", **kw)


class ApiCase:
    """Mix-in: setUp starts a server; self.call() makes a request."""

    def setUp(self):
        # The service's JSON log lines, kept to check they hold no mail words.
        self.logs = io.StringIO()
        patcher = mock.patch("sys.stdout", self.logs)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.store = fakes.FakeStore()
        self.store.add_account(fakes.fake_account(), "app-password")
        self.store.save_folders("a_gmail", [
            Folder("INBOX", "a_gmail", "Inbox", "inbox", 1),
            Folder("Kevin/Spam", "a_gmail", "Kevin/Spam", "kevin_spam")])
        self.store.add_account(fakes.fake_account("u_dana", "a_dana"), "pw")
        for i, (mid, tid) in enumerate([("m1", "t_cabin"), ("m2", "t_cabin"), ("m3", "t_bill")]):
            self.store.upsert_message(RawMessage("a_gmail", "INBOX", i + 1, b""),
                                      message(mid, tid, minute=i,
                                              subject="Bill" if tid == "t_bill" else "Cabin"))
        self.store.upsert_message(RawMessage("a_dana", "INBOX", 1, b""),
                                  message("md", "t_dana", account="a_dana"))
        self.bus = MemoryEventBus()
        self.kevin = fakes.FakeKevin()
        self.mailbox = StoreOnlyMailbox(self.store, refuse_password="wrong")
        self.auth = fakes.FakeAuth({ALEX: Owner("u_alex", "Alex"),
                                    DANA: Owner("u_dana", "Dana")})
        self.registry = Registry()
        self.added = []
        self.parts = Parts(store=self.store, mailbox=self.mailbox, kevin=self.kevin,
                           auth=self.auth, bus=self.bus, registry=self.registry,
                           keepalive_s=0.2, on_account_added=self.added.append,
                           mail_host_allow=frozenset({"qa-mail"}), resolve=self.resolve)
        self.srv = make_api(self.parts, "127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    # Pretend DNS: *.example.com is public, intranet.example.com is not.
    DNS = {"imap.example.com": "93.184.215.14", "smtp.example.com": "93.184.215.14",
           "intranet.example.com": "192.168.1.10"}

    def resolve(self, host, port, proto=0):
        import socket
        if host not in self.DNS:
            raise socket.gaierror("no such host")
        return [(socket.AF_INET, socket.SOCK_STREAM, proto, "", (self.DNS[host], port))]

    def tearDown(self):
        self.parts.stopping.set()
        self.srv.shutdown()
        self.srv.server_close()

    def call(self, method, path, body=None, token=ALEX, headers=None, raw=None,
             ctype="application/json"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = dict(headers or {})
        if token:
            h["Authorization"] = "Bearer " + token
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
        if data is not None:
            h["Content-Type"] = ctype
        conn.request(method, path, body=data, headers=h)
        r = conn.getresponse()
        payload = r.read()
        conn.close()
        out = None
        if r.getheader("Content-Type", "").startswith("application/json") and payload:
            out = json.loads(payload)
        return r.status, out, r, payload


def check(testcase, template, method, code, body):
    """The answer matches openapi.yaml for this path, method and status."""
    op = SPEC["paths"][template][method.lower()]
    resp = op["responses"].get(str(code))
    testcase.assertIsNotNone(resp, "%s %s has no %d in openapi.yaml" % (method, template, code))
    if "$ref" in resp:
        resp = SPEC["components"]["responses"][resp["$ref"].rsplit("/", 1)[-1]]
    content = resp.get("content", {})
    if "application/json" not in content:
        return
    schema = dict(content["application/json"]["schema"])
    schema["components"] = SPEC["components"]
    OAS30Validator(schema).validate(body)
