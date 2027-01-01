"""briefing.py -- the daily briefing at the top of For you.

At the time the person chose, in the household's time zone, it counts the
mail of the last day and asks Kevin for a few words on what needs them. When
Kevin is busy the briefing has the counts only, and the app words those.

Kept in memory only: after a restart today's is simply made again.
"""
from __future__ import annotations

import datetime as dt
import threading
from typing import Callable

from ..interfaces import EventBus, KevinBusy, Store
from ..logjson import hid, log
from ..models import Briefing, Event, Priority, ThreadSummary, Verdict
from ..quick_actions import may_have_button
from . import prompts
from .gpu import GpuQueue
from .service import is_quarantine_mark, utcnow

SECONDS_BETWEEN_CHECKS = 30
COVERS = dt.timedelta(days=1)
MAX_THREADS_COUNTED = 1000


class DailyBriefing:
    """Makes each person's briefing when it is due, and keeps today's."""

    def __init__(self, store: Store, kevin, gpu: GpuQueue, events: EventBus,
                 clock: Callable[[], dt.datetime] = utcnow, zone: dt.tzinfo = prompts.ZONE):
        self.store, self.kevin, self.gpu, self.events = store, kevin, gpu, events
        self.clock, self.zone = clock, zone
        self._latest: dict[str, Briefing] = {}
        self._being_made: set[str] = set()
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._run, name="briefing", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stopping.set()
        if self._thread.is_alive():
            self._thread.join()

    def todays(self, owner_id: str) -> Briefing | None:
        """Today's briefing. None before it is made, or with it switched off."""
        briefing = self._latest.get(owner_id)
        if briefing is None or not self._is_wanted(owner_id):
            return None
        if self._local_day(briefing.made_at) != self._local_day(self.clock()):
            return None
        return briefing

    def _run(self) -> None:
        while not self._stopping.wait(SECONDS_BETWEEN_CHECKS):
            try:
                self.make_due()
            except Exception as error:  # noqa: BLE001 -- the next check tries again
                log("briefing_check_failed", error=type(error).__name__)

    def make_due(self) -> None:
        """Queue a briefing for everyone whose time has come."""
        for owner_id in {account.owner_id for account in self.store.all_accounts()}:
            if owner_id in self._being_made or not self._is_due(owner_id):
                continue
            self._being_made.add(owner_id)
            queued = self.gpu.submit(lambda owner_id=owner_id: self._make(owner_id),
                                     feature="briefing")
            if not queued:
                self._being_made.discard(owner_id)

    def _is_wanted(self, owner_id: str) -> bool:
        # Without background reading nothing is sorted, so there is nothing to say.
        settings = self.store.settings(owner_id)
        return settings.briefing and settings.background_reading

    def _is_due(self, owner_id: str) -> bool:
        if not self._is_wanted(owner_id):
            return False
        hour, minute = self.store.settings(owner_id).briefing_time.split(":")
        now = self.clock().astimezone(self.zone)
        due_at = now.replace(hour=int(hour), minute=int(minute), second=0, microsecond=0)
        latest = self._latest.get(owner_id)
        return now >= due_at and (latest is None or latest.made_at < due_at)

    def _local_day(self, moment: dt.datetime) -> dt.date:
        return moment.astimezone(self.zone).date()

    def _make(self, owner_id: str) -> None:
        try:
            self._latest[owner_id] = self._write(owner_id)
        finally:
            self._being_made.discard(owner_id)
        log("briefing_made", owner=hid(owner_id))
        self.events.publish(Event("briefing.ready", owner_id))

    def needs_you_now(self, owner_id: str) -> list[ThreadSummary]:
        """The threads of the last day that need the person, for Kevin's morning
        summary. None with the briefing switched off. Mail that may be a trick
        is left out, because the summary shows a name without any warning."""
        if not self._is_wanted(owner_id):
            return []
        needs_you, _can_wait = self._sort_inbox(owner_id, self.clock() - COVERS)
        return [thread for thread in needs_you if may_have_button(thread.kevin)]

    def _sort_inbox(self, owner_id: str, since: dt.datetime) -> tuple[list[ThreadSummary], int]:
        """The threads that need the person, and how many can wait."""
        needs_you, can_wait = [], 0
        for thread in self._recent(owner_id, "inbox", since):
            if thread.kevin.verdict == Verdict.PHISHING or is_quarantine_mark(thread.kevin):
                continue
            if thread.triage is not None and thread.triage.priority == Priority.NEEDS_YOU:
                needs_you.append(thread)
            else:
                can_wait += 1
        return needs_you, can_wait

    def _write(self, owner_id: str) -> Briefing:
        now = self.clock()
        since = now - COVERS
        needs_you, can_wait = self._sort_inbox(owner_id, since)
        spam = len(self._recent(owner_id, "kevin_spam", since))
        return Briefing(now, self._words(needs_you), len(needs_you), can_wait, spam)

    def _words(self, needs_you: list[ThreadSummary]) -> str:
        if not needs_you:
            return ""
        try:
            return self.kevin.brief(needs_you)
        except KevinBusy:
            return ""

    def _recent(self, owner_id: str, view: str, since: dt.datetime) -> list[ThreadSummary]:
        """The threads of a view with mail after since, newest first."""
        recent, cursor = [], None
        while len(recent) < MAX_THREADS_COUNTED:
            page = self.store.threads(owner_id, view, cursor=cursor)
            for thread in page.items:
                if thread.last_date < since:
                    return recent
                recent.append(thread)
            cursor = page.next_cursor
            if cursor is None:
                return recent
        return recent
