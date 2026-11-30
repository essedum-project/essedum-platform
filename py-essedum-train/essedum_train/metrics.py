"""Buffered metrics: flushed every `max_age` seconds or every `max_points` points."""
import math
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from .events import utc_now


class MetricBuffer:
    def __init__(self, events: Any, max_points: int = 200, max_age: float = 5.0,
                 clock: Callable[[], float] = time.monotonic, background: bool = False):
        self._events = events
        self._max_points = max_points
        self._max_age = max_age
        self._clock = clock
        self._buf: List[Dict[str, Any]] = []
        self._first = 0.0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        if background:
            self._thread = threading.Thread(target=self._loop, name="essedum-metrics", daemon=True)
            self._thread.start()

    def log(self, name: str, value: float, step: int) -> None:
        v = float(value)
        point = {"name": str(name), "value": v if math.isfinite(v) else None,
                 "step": int(step), "ts": utc_now()}
        with self._lock:
            if not self._buf:
                self._first = self._clock()
            self._buf.append(point)
            due = (len(self._buf) >= self._max_points
                   or self._clock() - self._first >= self._max_age)
        if due:
            self.flush()

    def flush(self) -> None:
        with self._lock:
            points, self._buf = self._buf, []
        if points:
            self._events.post("METRICS", {"points": points},
                              key=self._events.key("metrics", self._events.next_seq()))

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=self._max_age + 1)
        self.flush()

    def _loop(self) -> None:
        while not self._stop.wait(self._max_age):
            self.flush()


def log_metric(name: str, value: float, step: int) -> None:
    """Record one metric point for the current run."""
    from .runtime import current
    current().metrics.log(name, value, step)
