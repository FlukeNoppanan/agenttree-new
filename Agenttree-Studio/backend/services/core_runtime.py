"""Bounded process-local bridge to AgentTree Core ExecutionRuntime."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from threading import RLock
from pathlib import Path

from agenttree.core import ExecutionRuntime
from agenttree.core.artifact_store import ArtifactStoreError, FileArtifactStore
from agenttree.core.execution_store import TERMINAL, SQLiteExecutionStore
from agenttree.models import Task

from backend.services.runtime_builder import RuntimeBundle
from backend.core.config import settings


@dataclass
class ActiveExecution:
    bundle: RuntimeBundle
    handle: object


class StudioAgentTreeRuntime:
    """Own Core workers and a bounded registry of active Studio Runs.

    Studio persistence is authoritative. Production hosts supply a durable Core
    store; output deltas remain process-local and final artifacts are durable.
    """

    def __init__(self, *, max_workers: int = 4, max_pending: int = 32,
                 max_active: int = 64, store_path: str | Path | None = None) -> None:
        self._artifact_store = FileArtifactStore(settings.artifact_store_root)
        store = None
        if store_path is not None:
            Path(store_path).parent.mkdir(parents=True, exist_ok=True)
            store = SQLiteExecutionStore(str(store_path))
        self._runtime = ExecutionRuntime(store,
            max_workers=max_workers, max_pending=max_pending,
            artifact_store=self._artifact_store,
        )
        self._active: OrderedDict[str, ActiveExecution] = OrderedDict()
        self._max_active = max_active
        self._lock = RLock()

    def submit(self, run_id: str, bundle: RuntimeBundle, task: Task,
               *, timeout: float | None = None):
        if task.id != run_id:
            raise ValueError("Studio Run ID must equal Core execution ID")
        with self._lock:
            if run_id in self._active:
                raise ValueError("Run is already active")
            self._evict_terminal()
            if len(self._active) >= self._max_active:
                raise RuntimeError("Studio active execution registry is full")
            handle = bundle.runtime.start(task, runtime=self._runtime, timeout=timeout)
            self._active[run_id] = ActiveExecution(bundle, handle)
            return handle

    def handle(self, run_id: str):
        with self._lock:
            active = self._active.get(run_id)
            if active is None:
                raise KeyError(run_id)
            self._active.move_to_end(run_id)
            return active.handle

    def bundle(self, run_id: str) -> RuntimeBundle:
        with self._lock:
            active = self._active.get(run_id)
            if active is None:
                raise KeyError(run_id)
            return active.bundle

    def stream_output(self, run_id: str, *, timeout: float | None = None):
        return self.handle(run_id).stream_output(timeout=timeout)

    def cancel(self, run_id: str):
        return self.handle(run_id).cancel()

    def artifact(self, run_id: str, artifact_id: str) -> bytes:
        """Read durable bytes directly; DB authorization is enforced by callers."""
        return self._artifact_store.get(run_id, artifact_id)

    def is_active(self, run_id: str) -> bool:
        with self._lock:
            return run_id in self._active

    def release(self, run_id: str) -> None:
        with self._lock:
            active = self._active.pop(run_id, None)
        if active is not None:
            active.bundle.close()

    def inspect_recoverable(self) -> tuple[str, ...]:
        return tuple(record.execution_id for record in self._runtime.store.list_recoverable())

    def recover(self, run_id: str, bundle: RuntimeBundle):
        with self._lock:
            if run_id in self._active:
                raise ValueError("Run is already active")
            self._evict_terminal()
            if len(self._active) >= self._max_active:
                raise RuntimeError("Studio active execution registry is full")
            handle = self._runtime.recover(run_id, bundle.runtime)
            self._active[run_id] = ActiveExecution(bundle, handle)
            return handle

    def has_record(self, run_id: str) -> bool:
        try:
            self._runtime.store.get(run_id)
            return True
        except KeyError:
            return False

    def _evict_terminal(self) -> None:
        for run_id, active in tuple(self._active.items()):
            if active.handle.status().state in TERMINAL:
                self.release(run_id)

    def shutdown(self) -> None:
        with self._lock:
            run_ids = tuple(self._active)
        self._runtime.shutdown(timeout=5.0)
        for run_id in run_ids:
            self.release(run_id)


_studio_runtime: StudioAgentTreeRuntime | None = None
_singleton_lock = RLock()


def get_studio_runtime(policy=None) -> StudioAgentTreeRuntime:
    global _studio_runtime
    with _singleton_lock:
        if _studio_runtime is None:
            limits = ({"max_workers":policy["run_workers"], "max_pending":policy["run_queue"],
                       "max_active":max(64,policy["run_workers"]+policy["run_queue"])} if policy else {})
            _studio_runtime = StudioAgentTreeRuntime(store_path=settings.execution_store_path, **limits)
        return _studio_runtime


def shutdown_studio_runtime(*, clear: bool = True) -> None:
    global _studio_runtime
    with _singleton_lock:
        runtime = _studio_runtime
        if clear:
            _studio_runtime = None
    if runtime is not None:
        runtime.shutdown()
