"""Bounded structured-operation failover and process-local model circuits."""

from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock
from time import monotonic

from agenttree.providers.exceptions import ProviderConfigurationError
from agenttree.providers.traffic_failure import failure_from_exception


class RecoveryExhausted(ProviderConfigurationError):
    """The operation or parent Run has consumed its recovery allowance."""


class CallBudget:
    def __init__(self, calls):
        self.remaining = calls
        self._lock = Lock()

    def consume(self, parent=None):
        with self._lock:
            if not self.remaining:
                raise RecoveryExhausted("Structured operation attempt budget exhausted")
            if parent:
                parent.consume()
            self.remaining -= 1


@dataclass(frozen=True)
class Candidate:
    provider: object
    model: str
    connection: str
    strategies: frozenset[str]
    independent_quota: bool = False


@dataclass(frozen=True)
class RecoveryPolicy:
    primary: Candidate
    candidates: tuple[Candidate, ...]
    run_budget: CallBudget
    attempts: int = 6
    switches: int = 2
    mode: int = 1
    threshold: int = 2
    cooldown: int = 120
    allow_cross_connection: bool = False


class Circuits:
    def __init__(self, clock=monotonic, capacity=1024):
        self.clock = clock
        self.capacity = capacity
        self._states = OrderedDict()
        self._lock = Lock()

    def allow(self, candidate):
        key = (candidate.connection, candidate.model)
        with self._lock:
            until, _, _, busy = self._states.get(key, (0, 0, 0, False))
            if not until:
                return True
            if until > self.clock() or busy:
                return False
            self._states[key] = (until, 0, self.clock(), True)
            return True

    def finish(self, candidate, error, policy):
        key = (candidate.connection, candidate.model)
        with self._lock:
            at = self.clock()
            until, failures, last, half = self._states.get(key, (0, 0, 0, False))
            if error is None:
                self._states.pop(key, None)
                return
            stop_reason = (getattr(error, "traffic_diagnostic", None) or {}).get("stop_reason")
            if stop_reason in {"queue_budget", "queue_full", "deadline"}:
                # Local admission queueing or caller deadline is not a remote provider outage.
                if half:
                    self._states[key] = (until, failures, last, False)
                return
            failure = failure_from_exception(error)
            model_signal = failure.rate_limit and failure.rate_limit.scope == "model"
            if failure.category not in {"capacity", "network", "timeout", "model_unavailable"} and not model_signal:
                if half:
                    self._states[key] = (at + policy.cooldown, failures, at, False)
                return
            failures = 1 if at - last > policy.cooldown else failures + 1
            delay = failure.rate_limit.retry_after or 0 if model_signal else 0
            if half or failures >= policy.threshold or model_signal or failure.category == "model_unavailable":
                until = at + max(policy.cooldown, delay)
            self._states[key] = (until, failures, at, False)
            self._states.move_to_end(key)
            while len(self._states) > self.capacity:
                self._states.popitem(last=False)

    def health(self, candidate):
        with self._lock:
            until, _, _, trial = self._states.get((candidate.connection, candidate.model), (0,0,0,False))
            return "open" if until > self.clock() else "half_open" if until or trial else "closed"

    def snapshot(self):
        with self._lock:
            now = self.clock()
            return {"open":sum(until > now for until, *_ in self._states.values()),
                    "half_open":sum(bool(until) and until <= now for until, *_ in self._states.values())}


circuits = Circuits()


def eligible_after(error, primary, candidate, *, allow_cross_connection: bool = False):
    cross_connection = candidate.connection != primary.connection
    if cross_connection and not allow_cross_connection:
        return False
    if isinstance(error, RecoveryExhausted):
        return False
    if (getattr(error, "traffic_diagnostic", None) or {}).get("stop_reason") in {"stream_started", "deadline"}:
        return False
    from agenttree.exceptions import DecisionOutputError
    if isinstance(error, DecisionOutputError):
        return True
    failure = failure_from_exception(error)
    if failure.rate_limit:
        if cross_connection:
            return True
        return failure.rate_limit.scope == "model" and candidate.independent_quota
    if failure.category == "quota_reservation":
        diagnostic = getattr(error, "traffic_diagnostic", None) or {}
        return diagnostic.get("limiting_factor") in {"context", "model_input", "model_completion"}
    return failure.category in {
        "malformed_response", "model_unavailable",
        "empty_response", "truncated_response", "invalid_json", "stream_interrupted", "invalid_response",
    } or (
        failure.retryable and failure.category in {"timeout", "capacity", "network"})


def _record_recovery_switch(agent_id, strategy, primary, candidate, reason, switch_number, remaining_calls):
    from agenttree.core.operation_journal import current_journal
    from agenttree.core.structured_output import _diagnostics
    from agenttree.models import ExecutionEvent

    selection_reason = (
        "qualified_cross_connection"
        if candidate.connection != primary.connection
        else "qualified_same_connection"
    )
    metadata = {
        "strategy": strategy,
        "original_model": primary.model,
        "model": candidate.model,
        "connection": candidate.connection,
        "reason": reason,
        "remaining_calls": remaining_calls,
        "switch_number": switch_number,
        "selection_reason": selection_reason,
    }
    records = _diagnostics.get()
    if records is not None:
        records.append({"event": "model_switch", **metadata})
    journal = current_journal()
    if journal is not None:
        journal.store.append_event(
            journal.execution_id,
            ExecutionEvent(
                task_id=journal.execution_id,
                actor_id=agent_id,
                event_type="structured_decision.model_switch",
                metadata=metadata,
            ),
        )


def execute_with_recovery(agent_id, provider, request, strategy, *, recovery, execute_fn):
    """Execute a generation call with bounded failover and circuit breaker checks."""
    if recovery is None:
        return execute_fn(provider, request)

    from dataclasses import replace as dc_replace
    from agenttree.exceptions import DecisionOutputError
    from agenttree.providers.exceptions import ProviderError, ProviderUnavailableError
    from agenttree.providers.token_budget import TokenBudgetError
    from agenttree.providers.traffic import traffic_context

    budget = CallBudget(recovery.attempts)
    current = recovery.primary
    tried = {current}
    switches = 0

    def pick_candidate(error, *, check_eligible: bool):
        nonlocal current, switches
        if not recovery.mode or switches >= recovery.switches or not budget.remaining or not recovery.run_budget.remaining:
            return None
        for cand in recovery.candidates:
            if cand in tried:
                continue
            if cand.strategies and strategy not in cand.strategies:
                continue
            if not circuits.allow(cand):
                continue
            if check_eligible and not eligible_after(
                error, recovery.primary, cand, allow_cross_connection=recovery.allow_cross_connection
            ):
                continue
            tried.add(cand)
            switches += 1
            reason = (
                "circuit_open" if not check_eligible
                else failure_from_exception(error).category if isinstance(error, ProviderError)
                else type(error).__name__
            )
            _record_recovery_switch(
                agent_id, strategy, recovery.primary, cand, reason, switches, budget.remaining,
            )
            current = cand
            return cand
        return None

    admitted = circuits.allow(current)
    if not admitted:
        replacement = pick_candidate(ProviderUnavailableError("Model circuit is open"), check_eligible=False)
        if replacement is None:
            raise ProviderUnavailableError("Model circuit is open")

    with traffic_context(structured_recovery=(budget, recovery.run_budget)):
        while True:
            active_request = dc_replace(request, model=current.model)
            try:
                response = execute_fn(current.provider, active_request)
            except (ProviderError, TokenBudgetError, DecisionOutputError) as error:
                circuits.finish(current, error, recovery)
                replacement = pick_candidate(error, check_eligible=True)
                if replacement is None:
                    raise
                continue
            circuits.finish(current, None, recovery)
            return response
