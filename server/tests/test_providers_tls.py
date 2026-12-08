#!/usr/bin/env python3
"""providers/tls.py: reading the key exchange group, the post-quantum spike."""
import os
import ssl
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]

from imapd_for_tests import ImapServer  # noqa: E402
from kevinmail.providers import tls  # noqa: E402


def server_hello(group_id: int, with_key_share=True) -> bytes:
    exts = b""
    if with_key_share:
        share = group_id.to_bytes(2, "big") + (4).to_bytes(2, "big") + b"\x01\x02\x03\x04"
        exts += (0x0033).to_bytes(2, "big") + len(share).to_bytes(2, "big") + share
    exts = (0x002B).to_bytes(2, "big") + b"\x00\x02\x03\x04" + exts   # supported_versions
    body = b"\x03\x03" + b"\x11" * 32 + b"\x00" + b"\x13\x01" + b"\x00" + len(exts).to_bytes(2, "big") + exts
    hs = b"\x02" + len(body).to_bytes(3, "big") + body
    return b"\x16\x03\x03" + len(hs).to_bytes(2, "big") + hs


class ServerHello(unittest.TestCase):
    def test_reads_the_group(self):
        self.assertEqual(tls.server_hello_group(server_hello(0x11EC)), "X25519MLKEM768")
        self.assertEqual(tls.server_hello_group(server_hello(0x001D)), "X25519")
        self.assertEqual(tls.server_hello_group(server_hello(0x7777)), "0x7777")

    def test_tls12_and_junk(self):
        self.assertIsNone(tls.server_hello_group(server_hello(0x11EC, with_key_share=False)))
        self.assertIsNone(tls.server_hello_group(b""))
        self.assertIsNone(tls.server_hello_group(b"\x16\x03\x03\x00\x05\x02\x00\x00\x50\x03"))
        self.assertIsNone(tls.server_hello_group(b"\x15\x03\x03\x00\x02\x02\x28"))

    def test_post_quantum(self):
        self.assertTrue(tls.is_post_quantum("X25519MLKEM768"))
        self.assertTrue(tls.is_post_quantum("SecP256r1MLKEM768"))
        self.assertFalse(tls.is_post_quantum("X25519"))
        self.assertFalse(tls.is_post_quantum(None))

    def test_group_of_uses_python_315_api(self):
        class Sock:
            def group(self):
                return "X25519MLKEM768"
        self.assertEqual(tls.group_of(Sock()), "X25519MLKEM768")
        self.assertIsNone(tls.group_of(object()))

    def test_context_is_verified(self):
        ctx = tls.context()
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)
        self.assertGreaterEqual(ctx.minimum_version, ssl.TLSVersion.TLSv1_2)


class ExtraCA(unittest.TestCase):
    """KEVINMAIL_EXTRA_CA_FILE (test setups) adds a CA without dropping the public ones."""

    @classmethod
    def setUpClass(cls):
        cls.srv = ImapServer()

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def test_trusts_the_extra_ca(self):
        os.environ.pop(tls.EXTRA_CA_ENV, None)
        public = len(tls.context().get_ca_certs())
        with self.assertRaises(ssl.SSLError):
            tls.probe_group("127.0.0.1", self.srv.port, tls.context())
        os.environ[tls.EXTRA_CA_ENV] = self.srv.cert
        try:
            ctx = tls.context()
            self.assertIsNotNone(tls.probe_group("127.0.0.1", self.srv.port, ctx))
            self.assertGreaterEqual(len(ctx.get_ca_certs()), public)
        finally:
            del os.environ[tls.EXTRA_CA_ENV]


class LiveProbe(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ImapServer()

    @classmethod
    def tearDownClass(cls):
        cls.srv.close()

    def test_probe_matches_the_library(self):
        group = tls.probe_group("127.0.0.1", self.srv.port, self.srv.client_context())
        self.assertIn(group, tls.GROUP_NAMES.values())
        if ssl.OPENSSL_VERSION_INFO >= (3, 5):
            # OpenSSL 3.5 on both ends: hybrid post-quantum by default.
            self.assertEqual(group, "X25519MLKEM768")


if __name__ == "__main__":
    unittest.main()
