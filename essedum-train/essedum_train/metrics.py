"""Metric batching. Points are buffered and sent as one METRIC event, flushed at 200 points or every 5 seconds.

ICIP's METRIC payload (RunEventIngestor.insertMetrics): {"points": [{"step": n, "metrics": {name: value}, "ts": ...}]}
"""
import time

from essedum_train.events import EventClient, utc_now

MAX_POINTS = 200
FLUSH_SECONDS = 5.0


class MetricLogger:
    def __init__(self, events: EventClient, clock=time.monotonic, max_points=MAX_POINTS, flush_seconds=FLUSH_SECONDS):
        self.events = events
        self.clock = clock
        self.max_points = max_points
        self.flush_seconds = flush_seconds
        self._buffer = {}          # step -> {name: value}
        self._count = 0
        self._last_flush = clock()

    def log(self, name: str, value, step: int):
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise TypeError(f"metric {name!r} must be a number")
        self._buffer.setdefault(int(step), {})[name] = float(value)
        self._count += 1
        if self._count >= self.max_points or self.clock() - self._last_flush >= self.flush_seconds:
            self.flush()

    def flush(self):
        if not self._buffer:
            self._last_flush = self.clock()
            return
        ts = utc_now()
        points = [{"step": step, "metrics": metrics, "ts": ts} for step, metrics in sorted(self._buffer.items())]
        self._buffer = {}
        self._count = 0
        self._last_flush = self.clock()
        self.events.post("METRIC", {"points": points})
