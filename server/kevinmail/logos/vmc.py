"""vmc.py -- check a Verified Mark Certificate and take the logo out of it.

A VMC (or Common Mark Certificate) is an X.509 certificate a Mark Verifying
Authority issues after checking that the brand owns the logo and the domain.
The logo travels inside the certificate (the logotype extension), so the logo
we show is the one the authority signed, never one fetched separately.

The roots in mark_roots.pem are the authorities Gmail trusts (DigiCert,
GlobalSign, SSL.com), copied from checkdmarc's MVACAs.pem. Revocation is not
checked: a revoked mark keeps its logo here until the certificate expires.
"""
from __future__ import annotations

import base64
import binascii
import datetime as dt
import pathlib
import zlib

from cryptography import x509
from cryptography.x509.oid import ObjectIdentifier
from cryptography.x509.verification import (
    Criticality, ExtensionPolicy, PolicyBuilder, Store, VerificationError,
)

ROOTS_FILE = pathlib.Path(__file__).with_name("mark_roots.pem")
# id-kp-BrandIndicatorforMessageIdentification: the certificate is for BIMI.
BIMI_KEY_PURPOSE = ObjectIdentifier("1.3.6.1.5.5.7.3.31")
LOGOTYPE_EXTENSION = ObjectIdentifier("1.3.6.1.5.5.7.1.12")
SVG_DATA_PREFIX = "data:image/svg+xml;base64,"
MAX_CERTIFICATES = 6
MAX_SVG_BYTES = 64 * 1024
IA5_STRING_TAG = 0x16
MAX_NESTING = 20


class NotVerified(Exception):
    """The certificate is not a valid mark for this domain."""


def require_bimi_purpose(_policy, _certificate, key_usage) -> None:
    """Refuse a leaf certificate that was not issued for BIMI."""
    if key_usage is None or BIMI_KEY_PURPOSE not in key_usage:
        raise ValueError("not a BIMI certificate")


def build_verifier(roots_pem: bytes, now: dt.datetime | None = None):
    """A chain checker that trusts only the mark authorities in roots_pem."""
    store = Store(x509.load_pem_x509_certificates(roots_pem))
    leaf_policy = (
        ExtensionPolicy.permit_all()
        .require_present(x509.SubjectAlternativeName, Criticality.AGNOSTIC, None)
        .require_present(x509.ExtendedKeyUsage, Criticality.AGNOSTIC, require_bimi_purpose)
    )
    authority_policy = (
        ExtensionPolicy.permit_all()
        .require_present(x509.BasicConstraints, Criticality.AGNOSTIC, None)
        .may_be_present(x509.ExtendedKeyUsage, Criticality.AGNOSTIC, None)
    )
    builder = (PolicyBuilder().store(store)
               .extension_policies(ee_policy=leaf_policy, ca_policy=authority_policy)
               .max_chain_depth(5))
    if now is not None:
        builder = builder.time(now)
    return builder.build_client_verifier()


def certificate_domains(certificate: x509.Certificate) -> set[str]:
    """The DNS names the certificate was issued for, lower case."""
    names = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName)
    return {name.lower().rstrip(".") for name in names.value.get_values_for_type(x509.DNSName)}


def ia5_strings(der: bytes, depth: int = 0) -> list[str]:
    """Every IA5String in a DER blob, walking into nested parts.

    The logotype extension is deep ASN.1 that cryptography does not parse;
    the logo is the one IA5String that is a data: URL."""
    found = []
    if depth > MAX_NESTING:
        return found
    position = 0
    while position + 2 <= len(der):
        tag = der[position]
        length, header_size = der_length(der, position + 1)
        start = position + 1 + header_size
        end = start + length
        if end > len(der):
            break
        if tag == IA5_STRING_TAG:
            found.append(der[start:end].decode("ascii", errors="replace"))
        elif tag & 0x20:
            found.extend(ia5_strings(der[start:end], depth + 1))
        position = end
    return found


def der_length(der: bytes, position: int) -> tuple[int, int]:
    """(length, bytes the length used) for the DER length at position."""
    first = der[position] if position < len(der) else 0
    if first < 0x80:
        return first, 1
    size = first & 0x7F
    if size == 0 or size > 4 or position + 1 + size > len(der):
        return len(der) + 1, 1
    value = int.from_bytes(der[position + 1:position + 1 + size], "big")
    return value, 1 + size


def logo_from_certificate(certificate: x509.Certificate) -> bytes:
    """The SVG inside the logotype extension (gzipped in the certificate)."""
    try:
        extension = certificate.extensions.get_extension_for_oid(LOGOTYPE_EXTENSION)
    except x509.ExtensionNotFound:
        raise NotVerified("no logo in the certificate") from None
    for text in ia5_strings(extension.value.value):
        if text.startswith(SVG_DATA_PREFIX):
            return decode_svg(text[len(SVG_DATA_PREFIX):])
    raise NotVerified("no SVG logo in the certificate")


def decode_svg(base64_text: str) -> bytes:
    """Base64, then gunzip if gzipped, never past MAX_SVG_BYTES."""
    try:
        packed = base64.b64decode(base64_text, validate=True)
    except (binascii.Error, ValueError):
        raise NotVerified("logo is not base64") from None
    if not packed.startswith(b"\x1f\x8b"):
        return packed
    unpacker = zlib.decompressobj(wbits=zlib.MAX_WBITS | 16)
    try:
        svg = unpacker.decompress(packed, MAX_SVG_BYTES + 1)
    except zlib.error:
        raise NotVerified("logo gzip is broken") from None
    return svg


def verified_logo(pem: bytes, sender_domains: list[str], verifier) -> bytes:
    """The SVG logo from a VMC that chains to a mark authority and was issued
    for one of sender_domains, or NotVerified."""
    try:
        certificates = x509.load_pem_x509_certificates(pem)
    except ValueError:
        raise NotVerified("not a PEM certificate") from None
    if len(certificates) > MAX_CERTIFICATES:
        raise NotVerified("too many certificates")
    leaf = certificates[0]
    try:
        verifier.verify(leaf, certificates[1:])
    except VerificationError:
        raise NotVerified("not issued by a mark authority") from None
    issued_for = certificate_domains(leaf)
    if not any(domain in issued_for for domain in sender_domains):
        raise NotVerified("issued for another domain")
    return logo_from_certificate(leaf)
