#!/usr/bin/env python3
"""Tests for kevin/shared_gpu.py: background work waits for a shared GPU.

Run: python3 -m unittest discover -s server/tests
"""
import http.client
import io
import os
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kevinmail.kevin import gpu, shared_gpu  # noqa: E402
from kevinmail.kevin.gpu import GpuQueue  # noqa: E402
from kevinmail.kevin.shared_gpu import SharedGpu, model_is_loaded  # noqa: E402


def ollama_says(text):
    """An opener whose answer is this text."""
    return lambda _url, timeout: io.BytesIO(text)


class ModelIsLoaded(unittest.TestCase):

    def test_reads_ollamas_list(self):
        self.assertTrue(model_is_loaded("http://o", ollama_says(b'{"models": [{"name": "x"}]}')))
        self.assertFalse(model_is_loaded("http://o/", ollama_says(b'{"models": []}')))

    def test_a_broken_check_never_holds_mail(self):
        def refuse(_url, timeout):
            raise OSError("refused")
        self.assertTrue(model_is_loaded("http://o", refuse))
        self.assertTrue(model_is_loaded("http://o", ollama_says(b"<html>")))

        def cut_off(_url, timeout):
            raise http.client.IncompleteRead(b"")
        self.assertTrue(model_is_loaded("http://o", cut_off))


class Waiting(unittest.TestCase):

    def test_waits_but_not_forever(self):
        now = [0.0]
        shared = SharedGpu("http://o", is_loaded=lambda _url: False, clock=lambda: now[0])
        self.assertTrue(shared.background_should_wait())
        now[0] = shared_gpu.MAX_WAIT_S - 1
        self.assertTrue(shared.background_should_wait())
        now[0] = shared_gpu.MAX_WAIT_S
        self.assertFalse(shared.background_should_wait())

    def test_a_check_that_breaks_does_not_stop_the_worker(self):
        def break_down(_url):
            raise RuntimeError("unexpected")
        queue = GpuQueue(threads=1, shared_gpu=SharedGpu("http://o", is_loaded=break_down))
        self.addCleanup(queue.stop)
        screened = threading.Event()
        queue.submit(screened.set)
        self.assertTrue(screened.wait(5))

    def test_background_waits_and_a_tap_does_not(self):
        loaded = threading.Event()
        shared = SharedGpu("http://o", is_loaded=lambda _url: loaded.is_set())
        screened = threading.Event()
        with mock.patch.object(gpu, "SHARED_GPU_CHECK_S", 0.02):
            queue = GpuQueue(threads=1, shared_gpu=shared)
            self.addCleanup(queue.stop)
            queue.submit(screened.set)
            self.assertFalse(screened.wait(0.1))
            self.assertEqual(queue.run(lambda: "summary", timeout_s=5), "summary")
            self.assertFalse(screened.is_set())
            loaded.set()
            self.assertTrue(screened.wait(5))


if __name__ == "__main__":
    unittest.main()
