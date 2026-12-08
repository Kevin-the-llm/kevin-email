#!/usr/bin/env python3
"""The store's crypto: AES-256-GCM sealing bound to its place, key handling,
blind tokens, and the search words they are made from."""
import base64
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from cryptography.exceptions import InvalidTag  # noqa: E402

from kevinmail.store import textindex  # noqa: E402
from kevinmail.store.crypto import ENV_VAR, Keyring, StoreKeyError  # noqa: E402


class KeyringTest(unittest.TestCase):
    def setUp(self):
        self.k = Keyring(os.urandom(32))

    def test_round_trip_with_fresh_nonces(self):
        a = self.k.seal(b"hello", "messages:u:m1:body")
        b = self.k.seal(b"hello", "messages:u:m1:body")
        self.assertNotEqual(a, b)
        self.assertEqual(self.k.open(a, "messages:u:m1:body"), b"hello")
        self.assertEqual(len(a), 1 + 12 + 5 + 16)

    def test_bound_to_its_place(self):
        a = self.k.seal(b"hello", "messages:u:m1:body")
        with self.assertRaises(InvalidTag):
            self.k.open(a, "messages:u:m2:body")
        tampered = a[:-1] + bytes([a[-1] ^ 1])
        with self.assertRaises(InvalidTag):
            self.k.open(tampered, "messages:u:m1:body")
        with self.assertRaises(InvalidTag):
            Keyring(os.urandom(32)).open(a, "messages:u:m1:body")

    def test_keys(self):
        with self.assertRaises(StoreKeyError):
            Keyring(b"short")
        with self.assertRaises(StoreKeyError):
            Keyring.from_env({})
        with self.assertRaises(StoreKeyError):
            Keyring.from_env({ENV_VAR: "not base64!!"})
        key = Keyring.new_key_b64()
        self.assertEqual(len(base64.b64decode(key)), 32)
        k = Keyring.from_env({ENV_VAR: key})
        self.assertEqual(k.blind("s", "x"), Keyring(base64.b64decode(key)).blind("s", "x"))

    def test_blind_tokens(self):
        self.assertEqual(self.k.blind("w:u1", "chili"), self.k.blind("w:u1", "chili"))
        self.assertNotEqual(self.k.blind("w:u1", "chili"), self.k.blind("w:u2", "chili"))
        self.assertNotIn("chili", self.k.blind("w:u1", "chili"))


class TextIndexTest(unittest.TestCase):
    def test_tokens(self):
        self.assertEqual(textindex.tokens("Café, CHILI-night! 42"),
                         ["cafe", "chili", "night", "42"])
        self.assertEqual(textindex.tokens("a" * 50), [])
        self.assertEqual(textindex.prefixes(["invoice"]), ["inv", "invo", "invoi", "invoic"])

    def test_query_terms(self):
        self.assertEqual(textindex.query_terms('chili "saturday dinner" x'),
                         [("chili",), ("saturday", "dinner"), ("x",)])

    def test_address_tokens(self):
        t = textindex.address_tokens("Billing@Shop.Example.net", "Shop Billing")
        self.assertIn("@billing@shop.example.net", t)
        self.assertIn("@shop.example.net", t)
        self.assertIn("@example.net", t)
        self.assertIn("shop", t)


if __name__ == "__main__":
    unittest.main()
