"""Invitations in mail, which Kevin Calendar reads and answers.

  calendar.py  talks to Kevin Calendar
  find.py      finds the invitation in a message
  feed.py      tells the calendar about new ones, in the background
"""


class CalendarDown(Exception):
    """Kevin Calendar can't be asked now. Mail itself still works."""


class NotForCalendar(Exception):
    """The calendar can do nothing with it. The text says why, for the person."""
