"""providers -- one MailProvider per kind of account.

    provider_for("gmail")  -> ImapProvider with the Gmail extensions
    provider_for("imap")   -> ImapProvider for any IMAP+SMTP server

Proton (later) is one more entry: Proton Bridge serves IMAP
on 1143 and SMTP on 1025 with its own certificate, so it will be an
ImapProvider subclass with Bridge's CA as ssl_context and labels as folders.
Until then its kind is known but refused.
"""
from __future__ import annotations

from typing import Callable

from ..interfaces import MailProvider, ProviderError
from ..models import ProviderKind
from .imap import ImapProvider

_REGISTRY: dict[str, Callable[[], MailProvider]] = {
    ProviderKind.GMAIL.value: lambda: ImapProvider("gmail", gmail=True),
    ProviderKind.IMAP.value: lambda: ImapProvider("imap", gmail=False),
}


def register(kind: str, factory: Callable[[], MailProvider]) -> None:
    _REGISTRY[kind] = factory


def provider_for(kind) -> MailProvider:
    key = kind.value if isinstance(kind, ProviderKind) else str(kind)
    if key not in _REGISTRY:
        raise ProviderError("That kind of account is not supported yet.")
    return _REGISTRY[key]()


__all__ = ["ImapProvider", "provider_for", "register"]
