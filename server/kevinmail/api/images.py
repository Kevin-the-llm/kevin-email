"""images.py -- the pictures in a message, fetched for the app.

The sanitizer (sync/parser.py) keeps each <img> but blocks remote ones: their
address moves to data-remote-src. When the person taps Show images, the app
asks for them here by position, and the home server fetches each one. The
sender sees the home server, never the person's phone, address or browser.

The address comes from a stranger's mail, so the fetch is fenced like hosts.py:
public addresses only, checked again at every redirect and pinned for the
connection (no DNS rebinding), ports 80 and 443, a size cap, and raster image
types only (an SVG can carry script).
"""
from __future__ import annotations

import dataclasses as dc
import http.client
import ipaddress
import socket
import ssl
import urllib.parse
from html.parser import HTMLParser
from typing import Callable

from .hosts import INTERNAL_SUFFIXES, is_public

MAX_IMAGE_BYTES = 5 * 1024 * 1024
TIMEOUT_S = 10
MAX_REDIRECTS = 3
REDIRECT_CODES = (301, 302, 303, 307, 308)

# Raster types a browser and an Android WebView draw without running anything.
IMAGE_TYPES = frozenset({
    "image/png", "image/jpeg", "image/gif", "image/webp", "image/avif",
    "image/bmp", "image/x-icon", "image/vnd.microsoft.icon",
})

# Labels some senders put on real pictures. The bytes decide what they are.
VAGUE_TYPES = frozenset({
    "", "image/jpg", "image/pjpeg", "image/x-png",
    "application/octet-stream", "binary/octet-stream",
})

# Says what it is without naming the person or the app's version.
USER_AGENT = "Mozilla/5.0 (compatible; HomeImageProxy)"


@dc.dataclass(frozen=True)
class ImageRef:
    """One picture in a message. kind is "remote" (source is its address)
    or "inline" (source is the id of the attachment it shows)."""
    kind: str
    source: str


@dc.dataclass(frozen=True)
class FetchFence:
    """Where a remote fetch may go. Tests swap in a local server."""
    resolve: Callable = socket.getaddrinfo
    address_allowed: Callable[[str], bool] = is_public
    ports: frozenset = frozenset({80, 443})


class ImageFetchFailed(Exception):
    """The picture could not be fetched. reason is a short metric label."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class _ImageFinder(HTMLParser):
    """Collects the pictures of sanitized HTML, in document order."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.refs: list[ImageRef] = []

    def handle_starttag(self, tag, attrs):
        if tag != "img":
            return
        values = dict(attrs)
        remote_source = values.get("data-remote-src")
        source = values.get("src") or ""
        if remote_source:
            self.refs.append(ImageRef("remote", remote_source))
        elif source.startswith("cid:"):
            self.refs.append(ImageRef("inline", source[len("cid:"):]))


def image_refs(body_html: str) -> list[ImageRef]:
    """The pictures of a message's sanitized HTML, in the order the app counts
    them: every <img> with a data-remote-src or a cid: src."""
    finder = _ImageFinder()
    finder.feed(body_html or "")
    finder.close()
    return finder.refs


def fetch_remote_image(url: str, fence: FetchFence = FetchFence()) -> tuple[str, bytes]:
    """-> (content type, bytes) of the picture at url, following at most
    MAX_REDIRECTS redirects. Raises ImageFetchFailed."""
    for _ in range(MAX_REDIRECTS + 1):
        target = _target(url, fence)
        address = _public_address(target.hostname, target.port, fence)
        connection = _pinned_connection(target, address)
        try:
            response = _get(connection, target)
            if response.status in REDIRECT_CODES:
                location = response.getheader("Location")
                if not location:
                    raise ImageFetchFailed("bad_redirect")
                url = urllib.parse.urljoin(url, location)
                continue
            if response.status != 200:
                raise ImageFetchFailed("http_error")
            return _read_image(response)
        except (OSError, ValueError, http.client.HTTPException):
            # ValueError: a name http.client can't put in a Host header.
            raise ImageFetchFailed("unreachable") from None
        finally:
            connection.close()
    raise ImageFetchFailed("too_many_redirects")


@dc.dataclass(frozen=True)
class _Target:
    scheme: str
    hostname: str
    port: int
    path: str


def _target(url: str, fence: FetchFence) -> _Target:
    """Split url into what the fetch needs, refusing anything but plain
    http(s) on an allowed port."""
    if url.startswith("//"):
        url = "https:" + url
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        raise ImageFetchFailed("bad_address") from None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.hostname:
        raise ImageFetchFailed("bad_address")
    if parts.username or parts.password:
        raise ImageFetchFailed("bad_address")
    if port is None:
        port = 443 if scheme == "https" else 80
    if port not in fence.ports:
        raise ImageFetchFailed("bad_address")
    path = parts.path or "/"
    if parts.query:
        path = path + "?" + parts.query
    return _Target(scheme, parts.hostname.rstrip(".").lower(), port, path)


def _public_address(hostname: str, port: int, fence: FetchFence) -> str:
    """The one address the fetch connects to. Every address the name has
    must be allowed, so a name that also points inside is refused."""
    if hostname == "localhost" or hostname.endswith(INTERNAL_SUFFIXES):
        raise ImageFetchFailed("private_address")
    if _is_literal_address(hostname):
        if not fence.address_allowed(hostname):
            raise ImageFetchFailed("private_address")
        return hostname
    if "." not in hostname:
        raise ImageFetchFailed("private_address")
    try:
        infos = fence.resolve(hostname, port, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        raise ImageFetchFailed("unknown_host") from None
    addresses = []
    for info in infos:
        addresses.append(info[4][0])
    if not addresses:
        raise ImageFetchFailed("unknown_host")
    for address in addresses:
        if not fence.address_allowed(address):
            raise ImageFetchFailed("private_address")
    return addresses[0]


def _is_literal_address(hostname: str) -> bool:
    """True for 93.184.215.14 or 2606:2800::1, False for a name."""
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        return False
    return True


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """Connects to an address checked beforehand, not a fresh lookup of the
    name, so DNS can't swap in an inside address between check and connect."""

    def __init__(self, hostname: str, port: int, address: str):
        super().__init__(hostname, port, timeout=TIMEOUT_S)
        self.pinned_address = address

    def connect(self):
        self.sock = socket.create_connection((self.pinned_address, self.port), self.timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """As _PinnedHTTPConnection, with the certificate checked for the name."""

    def __init__(self, hostname: str, port: int, address: str):
        self.tls = ssl.create_default_context()
        super().__init__(hostname, port, timeout=TIMEOUT_S, context=self.tls)
        self.pinned_address = address

    def connect(self):
        plain = socket.create_connection((self.pinned_address, self.port), self.timeout)
        self.sock = self.tls.wrap_socket(plain, server_hostname=self.host)


def _pinned_connection(target: _Target, address: str) -> http.client.HTTPConnection:
    """An HTTP or HTTPS connection to target's name, pinned to address."""
    if target.scheme == "https":
        return _PinnedHTTPSConnection(target.hostname, target.port, address)
    return _PinnedHTTPConnection(target.hostname, target.port, address)


def _get(connection: http.client.HTTPConnection, target: _Target) -> http.client.HTTPResponse:
    """GET with no cookies, no referrer and nothing about the person."""
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "image/avif,image/webp,image/png,image/*;q=0.8",
        "Accept-Encoding": "identity",
    }
    connection.request("GET", target.path, headers=headers)
    return connection.getresponse()


def _read_image(response: http.client.HTTPResponse) -> tuple[str, bytes]:
    """The body and its real type, if it is a raster picture no larger than
    MAX_IMAGE_BYTES."""
    declared_type = (response.getheader("Content-Type") or "").split(";")[0].strip().lower()
    if declared_type not in IMAGE_TYPES and declared_type not in VAGUE_TYPES:
        raise ImageFetchFailed("not_an_image")
    declared_length = response.getheader("Content-Length")
    if declared_length and declared_length.isdigit() and int(declared_length) > MAX_IMAGE_BYTES:
        raise ImageFetchFailed("too_large")
    data = response.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise ImageFetchFailed("too_large")
    return picture_type(data), data


def picture_type(data: bytes) -> str:
    """The raster type data really is, from its first bytes. Raises
    ImageFetchFailed for anything else, whatever its label said."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    if data[4:12] == b"ftypavif" or data[4:12] == b"ftypavis":
        return "image/avif"
    if data.startswith(b"BM"):
        return "image/bmp"
    if data.startswith(b"\x00\x00\x01\x00"):
        return "image/x-icon"
    raise ImageFetchFailed("not_an_image")
