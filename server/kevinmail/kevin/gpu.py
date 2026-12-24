"""gpu.py -- one line for the GPU, taps first.

Kevin usually runs on one graphics card that the household's chat shares. On-tap work (a
person waiting on Sum up or Proofread) goes ahead of background work
(screening and sorting new mail), and only one mail job asks Kevin at a time.
A running job is not stopped for a tap; jobs are a few seconds each.
With shared_gpu, background work also waits while another program has the GPU.

  run(fn)     on-tap: waits for its turn and the answer. KevinBusy if too
              many taps already wait, or it took longer than timeout_s.
  submit(fn)  background: returns at once. False if the line is full (the
              message keeps its "checking" mark; nothing is lost but time).

threads=0 runs nothing by itself: tests call run_pending() to work through
the line in order, and run() calls fn straight away.
"""
from __future__ import annotations

import heapq
import itertools
import threading
import time
from typing import Callable

from ..interfaces import KevinBusy
from ..logjson import log
from .meter import Meter, NullMeter
from .shared_gpu import SharedGpu

TAP, BACKGROUND = 0, 1
SHARED_GPU_CHECK_S = 10


class _Job:
    __slots__ = ("fn", "kind", "done", "result", "error", "cancelled", "feature")

    def __init__(self, fn, kind, feature):
        self.fn, self.kind, self.feature = fn, kind, feature
        self.done = threading.Event()
        self.result = self.error = None
        self.cancelled = False


class GpuQueue:
    def __init__(self, threads: int = 1, max_taps_waiting: int = 4,
                 max_background: int = 2000, meter: Meter | None = None,
                 shared_gpu: SharedGpu | None = None):
        self.max_taps = max_taps_waiting
        self.max_background = max_background
        self.meter = meter or NullMeter()
        self.shared_gpu = shared_gpu
        self._heap: list = []
        self._seq = itertools.count()
        self._cv = threading.Condition()
        self._waiting = {TAP: 0, BACKGROUND: 0}
        self._stopped = False
        self._threads = [threading.Thread(target=self._work, name="kevin-gpu-%d" % i, daemon=True)
                         for i in range(threads)]
        for t in self._threads:
            t.start()

    @property
    def background_waiting(self) -> int:
        return self._waiting[BACKGROUND]

    def _push(self, job):
        heapq.heappush(self._heap, (job.kind, next(self._seq), job))
        self._waiting[job.kind] += 1
        self._gauge()
        self._cv.notify()

    def _pop(self):
        _, _, job = heapq.heappop(self._heap)
        self._waiting[job.kind] -= 1
        self._gauge()
        return job

    def _gauge(self):
        self.meter.set("kevinmail_kevin_queue_depth", self._waiting[BACKGROUND])

    def run(self, fn: Callable, timeout_s: float = 90, feature: str = "") :
        if not self._threads:
            return fn()
        job = _Job(fn, TAP, feature)
        with self._cv:
            if self._waiting[TAP] >= self.max_taps:
                raise KevinBusy("Kevin is busy. Try again in a minute.")
            self._push(job)
        if not job.done.wait(timeout_s):
            job.cancelled = True
            raise KevinBusy("Kevin is busy. Try again in a minute.")
        if job.error is not None:
            raise job.error
        return job.result

    def submit(self, fn: Callable, feature: str = "") -> bool:
        job = _Job(fn, BACKGROUND, feature)
        with self._cv:
            if self._waiting[BACKGROUND] >= self.max_background:
                log("kevin_queue_full", feature=feature, waiting=self._waiting[BACKGROUND])
                return False
            self._push(job)
        return True

    def _execute(self, job):
        if job.cancelled:
            return
        started = time.monotonic()
        try:
            job.result = job.fn()
        except BaseException as e:  # noqa: BLE001 -- handed to the caller, or logged
            job.error = e
            if job.kind == BACKGROUND:
                log("kevin_background_error", feature=job.feature, error=type(e).__name__)
        finally:
            job.done.set()
            if job.kind == BACKGROUND:
                # Tells a program that shares the GPU that nobody waited for this.
                log("kevin_background_done", feature=job.feature,
                    seconds=round(time.monotonic() - started, 1))

    def _background_should_wait(self) -> bool:
        """False when the check itself breaks: it must not end the only worker."""
        try:
            return self.shared_gpu.background_should_wait()
        except Exception as e:  # noqa: BLE001 -- any error means: do the work
            log("kevin_shared_gpu_error", error=type(e).__name__)
            return False

    def _wait_for_shared_gpu(self):
        """Return when the next job may run: at once for a tap."""
        if self.shared_gpu is None:
            return
        while not self._waiting[TAP] and not self._stopped and self._background_should_wait():
            with self._cv:
                # A new tap wakes this up; new mail does too, and only asks again.
                if not self._waiting[TAP] and not self._stopped:
                    self._cv.wait(SHARED_GPU_CHECK_S)

    def _work(self):
        while True:
            with self._cv:
                while not self._heap and not self._stopped:
                    self._cv.wait()
            self._wait_for_shared_gpu()
            with self._cv:
                if self._stopped:
                    return
                if not self._heap:
                    continue
                job = self._pop()
            self._execute(job)

    def run_pending(self, limit: int | None = None) -> int:
        """Tests: do the waiting jobs here, in order. -> how many ran."""
        n = 0
        while limit is None or n < limit:
            with self._cv:
                if not self._heap:
                    return n
                job = self._pop()
            self._execute(job)
            n += 1
        return n

    def stop(self):
        with self._cv:
            self._stopped = True
            self._cv.notify_all()
