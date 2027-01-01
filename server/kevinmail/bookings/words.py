"""words.py -- a booking that is only in a mail's words.

Kevin reads those. Code picks the mail worth his time, and checks his answer:
a day or a time that the mail doesn't have is made up, and is dropped.
"""
from __future__ import annotations

import datetime as dt
import re

from ..kevin import guard
from .airports import find_airport
from .booking import Booking
from .reservations import LONGEST_TITLE, clean_line

MAX_BOOKINGS = 6
# A booking is rarely further ahead. A wrong year is.
MAX_DAYS_AHEAD = 550

_BOOKED = re.compile(
    r"\b(your|the) (\w+ ){0,2}(booking|reservation|flight|trip|stay|itinerary|tickets?|table|"
    r"appointment|visit)\b"
    r"|\b(booking|reservation|appointment|order|table|flight) (is |has been |was )?(confirmed|booked)\b"
    r"|\b(booking|reservation|flight|trip|travel|appointment|ticket) "
    r"(confirmation|reference|number|details|reminder)\b"
    r"|\b(e-?ticket|boarding pass|check-?in)\b", re.I)
_MONTH = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_DATE = re.compile(
    r"\b%s \d{1,2}\b|\b\d{1,2}(st|nd|rd|th)?( of)? %s\b|\b\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}\b"
    % (_MONTH, _MONTH), re.I)
_TIME = re.compile(r"\b(\d{1,2})[:.h](\d{2})\s*([ap])?|\b(\d{1,2})\s*([ap])\.?\s?m\b", re.I)

_FIELD = re.compile(r"^\W*(title|date|start|end date|end|from|to|where|number)\s*:\s*(.*)$", re.I)


def looks_like_booking(subject: str, body_text: str) -> bool:
    """Whether the mail talks of something booked and gives a date."""
    text = "%s\n%s" % (subject, body_text)
    return bool(_BOOKED.search(text)) and bool(_DATE.search(text))


def parse_answer(answer: str, mail_text: str, mail_date: dt.date, home_zone: str) -> list[Booking] | None:
    """Kevin's answer as bookings. [] when he found none, and None when the
    answer is in no form that was asked for."""
    lines = [guard.plain(text).strip() for text in (answer or "").splitlines()]
    if any(re.fullmatch(r"\W*none\W*", text, re.I) for text in lines):
        return []
    blocks = _read_blocks(lines)
    if not blocks:
        return None
    bookings = []
    for block in blocks[:MAX_BOOKINGS]:
        booking = _booking_of(block, mail_text, mail_date, home_zone)
        if booking is not None:
            bookings.append(booking)
    return bookings


def _read_blocks(lines: list[str]) -> list[dict[str, str]]:
    """The fields of each booking. A TITLE line starts the next one."""
    blocks: list[dict[str, str]] = []
    for text in lines:
        match = _FIELD.match(text)
        if match is None:
            continue
        name, value = match.group(1).lower(), match.group(2).strip()
        if name == "title":
            blocks.append({})
        if blocks and not re.fullmatch(r"\W*(none|n/?a|unknown)?\W*", value, re.I):
            blocks[-1][name] = value
    return blocks


def _booking_of(block, mail_text, mail_date, home_zone) -> Booking | None:
    title = clean_line(block.get("title", ""), LONGEST_TITLE)
    day = _read_day(block.get("date"), mail_text, mail_date)
    if not title or day is None:
        return None
    end_day = _read_day(block.get("end date"), mail_text, mail_date)
    location = clean_line(block.get("where", ""))
    number = clean_line(block.get("number", ""))
    notes = ""
    if number and number.lower() in mail_text.lower():
        notes = "Booking number: %s" % number
    else:
        number = ""
    start_time = _read_time(block.get("start"), mail_text)
    if start_time is None:
        if end_day is not None and end_day < day:
            end_day = None
        return Booking(title, day, end_day, location=location, notes=notes, number=number,
                       by_kevin=True)
    leaves_from = find_airport(block.get("from", ""))
    goes_to = find_airport(block.get("to", ""))
    zone = leaves_from.zone if leaves_from else home_zone
    end_zone = goes_to.zone if goes_to else zone
    start = dt.datetime.combine(day, start_time)
    end = None
    end_time = _read_time(block.get("end"), mail_text)
    if end_time is not None:
        end = _end_after(start, dt.datetime.combine(end_day or day, end_time), zone == end_zone)
    return Booking(title, start, end, zone, end_zone, location, notes, number, by_kevin=True)


def _end_after(start, end, is_same_zone) -> dt.datetime | None:
    """The end, or None when it makes no sense. A flight to the west can land
    at an earlier clock time than it left."""
    if end > start or (not is_same_zone and start - end < dt.timedelta(days=1)):
        return end
    return None


def _read_day(text: str | None, mail_text: str, mail_date: dt.date) -> dt.date | None:
    """A day that Kevin wrote, if the mail has its number and it is soon enough."""
    try:
        day = dt.date.fromisoformat(text or "")
    except ValueError:
        return None
    days_ahead = (day - mail_date).days
    if days_ahead < -1 or days_ahead > MAX_DAYS_AHEAD:
        return None
    if not re.search(r"(?<!\d)0?%d(?!\d)" % day.day, mail_text):
        return None
    return day


def _read_time(text: str | None, mail_text: str) -> dt.time | None:
    """A time that Kevin wrote, if the mail has it."""
    try:
        time = dt.time.fromisoformat(text or "")
    except ValueError:
        return None
    if (time.hour, time.minute) not in _times_in(mail_text):
        return None
    return time.replace(second=0, microsecond=0, tzinfo=None)


def _times_in(mail_text: str) -> set[tuple[int, int]]:
    """Every clock time in the mail, on a 24-hour clock. One that doesn't say
    am or pm counts as both."""
    times = set()
    for match in _TIME.finditer(mail_text):
        hour = int(match.group(1) or match.group(4))
        minute = int(match.group(2) or 0)
        half = (match.group(3) or match.group(5) or "").lower()
        if half != "p":
            times.add((0 if half == "a" and hour == 12 else hour, minute))
        if half != "a" and hour <= 12:
            times.add((hour if hour == 12 else hour + 12, minute))
    return times
