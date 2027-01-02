"""codec.py -- models to JSON bytes and back, for sealing.

Explicit per type, so a stored blob never turns into something unexpected.
"""
from __future__ import annotations

import dataclasses as dc
import datetime as dt
import enum
import json

from ..models import (
    Account, AccountStatus, Address, Attachment, KevinMark, Link, Message,
    OutboxMail, OutboxState, ProviderKind, Settings, Signal, Verdict,
)


def _default(value):
    """JSON for the types dataclasses hold."""
    if isinstance(value, dt.datetime):
        return value.isoformat()
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, (set, frozenset, tuple)):
        return list(value)
    raise TypeError(type(value).__name__)


def dumps(value) -> bytes:
    """A model or plain value as compact JSON bytes."""
    if dc.is_dataclass(value):
        value = dc.asdict(value)
    return json.dumps(value, default=_default, separators=(",", ":")).encode()


def loads(data: bytes):
    """JSON bytes back to plain values."""
    return json.loads(data)


def _date(value):
    if not value:
        return None
    return dt.datetime.fromisoformat(value)


def utc(value: dt.datetime) -> dt.datetime:
    """Naive datetimes are taken as UTC."""
    if value.tzinfo:
        return value
    return value.replace(tzinfo=dt.timezone.utc)


def address(data) -> Address | None:
    """An Address from its dict, or None."""
    if not data:
        return None
    return Address(data["email"], data.get("name", ""))


def message(data: dict) -> Message:
    """A Message from its stored dict."""
    return Message(
        id=data["id"], thread_id=data["thread_id"], account_id=data["account_id"],
        message_id_header=data["message_id_header"], from_=address(data["from_"]),
        to=[address(item) for item in data["to"]],
        cc=[address(item) for item in data["cc"]],
        bcc=[address(item) for item in data.get("bcc", [])],
        date=_date(data["date"]), subject=data["subject"], body_text=data["body_text"],
        body_html=data.get("body_html"), reply_to=address(data.get("reply_to")),
        in_reply_to=data.get("in_reply_to"), references=list(data.get("references", [])),
        links=[Link(**link) for link in data.get("links", [])],
        attachments=[Attachment(**item) for item in data.get("attachments", [])],
        remote_images=data.get("remote_images", 0), seen=data.get("seen", False),
        starred=data.get("starred", False), labels=list(data.get("labels", [])),
        auth_results=data.get("auth_results", ""),
        list_unsubscribe=data.get("list_unsubscribe"))


def account(data: dict) -> Account:
    """An Account from its stored dict."""
    return Account(
        id=data["id"], owner_id=data["owner_id"], kind=ProviderKind(data["kind"]),
        email=data["email"], display_name=data["display_name"], username=data["username"],
        imap_host=data["imap_host"], imap_port=data["imap_port"],
        smtp_host=data["smtp_host"], smtp_port=data["smtp_port"],
        status=AccountStatus(data["status"]), last_sync=_date(data.get("last_sync")),
        provider_tls_group=data.get("provider_tls_group"),
        sender_name=data.get("sender_name"), signature=data.get("signature", ""))


def outbox_mail(row, details: dict) -> OutboxMail:
    """An OutboxMail from its row and the sealed details."""
    return OutboxMail(
        id=row["id"], owner_id=row["owner_id"], account_id=row["account_id"],
        send_at=dt.datetime.fromtimestamp(row["send_at"], dt.timezone.utc),
        state=OutboxState(row["state"]), tries=row["tries"],
        is_scheduled=bool(row["is_scheduled"]),
        to=[address(item) for item in details["to"]], subject=details["subject"],
        snippet=details["snippet"], draft_id=details["draft_id"], problem=details["problem"])


def mark(verdict: str, data: dict) -> KevinMark:
    """A KevinMark from its verdict and stored dict."""
    signals = []
    for name in data.get("signals", []):
        try:
            signals.append(Signal(name))
        except ValueError:
            pass  # a signal from a newer version; drop rather than fail
    return KevinMark(Verdict(verdict), data.get("reason", ""), signals)


def settings(data: dict) -> Settings:
    """Settings from their stored dict, ignoring unknown keys."""
    known = set()
    for field in dc.fields(Settings):
        known.add(field.name)
    values = {}
    for name, value in data.items():
        if name in known:
            values[name] = value
    # Saved before spam levels existed: the old switch turned off is "off".
    if "spam_level" not in data and data.get("spam_protection") is False:
        values["spam_level"] = "off"
    return Settings(**values)
