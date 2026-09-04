"""Per-key request pacing, shared by search and fetch, so neither hammers a host."""

from __future__ import annotations

import threading
import time


class RateLimiter:
    def __init__(self, min_interval: float) -> None:
        self._min_interval = min_interval
        self._lock = threading.Lock()
        self._last_call: dict[str, float] = {}

    def wait(self, key: str) -> None:
        with self._lock:
            now = time.monotonic()
            last = self._last_call.get(key)
            if last is not None:
                remaining = self._min_interval - (now - last)
                if remaining > 0:
                    time.sleep(remaining)
                    now = time.monotonic()
            self._last_call[key] = now
