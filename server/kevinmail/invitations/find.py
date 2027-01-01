"""find.py -- the invitation in a message, as Kevin Calendar takes it."""
from __future__ import annotations

from ..api.convert import sender_verified
from ..interfaces import Store
from ..models import Attachment, Message

CALENDAR_TYPES = ("text/calendar", "application/ics")
MAX_ICS_BYTES = 1024 * 1024


def calendar_file(message: Message) -> Attachment | None:
    """The message's first calendar file, if it has one."""
    for attachment in message.attachments:
        is_calendar = (attachment.content_type in CALENDAR_TYPES
                       or attachment.filename.lower().endswith(".ics"))
        if is_calendar and attachment.size <= MAX_ICS_BYTES:
            return attachment
    return None


def find_invitation(store: Store, owner_id: str, message: Message,
                    authserv_ids: frozenset[str]) -> dict | None:
    """MailMessage in the calendar's API, or None for a mail without a calendar
    file and for the person's own copy of what they sent."""
    attachment = calendar_file(message)
    if attachment is None:
        return None
    my_address = store.account(owner_id, message.account_id).email.lower()
    sender = message.from_.email.lower()
    if sender == my_address:
        return None
    _name, _type, content = store.attachment(owner_id, message.id, attachment.id)
    return {
        "ics": content.decode("utf-8", "replace"),
        "sender": sender,
        "my_address": my_address,
        "is_verified": sender_verified(message, authserv_ids),
        "is_known_sender": store.is_known_sender(owner_id, sender),
    }
