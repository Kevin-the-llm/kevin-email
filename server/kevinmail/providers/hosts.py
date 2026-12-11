"""hosts.py -- where the service may connect for mail (interfaces.MailProvider).

An account's IMAP and SMTP hosts are typed by a person, so they must not be a
way into the home network or the cluster. Before every connect and send:

  * resolve the host once, and refuse loopback, private, link-local, CGNAT,
    multicast, reserved and unspecified addresses, unless the host is on
    KEVINMAIL_HOST_ALLOWLIST (for a test mail server only);
  * connect to the address that was checked, never a second lookup, so DNS
    rebinding can't swap in a home address between check and connect;
  * allow only the mail ports: IMAP 993, SMTP 465 or 587, allowlisted or
    not. (any_port exists for the unit tests' throwaway server only.)

KEVINMAIL_HOST_ALLOWLIST: comma-separated host names, matched exactly against
the account's configured host before resolving, ignoring case, no wildcards.
A match skips only the private-address refusal. Leave it empty in production.
"""
from __future__ import annotations

import ipaddress
import os
import socket

from ..interfaces import ProviderError

ALLOWLIST_ENV = "KEVINMAIL_HOST_ALLOWLIST"
IMAP_PORTS = {993}
SMTP_PORTS = {465, 587}
_CGNAT = ipaddress.ip_network("100.64.0.0/10")
# IPv6 ranges that carry or stand for an inner address the checks below do
# not look at: NAT64, 6to4 and the old site-local range.
_INNER_ADDRESS_NETWORKS = (ipaddress.ip_network("64:ff9b::/96"),
                           ipaddress.ip_network("2002::/16"),
                           ipaddress.ip_network("fec0::/10"))


def allowlist() -> set[str]:
    return {h.strip().lower() for h in os.environ.get(ALLOWLIST_ENV, "").split(",") if h.strip()}


def is_public(ip: str) -> bool:
    a = ipaddress.ip_address(ip.split("%")[0])
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    if isinstance(a, ipaddress.IPv6Address):
        for network in _INNER_ADDRESS_NETWORKS:
            if a in network:
                return False
    return not (a.is_private or a.is_loopback or a.is_link_local or a.is_multicast
                or a.is_reserved or a.is_unspecified
                or (isinstance(a, ipaddress.IPv4Address) and a in _CGNAT))


def checked_address(host: str, port: int, ports: set[int],
                    allow: set[str] | None = None, any_port: bool = False) -> str:
    """The one address to connect to for host:port, or ProviderError."""
    allow = allowlist() if allow is None else {h.lower() for h in allow}
    allowed = host.lower().rstrip(".") in allow
    if not any_port and port not in ports:
        raise ProviderError("That port isn't allowed for mail (use %s)."
                            % " or ".join(str(p) for p in sorted(ports)))
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as e:
        raise ProviderError("Could not find that mail server.") from e
    for _family, _type, _proto, _canon, addr in infos:
        ip = addr[0]
        if allowed or is_public(ip):
            return ip
    raise ProviderError("That mail server address isn't allowed.")
