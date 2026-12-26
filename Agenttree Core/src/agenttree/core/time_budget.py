"""Reserve delivery time within the original execution deadline."""

from contextlib import contextmanager
from time import monotonic

from agenttree.core.execution_control import _active_execution_control
from agenttree.providers.exceptions import ProviderTimeoutError
from agenttree.providers.traffic import _traffic_context, traffic_context


class ExecutionTimeBudget:
    def __init__(self, control, managers):
        self._control = control
        self.initial = control.remaining()
        self.managers = max(1, managers)
        self._observed_units = []

    @classmethod
    def for_team(cls, task, managers):
        control = _active_execution_control.get()
        enabled = (
            task.metadata.get("require_team_execution") is True
            or bool(task.metadata.get("chat_session_id"))
            or task.metadata.get("_chat_time_budget") is True
        )
        if not enabled or not control or control.remaining() is None:
            return None
        return cls(control, managers)

    @property
    def delivery_reserve(self):
        recent = self._observed_units[-4:]
        estimate = sum(recent) / len(recent) if recent else 45.0
        # Each measured work unit includes both Specialist and Manager Review.
        # Reserve time for each Manager synthesis, Root synthesis, review and commit.
        per_call = min(42., max(16., estimate / 2))
        return min(self.initial * .55, per_call * (self.managers + 2) + 3.)

    def metrics(self, pending, dependency_depth):
        recent = self._observed_units[-4:]
        return {"remaining_seconds": round(self._control.remaining(), 3),
                "finalization_reserve_seconds": round(self.delivery_reserve, 3),
                "pending_tasks": pending, "dependency_depth": dependency_depth,
                "estimated_work_unit_seconds": round(sum(recent) / len(recent), 3) if recent else None}

    def work_remaining(self):
        return max(0., self._control.remaining() - self.delivery_reserve)

    @contextmanager
    def work_slot(self):
        started = monotonic()
        reserve = self.delivery_reserve
        per_slot_cap = max(20.0, self.initial * 0.45)
        try:
            with self.provider_slot(reserve, max_duration=per_slot_cap):
                yield
        finally:
            self._observed_units.append(monotonic() - started)

    @contextmanager
    def provider_slot(self, reserve, *, max_duration: float | None = None):
        """Limit admission and transport while leaving journal commits on the hard deadline."""
        parent = _traffic_context.get()
        slot_started = monotonic()

        def remaining():
            allowance = max(0., self._control.remaining() - reserve)
            if max_duration is not None:
                slot_left = max(0., max_duration - (monotonic() - slot_started))
                allowance = min(allowance, slot_left)
            outer = parent["remaining"]() if parent.get("remaining") else None
            return min(allowance, outer) if outer is not None else allowance

        def check():
            if parent.get("check"):
                parent["check"]()
            if remaining() <= 0:
                raise ProviderTimeoutError("Execution phase allowance exhausted")

        self._control.check()
        check()
        with traffic_context(remaining=remaining, check=check):
            yield

    def synthesis_reserve(self, stages_left, stages_total):
        fraction = stages_left / stages_total
        return 2.0 + max(0., self._control.remaining() - 2.) * fraction
