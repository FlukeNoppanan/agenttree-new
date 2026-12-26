"""Process-local Provider admission, bounded recovery and sanitized diagnostics."""
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import math
from random import uniform
from threading import Condition
from time import monotonic
from uuid import uuid4

from agenttree.providers.base import BaseProvider
from agenttree.providers.exceptions import (
    ProviderConfigurationError, ProviderError, ProviderRateLimitError,
    ProviderTimeoutError, ProviderUnavailableError,
)
from agenttree.providers.models import ProviderResponse
from agenttree.providers.token_budget import TokenBudgetError, plan
from agenttree.providers.traffic_budget import TrafficLedger
from agenttree.providers.traffic_failure import ProviderFailure, RateLimitSignal, failure_from_exception, safe_headers, seconds


@dataclass(frozen=True)
class TrafficPolicy:
    concurrency: int = 2
    tpm: int = 0
    queue_capacity: int = 256
    backoff: int = 2
    max_backoff: int = 30
    rpm: int = 0
    interval_seconds: float = 0
    retries: int = 2
    queue_seconds: float = 90
    rpd: int = 0
    tpd: int = 0
    uncached_tpm: int = 0
    uncached_tpd: int = 0
    burst: int = 0
    jitter_seconds: float = 0.5
    rph: int = 0
    tph: int = 0

    def __post_init__(self):
        if not (1 <= self.concurrency <= 32 and 0 <= self.rpm <= 6000 and 0 <= self.retries <= 5
                and 0 <= self.tpm <= 10000000 and 1 <= self.queue_capacity <= 256
                and 1 <= self.backoff <= 120 and 1 <= self.max_backoff <= 600
                and 0 <= self.interval_seconds <= 60 and 0 < self.queue_seconds <= 86400
                and 0 <= self.rpd <= 10_000_000 and 0 <= self.tpd <= 10_000_000_000
                and 0 <= self.rph <= 10_000_000 and 0 <= self.tph <= 10_000_000_000
                and 0 <= self.uncached_tpm <= 10_000_000 and 0 <= self.uncached_tpd <= 10_000_000_000
                and 0 <= self.burst <= 6000 and 0 <= self.jitter_seconds <= 30):
            raise ValueError("Invalid provider traffic policy")


@dataclass
class _Scope:
    ledger: TrafficLedger = field(default_factory=TrafficLedger)
    active: int = 0
    cooldown: float = 0.0
    signal: RateLimitSignal | None = None
    failure: object = None
    budgets: dict = field(default_factory=dict)
    observed_limits: dict = field(default_factory=dict)


_traffic_context = ContextVar("agenttree_traffic_context", default={})


@contextmanager
def traffic_context(**values):
    token = _traffic_context.set({"workload": "runtime", **_traffic_context.get(), **values})
    try:
        yield
    finally:
        _traffic_context.reset(token)


def _remaining():
    from agenttree.core.execution_control import _active_execution_control
    parent = _active_execution_control.get()
    local = _traffic_context.get().get("remaining")
    values = [v for v in (parent.remaining() if parent else None, local() if local else None) if v is not None]
    return min(values) if values else None


def _check():
    from agenttree.core.execution_control import check_execution, ExecutionCancelled
    from agenttree.tools.runtime import _active_tool_cancellation
    check_execution()
    cancellation = _active_tool_cancellation.get()
    if cancellation is not None and cancellation.is_set():
        raise ExecutionCancelled("Provider request cancelled")
    check = _traffic_context.get().get("check")
    if check is not None:
        check()


def _emit(event, **metadata):
    context = _traffic_context.get()
    data = {**metadata, **{key: context[key] for key in (
        "agent_id", "strategy", "workload", "provider", "traffic_request_id",
        "policy_source", "queue_seconds", "retry_limit", "operation_key",
    ) if key in context}}
    remaining = _remaining()
    if remaining is not None:
        data["deadline_remaining_seconds"] = round(remaining, 3)
    callback = context.get("observer")
    if callback is not None:
        callback(event, data)
    from agenttree.core.operation_journal import current_journal
    journal = current_journal()
    if journal is not None:
        from agenttree.models import ExecutionEvent
        journal.store.append_event(journal.execution_id, ExecutionEvent(
            task_id=journal.execution_id, actor_id=context.get("agent_id"),
            event_type="provider." + event, metadata=data))
    return data


def _eligible_at(delay):
    # Avoid overflow when an upstream server sends an unusably large numeric duration.
    if 0 < delay <= 365 * 86400:
        return (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()
    return None


def _terminal(error, model, reason, **details):
    failure = failure_from_exception(error)
    error.traffic_governed = True
    error.traffic_diagnostic = _emit("retry.stopped", model=model, stop_reason=reason,
                                     **failure.diagnostic(), **details)
    return error


_FINALIZATION_STRATEGIES = frozenset({"final_review", "root_synthesis"})
_SOFT_RESERVE_STRATEGIES = frozenset({
    "specialist", "decomposition", "manager_review", "manager_synthesis", "triage", "root_planning",
})
_FINALIZATION_TPM_RESERVE_RATIO = 0.20


def _ticket_reserved_ratio(strategy: str | None) -> float:
    return _FINALIZATION_TPM_RESERVE_RATIO if strategy in _SOFT_RESERVE_STRATEGIES else 0.0


def _is_finalization(strategy: str | None) -> bool:
    return strategy in _FINALIZATION_STRATEGIES


class ProviderRequestGovernor:
    """Coordinate eligible FIFO dispatch and local quotas in one process."""

    def __init__(self, *, concurrency=1, max_queue=256, max_scopes=1024,
                 retries=2, max_wait=45.0, clock=monotonic, jitter=uniform):
        if concurrency < 1 or max_queue < 1 or max_scopes < 1 or retries < 0 or max_wait < 0:
            raise ValueError("Invalid governor bounds")
        self.concurrency = concurrency
        self.max_queue = max_queue
        self.max_scopes = max_scopes
        self.retries = retries
        self.max_wait = max_wait
        self.clock = clock
        self.jitter = jitter
        self._condition = Condition()
        self._scopes = {}
        self._queue = deque()
        self._inflight = 0

    def monitoring_snapshot(self):
        """Observe process-local admission without exposing quota identities or altering it."""
        with self._condition:
            now = self.clock()
            waits = [scope.cooldown - now for scope in self._scopes.values() if scope.cooldown > now]
            return {"active": self._inflight, "queued": len(self._queue),
                    "cooldown_scopes": len(waits), "next_cooldown_expiry": _eligible_at(min(waits)) if waits else None}

    def _scope(self, key):
        if key not in self._scopes:
            if len(self._scopes) >= self.max_scopes:
                now = self.clock()
                for old, scope in self._scopes.items():
                    scope.ledger.expire(now)
                    if (not scope.active and scope.cooldown <= now and not scope.ledger.minute
                            and not scope.ledger.days
                            and all(b[1] <= now for b in scope.budgets.values())
                            and not any(t[1] == old or (t[1], t[2]) == old or (
                                len(t) > 3 and any(k == old for k, _ in t[3])) for t in self._queue)):
                        del self._scopes[old]
                        break
                else:
                    raise ProviderConfigurationError("Provider scope capacity reached")
            self._scopes[key] = _Scope()
        return self._scopes[key]

    def _upstream_delay(self, scope, reserve, now):
        delay = max(0.0, scope.cooldown - now)
        for unit, (remaining, reset) in list(scope.budgets.items()):
            if reset <= now:
                del scope.budgets[unit]
            elif remaining <= 0 or remaining < (1 if unit == "requests" else reserve):
                delay = max(delay, reset - now)
        return delay

    def _candidate(self, ticket, now):
        _, key, model, policies, reserve, uncached, strategy = ticket
        reserved_ratio = _ticket_reserved_ratio(strategy)
        upstream = [self._scope(key), self._scope((key, model))]
        delay = max(self._upstream_delay(scope, reserve, now) for scope in upstream)
        room = True
        oversized = None
        reason = "cooldown" if delay else "queue"
        for quota_key, policy in policies:
            scope = self._scope(quota_key)
            if policy is not None:
                local_delay, dimension, limit, estimated = scope.ledger.delay(
                    now, policy, reserve, uncached, reserved_ratio=reserved_ratio,
                )
                if local_delay > delay:
                    delay, reason = local_delay, "local_quota"
                if dimension:
                    oversized = (dimension, limit, estimated)
                room &= scope.active < policy.concurrency
            else:
                room &= scope.active < self.concurrency
        return delay, room, reason, oversized

    @contextmanager
    def admission(self, key, model, *, reserve=0, uncached=None, max_wait=None, attempt_fields=None, strategy=None):
        context = _traffic_context.get()
        attempt_fields = attempt_fields or {}
        policy = context.get("policy")
        quotas = context.get("quota_layers") or ((key, policy),)
        ticket = (uuid4().hex, key, model, quotas, reserve, reserve if uncached is None else uncached, strategy)
        started = self.clock()
        bound = self.max_wait if max_wait is None else max_wait
        waiting = None
        acquired = []
        dispatched = False
        reservations = []
        _check()
        with self._condition:
            if len(self._queue) >= min(self.max_queue, policy.queue_capacity if policy else self.max_queue):
                raise _terminal(ProviderConfigurationError("Provider queue is full"), model, "queue_full")
            self._queue.append(ticket)
        try:
            _emit("request.queued", model=model, queue_depth=len(self._queue))
            while True:
                _check()
                with self._condition:
                    now = self.clock()
                    delay, room, reason, oversized = self._candidate(ticket, now)
                    if oversized:
                        dimension, limit, estimated = oversized
                        error = ProviderConfigurationError("Request estimate exceeds configured quota")
                        error.failure = ProviderFailure("quota_reservation", reason_code="estimate_exceeds_limit")
                        raise _terminal(error, model, "estimate_exceeds_limit", dimension=dimension,
                                        configured_limit=limit, estimated_tokens=estimated)
                    earlier = False
                    ticket_final = _is_finalization(strategy)
                    for prior in self._queue:
                        if prior == ticket:
                            break
                        if len(prior) >= 6 and ({k for k, _ in prior[3]} & {k for k, _ in quotas}):
                            prior_strategy = prior[6] if len(prior) > 6 else None
                            if ticket_final and not _is_finalization(prior_strategy):
                                continue
                            ahead, has_room, _, impossible = self._candidate(prior, now)
                            if not ahead and has_room and not impossible:
                                earlier = True
                                break
                    elapsed = now - started
                    remaining = _remaining()
                    if not delay and not earlier and room and (remaining is None or remaining > 0):
                        _check()
                        self._queue.remove(ticket)
                        for quota_key, quota_policy in quotas:
                            scope = self._scope(quota_key)
                            scope.active += 1
                            acquired.append(scope)
                            if quota_policy:
                                reservations.append(scope.ledger.record(
                                    now, quota_policy, context.get("traffic_request_id"), reserve, ticket[5]))
                        for scope in (self._scope(key), self._scope((key, model))):
                            for unit, (balance, reset) in list(scope.budgets.items()):
                                scope.budgets[unit] = (max(0, balance - (1 if unit == "requests" else reserve)), reset)
                        self._inflight += 1
                        dispatched = True
                        break
                    stop = ("deadline" if remaining is not None and (remaining <= 0 or delay >= remaining)
                            else "queue_budget" if elapsed >= bound or delay > bound - elapsed else None)
                    if stop:
                        _emit("wait.deferred", model=model, wait_seconds=round(delay, 3), stop_reason=stop)
                        base, specific = self._scope(key), self._scope((key, model))
                        scope = max((base, specific), key=lambda item: item.cooldown)
                        if not delay:
                            error = ProviderTimeoutError("Provider queue wait budget exceeded")
                        elif scope.cooldown > now and scope.failure and scope.failure.category not in {"rate_limit", "quota_exhausted"}:
                            error = ProviderUnavailableError("Provider retry waiting")
                            error.failure = scope.failure
                        else:
                            signal = replace(scope.signal, retry_after=delay) if scope.cooldown > now and scope.signal else RateLimitSignal(retry_after=delay)
                            error = ProviderRateLimitError("Provider traffic waiting", retry_after=delay,
                                failure_scope=signal.scope, quota_exhausted=signal.quota_exhausted, signal=signal)
                        raise _terminal(error, model, stop, next_eligible_at=_eligible_at(delay), **attempt_fields)
                if waiting != reason:
                    waiting = reason
                    _emit("wait.started", model=model, reason=reason, wait_seconds=round(delay, 3),
                          next_eligible_at=_eligible_at(delay), **attempt_fields)
                    if reason == "cooldown" and delay > 0:
                        wait_secs = round(delay, 1)
                        _emit(
                            "waiting_for_provider",
                            model=model,
                            reason="rate_limit",
                            wait_seconds=wait_secs,
                            retry_after=wait_secs,
                            next_eligible_at=_eligible_at(delay),
                            message=f"Provider cooldown active on {model}; waiting {max(1, int(round(delay)))}s before retrying.",
                            **attempt_fields,
                        )
                with self._condition:
                    self._condition.wait(min(.2, max(.01, bound - (self.clock() - started))))
            if waiting is not None:
                _emit("wait.resumed", model=model, wait_seconds=round(self.clock() - started, 3))
            with traffic_context(reservations=reservations):
                yield self.clock() - started
        finally:
            with self._condition:
                if ticket in self._queue:
                    self._queue.remove(ticket)
                if dispatched:
                    self._inflight -= 1
                for scope in acquired:
                    scope.active -= 1
                self._condition.notify_all()

    def cooldown(self, key, model, signal, attempt=0, failure=None):
        delay = signal.retry_after
        if delay is None:
            policy = _traffic_context.get().get("policy")
            initial, maximum, jitter = ((policy.backoff, policy.max_backoff, policy.jitter_seconds)
                                         if policy else (2, 30, .5))
            delay = min(maximum, initial * 2 ** attempt + self.jitter(0, jitter))
        model_scoped_capacity = (
            failure is not None and failure.category == "capacity" and signal.scope != "provider"
        )
        scope_key = (key, model) if (signal.scope == "model" or model_scoped_capacity) else key
        with self._condition:
            scope = self._scope(scope_key)
            now = self.clock()
            if now + delay >= scope.cooldown:
                scope.cooldown, scope.signal, scope.failure = now + delay, signal, failure
            self._condition.notify_all()
            return max(0.0, scope.cooldown - now)

    @contextmanager
    def record_failure_before_release(self, key, model, attempt):
        # Publish cooldown while this request still holds its admission slot.
        # Otherwise a waking peer can dispatch against the old quota state.
        try:
            yield
        except ProviderError as error:
            if not getattr(error, "traffic_governed", False):
                failure = failure_from_exception(error)
                if failure.rate_limit or failure.retryable:
                    error.traffic_cooldown = self.cooldown(
                        key, model, failure.rate_limit or RateLimitSignal(), attempt - 1, failure)
            raise

    def _observed_policy(self, scope, policy):
        percent = _traffic_context.get()["headroom"]
        return {name: min(getattr(policy, name) or value, max(1, value * percent // 100))
                for name, value in scope.observed_limits.items()}

    def observed_token_limit(self, key, model):
        return self.observed_policy(key, model, TrafficPolicy()).get("tpm", 0)

    def observed_policy(self, key, model, policy):
        if not _traffic_context.get().get("headroom"):
            return {}
        with self._condition:
            scope = self._scopes.get((key, model))
            return self._observed_policy(scope, policy) if scope else {}

    def observe(self, key, model, response, reserved=0):
        headers = safe_headers(response.metadata.get("traffic_headers", {}))
        usage = response.usage
        reported_total = getattr(usage, "total_tokens", None)
        reported_input = getattr(usage, "input_tokens", None)
        reported_output = getattr(usage, "output_tokens", None)
        cached = getattr(usage, "cached_input_tokens", None)
        reasoning = getattr(usage, "reasoning_tokens", None)
        valid = lambda n: type(n) is int and n >= 0
        total = reported_total if valid(reported_total) else (
            reported_input + reported_output if valid(reported_input) and valid(reported_output) else None)
        uncached = total - cached if total is not None and valid(cached) and valid(reported_input) and cached <= min(total, reported_input) else None
        with self._condition:
            scope = self._scope(key)
            now = self.clock()
            # Studio enables only official endpoint contracts with known units.
            if _traffic_context.get().get("headroom"):
                learned = self._scope((key, model)).observed_limits
                provider = _traffic_context.get().get("provider")
                request_window = ("rpd", 10000000) if provider == "groq" else ("rpm", 6000)
                fields = [("requests", *request_window), ("tokens", "tpm", 10000000)]
                if provider == "openai":
                    fields.append(("project-tokens", "tpm", 10000000))
                for unit, name, maximum in fields:
                    raw = headers.get("x-ratelimit-limit-" + unit, "")
                    if raw.isascii() and raw.isdecimal() and len(raw) <= 8 and 0 < (limit := int(raw)) <= maximum:
                        learned[name] = min(learned.get(name, limit), limit)
            for unit in ("requests", "tokens"):
                remaining = headers.get("x-ratelimit-remaining-" + unit)
                reset = seconds(headers.get("x-ratelimit-reset-" + unit))
                try:
                    value = float(remaining)
                except (TypeError, ValueError):
                    continue
                if reset is not None and math.isfinite(value) and value >= 0:
                    prior = scope.budgets.get(unit)
                    scope.budgets[unit] = (min(value, prior[0]), max(now + reset, prior[1])) if prior and prior[1] > now else (value, now + reset)
            for item in _traffic_context.get().get("reservations", ()):
                TrafficLedger.reconcile(item, total, uncached)
            if total is not None and "tokens" in scope.budgets and "x-ratelimit-remaining-tokens" not in headers:
                remaining, reset = scope.budgets["tokens"]
                scope.budgets["tokens"] = (max(0, remaining + reserved - total), reset)
            self._condition.notify_all()
        _emit("usage.reconciled", model=model, total_tokens=total, reported_usage=total is not None,
              estimated_total_tokens=reserved, cached_input_tokens=cached if valid(cached) else None,
              observed_input_tokens=reported_input if valid(reported_input) else None,
              observed_output_tokens=reported_output if valid(reported_output) else None,
              observed_uncached_tokens=uncached, reasoning_tokens=reasoning if valid(reasoning) else None)


shared_governor = ProviderRequestGovernor(concurrency=2)


class GovernedProvider(BaseProvider):
    """Retry only the affected request. Never replay a stream after a chunk."""

    traffic_managed = True

    def __init__(self, delegate, *, key=None, governor=None, policy=None, quota_layers=(), policy_source=None,
                 transport_limit=None, token_budget=None, headroom=None, exact_model=False):
        super().__init__(delegate.config)
        self.delegate = delegate
        self.policy = policy
        self.scope_key = key or sha256((delegate.provider_type + ":" + delegate.name).encode()).hexdigest()
        self.governor = governor or shared_governor
        self.quota_layers = quota_layers
        self.policy_source = policy_source or {}
        self.transport_limit = transport_limit
        self.token_budget = token_budget
        self.headroom = headroom
        self.exact_model = exact_model

    @property
    def provider_type(self):
        return self.delegate.provider_type

    @property
    def capabilities(self):
        return self.delegate.capabilities

    def list_models(self, **kwargs):
        return self.delegate.list_models(**kwargs)

    def validate_connection(self, **kwargs):
        return self.delegate.validate_connection(**kwargs)

    def _estimate(self, request):
        reserve = request.metadata.get("estimated_total_tokens")
        if type(reserve) is int and reserve > 0:
            return request, reserve
        choices = [policy for _, policy in self.quota_layers] if self.quota_layers else [self.policy]
        output = request.max_tokens or self.config.max_tokens
        if any(p and (p.tpm or p.tph or p.tpd or p.uncached_tpm or p.uncached_tpd) for p in choices):
            if output is None:
                output = 4096
                request = replace(request, max_tokens=output)
            prompt_bytes = len(json.dumps([request.prompt, request.system_prompt, request.context, request.tools,
                                           request.tool_history, request.response_format],
                                          default=str, ensure_ascii=False).encode())
            return request, prompt_bytes + output
        return request, output or 0

    def plan_generation(self, request):
        model = request.model or self.config.model
        if self.exact_model and model != self.config.model:
            raise ProviderConfigurationError("Request model must match the authorized provider binding")
        choices = [policy for _, policy in self.quota_layers] if self.quota_layers else [self.policy]
        caps = [value for p in choices if p for value in (p.tpm, p.tph, p.tpd, p.uncached_tpm, p.uncached_tpd) if value]
        with traffic_context(headroom=self.headroom):
            if learned := self.governor.observed_token_limit(self.scope_key, model):
                caps.append(learned)
        operation = request.metadata.get("strategy") or request.metadata.get("purpose") or _traffic_context.get().get("strategy")
        policy = self.token_budget
        if model != self.config.model:
            policy = replace(policy, context=None, completion=None, input_limit=None, model_context_source=None)
        return plan(request, policy, min(caps, default=0), operation)

    def _prior_attempts(self, operation_key, model):
        from agenttree.core.operation_journal import current_journal
        journal = current_journal()
        if journal is None or operation_key is None:
            return 0, 0.0
        record = journal.store.get_operation(journal.execution_id, operation_key)
        if record is None or record.attempt <= 1:
            return 0, 0.0
        cursor = dispatched = 0
        waited = 0.0
        pending_wait = eligible_at = None
        scope = "unknown"
        while page := journal.store.read_events(journal.execution_id, after=cursor, limit=500):
            for row in page:
                event = row.event
                data = event.metadata
                if data.get("operation_key") != operation_key:
                    continue
                if event.event_type == "provider.request.dispatched":
                    dispatched += 1
                    pending_wait = None
                elif event.event_type == "provider.wait.started" and pending_wait is None:
                    pending_wait = event.timestamp
                elif event.event_type == "provider.wait.resumed":
                    waited += data.get("wait_seconds", 0)
                    pending_wait = None
                if event.event_type in {"provider.retry.scheduled", "provider.rate_limited"}:
                    moment = data.get("next_eligible_at")
                    if isinstance(moment, str) and (eligible_at is None or moment > eligible_at):
                        eligible_at = moment
                        scope = (data.get("rate_limit") or {}).get("scope", "unknown")
            cursor = page[-1].sequence
        now = datetime.now(timezone.utc)
        if eligible_at is not None:
            left = (datetime.fromisoformat(eligible_at) - now).total_seconds()
            if left > 0:
                self.governor.cooldown(self.scope_key, model, RateLimitSignal(scope=scope, retry_after=left))
        if pending_wait is not None:
            # Preserve elapsed waiting, including downtime spent in a pending wait.
            waited += max(0.0, (now - pending_wait).total_seconds())
        return dispatched, waited

    def _dispatch(self, request, streaming):
        from agenttree.core.operation_journal import _active_operation_key
        model = request.model or self.config.model
        qualifying = _traffic_context.get().get("workload") == "qualification" or request.metadata.get("purpose") == "studio_model_qualification"
        wait = self.policy.queue_seconds if self.policy else (5.0 if qualifying else self.governor.max_wait)
        retries = self.policy.retries if self.policy else self.governor.retries
        layers = self.quota_layers or ((self.scope_key, self.policy),)
        if self.headroom and all(key != (self.scope_key, model) for key, _ in layers):
            upstream_policy = TrafficPolicy(concurrency=32)
            with traffic_context(headroom=self.headroom):
                learned = self.governor.observed_policy(self.scope_key, model, upstream_policy)
            layers = (*layers, ((self.scope_key, model), replace(upstream_policy, **learned)))
        with traffic_context(policy=self.policy, quota_layers=layers, provider=self.provider_type, headroom=self.headroom,
                             traffic_request_id=uuid4().hex, operation_key=_active_operation_key.get(),
                             policy_source=self.policy_source, queue_seconds=wait, retry_limit=retries):
            _check()
            if self.token_budget:
                try:
                    request, budget = self.plan_generation(request)
                except TokenBudgetError as error:
                    _emit("token_budget.rejected", model=model, **error.diagnostic)
                    failure = ProviderConfigurationError("Required evidence exceeds the available context or quota. Select a model with more capacity or adjust the authorized local limits.")
                    failure.failure = ProviderFailure("quota_reservation", reason_code="estimate_exceeds_limit")
                    raise _terminal(failure, model, "token_budget", **error.diagnostic) from None
                reserve = budget["estimated_input_tokens"] + request.max_tokens
                _emit("token_budget.planned", model=model, **budget)
            else:
                request, reserve = self._estimate(request)
            uncached = request.metadata.get("estimated_uncached_tokens")
            uncached = uncached if not self.token_budget and type(uncached) is int and 0 <= uncached <= reserve else reserve
            dispatched, waited_total = self._prior_attempts(_active_operation_key.get(), model)
            if dispatched >= retries + 1:
                error = ProviderRateLimitError("Provider retry budget was consumed before recovery")
                raise _terminal(error, model, "retry_budget", attempt=dispatched, remaining_retries=0)
            for attempt in range(dispatched + 1, retries + 2):
                remaining_retries = retries + 1 - attempt
                fields = dict(attempt=attempt, remaining_retries=remaining_retries, streaming=streaming)
                emitted = False
                try:
                    strategy = request.metadata.get("strategy") or _traffic_context.get().get("operation")
                    with self.governor.admission(self.scope_key, model, reserve=reserve, uncached=uncached,
                                                 max_wait=max(0, wait - waited_total), attempt_fields=fields,
                                                 strategy=strategy) as waited:
                        waited_total += waited
                        _check()
                        remaining = _remaining()
                        bounds = [v for v in (remaining, request.timeout, self.transport_limit) if v is not None]
                        if remaining is not None and remaining <= 0:
                            raise _terminal(ProviderTimeoutError("Provider operation deadline expired"), model, "deadline", **fields)
                        dispatch = request
                        if self.delegate.supports_request_timeout and bounds and min(bounds) != request.timeout:
                            dispatch = replace(request, timeout=min(bounds))
                        recovery = _traffic_context.get().get("structured_recovery")
                        if recovery:
                            operation_budget, run_budget = recovery
                            try:
                                operation_budget.consume(run_budget)
                            except ProviderConfigurationError as error:
                                raise _terminal(error, model, "structured_attempt_budget", **fields)
                        with self.governor.record_failure_before_release(self.scope_key, model, attempt):
                            _emit("request.dispatched", model=model, **fields)
                            if streaming:
                                source = self.delegate.generate_stream(dispatch)
                                try:
                                    for chunk in source:
                                        if chunk.response is not None:
                                            self.governor.observe(self.scope_key, model, chunk.response, reserve)
                                        _check()
                                        emitted = True
                                        yield chunk
                                finally:
                                    if hasattr(source, "close"):
                                        source.close()
                            else:
                                response = self.delegate.generate(dispatch)
                                if isinstance(response, ProviderResponse):
                                    self.governor.observe(self.scope_key, model, response, reserve)
                                _check()
                            _emit("request.completed", model=model, **fields)
                            if not streaming:
                                yield response
                            return
                except ProviderError as error:
                    if getattr(error, "traffic_governed", False):
                        raise
                    failure = failure_from_exception(error)
                    signal = failure.rate_limit
                    remaining = _remaining()
                    if remaining is not None and remaining <= 0 and isinstance(error, ProviderTimeoutError):
                        _emit("request.failed", model=model, **failure.diagnostic(), **fields)
                        raise _terminal(error, model, "deadline", **fields)
                    if not failure.retryable or emitted and signal is None:
                        _emit("request.failed", model=model, **failure.diagnostic(), **fields)
                        raise _terminal(error, model, "permanent_failure", **fields)
                    delay = getattr(error, "traffic_cooldown", None)
                    if delay is None:
                        delay = self.governor.cooldown(
                            self.scope_key, model, signal or RateLimitSignal(), attempt - 1, failure,
                        )
                        error.traffic_cooldown = delay
                    timing = dict(wait_seconds=delay, next_eligible_at=_eligible_at(delay))
                    _emit("rate_limited" if signal else "request.failed", model=model,
                          **failure.diagnostic(), **fields, **timing)
                    stop = ("stream_started" if emitted else "retry_budget" if not remaining_retries
                            else "deadline" if remaining is not None and delay >= remaining
                            else "queue_budget" if delay > wait - waited_total else None)
                    if stop:
                        if isinstance(error, ProviderRateLimitError) and getattr(error, "retry_after", None) is None and delay > 0:
                            error.retry_after = delay
                        raise _terminal(error, model, stop, retry_after_seconds=round(delay, 1) if delay > 0 else None,
                                        **fields, **timing)
                    if signal and delay > 0:
                        wait_secs = round(delay, 1)
                        _emit(
                            "waiting_for_provider",
                            model=model,
                            reason="rate_limit",
                            retry_after=wait_secs,
                            message=f"Rate limit reached on {model}; waiting {max(1, int(round(delay)))}s before retrying.",
                            **failure.diagnostic(),
                            **fields,
                            **timing,
                        )
                    _emit("retry.scheduled", model=model, attempt=attempt + 1,
                          remaining_retries=remaining_retries, **failure.diagnostic(), **timing)

    def generate(self, request):
        with contextmanager(self._dispatch)(request, False) as response:
            return response

    def generate_stream(self, request):
        yield from self._dispatch(request, True)


def governed(provider, *, key=None, policy=None, quota_layers=(), policy_source=None, transport_limit=None,
             token_budget=None, headroom=None, exact_model=False):
    return provider if getattr(provider, "traffic_managed", False) else GovernedProvider(
        provider, key=key, policy=policy, quota_layers=quota_layers, policy_source=policy_source,
        transport_limit=transport_limit, token_budget=token_budget, headroom=headroom, exact_model=exact_model)
