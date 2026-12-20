"""Bounded process-local dispatch for durable Studio Run resources."""

from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore, Condition, RLock, Thread
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm import sessionmaker

from backend.models.run import Run
from backend.services.run_service import RunService


class RuntimeCapacityError(RuntimeError):
    pass


def reconcile_interrupted_runs(database: Session, *, factory: sessionmaker | None = None,
                               coordinator=None) -> int:
    """Recover pinned local executions; legacy records fail visibly and safely."""
    runs = list(database.scalars(select(Run).where(Run.status.in_(
        ("pending", "running", "cancellation_requested"),
    )).order_by(Run.created_at, Run.id)))
    service = RunService(database)
    dispatcher = (coordinator or get_async_run_coordinator()) if factory is not None else None
    recoverable = []
    for run in runs:
        if factory is not None:
            # Includes terminal Core records whose result had not reached Studio.
            runtime = service._core_runtime
            recover = runtime.has_record(run.core_execution_id or run.id)
            if recover or run.status == "pending":
                recoverable.append((run.id, recover))
                continue
        run.status = "failed"
        run.final_status = "failed"
        run.finished_at = datetime.now(timezone.utc)
        run.error_code = "RECOVERY_UNAVAILABLE"
        run.error_message = "Execution stopped when the backend restarted; active Core recovery is unavailable."
        service._append_public_event(run, "execution.failed", {
            "run_id": run.id, "error_code": run.error_code,
        })
    if runs:
        database.commit()
    if dispatcher is not None:
        deferred = []
        for run_id, recover in recoverable:
            try:
                dispatcher.submit(factory, run_id, recover=recover)
            except RuntimeCapacityError:
                deferred.append((run_id, recover))
        if deferred:
            dispatcher.defer_recovery(factory, deferred)
    return len(runs)


class AsyncRunCoordinator:
    def __init__(self, *, workers: int = 8, pending: int = 32) -> None:
        self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="studio-v2-run")
        self._capacity = BoundedSemaphore(workers + pending)
        self._closed = False
        self._workers = workers
        self._pending_limit = pending
        self._admitted = 0
        self._run_keys = set()
        self._busy = 0
        self._slots = Condition(RLock())
        self._recovery: Thread | None = None

    def submit(self, factory: sessionmaker, run_id: str,
               *, timeout_seconds: float | None = None, recover: bool = False) -> None:
        with self._slots:
            if (factory.kw.get("bind"), run_id) in self._run_keys:
                return
            if self._closed or not self._capacity.acquire(blocking=False):
                raise RuntimeCapacityError("Asynchronous Run capacity is exhausted")
            self._submit_reserved(factory, run_id, timeout_seconds, recover)

    def _submit_reserved(self, factory, run_id, timeout_seconds, recover) -> None:
        key = (factory.kw.get("bind"), run_id)
        if key in self._run_keys:
            self._capacity.release()
            return
        self._run_keys.add(key)
        self._admitted += 1
        try:
            future = self._executor.submit(self._execute, factory, run_id, timeout_seconds, recover)
        except Exception:
            self._release_slot(key)
            raise
        future.add_done_callback(lambda _: self._release_slot(key))

    def _release_slot(self, key) -> None:
        with self._slots:
            self._run_keys.discard(key)
            self._admitted -= 1
            self._capacity.release()
            self._slots.notify()

    def defer_recovery(self, factory: sessionmaker, deferred: list[tuple[str, bool]]) -> None:
        """Feed startup overflow as workers free capacity. Rows stay durable until dispatched."""
        with self._slots:
            if self._closed:
                return
            if self._recovery is not None and self._recovery.is_alive():
                raise RuntimeError("A startup recovery backlog is already being dispatched")
            self._recovery = Thread(target=self._dispatch_recovery, args=(factory, tuple(deferred)),
                                    name="studio-run-recovery", daemon=True)
            self._recovery.start()

    def _dispatch_recovery(self, factory, deferred) -> None:
        for run_id, recover in deferred:
            with self._slots:
                while not self._closed and not self._capacity.acquire(blocking=False):
                    self._slots.wait()
                if self._closed:
                    return
                self._submit_reserved(factory, run_id, None, recover)

    def _execute(self, factory: sessionmaker, run_id: str,
                 timeout_seconds: float | None, recover: bool = False) -> None:
        with self._slots:
            self._busy += 1
        try:
            with factory() as database:
                RunService(database).execute(run_id, timeout_seconds=timeout_seconds, recover=recover)
        finally:
            with self._slots:
                self._busy -= 1

    def snapshot(self):
        with self._slots:
            return {"accepting": not self._closed, "workers": self._workers, "busy": self._busy,
                    "available": self._workers - self._busy, "queued": self._admitted - self._busy,
                    "admission_remaining": self._workers + self._pending_limit - self._admitted}

    def shutdown(self) -> None:
        with self._slots:
            self._closed = True
            self._slots.notify_all()
        if self._recovery is not None:
            self._recovery.join()
        self._executor.shutdown(wait=True, cancel_futures=False)


_coordinator: AsyncRunCoordinator | None = None
_lock = RLock()


def configure_run_workers(database):
    from backend.services.runtime_policy import resolve
    from backend.services.core_runtime import get_studio_runtime
    policy = resolve(database)[0]
    get_studio_runtime(policy)
    get_async_run_coordinator(policy)


def get_async_run_coordinator(policy=None) -> AsyncRunCoordinator:
    global _coordinator
    with _lock:
        if _coordinator is None:
            _coordinator = AsyncRunCoordinator(workers=policy["run_workers"], pending=policy["run_queue"]) if policy else AsyncRunCoordinator()
        return _coordinator


def run_worker_snapshot():
    with _lock:
        return _coordinator.snapshot() if _coordinator is not None else None


def shutdown_async_run_coordinator() -> None:
    global _coordinator
    with _lock:
        coordinator, _coordinator = _coordinator, None
    if coordinator is not None:
        coordinator.shutdown()
