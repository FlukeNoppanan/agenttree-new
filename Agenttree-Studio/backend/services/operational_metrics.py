"""Bounded, process-local API measurements. Request bodies and paths are never retained."""
from collections import deque
from datetime import datetime, timezone
from math import ceil
from threading import Lock
from time import monotonic

_WINDOW_SECONDS = 3600
_CAPACITY = 4096
_STARTED = datetime.now(timezone.utc)
_records = deque(maxlen=_CAPACITY)
_lock = Lock()
_active = 0


def percentiles(samples):
    ordered = sorted(samples)
    return {key: round(ordered[ceil(len(ordered) * fraction) - 1], 1) if ordered else None
            for key, fraction in (("p50", .5), ("p95", .95), ("p99", .99))}


def api_metrics():
    cutoff = monotonic() - _WINDOW_SECONDS
    with _lock:
        rows = [row for row in _records if row[0] >= cutoff]
        active = _active
    return {"window_seconds": _WINDOW_SECONDS, "sample_limit": _CAPACITY, "sample_limited": len(rows) == _CAPACITY,
            "started_at": _STARTED, "active": active, "responses": len(rows),
            "errors": sum(status >= 500 for _, _, status in rows), "unit": "ms",
            **percentiles([duration for _, duration, _ in rows])}


class MeasureApi:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        global _active
        path = scope.get("path", "")
        if scope["type"] != "http" or not path.startswith("/api/") or path.endswith(("/stream", "/events/stream")) or path == "/api/system-health/monitor":
            return await self.app(scope, receive, send)

        began = monotonic()
        status = None
        with _lock:
            _active += 1

        async def capture(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, capture)
        finally:
            finished = monotonic()
            with _lock:
                _active -= 1
                if status is not None:
                    _records.append((finished, (finished - began) * 1000, status))
