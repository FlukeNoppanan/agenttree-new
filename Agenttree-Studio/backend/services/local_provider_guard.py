"""Per-connection concurrency guard for local Ollama providers (single-GPU contention protection)."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from contextlib import contextmanager
import logging
import os
from threading import BoundedSemaphore, Lock

logger = logging.getLogger(__name__)

_REGISTRY_LOCK = Lock()
_SEMAPHORES: dict[str, tuple[int, BoundedSemaphore]] = {}


def _max_concurrent_ollama_runs() -> int:
    raw = os.getenv("AGENTTREE_OLLAMA_MAX_CONCURRENT_RUNS", "1").strip()
    try:
        value = int(raw)
    except ValueError:
        return 1
    return max(1, min(value, 16))


def _semaphore_for(connection_id: str, limit: int | None = None) -> BoundedSemaphore:
    effective = max(1, limit) if limit is not None else _max_concurrent_ollama_runs()
    with _REGISTRY_LOCK:
        existing = _SEMAPHORES.get(connection_id)
        if existing is not None and existing[0] == effective:
            return existing[1]
        sem = BoundedSemaphore(effective)
        _SEMAPHORES[connection_id] = (effective, sem)
        return sem


def local_ollama_connection_ids(version) -> tuple[str, ...]:
    """Return sorted unique provider_connection_ids belonging to local Ollama connections."""
    from backend.services.architect_catalog import is_local_ollama

    ids: set[str] = set()
    for agent in getattr(version, "agents", ()) or ():
        conn = getattr(agent, "provider_connection", None)
        conn_id = getattr(agent, "provider_connection_id", None)
        if conn is not None and conn_id and is_local_ollama(conn):
            ids.add(str(conn_id))
    return tuple(sorted(ids))


@contextmanager
def acquire_local_ollama_slots(
    connection_ids: Iterable[str],
    *,
    limit: int | None = None,
    timeout: float | None = None,
    on_waiting: Callable[[str], None] | None = None,
):
    """Serialize concurrent multi-agent runs sharing a local Ollama GPU without deadlocks."""
    ordered = tuple(sorted({str(cid) for cid in connection_ids if cid}))
    acquired: list[BoundedSemaphore] = []
    try:
        for cid in ordered:
            sem = _semaphore_for(cid, limit=limit)
            if not sem.acquire(blocking=False):
                if on_waiting is not None:
                    try:
                        on_waiting(cid)
                    except Exception:
                        logger.debug("Local Ollama waiting callback failed for %s", cid, exc_info=True)
                ok = sem.acquire(timeout=timeout) if timeout is not None else sem.acquire()
                if not ok:
                    raise TimeoutError(f"Timed out waiting for local Ollama execution slot ({cid})")
            acquired.append(sem)
        yield ordered
    finally:
        for sem in reversed(acquired):
            sem.release()


def reset_local_ollama_guards() -> None:
    """Test helper to reset process-local semaphores."""
    with _REGISTRY_LOCK:
        _SEMAPHORES.clear()
