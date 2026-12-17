"""records.py -- read a sender's BIMI and DMARC records from DNS.

A BIMI record ("v=BIMI1; l=<svg url>; a=<certificate url>") lives at
default._bimi.<domain>, a DMARC record at _dmarc.<domain>. Either may sit on
the From domain or on its organisation domain (mail.example.com ->
example.com), so both are tried, From domain first.

DNS answers are not trusted for the logo itself: vmc.py checks that the
certificate a record points to was issued for the domain.
"""
from __future__ import annotations

import dataclasses as dc
from typing import Callable

import dns.exception
import dns.resolver

from ..safety.rules import registrable

LOOKUP_SECONDS = 3

TxtLookup = Callable[[str], list[str]]


@dc.dataclass(frozen=True)
class BimiRecord:
    logo_url: str
    certificate_url: str


def dns_txt(name: str) -> list[str]:
    """The TXT strings at name, each record's parts joined. [] for none."""
    resolver = dns.resolver.Resolver()
    resolver.lifetime = LOOKUP_SECONDS
    try:
        answer = resolver.resolve(name, "TXT")
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return []
    except dns.exception.DNSException:
        raise LookupError("DNS lookup failed") from None
    texts = []
    for record in answer:
        joined = b"".join(record.strings)
        texts.append(joined.decode("ascii", errors="replace"))
    return texts


def domains_to_try(from_domain: str) -> list[str]:
    """The From domain, then its organisation domain if that differs."""
    domain = from_domain.lower().rstrip(".")
    organisation = registrable(domain)
    if organisation and organisation != domain:
        return [domain, organisation]
    return [domain]


def parse_tags(text: str) -> dict[str, str]:
    """'v=BIMI1; l=x; a=y' -> {'v': 'BIMI1', 'l': 'x', 'a': 'y'}."""
    tags = {}
    for part in text.split(";"):
        name, equals, value = part.partition("=")
        if equals:
            tags[name.strip().lower()] = value.strip()
    return tags


def records_starting_with(texts: list[str], version: str) -> list[dict[str, str]]:
    """The records whose first tag is v=<version>, as tag dicts."""
    found = []
    for text in texts:
        tags = parse_tags(text)
        first_tag = text.split(";", 1)[0].replace(" ", "")
        if first_tag == "v=" + version:
            found.append(tags)
    return found


def bimi_record(from_domain: str, txt: TxtLookup = dns_txt) -> BimiRecord | None:
    """The sender's BIMI record, or None if there is none or it is broken.

    More than one record at a name is broken (the spec says ignore them all).
    """
    for domain in domains_to_try(from_domain):
        records = records_starting_with(txt("default._bimi." + domain), "BIMI1")
        if not records:
            continue
        if len(records) > 1:
            return None
        tags = records[0]
        return BimiRecord(logo_url=tags.get("l", ""), certificate_url=tags.get("a", ""))
    return None


def dmarc_enforced(from_domain: str, txt: TxtLookup = dns_txt) -> bool:
    """True when the sender's DMARC policy quarantines or rejects all
    failing mail, as BIMI requires. Without it, spoofed mail still lands."""
    from_domain = from_domain.lower().rstrip(".")
    for domain in domains_to_try(from_domain):
        records = records_starting_with(txt("_dmarc." + domain), "DMARC1")
        if not records:
            continue
        if len(records) > 1:
            return False
        return policy_is_enforced(records[0], applies_to_subdomain=domain != from_domain)
    return False


def policy_is_enforced(tags: dict[str, str], applies_to_subdomain: bool) -> bool:
    """p (or sp, for a subdomain) is quarantine or reject, for 100% of mail."""
    policy = tags.get("p", "").lower()
    if applies_to_subdomain and "sp" in tags:
        policy = tags["sp"].lower()
    if policy not in ("quarantine", "reject"):
        return False
    return tags.get("pct", "100") == "100"
