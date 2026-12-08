"""guard.py -- no login storms.

Google revokes an app password after repeated logins, and a revoked password
looks exactly like a wrong one ("Invalid credentials"). So every login to a
provider, IMAP or SMTP, from sync or from a tap, goes through one guard:

  * After a refusal, the same password is never tried again. Only a new
    password (the person re-enters it) unlocks the account.
  * Logins are capped per account per WINDOW seconds, with a budget per leg:
    IMAP (sync and taps hold their connections, so a few an hour is normal)
    and SMTP (one login per message sent). Only attempts that actually send
    LOGIN/AUTH count; a connection that never got that far does not.
  * Only a real credentials rejection locks (IMAP [AUTHENTICATIONFAILED],
    SMTP 535). Dropped connections and "try later" answers back off instead.

Passwords are held only as a SHA-256 to compare, never in the clear.
"""
from __future__ import annotations

import collections
import hashlib
import threading
import time

from ..interfaces import LoginFailed, ProviderError

BUDGET = {"imap": 12, "smtp": 60}
WINDOW = 3600


def _digest(password: str) -> str:
    return hashlib.sha256(password.encode()).hexdigest()


class LoginGuard:
    def __init__(self, budget: dict[str, int] | None = None, window: float = WINDOW,
                 clock=time.monotonic):
        self.budget, self.window, self.clock = dict(budget or BUDGET), window, clock
        self._lock = threading.Lock()
        self._refused: dict[str, str] = {}
        self._recent: dict[tuple[str, str], collections.deque] = collections.defaultdict(collections.deque)

    def check(self, account_id: str, password: str) -> None:
        """Raise LoginFailed if this password was already refused. Free: call
        it before even connecting."""
        with self._lock:
            if self._refused.get(account_id) == _digest(password):
                raise LoginFailed("The mail server refused this password. "
                                  "Enter a new app password to try again.")

    def before(self, account_id: str, password: str, leg: str = "imap") -> None:
        """Call right before sending LOGIN/AUTH. Raises instead when a login
        now would be unwise; otherwise counts it against the leg's budget."""
        self.check(account_id, password)
        with self._lock:
            q = self._recent[(account_id, leg)]
            now = self.clock()
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.budget.get(leg, min(self.budget.values())):
                raise ProviderError("Too many sign-ins to this account in the last hour. "
                                    "Waiting before trying again.")
            q.append(now)

    def refused(self, account_id: str, password: str) -> None:
        with self._lock:
            self._refused[account_id] = _digest(password)

    def ok(self, account_id: str) -> None:
        with self._lock:
            self._refused.pop(account_id, None)

    def is_locked(self, account_id: str, password: str) -> bool:
        with self._lock:
            return self._refused.get(account_id) == _digest(password)


GUARD = LoginGuard()
