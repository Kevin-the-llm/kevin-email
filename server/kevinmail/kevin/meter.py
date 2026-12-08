"""meter.py -- how Kevin counts things, without owning the /metrics endpoint.

The API owns the Prometheus registry and /metrics. Kevin and the safety rules
only need three verbs, so they take any object with inc / observe / set (the
Meter protocol below). main.py passes the registry; tests pass a
RecordingMeter, which also refuses a name or label set that metrics.py does
not list, so this code can never emit a metric the dashboard does not know.

Label values are never mail words, addresses or subjects (metrics.py).
"""
from __future__ import annotations

import threading
from typing import Protocol

from ..metrics import METRICS


class Meter(Protocol):
    def inc(self, name: str, by: float = 1, **labels: str) -> None: ...
    def observe(self, name: str, value: float, **labels: str) -> None: ...
    def set(self, name: str, value: float, **labels: str) -> None: ...


class NullMeter:
    """Counts nothing. The default until main.py wires the real registry."""

    def inc(self, name, by=1, **labels):
        pass

    def observe(self, name, value, **labels):
        pass

    def set(self, name, value, **labels):
        pass


_KIND = {"inc": "counter", "observe": "histogram", "set": "gauge"}


class RecordingMeter:
    """Keeps every call, and checks it against metrics.py."""

    def __init__(self):
        self.calls: list[tuple[str, str, float, dict]] = []
        self._lock = threading.Lock()

    def _record(self, verb, name, value, labels):
        if name not in METRICS:
            raise AssertionError("metric %s is not in metrics.py" % name)
        kind, names, _owner, _help = METRICS[name]
        if kind != _KIND[verb]:
            raise AssertionError("%s is a %s, not a %s" % (name, kind, _KIND[verb]))
        if sorted(labels) != sorted(names):
            raise AssertionError("%s takes labels %s, got %s" % (name, names, sorted(labels)))
        with self._lock:
            self.calls.append((verb, name, value, dict(labels)))

    def inc(self, name, by=1, **labels):
        self._record("inc", name, by, labels)

    def observe(self, name, value, **labels):
        self._record("observe", name, value, labels)

    def set(self, name, value, **labels):
        self._record("set", name, value, labels)

    def total(self, name, **labels) -> float:
        """Sum of inc calls for name whose labels include these."""
        return sum(v for verb, n, v, ls in self.calls
                   if verb == "inc" and n == name
                   and all(ls.get(k) == w for k, w in labels.items()))

    def values(self, name) -> list[float]:
        return [v for _verb, n, v, _ls in self.calls if n == name]
