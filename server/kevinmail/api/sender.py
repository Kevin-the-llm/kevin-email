"""sender.py -- the name that goes out with a person's mail.

The person can choose it in Settings. Until then it is the name that their
mail already went out with, which for Gmail is the name they set there, or else
the name of their Kevin login.
"""
from __future__ import annotations

import dataclasses as dc

from ..interfaces import Store
from ..models import Account, Owner
from .convert import same_mailbox_key

# Enough to get past mail this app sent before it gave a name.
SENT_THREADS_TO_READ = 50


def name_for(store: Store, account: Account, owner: Owner) -> str:
    """The name on mail from this account. Empty when nobody knows one."""
    if account.sender_name is not None:
        return account.sender_name
    return _name_in_sent_mail(store, account) or _login_name(owner)


def remember_name(store: Store, account: Account, owner: Owner) -> None:
    """Keep the name with the account, where the mailbox reads it."""
    if account.sender_name is None:
        name = name_for(store, account, owner)
        store.update_account(dc.replace(account, sender_name=name))


def _name_in_sent_mail(store: Store, account: Account) -> str:
    own_mailbox = same_mailbox_key(account.email)
    page = store.threads(account.owner_id, "sent", account_id=account.id,
                         limit=SENT_THREADS_TO_READ)
    for thread in page.items:
        for person in thread.participants:
            if person.name and same_mailbox_key(person.email) == own_mailbox:
                return person.name
    return ""


def _login_name(owner: Owner) -> str:
    """Some logins have the email address for a name, which says nothing new."""
    return "" if "@" in owner.name else owner.name
