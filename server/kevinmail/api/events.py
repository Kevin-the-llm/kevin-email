"""events.py -- the live connection's bus (implements interfaces.EventBus).

In memory, one per process. Events carry ids and marks only, never mail
words, so losing them on a restart costs the app a refetch and nothing else.

Event ids are numbers that keep growing across restarts (milliseconds since
1970, bumped by one when two land in the same millisecond). That lets a
client that comes back after a restart, or after more than 24 hours, be
told plainly: a "resync" event, after which it refetches its open views.
"""
from __future__ import annotations

import collections
import datetime as dt
import threading
import time
from typing import Iterator

from ..models import Event

KEEP_S = 24 * 3600
MAX_EVENTS = 50_000


class Stamped:
    __slots__ = ("id", "at", "event")

    def __init__(self, id_: int, at: dt.datetime, event: Event):
        self.id, self.at, self.event = id_, at, event


class MemoryEventBus:
    def __init__(self, clock=time.time, keep_s: int = KEEP_S, max_events: int = MAX_EVENTS):
        self._clock = clock
        self.keep_s = keep_s
        self.max_events = max_events
        self._cond = threading.Condition()
        self._log: collections.deque[Stamped] = collections.deque()
        # Ids at or below the floor may have been missed: before this process
        # started, or dropped for age or size.
        self._floor = int(clock() * 1000)
        self._last = self._floor

    # --- interfaces.EventBus ---------------------------------------------

    def publish(self, event: Event) -> None:
        now = self._clock()
        with self._cond:
            self._last = max(self._last + 1, int(now * 1000))
            # The event's own time (models.Event.at), kept on replay.
            self._log.append(Stamped(self._last, event.at, event))
            self._trim(now)
            self._cond.notify_all()

    def subscribe(self, owner_id: str, last_event_id: str | None) -> Iterator[tuple[str, Event]]:
        after, resync = self.start(owner_id, last_event_id)
        if resync:
            yield str(resync.id), resync.event
        while True:
            got, after = self.wait(owner_id, after, timeout=None)
            for s in got:
                yield str(s.id), s.event

    # --- what the SSE handler uses (it needs a timeout for keepalives) ----

    def start(self, owner_id: str, last_event_id: str | None) -> tuple[int, Stamped | None]:
        """Where a new stream starts, and a resync event if the client may
        have missed something we no longer have."""
        with self._cond:
            if last_event_id is None:
                return self._last, None
            try:
                after = int(last_event_id)
            except ValueError:
                after = -1
            if after < self._floor or after > self._last:
                stamp = Stamped(self._last, dt.datetime.now(dt.timezone.utc),
                                Event(type="resync", owner_id=owner_id))
                return self._last, stamp
            return after, None

    def wait(self, owner_id: str, after: int, timeout: float | None) -> tuple[list[Stamped], int]:
        """This owner's events after id `after`, waiting up to `timeout` seconds
        for one. Returns (events, the id to wait after next time)."""
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            while True:
                newer = self._newer(after)
                found = [s for s in newer if s.event.owner_id == owner_id]
                if found:
                    return found, newer[-1].id
                if newer:
                    after = newer[-1].id   # only other people's: skip past them
                left = None if deadline is None else deadline - time.monotonic()
                if left is not None and left <= 0:
                    return [], after
                self._cond.wait(left)

    def _newer(self, after: int):
        # The log is short and ordered; walk back from the end.
        out = []
        for s in reversed(self._log):
            if s.id <= after:
                break
            out.append(s)
        out.reverse()
        return out

    def _trim(self, now: float) -> None:
        cutoff = int((now - self.keep_s) * 1000)
        while self._log and (self._log[0].id < cutoff or len(self._log) > self.max_events):
            self._floor = self._log.popleft().id
