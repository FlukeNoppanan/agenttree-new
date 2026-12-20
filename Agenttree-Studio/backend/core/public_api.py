"""Public API error and process-local throttling primitives."""

from collections import deque
from threading import Lock
from time import monotonic


class PublicAPIError(Exception):
    def __init__(self, status_code: int, code: str, message: str):
        self.status_code = status_code
        self.code = code
        self.message = message


_buckets: dict[tuple[str, str], deque[float]] = {}
_lock = Lock()
_connections: dict[str, int] = {}
_bucket_expiry: dict[tuple[str, str], float] = {}
_MAX_BUCKETS = 10_000
_next_sweep = 0.0


def rate_limited(kind: str, identity: str, *, limit: int, window: int = 60) -> bool:
    """Separate per-key invocation and per-peer authentication-abuse buckets."""
    global _next_sweep
    current = monotonic()
    bucket_key = kind, identity
    with _lock:
        if current >= _next_sweep or len(_buckets) >= _MAX_BUCKETS:
            for key, expiry in tuple(_bucket_expiry.items()):
                if expiry <= current or key not in _buckets:
                    _buckets.pop(key, None)
                    _bucket_expiry.pop(key, None)
            _next_sweep = current + 1.0
        if bucket_key not in _buckets and len(_buckets) >= _MAX_BUCKETS:
            return True  # Never evict active abusive peers to admit fresh identities.
        bucket = _buckets.setdefault(bucket_key, deque())
        _bucket_expiry[bucket_key] = current + window
        while bucket and bucket[0] <= current - window:
            bucket.popleft()
        if len(bucket) >= limit:
            return True
        bucket.append(current)
        return False


def acquire_sse(identity: str, *, limit: int = 4) -> bool:
    with _lock:
        current = _connections.get(identity, 0)
        if current >= limit:
            return False
        _connections[identity] = current + 1
        return True


def release_sse(identity: str) -> None:
    with _lock:
        current = _connections.get(identity, 0)
        if current <= 1:
            _connections.pop(identity, None)
        else:
            _connections[identity] = current - 1


def active_sse_connections() -> int:
    with _lock:
        return sum(_connections.values())
