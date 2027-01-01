#!/usr/bin/env python3
"""The shared contracts hold together.

  - shared/api/openapi.yaml is a valid OpenAPI 3.0 document.
  - Every shared/api/examples/<Schema>.json matches its schema. The Flutter
    app's tests parse the same files, so both sides agree on the JSON.
  - Every fake in kevinmail/fakes.py has every method of its Protocol.
  - Every metric is named kevinmail_* and has an owner.
  - The test mail in shared/fixtures/mail parses.

Run: python3 -m unittest discover -s server/tests   (needs requirements-dev.txt)
"""
import email
import email.policy
import inspect
import json
import os
import sys
import unittest

# server/. The API contract and the test mail are in ../shared.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import yaml  # noqa: E402
from openapi_schema_validator import OAS30Validator  # noqa: E402
from openapi_spec_validator import validate  # noqa: E402

from kevinmail import fakes, interfaces  # noqa: E402
from kevinmail.metrics import METRICS  # noqa: E402

API = os.path.join(ROOT, "..", "shared", "api")
MAIL = os.path.join(ROOT, "..", "shared", "fixtures", "mail")


# Kevin's other services make these calls, with a secret.
SERVICE_PATHS = {"/v1/service/needs-you", "/v1/service/ask"}


def load_spec():
    with open(os.path.join(API, "openapi.yaml")) as f:
        return yaml.safe_load(f)


class OpenApiTest(unittest.TestCase):
    def test_valid(self):
        validate(load_spec())

    def test_examples_match_schemas(self):
        spec = load_spec()
        schemas = spec["components"]["schemas"]
        folder = os.path.join(API, "examples")
        names = sorted(n for n in os.listdir(folder) if n.endswith(".json"))
        self.assertTrue(names)
        for name in names:
            schema_name = name[:-5]
            with self.subTest(example=name):
                self.assertIn(schema_name, schemas, "example named after a schema")
                schema = {"$ref": "#/components/schemas/" + schema_name,
                          "components": spec["components"]}
                with open(os.path.join(folder, name)) as f:
                    OAS30Validator(schema).validate(json.load(f))

    def test_thread_summary_is_left_out_not_null(self):
        spec = load_spec()
        schema = {"$ref": "#/components/schemas/Thread", "components": spec["components"]}
        with open(os.path.join(API, "examples", "Thread.json")) as f:
            thread = json.load(f)
        del thread["summary"]
        OAS30Validator(schema).validate(thread)
        thread["summary"] = None
        with self.assertRaises(Exception):
            OAS30Validator(schema).validate(thread)

    def test_503s_say_which_kind(self):
        spec = load_spec()
        responses = spec["components"]["responses"]
        self.assertIn("code", spec["components"]["schemas"]["Error"]["properties"])
        for name, code in (("LoginCheckDown", "login_check_down"), ("KevinBusy", "kevin_busy")):
            with self.subTest(response=name):
                self.assertIn("Retry-After", responses[name]["headers"])
                self.assertEqual(responses[name]["content"]["application/json"]["example"]["code"], code)
        self.assertIn("login_check_down", responses["KevinBusy"]["description"])

    def test_every_call_but_health_needs_login(self):
        spec = load_spec()
        for path, ops in spec["paths"].items():
            for method, op in ops.items():
                if method == "parameters":
                    continue
                with self.subTest(path=path, method=method):
                    if path == "/v1/health":
                        self.assertEqual(op.get("security"), [])
                    elif path in SERVICE_PATHS:
                        self.assertEqual(op.get("security"), [{"kevinService": []}])
                        self.assertIn("401", op["responses"])
                    else:
                        self.assertNotIn("security", op, "uses the global login")
                        self.assertIn("401", op["responses"])
                        # LibreChat down is a 503, never a 401 (sign-out), and
                        # every 503 says how to tell it from Kevin being busy.
                        ref = op["responses"].get("503", {}).get("$ref", "")
                        self.assertIn(ref.rsplit("/", 1)[-1], ("LoginCheckDown", "KevinBusy"))


class FakesTest(unittest.TestCase):
    PAIRS = [
        (fakes.FakeAuth, interfaces.Auth),
        (fakes.FakeStore, interfaces.Store),
        (fakes.FakeProvider, interfaces.MailProvider),
        (fakes.FakeSession, interfaces.ProviderSession),
        (fakes.FakeSafety, interfaces.Safety),
        (fakes.FakeKevin, interfaces.Kevin),
        (fakes.FakeEventBus, interfaces.EventBus),
    ]

    def test_fakes_have_every_method(self):
        for fake, proto in self.PAIRS:
            wanted = {n for n, v in vars(proto).items()
                      if inspect.isfunction(v) and not n.startswith("_")}
            with self.subTest(fake=fake.__name__):
                missing = {n for n in wanted if not callable(getattr(fake, n, None))}
                self.assertEqual(missing, set())

    def test_store_scopes_by_owner(self):
        store = fakes.FakeStore()
        store.add_account(fakes.fake_account(), "pw")
        self.assertEqual(len(store.accounts("u_alex")), 1)
        self.assertEqual(store.accounts("u_someone_else"), [])
        with self.assertRaises(interfaces.NotFound):
            store.account("u_someone_else", "a_gmail")

    def test_event_bus_two_devices_and_replay(self):
        from kevinmail.models import Event
        bus = fakes.FakeEventBus()
        bus.publish(Event("thread.new", "u_alex", thread_id="t_old"))
        phone = bus.subscribe("u_alex", None)
        web = bus.subscribe("u_alex", "0")
        self.assertEqual(next(web)[1].thread_id, "t_old")   # replayed
        bus.publish(Event("thread.new", "u_alex", thread_id="t_new"))
        bus.publish(Event("thread.new", "u_other", thread_id="t_theirs"))
        self.assertEqual(next(phone)[1].thread_id, "t_new")  # no replay without an id
        eid, e = next(web)
        self.assertEqual((eid, e.thread_id), ("2", "t_new"))  # once, not twice
        self.assertIsNotNone(e.at)
        phone.close()
        web.close()
        self.assertEqual(bus._subs["u_alex"], [])

    def test_event_bus_close_before_first_read(self):
        bus = fakes.FakeEventBus()
        stream = bus.subscribe("u_alex", None)
        stream.close()
        self.assertEqual(bus._subs["u_alex"], [])

    def test_uid_thread_ids_differ_by_folder(self):
        from kevinmail.models import RawMessage
        store = fakes.FakeStore()
        a = store.thread_id_for("a_x", RawMessage("a_x", "INBOX", 5, b""), None, [])
        b = store.thread_id_for("a_x", RawMessage("a_x", "Sent", 5, b""), None, [])
        self.assertNotEqual(a, b)

    def test_store_views_and_removal(self):
        import datetime as dt
        from kevinmail.models import Address, Message, Priority, RawMessage, Triage
        store = fakes.FakeStore()
        store.add_account(fakes.fake_account(), "pw")

        def put(uid, labels, minute):
            m = Message(id="m%d" % uid, thread_id="t%d" % uid, account_id="a_gmail",
                        message_id_header="<%d@example.com>" % uid,
                        from_=Address("a@example.com"), to=[], cc=[],
                        date=dt.datetime(2026, 12, 5, 9, minute, tzinfo=dt.timezone.utc),
                        subject="s", body_text="b", labels=labels)
            store.upsert_message(RawMessage("a_gmail", "INBOX", uid, b""), m)

        put(1, ["inbox"], 1)
        put(2, ["Inbox"], 2)
        put(3, ["Kevin/Spam"], 3)
        store.set_triage("t1", Triage(Priority.NEEDS_YOU))
        ids = lambda view: [t.id for t in store.threads("u_alex", view).items]
        self.assertEqual(ids("for_you"), ["t1", "t2"])     # needs_you first
        self.assertEqual(ids("kevin_spam"), ["t3"])
        self.assertNotIn("t3", ids("all"))
        self.assertEqual(ids("inbox"), ["t2", "t1"])       # newest first, no ranking
        self.assertEqual(ids("archived"), [])

        self.assertEqual(store.messages_at("a_gmail", "INBOX"), {1: "m1", 2: "m2", 3: "m3"})
        self.assertEqual(store.messages_at("a_gmail", "Sent"), {})
        store.set_triage("t2", Triage(Priority.NEEDS_YOU))
        store.remove_message("a_gmail", "m2")
        self.assertEqual(store.messages_at("a_gmail", "INBOX"), {1: "m1", 3: "m3"})
        self.assertNotIn("t2", store._triage)                # emptied threads lose triage
        self.assertNotIn("t2", ids("all"))
        with self.assertRaises(KeyError):
            store.remove_message("a_gmail", "m2")

        store.remove_account("u_alex", "a_gmail")
        with self.assertRaises(KeyError):
            store.password("a_gmail")
        self.assertIsNone(store.sync_state("a_gmail", "INBOX"))

    def test_log_ids_are_keyed(self):
        import hashlib
        from kevinmail.logjson import hid
        self.assertNotEqual(hid("alex@example.com"),
                            hashlib.sha256(b"alex@example.com").hexdigest()[:16])
        self.assertEqual(hid("x"), hid("x"))

    def test_kevin_busy(self):
        with self.assertRaises(interfaces.KevinBusy):
            fakes.FakeKevin(busy=True).suggest_replies("u_alex", None)


class MetricsTest(unittest.TestCase):
    def test_names_and_owners(self):
        for name, (kind, labels, owner, help_) in METRICS.items():
            with self.subTest(metric=name):
                self.assertTrue(name.startswith("kevinmail_"))
                self.assertIn(kind, {"gauge", "counter", "histogram"})
                self.assertIn(owner, {"sync", "store", "api", "kevin"})
                for bad in ("email", "address", "subject", "sender"):
                    self.assertNotIn(bad, labels)
                if kind == "counter":
                    self.assertTrue(name.endswith("_total"))


class FixturesTest(unittest.TestCase):
    def test_mail_parses(self):
        names = [n for n in os.listdir(MAIL) if n.endswith(".eml")]
        self.assertGreaterEqual(len(names), 5)
        for name in names:
            with self.subTest(file=name), open(os.path.join(MAIL, name), "rb") as f:
                msg = email.message_from_binary_file(f, policy=email.policy.default)
                self.assertTrue(msg["Message-ID"])
                self.assertTrue(msg["Authentication-Results"])
                for domain in msg["From"].addresses:
                    self.assertIn("example", domain.domain, "made-up domains only")


if __name__ == "__main__":
    unittest.main()
