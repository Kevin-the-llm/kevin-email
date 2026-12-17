#!/usr/bin/env python3
"""Sender logos (kevinmail/logos): DNS records, the mark certificate check,
SVG safety, the cache, and GET /v1/threads/{id}/sender-logo.

Run: python3 -m unittest discover -s server/tests
"""
import base64
import datetime as dt
import gzip
import io
import unittest
from unittest import mock

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from test_api_helpers import ApiCase, check

from kevinmail.logos import fetch, records, render, service, vmc

LOGO_SVG = (b'<svg xmlns="http://www.w3.org/2000/svg" version="1.2" baseProfile="tiny-ps" '
            b'viewBox="0 0 100 100"><title>Example</title>'
            b'<rect width="100" height="100" fill="#0a66c2"/></svg>')
NOW = dt.datetime(2026, 12, 17, tzinfo=dt.timezone.utc)


def der_ia5(text: str) -> bytes:
    """A DER IA5String (short or two-byte length)."""
    data = text.encode("ascii")
    if len(data) < 0x80:
        return b"\x16" + bytes([len(data)]) + data
    return b"\x16\x82" + len(data).to_bytes(2, "big") + data


def der_sequence(content: bytes) -> bytes:
    """A DER SEQUENCE around content."""
    if len(content) < 0x80:
        return b"\x30" + bytes([len(content)]) + content
    return b"\x30\x82" + len(content).to_bytes(2, "big") + content


def logotype_value(svg: bytes) -> bytes:
    """A logotype extension holding svg the way VMCs do: gzipped, base64,
    in a data: URL next to its media type."""
    data_url = "data:image/svg+xml;base64," + base64.b64encode(gzip.compress(svg)).decode()
    return der_sequence(der_sequence(der_ia5("image/svg+xml") + der_sequence(der_ia5(data_url))))


def make_name(common_name: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])


def make_root():
    """A self-signed mark authority for the tests."""
    key = ec.generate_private_key(ec.SECP256R1())
    certificate = (
        x509.CertificateBuilder()
        .subject_name(make_name("Test Mark Root")).issuer_name(make_name("Test Mark Root"))
        .public_key(key.public_key()).serial_number(1)
        .not_valid_before(NOW - dt.timedelta(days=30))
        .not_valid_after(NOW + dt.timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False),
                       critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256()))
    return key, certificate


def make_mark(root_key, root, domain="example.com", purpose=vmc.BIMI_KEY_PURPOSE,
              svg=LOGO_SVG) -> bytes:
    """A VMC for domain signed by root, as PEM."""
    key = ec.generate_private_key(ec.SECP256R1())
    builder = (
        x509.CertificateBuilder()
        .subject_name(make_name("Example Inc")).issuer_name(root.subject)
        .public_key(key.public_key()).serial_number(2)
        .not_valid_before(NOW - dt.timedelta(days=1))
        .not_valid_after(NOW + dt.timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(domain)]), critical=False)
        .add_extension(x509.ExtendedKeyUsage([purpose]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(root_key.public_key()),
                       critical=False))
    if svg is not None:
        builder = builder.add_extension(
            x509.UnrecognizedExtension(vmc.LOGOTYPE_EXTENSION, logotype_value(svg)), critical=False)
    certificate = builder.sign(root_key, hashes.SHA256())
    return certificate.public_bytes(serialization.Encoding.PEM)


def root_pem(root) -> bytes:
    return root.public_bytes(serialization.Encoding.PEM)


class FakeDns:
    """TXT records by name; names in failing raise like a DNS timeout."""

    def __init__(self, texts: dict, failing=()):
        self.texts = texts
        self.failing = set(failing)
        self.asked = []

    def __call__(self, name):
        self.asked.append(name)
        if name in self.failing:
            raise LookupError("timed out")
        return self.texts.get(name, [])


GOOD_DNS = {
    "default._bimi.example.com": ["v=BIMI1; l=https://example.com/logo.svg; "
                                  "a=https://example.com/vmc.pem"],
    "_dmarc.example.com": ["v=DMARC1; p=reject; rua=mailto:d@example.com"],
}


class RecordsTest(unittest.TestCase):
    def test_reads_the_bimi_record(self):
        record = records.bimi_record("example.com", FakeDns(GOOD_DNS))
        self.assertEqual(record, records.BimiRecord("https://example.com/logo.svg",
                                                    "https://example.com/vmc.pem"))

    def test_falls_back_to_the_organisation_domain(self):
        dns = FakeDns(GOOD_DNS)
        self.assertIsNotNone(records.bimi_record("mail.example.com", dns))
        self.assertEqual(dns.asked, ["default._bimi.mail.example.com",
                                     "default._bimi.example.com"])

    def test_two_records_or_another_version_count_as_none(self):
        two = {"default._bimi.example.com": ["v=BIMI1; l=a", "v=BIMI1; l=b"]}
        self.assertIsNone(records.bimi_record("example.com", FakeDns(two)))
        other = {"default._bimi.example.com": ["l=a; v=BIMI1", "v=spf1 -all"]}
        self.assertIsNone(records.bimi_record("example.com", FakeDns(other)))

    def test_dmarc_must_quarantine_or_reject_everything(self):
        cases = [
            ("v=DMARC1; p=reject", True),
            ("v=DMARC1; p=quarantine; pct=100", True),
            ("v=DMARC1; p=quarantine; pct=50", False),
            ("v=DMARC1; p=none", False),
            ("v=spf1 -all", False),
        ]
        for text, want in cases:
            with self.subTest(text=text):
                dns = FakeDns({"_dmarc.example.com": [text]})
                self.assertIs(records.dmarc_enforced("example.com", dns), want)

    def test_a_subdomain_uses_the_subdomain_policy(self):
        dns = FakeDns({"_dmarc.example.com": ["v=DMARC1; p=reject; sp=none"]})
        self.assertFalse(records.dmarc_enforced("news.example.com", dns))
        self.assertTrue(records.dmarc_enforced("example.com", dns))


class MarkCertificateTest(unittest.TestCase):
    def setUp(self):
        self.root_key, self.root = make_root()
        self.verifier = vmc.build_verifier(root_pem(self.root), now=NOW)

    def test_takes_the_logo_out_of_a_good_mark(self):
        pem = make_mark(self.root_key, self.root)
        self.assertEqual(vmc.verified_logo(pem, ["example.com"], self.verifier), LOGO_SVG)

    def test_refuses_a_mark_for_another_domain(self):
        pem = make_mark(self.root_key, self.root, domain="linkedln.com")
        with self.assertRaises(vmc.NotVerified):
            vmc.verified_logo(pem, ["example.com"], self.verifier)

    def test_refuses_a_certificate_not_made_for_bimi(self):
        pem = make_mark(self.root_key, self.root, purpose=ExtendedKeyUsageOID.SERVER_AUTH)
        with self.assertRaises(vmc.NotVerified):
            vmc.verified_logo(pem, ["example.com"], self.verifier)

    def test_refuses_a_mark_from_an_unknown_authority(self):
        other_key, other_root = make_root()
        pem = make_mark(other_key, other_root)
        with self.assertRaises(vmc.NotVerified):
            vmc.verified_logo(pem, ["example.com"], self.verifier)

    def test_refuses_a_mark_without_a_logo(self):
        pem = make_mark(self.root_key, self.root, svg=None)
        with self.assertRaises(vmc.NotVerified):
            vmc.verified_logo(pem, ["example.com"], self.verifier)

    def test_refuses_what_is_not_a_certificate(self):
        with self.assertRaises(vmc.NotVerified):
            vmc.verified_logo(b"<html>hello</html>", ["example.com"], self.verifier)

    def test_the_bundled_authorities_load(self):
        vmc.build_verifier(vmc.ROOTS_FILE.read_bytes())

    def test_a_gzip_bomb_stops_at_the_cap(self):
        bomb = base64.b64encode(gzip.compress(b" " * (vmc.MAX_SVG_BYTES * 20))).decode()
        self.assertEqual(len(vmc.decode_svg(bomb)), vmc.MAX_SVG_BYTES + 1)


class RenderTest(unittest.TestCase):
    def test_draws_a_square_png(self):
        png = render.svg_to_png(LOGO_SVG)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        width = int.from_bytes(png[16:20], "big")
        height = int.from_bytes(png[20:24], "big")
        self.assertEqual((width, height), (render.ICON_PIXELS, render.ICON_PIXELS))

    def test_refuses_unsafe_svg(self):
        cases = [
            b'<!DOCTYPE svg [<!ENTITY a "aaaa">]><svg xmlns="http://www.w3.org/2000/svg">&a;</svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><image href="file:///etc/passwd"/></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><rect',
            b'<html xmlns="http://www.w3.org/1999/xhtml"></html>',
            b'<svg xmlns="http://www.w3.org/2000/svg">' + b" " * render.MAX_SVG_BYTES + b"</svg>",
        ]
        for svg in cases:
            with self.subTest(svg=svg[:60]):
                with self.assertRaises(render.UnsafeSvg):
                    render.svg_to_png(svg)


class FetchTest(unittest.TestCase):
    def test_only_plain_https(self):
        for url in ["http://example.com/vmc.pem", "https://example.com:8443/vmc.pem",
                    "https://user:pw@example.com/vmc.pem", "file:///etc/passwd", "https:///x"]:
            with self.subTest(url=url):
                with self.assertRaises(fetch.FetchError):
                    fetch.https_get(url, resolve=lambda host: "93.184.215.14")

    def test_refuses_a_home_address(self):
        with self.assertRaises(fetch.FetchError):
            fetch.public_address("localhost")


class SenderLogosTest(unittest.TestCase):
    def setUp(self):
        quiet = mock.patch("sys.stdout", io.StringIO())
        quiet.start()
        self.addCleanup(quiet.stop)
        self.root_key, self.root = make_root()
        self.pem = make_mark(self.root_key, self.root)
        self.fetched = []
        self.now = 1000.0
        self.results = []
        self.today = NOW

    def logos(self, dns):
        return service.SenderLogos(txt=dns, get=self.get, roots_pem=root_pem(self.root),
                                   clock=lambda: self.now, wall_clock=lambda: self.today,
                                   count=self.results.append)

    def get(self, url):
        self.fetched.append(url)
        return self.pem

    def test_finds_draws_and_caches_the_logo(self):
        logos = self.logos(FakeDns(GOOD_DNS))
        png = logos.png_for("Example.com")
        self.assertTrue(png.startswith(b"\x89PNG"))
        self.assertIs(logos.png_for("example.com"), png)
        self.assertEqual(self.fetched, ["https://example.com/vmc.pem"])
        self.assertEqual(self.results, ["found"])

    def test_no_logo_without_enforced_dmarc_or_a_certificate(self):
        weak = dict(GOOD_DNS, **{"_dmarc.example.com": ["v=DMARC1; p=none"]})
        self.assertIsNone(self.logos(FakeDns(weak)).png_for("example.com"))
        no_certificate = dict(GOOD_DNS, **{"default._bimi.example.com": ["v=BIMI1; l=https://x/l.svg"]})
        self.assertIsNone(self.logos(FakeDns(no_certificate)).png_for("example.com"))
        self.assertIsNone(self.logos(FakeDns({})).png_for("example.com"))
        self.assertEqual(self.results, ["not_enforced", "no_certificate", "no_record"])
        self.assertEqual(self.fetched, [])

    def test_a_failed_lookup_is_retried_after_ten_minutes(self):
        dns = FakeDns(GOOD_DNS, failing={"default._bimi.example.com"})
        logos = self.logos(dns)
        self.assertIsNone(logos.png_for("example.com"))
        dns.failing.clear()
        self.assertIsNone(logos.png_for("example.com"))
        self.now += service.FAILED_SECONDS + 1
        self.assertIsNotNone(logos.png_for("example.com"))
        self.assertEqual(self.results, ["failed", "found"])

    def test_a_mark_that_expires_while_running_stops_showing(self):
        logos = self.logos(FakeDns(GOOD_DNS))
        self.assertIsNotNone(logos.png_for("example.com"))
        self.now += service.FOUND_SECONDS + 1
        self.today = NOW + dt.timedelta(days=400)
        self.assertIsNone(logos.png_for("example.com"))
        self.assertEqual(self.results, ["found", "not_verified"])

    def test_a_forged_certificate_shows_nothing(self):
        other_key, other_root = make_root()
        self.pem = make_mark(other_key, other_root)
        self.assertIsNone(self.logos(FakeDns(GOOD_DNS)).png_for("example.com"))
        self.assertEqual(self.results, ["not_verified"])


class StubLogos:
    def __init__(self):
        self.asked = []

    def png_for(self, domain):
        self.asked.append(domain)
        return b"\x89PNG fake"


class SenderLogoApiTest(ApiCase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.parts.sender_logos = StubLogos()

    def test_verified_sender_gets_the_logo(self):
        code, body, _, _ = self.call("GET", "/v1/threads/t_cabin/sender-logo")
        self.assertEqual(code, 200)
        check(self, "/v1/threads/{threadId}/sender-logo", "GET", 200, body)
        self.assertEqual(base64.b64decode(body["png"]), b"\x89PNG fake")
        self.assertEqual(self.parts.sender_logos.asked, ["example.com"])

    def test_unverified_sender_gets_none_and_no_lookup(self):
        newest = self.store.message("u_alex", "m2")
        newest.auth_results = "mx.google.com; dmarc=fail header.from=example.com"
        code, body, _, _ = self.call("GET", "/v1/threads/t_cabin/sender-logo")
        self.assertEqual((code, body), (200, {"png": None}))
        check(self, "/v1/threads/{threadId}/sender-logo", "GET", 200, body)
        self.assertEqual(self.parts.sender_logos.asked, [])

    def test_someone_elses_thread_is_not_found(self):
        self.assertEqual(self.call("GET", "/v1/threads/t_dana/sender-logo")[0], 404)


if __name__ == "__main__":
    unittest.main()
