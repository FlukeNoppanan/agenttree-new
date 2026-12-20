"""Cooperative cancellation shared by orchestration, providers, and Tools."""

from contextvars import ContextVar
from datetime import datetime, timezone
from threading import Event, Lock


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ExecutionCancelled(RuntimeError):
    """An explicit cancellation request stopped execution progress."""


class ExecutionDeadlineExceeded(ExecutionCancelled):
    """The hard UTC deadline stopped further work."""


class ExecutionControl:
    def __init__(self, cancelled: Event, deadline_at: datetime | None = None, *, candidate=None) -> None:
        self.cancelled = cancelled
        self.deadline_at = deadline_at
        self._candidate_lock = Lock()
        self._candidate = candidate

    def remember(self, result) -> None:
        with self._candidate_lock:
            self.check()
            self._candidate = result

    def discard_partial(self) -> None:
        with self._candidate_lock:
            if self._candidate is not None and not self._candidate.success:
                self._candidate = None

    @property
    def candidate(self):
        with self._candidate_lock:
            return self._candidate

    def check(self) -> None:
        if self.cancelled.is_set():
            raise ExecutionCancelled("Execution cancelled")
        if self.deadline_at is not None and _utc_now() >= self.deadline_at:
            raise ExecutionDeadlineExceeded("Execution deadline exceeded")

    def remaining(self) -> float | None:
        if self.deadline_at is None:
            return None
        return max(0.0, (self.deadline_at - _utc_now()).total_seconds())


_active_execution_control: ContextVar[ExecutionControl | None] = ContextVar(
    "agenttree_execution_control", default=None)


def check_execution() -> None:
    control = _active_execution_control.get()
    if control is not None:
        control.check()
