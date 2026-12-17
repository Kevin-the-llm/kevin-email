"""fetch.py -- one HTTPS GET for a BIMI certificate.

The URL comes from a stranger's DNS record, so it must not be a way into the
home network: the host is resolved once, only a public address is used, and
the connection goes to that checked address (no second lookup for DNS
rebinding to swap). No redirects, no cookies, a size cap and a time cap.
"""
from __future__ import annotations

import http.client
import socket
import ssl
import urllib.parse

from ..providers.hosts import is_public

FETCH_SECONDS = 5
MAX_BYTES = 256 * 1024


class FetchError(Exception):
    """The certificate could not be fetched. Says nothing about the sender."""


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    """An HTTPS connection to one already checked address, with TLS still
    checked against the host name."""

    def __init__(self, host: str, address: str, context: ssl.SSLContext, timeout: float):
        super().__init__(host, 443, context=context, timeout=timeout)
        self.checked_address = address
        self.tls_context = context

    def connect(self):
        raw = socket.create_connection((self.checked_address, 443), self.timeout)
        self.sock = self.tls_context.wrap_socket(raw, server_hostname=self.host)


def public_address(host: str) -> str:
    """The first public address of host, or FetchError."""
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise FetchError("no address") from None
    for _family, _type, _proto, _canon, address in infos:
        if is_public(address[0]):
            return address[0]
    raise FetchError("not a public address")


def checked_url(url: str) -> urllib.parse.SplitResult:
    """The URL split up, if it is plain https on the default port."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise FetchError("not https")
    if parts.port not in (None, 443) or parts.username or parts.password:
        raise FetchError("unusual https url")
    return parts


def https_get(url: str, resolve=public_address, timeout: float = FETCH_SECONDS,
              max_bytes: int = MAX_BYTES) -> bytes:
    """The body of a 200 answer to GET url, or FetchError."""
    parts = checked_url(url)
    address = resolve(parts.hostname)
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    connection = PinnedHTTPSConnection(parts.hostname, address, context, timeout)
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    try:
        connection.request("GET", path, headers={"User-Agent": "kevinmail-bimi",
                                                 "Accept": "*/*"})
        response = connection.getresponse()
        if response.status != 200:
            raise FetchError("status %d" % response.status)
        body = response.read(max_bytes + 1)
    except (OSError, http.client.HTTPException):
        raise FetchError("connection failed") from None
    finally:
        connection.close()
    if len(body) > max_bytes:
        raise FetchError("too large")
    return body
