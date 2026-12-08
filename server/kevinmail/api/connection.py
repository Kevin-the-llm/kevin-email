"""connection.py -- how a request reached home, for the "Secure" row.

The ingress passes the key exchange it negotiated with the client as
X-SSL-Curve (nginx's $ssl_curve) and the client's address as X-Real-IP.
Only the ingress can reach this pod (NetworkPolicy), so the headers are
trusted as far as that goes.
"""
from __future__ import annotations

import ipaddress

# The client network of the common linuxserver/wireguard image.
DEFAULT_VPN_NETS = "10.13.13.0/24"

# nginx names hybrid groups by OpenSSL's name (X25519MLKEM768) or, for some
# builds, by number: 0x11ec is X25519MLKEM768, 0x11eb SecP256r1MLKEM768,
# 0x11ed SecP384r1MLKEM1024 (IANA TLS Supported Groups).
_PQ_NUMBERS = {"0x11eb", "0x11ec", "0x11ed", "4587", "4588", "4589"}


def is_post_quantum(group: str) -> bool:
    g = group.strip().lower()
    return "mlkem" in g or "kyber" in g or g in _PQ_NUMBERS


def parse_nets(text: str) -> list:
    return [ipaddress.ip_network(n.strip(), strict=False)
            for n in text.split(",") if n.strip()]


def describe(curve: str | None, client_ip: str | None, vpn_nets: list) -> dict:
    group = (curve or "").strip()[:64] or "unknown"
    via = "home"
    try:
        ip = ipaddress.ip_address((client_ip or "").strip())
        if any(ip in n for n in vpn_nets):
            via = "vpn"
    except ValueError:
        pass
    return {"tls_group": group, "post_quantum": is_post_quantum(group), "via": via}
