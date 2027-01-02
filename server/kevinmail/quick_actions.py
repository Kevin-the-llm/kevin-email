"""quick_actions.py -- the one button a thread gets in the list.

Found by rules, never by Kevin. Nothing here opens an address: the app shows
it first, and only the person's tap opens it.

  Track package   a UPS, USPS or FedEx number in the mail. The address is the
                  carrier's own, made here, so a mail can't choose it.
  Unsubscribe     the https address in the List-Unsubscribe header.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from .models import KevinMark, Message, QuickAction, Signal, Verdict
from .safety.check import rules_say_phishing

UPS_PAGE = "https://www.ups.com/track?tracknum="
USPS_PAGE = "https://tools.usps.com/go/TrackConfirmAction?tLabels="
FEDEX_PAGE = "https://www.fedex.com/fedextrack/?trknbr="

MAX_ADDRESS_LENGTH = 2000

_TRUSTED_VERDICTS = (Verdict.OK, Verdict.SAFE, Verdict.NONE)

_UPS_NUMBER = re.compile(r"\b1Z[0-9A-Z]{16}\b")
# Often printed in groups of four.
_USPS_NUMBER = re.compile(r"\b9[2-5](?: ?[0-9]){20}\b")
_FEDEX_NUMBER = re.compile(r"\b[0-9]{12}\b")
HEADER_ADDRESS = re.compile(r"<([^<>]*)>")


def may_have_button(mark: KevinMark) -> bool:
    """False for mail that may be a trick, or that is not checked yet."""
    if mark.verdict not in _TRUSTED_VERDICTS:
        return False
    # A low phishing level turns the verdict of such mail into NONE. Only
    # its signals still tell.
    if Signal.INJECTION_SUSPECTED in mark.signals:
        return False
    return not rules_say_phishing(mark.signals)


def quick_action_for(message: Message) -> QuickAction | None:
    """The button for message, or None. A package goes before unsubscribing."""
    tracking_page = find_tracking_page(message.subject + "\n" + message.body_text)
    if tracking_page is not None:
        return QuickAction("track_package", "Track package", tracking_page)
    unsubscribe_page = find_unsubscribe_page(message.list_unsubscribe or "")
    if unsubscribe_page is not None:
        return QuickAction("unsubscribe", "Unsubscribe", unsubscribe_page)
    return None


def is_list_mail(message: Message) -> bool:
    """True for mail that says how to stop it: newsletters, offers, mailing lists."""
    for address in HEADER_ADDRESS.findall(message.list_unsubscribe or ""):
        if address.strip().lower().startswith(("https:", "mailto:")):
            return True
    return False


def find_unsubscribe_page(header: str) -> str | None:
    """The first https address in a List-Unsubscribe header. One that only
    gives an email address gets no button."""
    for found in HEADER_ADDRESS.findall(header):
        address = "".join(found.split())      # long headers are folded
        if is_safe_page(address):
            return address
    return None


def is_safe_page(address: str) -> bool:
    """True for a plain https address, with no login in front of the host."""
    if len(address) > MAX_ADDRESS_LENGTH or not address.isprintable():
        return False
    try:
        parts = urlsplit(address)
    except ValueError:
        return False
    return parts.scheme == "https" and bool(parts.hostname) and "@" not in parts.netloc


def find_tracking_page(text: str) -> str | None:
    """The carrier's page for the first real tracking number in text."""
    for number in _UPS_NUMBER.findall(text):
        if is_ups_number(number):
            return UPS_PAGE + number
    for number in _USPS_NUMBER.findall(text):
        digits = number.replace(" ", "")
        if is_usps_number(digits):
            return USPS_PAGE + digits
    # Twelve digits can be an order number too, so FedEx must be named.
    if "fedex" not in text.lower():
        return None
    for number in _FEDEX_NUMBER.findall(text):
        if is_fedex_number(number):
            return FEDEX_PAGE + number
    return None


def is_ups_number(number: str) -> bool:
    """Checks the last digit of a 1Z number. Letters count as (code - 63) % 10."""
    if not number[-1].isdigit():
        return False
    total = 0
    for position, character in enumerate(number[2:-1]):
        value = int(character) if character.isdigit() else (ord(character) - 63) % 10
        total += value * 2 if position % 2 else value
    return (10 - total % 10) % 10 == int(number[-1])


def is_usps_number(digits: str) -> bool:
    """Checks the last digit: from the right, the others count 3, 1, 3, 1..."""
    total = 0
    for position, digit in enumerate(reversed(digits[:-1])):
        total += int(digit) * (1 if position % 2 else 3)
    return (10 - total % 10) % 10 == int(digits[-1])


def is_fedex_number(digits: str) -> bool:
    """Checks the last digit: from the right, the others count 1, 3, 7, 1..."""
    weights = (1, 3, 7)
    total = 0
    for position, digit in enumerate(reversed(digits[:-1])):
        total += int(digit) * weights[position % 3]
    return total % 11 % 10 == int(digits[-1])
