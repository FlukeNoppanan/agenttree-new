"""Bounded physical calls whose synchronous adapters may outlive cancellation.

Never release capacity on a waiter's timeout: only the physical call releases it.
Python cannot safely stop arbitrary user functions or synchronous SDK calls.
"""

from contextvars import ContextVar, copy_context
from math import isfinite
from threading import Event, Lock, Semaphore, Thread
from time import monotonic
from typing import Callable, TypeVar

from agenttree.core.execution_control import check_execution

T = TypeVar("T")


class ExternalCallCapacityError(RuntimeError):
    """Outstanding physical calls exhausted the bounded adapter capacity."""


class ExternalCallPool:
    def __init__(self, capacity: int = 32) -> None:
        if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 1:
            raise ValueError("capacity must be a positive integer")
        self._slots = Semaphore(capacity)
        self._lock = Lock()
        self._outstanding = 0

    @property
    def outstanding(self) -> int:
        with self._lock:
            return self._outstanding

    def call(self, action: Callable[[], T], *, timeout: float | None = None) -> T:
        if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                                    or not isfinite(timeout) or timeout < 0):
            raise ValueError("timeout must be finite and nonnegative")
        check_execution()
        if timeout == 0:
            raise TimeoutError("External call deadline already expired")
        if not self._slots.acquire(blocking=False):
            raise ExternalCallCapacityError("Outstanding external call capacity exceeded")
        done = Event()
        result, errors = [], []
        context = copy_context()
        with self._lock:
            self._outstanding += 1

        def admitted() -> T:
            check_execution()
            return action()

        def work() -> None:
            try:
                result.append(context.run(admitted))
            except BaseException as error:
                errors.append(error)
            finally:
                with self._lock:
                    self._outstanding -= 1
                self._slots.release()
                done.set()

        try:
            Thread(target=work, daemon=True, name="agenttree-external-call").start()
        except BaseException:
            with self._lock:
                self._outstanding -= 1
            self._slots.release()
            raise
        deadline = monotonic() + timeout if timeout is not None else None
        while not done.wait(0.01):
            check_execution()
            if deadline is not None and monotonic() >= deadline:
                raise TimeoutError("External call outcome is not yet known")
        check_execution()
        if errors:
            raise errors[0]
        return result[0]


_active_external_pool: ContextVar[ExternalCallPool | None] = ContextVar(
    "agenttree_external_pool", default=None)
_fallback_pool = ExternalCallPool()


def call_external(action: Callable[[], T], *, timeout: float | None = None) -> T:
    return (_active_external_pool.get() or _fallback_pool).call(action, timeout=timeout)
