"""unsubscribe.py -- asks a sender to take the person off its list.

Only for a person's tap. The ways, best first, as in Gmail:

  one click   a POST to the address in List-Unsubscribe (RFC 8058)
  by mail     a message to the address in List-Unsubscribe (RFC 2369)
  website     the app shows its address, and the person does the rest there

The first two act for the person, so they need a sender that the mail server
proved. One click also needs the sender's signature over the two headers, and
a message only goes to the sender's own domain: a stranger must not choose whom
the person writes to.

The address comes from a stranger's mail, so the POST is fenced like the logos
(logos/fetch.py): public addresses only, no redirects, and nothing about the
person but what the sender put in the address.
"""
from __future__ import annotations

import datetime as dt
import email.parser
import email.policy
import http.client
import re
import ssl
import urllib.parse
from typing import Callable

from .api import convert
from .interfaces import Mailbox, Store
from .logjson import hid, log
from .logos.fetch import FetchError, PinnedHTTPSConnection, checked_url, public_address
from .models import Address, Message, Outgoing
from .quick_actions import HEADER_ADDRESS, find_unsubscribe_page
from .safety.rules import host_of

# A sender that wrote in this time is a subscription. Long enough for a
# newsletter that comes once a month.
RECENT = dt.timedelta(days=90)

ONE_CLICK = "List-Unsubscribe=One-Click"
SIGNED_HEADERS = {"list-unsubscribe", "list-unsubscribe-post"}
POST_SECONDS = 15
MAX_WORDS = 500
_PLAIN_ADDRESS = re.compile(r"[^\s@<>,;\"]+@[^\s@<>,;\"]+")

# Domains where every address is another person.
SHARED_DOMAINS = {
    "aol.com", "comcast.net", "fastmail.com", "gmail.com", "gmx.com", "gmx.de", "gmx.net",
    "googlemail.com", "hotmail.com", "icloud.com", "live.com", "mac.com", "mail.com", "me.com",
    "msn.com", "outlook.com", "pm.me", "proton.me", "protonmail.com", "web.de", "yahoo.com",
    "yandex.com", "zoho.com",
}


class NoWayOut(Exception):
    """The sender gives no way to unsubscribe that is safe to use."""


def post_one_click(page: str, find_address: Callable[[str], str] = public_address) -> None:
    """Send the one-click request. FetchError unless the sender says yes."""
    try:
        parts = checked_url(page)
    except ValueError:
        raise FetchError("bad address") from None
    context = ssl.create_default_context()
    connection = PinnedHTTPSConnection(parts.hostname, find_address(parts.hostname), context,
                                       POST_SECONDS)
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    try:
        connection.request("POST", path, body=ONE_CLICK, headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "Mozilla/5.0 (compatible; OneClickUnsubscribe)"})
        status = connection.getresponse().status
    except (OSError, ValueError, http.client.HTTPException):
        raise FetchError("connection failed") from None
    finally:
        connection.close()
    # A redirect is not a yes: RFC 8058 forbids senders to answer with one.
    if not 200 <= status < 300:
        raise FetchError("status %d" % status)


def offers_one_click(rfc822: bytes) -> bool:
    """The sender offers one click, and signed that it does."""
    headers = email.parser.BytesHeaderParser(policy=email.policy.compat32).parsebytes(rfc822)
    offer = "".join(str(headers.get("List-Unsubscribe-Post", "")).split())
    if offer.lower() != ONE_CLICK.lower():
        return False
    for signature in headers.get_all("DKIM-Signature", []):
        if SIGNED_HEADERS <= signed_header_names(str(signature)):
            return True
    return False


def signed_header_names(signature: str) -> set[str]:
    """The header names in a DKIM signature's h= tag."""
    for tag in signature.split(";"):
        name, _, value = tag.partition("=")
        if name.strip() == "h":
            return {header.strip().lower() for header in value.split(":")}
    return set()


def unsubscribe_mail(header: str, account_id: str, sender: str) -> Outgoing | None:
    """The message that the first mailto: address of the sender's own in a
    List-Unsubscribe header asks for. Only its subject is used, never its body,
    a Cc or a second address."""
    for found in HEADER_ADDRESS.findall(header):
        link = "".join(found.split())
        if not link.lower().startswith("mailto:"):
            continue
        address, _, query = link[len("mailto:"):].partition("?")
        address = urllib.parse.unquote(address)
        if not _PLAIN_ADDRESS.fullmatch(address) or not belongs_to_sender(address, sender):
            continue
        # In a mailto: link a "+" is a plus sign, not a space (RFC 6068).
        fields = urllib.parse.parse_qs(query.replace("+", "%2B"))
        return Outgoing(account_id, to=[Address(address)],
                        subject=_subject(fields), body_text="unsubscribe")
    return None


def belongs_to_sender(address: str, sender: str) -> bool:
    """address is at the sender's domain, or one above or below it. Two domains
    beside each other don't count: shop.co.id and bank.co.id are strangers."""
    if address.lower() == sender.lower():
        return True
    address_domain, sender_domain = host_of(address), host_of(sender)
    if not address_domain or not sender_domain or address_domain in SHARED_DOMAINS:
        return False
    if address_domain == sender_domain:
        return True
    return (address_domain.endswith("." + sender_domain)
            or sender_domain.endswith("." + address_domain))


def _subject(fields: dict) -> str:
    """The sender's subject on one line: it often says which list it is."""
    words = " ".join(fields.get("subject", [""])[0].split())
    return words[:MAX_WORDS] or "unsubscribe"


class Unsubscriber:
    """Takes a person off a sender's list."""

    def __init__(self, store: Store, mailbox: Mailbox,
                 authserv_ids: frozenset[str] = convert.DEFAULT_AUTHSERV,
                 post: Callable[[str], None] = post_one_click):
        self.store, self.mailbox = store, mailbox
        self.authserv_ids, self.post = authserv_ids, post

    def unsubscribe(self, owner_id: str, account_id: str, address: str) -> str | None:
        """None when the sender was asked. Else the page where the person has
        to do it. NotFound without list mail from address, NoWayOut when that
        mail gives no way, ProviderError when a message could not be sent."""
        message = self.store.newest_list_mail(owner_id, account_id, address)
        page = find_unsubscribe_page(message.list_unsubscribe)
        if self._ask_sender(owner_id, message, page):
            self.store.set_unsubscribed(owner_id, account_id, address,
                                        dt.datetime.now(dt.timezone.utc))
            return None
        if page is None:
            raise NoWayOut()
        return page

    def _ask_sender(self, owner_id: str, message: Message, page: str | None) -> bool:
        """Ask for the person. False when only the person can."""
        if not convert.sender_verified(message, self.authserv_ids):
            return False
        if page is not None and offers_one_click(self.store.raw_message(owner_id, message.id)):
            try:
                self.post(page)
                log("unsubscribed", message=hid(message.id), way="one_click")
                return True
            except FetchError as error:
                log("one_click_failed", message=hid(message.id), why=str(error))
        mail = unsubscribe_mail(message.list_unsubscribe, message.account_id,
                                message.from_.email)
        if mail is None:
            return False
        self.mailbox.send(owner_id, mail)
        log("unsubscribed", message=hid(message.id), way="mail")
        return True
