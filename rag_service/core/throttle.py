"""Process-wide spacing of outbound requests, shared by all threads."""

import threading
import time


class Throttle:
    """Spaces call start times at least `interval` seconds apart, across threads."""

    def __init__(self, interval):
        self.interval = interval
        self._lock = threading.Lock()
        self._next_at = 0.0

    def wait(self):
        with self._lock:
            now = time.monotonic()
            start_at = max(now, self._next_at)
            self._next_at = start_at + self.interval
        if start_at > now:
            time.sleep(start_at - now)
