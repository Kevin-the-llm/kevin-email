"""shared_gpu.py -- background work waits while another program has the GPU.

For an Ollama that keeps Kevin's model in memory (OLLAMA_KEEP_ALIVE=-1).
When it is not there, another program on the same graphics card may have
asked for the space.
Screening new mail would then load the model again and push that program
out, so background work waits a while. Taps never wait for this.

Off unless KEVINMAIL_OLLAMA_URL is set. Leave it off when Ollama unloads the
model by itself after a while: each check would then wait for nothing.
"""
from __future__ import annotations

import http.client
import json
import time
import urllib.request
from typing import Callable

MAX_WAIT_S = 15 * 60
ANSWER_TIMEOUT_S = 5
MAX_ANSWER = 1024 * 1024


def model_is_loaded(ollama_url: str, opener: Callable = urllib.request.urlopen) -> bool:
    """True when Ollama has a model in memory. Also when it can't say: a broken check must not hold mail."""
    try:
        with opener(ollama_url.rstrip("/") + "/api/ps", timeout=ANSWER_TIMEOUT_S) as response:
            return bool(json.loads(response.read(MAX_ANSWER))["models"])
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
        return True


class SharedGpu:
    """Says when background work should wait, but never for longer than MAX_WAIT_S."""

    def __init__(self, ollama_url: str, is_loaded: Callable[[str], bool] = model_is_loaded,
                 clock: Callable[[], float] = time.monotonic):
        self.ollama_url = ollama_url
        self._is_loaded = is_loaded
        self._clock = clock
        self._waiting_since: float | None = None

    def background_should_wait(self) -> bool:
        if self._is_loaded(self.ollama_url):
            self._waiting_since = None
            return False
        if self._waiting_since is None:
            self._waiting_since = self._clock()
        return self._clock() - self._waiting_since < MAX_WAIT_S
