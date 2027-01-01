"""booking.py -- one flight, stay, table or ticket."""
from __future__ import annotations

import dataclasses as dc
import datetime as dt
from zoneinfo import ZoneInfo


@dc.dataclass(frozen=True)
class Booking:
    """A clock time in zone and end_zone, or whole days (dates, no zones).

    end is the last day for whole days. It is None when the mail doesn't say."""
    title: str
    start: dt.date | dt.datetime
    end: dt.date | dt.datetime | None = None
    zone: str | None = None
    end_zone: str | None = None
    location: str = ""
    notes: str = ""
    number: str = ""
    by_kevin: bool = False

    @property
    def all_day(self) -> bool:
        return not isinstance(self.start, dt.datetime)

    def is_over(self, now: dt.datetime) -> bool:
        """Whether it ended before now. Whole days count until a day later,
        so that no time zone hides one too early."""
        if self.all_day:
            last_day = self.end or self.start
            return last_day < now.date() - dt.timedelta(days=1)
        if self.end is None:
            return self.start.replace(tzinfo=ZoneInfo(self.zone)) < now
        return self.end.replace(tzinfo=ZoneInfo(self.end_zone or self.zone)) < now
