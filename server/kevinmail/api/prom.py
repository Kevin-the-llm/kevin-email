"""prom.py -- a small Prometheus registry, stdlib only.

Every name must be in kevinmail/metrics.py (the contract the Grafana
dashboard and alert rules are written against), with exactly the labels
listed there. Anything else raises at the call site, so a typo shows up in
a test, not as a silent gap on the dashboard.

Any part of the service may use the shared REGISTRY. It is also Kevin's
Meter (inc, observe, set):

    from kevinmail.api.prom import REGISTRY
    REGISTRY.inc("kevinmail_imap_login_total", account="a_x", result="ok")
    REGISTRY.set("kevinmail_idle_heartbeat_seconds", time.time(), account="a_x")
    REGISTRY.observe("kevinmail_kevin_request_seconds", 1.2, feature="summary")

Label values are short codes (route templates, a_xxx ids, verdicts), never
mail words or addresses; values are checked against a narrow pattern.
"""
from __future__ import annotations

import math
import re
import threading

from ..metrics import METRICS

# Seconds. Wide enough for Kevin (tens of seconds) and the API (milliseconds).
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120)
_VALUE = re.compile(r"^[A-Za-z0-9_.:/{}\-]{0,80}$")


class Registry:
    def __init__(self, metrics: dict = METRICS):
        self._defs = metrics
        self._lock = threading.Lock()
        # name -> {label tuple: value}; histograms: label tuple -> [counts..., sum, count]
        self._data: dict[str, dict[tuple, object]] = {n: {} for n in metrics}

    def _key(self, name: str, kind: str, labels: dict) -> tuple:
        try:
            want_kind, want_labels, _, _ = self._defs[name]
        except KeyError:
            raise KeyError("metric %s is not in metrics.py" % name) from None
        if want_kind != kind:
            raise TypeError("%s is a %s, not a %s" % (name, want_kind, kind))
        if set(labels) != set(want_labels):
            raise ValueError("%s takes labels %s" % (name, want_labels))
        out = []
        for label in want_labels:
            value = str(labels[label])
            if not _VALUE.fullmatch(value):
                raise ValueError("label %s value is not a short code" % label)
            out.append(value)
        return tuple(out)

    def inc(self, name: str, by: float = 1, **labels) -> None:
        key = self._key(name, "counter", labels)
        with self._lock:
            series = self._data[name]
            series[key] = series.get(key, 0) + by

    def zero(self, name: str, **labels) -> None:
        """Export a counter series at 0 before its first event.

        increase() needs two samples, so a series that first appears at 1
        would hide the event that created it from an alert."""
        key = self._key(name, "counter", labels)
        with self._lock:
            self._data[name].setdefault(key, 0)

    def clear(self, name: str, **match) -> None:
        """Drop the series of name whose labels include match (info gauges)."""
        label_names = self._defs[name][1]
        with self._lock:
            series = self._data[name]
            for key in list(series):
                labels = dict(zip(label_names, key))
                if all(labels.get(k) == str(v) for k, v in match.items()):
                    del series[key]

    def set(self, name: str, value: float, **labels) -> None:
        key = self._key(name, "gauge", labels)
        with self._lock:
            self._data[name][key] = value

    def add(self, name: str, amount: float, **labels) -> None:
        """Move a gauge up or down (open streams, queue depth)."""
        key = self._key(name, "gauge", labels)
        with self._lock:
            series = self._data[name]
            series[key] = series.get(key, 0) + amount

    def observe(self, name: str, value: float, **labels) -> None:
        key = self._key(name, "histogram", labels)
        with self._lock:
            series = self._data[name]
            h = series.get(key)
            if h is None:
                h = series[key] = [0] * len(BUCKETS) + [0.0, 0]
            for i, edge in enumerate(BUCKETS):
                if value <= edge:
                    h[i] += 1
            h[-2] += value
            h[-1] += 1

    def value(self, name: str, **labels):
        """For tests: the current value (histograms: the count)."""
        kind = self._defs[name][0]
        key = self._key(name, kind, labels)
        with self._lock:
            v = self._data[name].get(key)
        if kind == "histogram":
            return v[-1] if v else 0
        return v or 0

    def text(self) -> str:
        """The Prometheus text exposition format, version 0.0.4."""
        out = []
        with self._lock:
            for name in sorted(self._data):
                kind, label_names, _, help_ = self._defs[name]
                out.append("# HELP %s %s" % (name, help_.replace("\\", "\\\\").replace("\n", " ")))
                out.append("# TYPE %s %s" % (name, kind))
                for key, v in sorted(self._data[name].items()):
                    pairs = list(zip(label_names, key))
                    if kind == "histogram":
                        for edge, count in zip(BUCKETS, v[:len(BUCKETS)]):
                            out.append(_line(name + "_bucket", pairs + [("le", _num(edge))], count))
                        out.append(_line(name + "_bucket", pairs + [("le", "+Inf")], v[-1]))
                        out.append(_line(name + "_sum", pairs, v[-2]))
                        out.append(_line(name + "_count", pairs, v[-1]))
                    else:
                        out.append(_line(name, pairs, v))
        return "\n".join(out) + "\n"


def _num(v) -> str:
    if isinstance(v, float) and (math.isinf(v) or math.isnan(v)):
        return "+Inf" if v > 0 else "NaN"
    if float(v).is_integer():
        return str(int(v))
    return repr(float(v))


def _line(name, pairs, value) -> str:
    if pairs:
        inner = ",".join('%s="%s"' % (k, v) for k, v in pairs)
        return "%s{%s} %s" % (name, inner, _num(value))
    return "%s %s" % (name, _num(value))


class LabelDictMeter:
    """the metric verbs (labels as a dict) on top of a Registry, so sync
    and the IMAP provider report into the same /metrics as everything else."""

    def __init__(self, registry: Registry):
        self.registry = registry

    def inc(self, name: str, labels: dict | None = None, by: float = 1) -> None:
        self.registry.inc(name, by, **(labels or {}))

    def set(self, name: str, labels: dict | None = None, value: float = 0) -> None:
        self.registry.set(name, value, **(labels or {}))

    def zero(self, name: str, **labels) -> None:
        self.registry.zero(name, **labels)

    def clear(self, name: str, **match) -> None:
        self.registry.clear(name, **match)

    def get(self, name: str, labels: dict | None = None) -> float:
        return self.registry.value(name, **(labels or {}))


REGISTRY = Registry()
