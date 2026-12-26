"""Hands checked mail to Kevin's inbox, so he can remember and remind.

  inbox.py   talks to the inbox, a part of kevin-server
  feed.py    decides which mail goes there, and sends it in the background
"""


class InboxDown(Exception):
    """Kevin's inbox can't be asked now. Mail itself still works."""


class SharedLogin(Exception):
    """Several people use this login, so Kevin keeps nothing for it."""
