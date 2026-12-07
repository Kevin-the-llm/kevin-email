"""telemetry.py -- the metric values, in memory, for /metrics to render.

Only names from kevinmail/metrics.py, with exactly the labels listed there.
The API owns the /metrics endpoint: it reads ``snapshot()`` (or swaps ``SINK`` for
its own object with the same inc/set methods).
"""
from __future__ import annotations

import threading

from ..metrics import METRICS


class Metrics:
    def __init__(self):
        self._lock = threading.Lock()
        self._values: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}

    def _key(self, name: str, labels: dict) -> tuple:
        if name not in METRICS:
            raise KeyError("metric not in metrics.py: " + name)
        want = METRICS[name][1]
        if sorted(labels) != sorted(want):
            raise ValueError("%s takes labels %s" % (name, want))
        return name, tuple(sorted((k, str(v)) for k, v in labels.items()))

    def inc(self, name: str, labels: dict | None = None, by: float = 1) -> None:
        key = self._key(name, labels or {})
        with self._lock:
            self._values[key] = self._values.get(key, 0) + by

    def zero(self, name: str, **labels) -> None:
        """Export a counter at 0 before its first event, so an alert using
        increase() sees the first failure. Never lowers a count. Same call as
        the REGISTRY.zero, so either can be the sink."""
        key = self._key(name, labels)
        with self._lock:
            self._values.setdefault(key, 0)

    def set(self, name: str, labels: dict | None = None, value: float = 0) -> None:
        key = self._key(name, labels or {})
        with self._lock:
            self._values[key] = value

    def clear(self, name: str, **match) -> None:
        """Drop the series of `name` whose labels include `match` (info gauges)."""
        with self._lock:
            for key in [k for k in self._values if k[0] == name
                        and all((m, str(v)) in k[1] for m, v in match.items())]:
                del self._values[key]

    def get(self, name: str, labels: dict | None = None) -> float:
        return self._values.get(self._key(name, labels or {}), 0)

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._values)


SINK = Metrics()
