"""tls.py -- TLS to mail providers, and which key exchange group was used.

Can Python tell us the negotiated group?
----------------------------------------
Yes, from Python 3.15 on: ``ssl.SSLSocket.group()`` (gh-136306) returns the
group after the handshake, e.g. "X25519MLKEM768". It needs OpenSSL 3.2 or
later; the image has 3.5. That is the normal path, and it costs nothing.

Before 3.15 (the CI runner, a laptop) ``ssl`` cannot say. Instead of shelling
out to ``openssl s_client`` -- a second binary whose version may not match the
library Python uses -- ``probe_group`` opens one extra TCP connection, runs the
handshake through ``ssl.MemoryBIO`` so it can see the raw bytes, and reads the
group id from the ServerHello's key_share extension (TLS 1.3 sends it in the
clear). Same library, same defaults, same answer. It never logs in, so it adds
nothing to the login count Google watches.

Post-quantum: OpenSSL 3.5's default group list already puts X25519MLKEM768
first, so nothing has to be set. ``context()`` only adds a floor of TLS 1.2.
"""
from __future__ import annotations

import os
import socket
import ssl

# IANA TLS Supported Groups registry, the ones a mail server might pick.
GROUP_NAMES = {
    0x0017: "secp256r1", 0x0018: "secp384r1", 0x0019: "secp521r1",
    0x001D: "X25519", 0x001E: "X448",
    0x0100: "ffdhe2048", 0x0101: "ffdhe3072",
    0x0200: "MLKEM512", 0x0201: "MLKEM768", 0x0202: "MLKEM1024",
    0x11EB: "SecP256r1MLKEM768", 0x11EC: "X25519MLKEM768",
    0x11ED: "SecP384r1MLKEM1024",
}

_HANDSHAKE = 22
_SERVER_HELLO = 2
_KEY_SHARE = 0x0033


# Test setups only: one more CA to trust, ON TOP of the public ones, for a
# throwaway mail server. Production never sets it.
EXTRA_CA_ENV = "KEVINMAIL_EXTRA_CA_FILE"


def context() -> ssl.SSLContext:
    """Verified TLS 1.2+ with the library's default groups (post-quantum first
    on OpenSSL 3.5), plus KEVINMAIL_EXTRA_CA_FILE when set."""
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    extra = os.environ.get(EXTRA_CA_ENV)
    if extra:
        ctx.load_verify_locations(cafile=extra)     # a missing file fails loudly
    return ctx


def is_post_quantum(group: str | None) -> bool:
    return bool(group) and "MLKEM" in group.upper()


def group_of(sock) -> str | None:
    """The group a live SSLSocket negotiated, if this Python can say (3.15+)."""
    fn = getattr(sock, "group", None)
    if fn is None:
        return None
    try:
        return fn()
    except (NotImplementedError, ssl.SSLError, ValueError):
        return None


def server_hello_group(data: bytes) -> str | None:
    """Group id from the first ServerHello's key_share in raw TLS records.

    Works on a HelloRetryRequest too (it is a ServerHello whose key_share is
    just the selected group). None for TLS 1.2 (no key_share) or junk.
    """
    hs = bytearray()
    i = 0
    while i + 5 <= len(data):                      # unwrap handshake records
        ctype, length = data[i], int.from_bytes(data[i + 3:i + 5], "big")
        if ctype == _HANDSHAKE:
            hs += data[i + 5:i + 5 + length]
        elif hs:
            break
        i += 5 + length
    if len(hs) < 4 or hs[0] != _SERVER_HELLO:
        return None
    body = hs[4:4 + int.from_bytes(hs[1:4], "big")]
    try:
        p = 2 + 32                                  # legacy_version, random
        p += 1 + body[p]                            # session id
        p += 2 + 1                                  # cipher suite, compression
        end = p + 2 + int.from_bytes(body[p:p + 2], "big")
        p += 2
        while p + 4 <= end:
            etype = int.from_bytes(body[p:p + 2], "big")
            elen = int.from_bytes(body[p + 2:p + 4], "big")
            if etype == _KEY_SHARE and elen >= 2:
                gid = int.from_bytes(body[p + 4:p + 6], "big")
                return GROUP_NAMES.get(gid, "0x%04x" % gid)
            p += 4 + elen
    except IndexError:
        return None
    return None


def probe_group(host: str, port: int, ctx: ssl.SSLContext | None = None,
                timeout: float = 10.0, addr: str | None = None) -> str | None:
    """Handshake once (no login) and read the group from the ServerHello.
    addr: the address hosts.py already checked, so no second lookup."""
    ctx = ctx or context()
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    tls = ctx.wrap_bio(incoming, outgoing, server_hostname=host)
    seen = bytearray()
    with socket.create_connection((addr or host, port), timeout=timeout) as raw:
        for _ in range(50):
            try:
                tls.do_handshake()
                done = True
            except ssl.SSLWantReadError:
                done = False
            out = outgoing.read()
            if out:
                raw.sendall(out)
            group = server_hello_group(bytes(seen))
            if done or group:
                return group
            chunk = raw.recv(16384)
            if not chunk:
                return server_hello_group(bytes(seen))
            seen += chunk
            incoming.write(chunk)
    return server_hello_group(bytes(seen))


def negotiated_group(sock, host: str, port: int, ctx: ssl.SSLContext | None = None,
                     addr: str | None = None) -> str | None:
    """group_of(sock), or a probe when this Python cannot say. Never raises.
    (Before 3.15 the probe can't speak STARTTLS, so SMTP on 587 is "unknown".)"""
    group = group_of(sock)
    if group or hasattr(sock, "group"):
        return group
    if port == 587:
        return None
    try:
        return probe_group(host, port, ctx, addr=addr)
    except (OSError, ssl.SSLError):
        return None
