"""service.py -- SenderLogos: a sender's domain to a PNG logo, or None.

Answers are kept in memory only (which brands write to the person is their
business, so it is never written to disk or logged by name). A found logo is
kept for a week, a domain without one for a day, a failed lookup for ten
minutes, so a DNS hiccup does not hide a logo for long.
"""
from __future__ import annotations

import dataclasses as dc
import datetime as dt
import threading
import time
from typing import Callable

from ..logjson import hid, log
from . import fetch, records, render, vmc

FOUND_SECONDS = 7 * 24 * 3600
NONE_SECONDS = 24 * 3600
FAILED_SECONDS = 10 * 60
MAX_DOMAINS = 2000


@dc.dataclass
class CachedLogo:
    png: bytes | None
    expires: float


class SenderLogos:
    """Finds, checks, draws and caches sender logos."""

    def __init__(self, txt: records.TxtLookup = records.dns_txt,
                 get: Callable[[str], bytes] = fetch.https_get,
                 roots_pem: bytes | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 wall_clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.timezone.utc),
                 count: Callable[[str], None] = lambda result: None):
        self.txt = txt
        self.get = get
        self.roots_pem = roots_pem or vmc.ROOTS_FILE.read_bytes()
        self.clock = clock
        self.wall_clock = wall_clock
        self.count = count
        self.lock = threading.Lock()
        self.cache: dict[str, CachedLogo] = {}

    def png_for(self, domain: str) -> bytes | None:
        """The PNG logo for a DMARC-verified sender domain, or None."""
        domain = domain.lower().rstrip(".")
        cached = self.cached(domain)
        if cached is not None:
            return cached.png
        png, result = self.look_up(domain)
        self.count(result)
        log("sender_logo", domain=hid(domain), result=result)
        self.remember(domain, png, result)
        return png

    def cached(self, domain: str) -> CachedLogo | None:
        """The cached answer for domain, if it has not expired."""
        with self.lock:
            entry = self.cache.get(domain)
        if entry is None or entry.expires <= self.clock():
            return None
        return entry

    def remember(self, domain: str, png: bytes | None, result: str) -> None:
        """Cache an answer, for longer when it is a real answer."""
        if result == "found":
            seconds = FOUND_SECONDS
        elif result == "failed":
            seconds = FAILED_SECONDS
        else:
            seconds = NONE_SECONDS
        with self.lock:
            if len(self.cache) >= MAX_DOMAINS:
                self.forget_oldest()
            self.cache[domain] = CachedLogo(png, self.clock() + seconds)

    def forget_oldest(self) -> None:
        """Drop the entry that expires first. Called with the lock held."""
        soonest = min(self.cache, key=lambda domain: self.cache[domain].expires)
        del self.cache[soonest]

    def look_up(self, domain: str) -> tuple[bytes | None, str]:
        """(png or None, result) where result is a short code for metrics:
        found, no_record, no_certificate, not_enforced, not_verified,
        unsafe_svg or failed."""
        try:
            record = records.bimi_record(domain, self.txt)
            if record is None:
                return None, "no_record"
            if not record.certificate_url:
                return None, "no_certificate"
            if not records.dmarc_enforced(domain, self.txt):
                return None, "not_enforced"
            pem = self.get(record.certificate_url)
            # A new verifier each time: it checks expiry against the time it was built.
            verifier = vmc.build_verifier(self.roots_pem, now=self.wall_clock())
            svg = vmc.verified_logo(pem, records.domains_to_try(domain), verifier)
            return render.svg_to_png(svg), "found"
        except vmc.NotVerified:
            return None, "not_verified"
        except render.UnsafeSvg:
            return None, "unsafe_svg"
        except (LookupError, fetch.FetchError):
            return None, "failed"
