"""airports.py -- an airport's city and time zone, by its three letters."""
from __future__ import annotations

import dataclasses as dc
import functools
from zoneinfo import ZoneInfo

import airportsdata


@dc.dataclass(frozen=True)
class Airport:
    code: str
    name: str
    city: str
    zone: str


@functools.cache
def _airports() -> dict[str, Airport]:
    """Every airport, read at the first booking. Only these fields are kept."""
    airports = {}
    for code, row in airportsdata.load("IATA").items():
        airports[code] = Airport(code, row["name"], row["city"], row["tz"])
    return airports


def find_airport(code: str) -> Airport | None:
    """The airport with this code, or None for an unknown one."""
    airport = _airports().get(code.strip().upper())
    if airport is None or not _is_known_zone(airport.zone):
        return None
    return airport


def _is_known_zone(zone: str) -> bool:
    """The image's zone files can be older than the list of airports."""
    try:
        ZoneInfo(zone)
    except (KeyError, ValueError, OSError):
        return False
    return True
