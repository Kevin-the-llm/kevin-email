"""hosts.py -- may a person point the service at this mail server?

Adding an account makes the service connect to a host the person typed. To
keep that from probing the home network (SSRF), a host must resolve only to
public addresses, unless it is on KEVINMAIL_HOST_ALLOWLIST (for example a
test mail server). Names that can only be internal are refused before
any lookup.

This check runs when the account is added. The sync checks the address again at
connect time, so a name that later re-resolves to a private address (DNS
rebinding) is still refused there.
"""
from __future__ import annotations

import ipaddress
import socket

INTERNAL_SUFFIXES = (".local", ".internal", ".home", ".lan", ".svc",
                     ".cluster.local", ".localhost", ".arpa")


class PrivateHost(ValueError):
    """The host is, or resolves to, somewhere inside."""


class UnknownHost(ValueError):
    """The host could not be found."""


def is_public(ip: str) -> bool:
    a = ipaddress.ip_address(ip.split("%", 1)[0])
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    return a.is_global and not a.is_multicast


def check_mail_host(name: str, port: int, allow: frozenset[str],
                    resolve=socket.getaddrinfo) -> None:
    host = name.strip().rstrip(".").lower()
    if host in allow:
        return
    if host == "localhost" or host.endswith(INTERNAL_SUFFIXES) or "." not in host:
        raise PrivateHost(host)
    try:
        ipaddress.ip_address(host)
        literal = True
    except ValueError:
        literal = False
    if literal:
        if not is_public(host):
            raise PrivateHost(host)
        return
    try:
        infos = resolve(host, port, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        raise UnknownHost(host) from None
    addrs = {info[4][0] for info in infos}
    if not addrs:
        raise UnknownHost(host)
    if not all(is_public(a) for a in addrs):
        raise PrivateHost(host)
