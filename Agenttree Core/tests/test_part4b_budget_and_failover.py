"""Part 4B Offline Regression Tests: Token Budget, Traffic Governance & Failover."""
from __future__ import annotations

import uuid

import pytest

from agenttree.agents import RootAgent, SpecialistAgent
from agenttree.core import model_recovery, structured_output
from agenttree.core.execution import ProviderSpecialistExecutor
from agenttree.core.model_recovery import CallBudget, Candidate, Circuits, RecoveryPolicy, eligible_after
from agenttree.core.root import ProviderRootSynthesizer
from agenttree.core.structured_output import _ProviderDecision, collect_decision_diagnostics
from agenttree.models import ExecutionTrace, Subtask, Task
from agenttree.orchestration.models import ExecutionStatus, FinalResult
from agenttree.providers import (
    BaseProvider,
    ProviderCapabilities,
    ProviderConfig,
    ProviderRegistry,
    ProviderRequest,
    ProviderResponse,
)
from agenttree.providers.exceptions import (
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from agenttree.providers.token_budget import _STAGE_OUTPUT, TokenBudget, plan
from agenttree.providers.traffic import GovernedProvider, ProviderRequestGovernor, TrafficPolicy, governed, traffic_context


class _ScriptedProvider(BaseProvider):
    supports_tools = True

    def __init__(self, name: str, model: str, handler) -> None:
        super().__init__(ProviderConfig(provider_name=name, model=model))
        self._handler = handler
        self.requests: list[ProviderRequest] = []

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(structured_output=True, tool_calling=True)

    def generate(self, request: ProviderRequest) -> ProviderResponse:
        self.requests.append(request)
        return self._handler(request, self.config.model)


# ---------------------------------------------------------------------------
# RC-P4-1: Specialist & ProviderRootSynthesizer Failover + Circuit Breaker
# ---------------------------------------------------------------------------
def test_rc_p4_1_specialist_switches_to_fallback_on_503_and_records_model_switch():
    local_circuits = Circuits()
    saved = model_recovery.circuits
    model_recovery.circuits = local_circuits
    try:
        p_primary_raw = _ScriptedProvider(
            "primary-spec",
            "primary-4b",
            lambda req, m: (_ for _ in ()).throw(ProviderUnavailableError("503 on primary")),
        )
        p_fallback_raw = _ScriptedProvider(
            "fallback-spec",
            "fallback-4b",
            lambda req, m: ProviderResponse("ยอดรวมจริง 250 บาท สูงเกิน 10 บาท", "ollama", m),
        )
        p_primary = governed(p_primary_raw, key=f"spec-p-{uuid.uuid4()}", policy=TrafficPolicy(retries=0))
        p_fallback = governed(p_fallback_raw, key=f"spec-f-{uuid.uuid4()}", policy=TrafficPolicy(retries=0))

        strategies = frozenset({"specialist"})
        p_primary.decision_recovery = {
            "spec-1": RecoveryPolicy(
                primary=Candidate(p_primary, "primary-4b", "conn-ollama", strategies),
                candidates=(Candidate(p_fallback, "fallback-4b", "conn-ollama", strategies),),
                run_budget=CallBudget(10),
                attempts=4,
                switches=2,
                threshold=1,
                cooldown=60,
            )
        }

        registry = ProviderRegistry()
        registry.register(p_primary)
        executor = ProviderSpecialistExecutor(
            provider_registry=registry,
            provider_bindings={"spec-1": p_primary.name},
            model_bindings={"spec-1": "primary-4b"},
        )
        task = Task(id="t-1", objective="Check invoice")
        subtask = Subtask(id="sub-1", parent_task_id="t-1", manager_id="mgr-1", objective="Verify totals")
        specialist = SpecialistAgent(id="spec-1", name="Calc", description="Verify invoice math", capabilities=("math",))

        with collect_decision_diagnostics() as events:
            res1 = executor.execute(task, subtask, specialist)
            # Second call should skip open circuit on primary immediately
            calls_before_2 = len(p_primary_raw.requests)
            res2 = executor.execute(task, subtask, specialist)

        assert res1.success is True
        assert "250" in res1.output
        assert res1.metadata["model"] == "fallback-4b"
        assert res2.success is True
        assert len(p_primary_raw.requests) == calls_before_2 == 1
        assert len(p_fallback_raw.requests) == 2
        switches = [e for e in events if e["event"] == "model_switch"]
        assert len(switches) == 2
        assert switches[0]["strategy"] == "specialist"
        assert switches[0]["original_model"] == "primary-4b"
        assert switches[0]["model"] == "fallback-4b"
        assert switches[0]["selection_reason"] == "qualified_same_connection"
    finally:
        model_recovery.circuits = saved


def test_rc_p4_1_root_synthesizer_switches_to_fallback_on_503_and_records_model_switch():
    local_circuits = Circuits()
    saved = model_recovery.circuits
    model_recovery.circuits = local_circuits
    try:
        p_primary_raw = _ScriptedProvider(
            "primary-root",
            "primary-4b",
            lambda req, m: (_ for _ in ()).throw(ProviderUnavailableError("503 on root_synthesis")),
        )
        p_fallback_raw = _ScriptedProvider(
            "fallback-root",
            "fallback-4b",
            lambda req, m: ProviderResponse("ยอดรวมจริงคือ 250 บาท ยอดที่พิมพ์ 260 บาท สูงเกิน 10 บาท", "ollama", m),
        )
        p_primary = governed(p_primary_raw, key=f"root-p-{uuid.uuid4()}", policy=TrafficPolicy(retries=0))
        p_fallback = governed(p_fallback_raw, key=f"root-f-{uuid.uuid4()}", policy=TrafficPolicy(retries=0))

        strategies = frozenset({"root_planning", "triage", "final_review", "root_synthesis"})
        p_primary.decision_recovery = {
            "root-1": RecoveryPolicy(
                primary=Candidate(p_primary, "primary-4b", "conn-ollama", strategies),
                candidates=(Candidate(p_fallback, "fallback-4b", "conn-ollama", strategies),),
                run_budget=CallBudget(10),
                attempts=4,
                switches=2,
                threshold=2,
                cooldown=60,
            )
        }

        from types import SimpleNamespace
        synthesizer = ProviderRootSynthesizer(p_primary)
        task = Task(id="t-1", objective="ตรวจยอดใบแจ้งหนี้")
        root = RootAgent(id="root-1", name="Root", description="Summarize invoice")
        final_result = SimpleNamespace(
            task_id="t-1",
            status=ExecutionStatus.COMPLETED,
            success=True,
            manager_results=(),
            artifacts=(),
            metadata={},
            trace=ExecutionTrace(task_id="t-1"),
        )

        with collect_decision_diagnostics() as events:
            answer = synthesizer.synthesize(task, root, final_result)

        assert "250" in answer and "10" in answer
        assert len(p_primary_raw.requests) == 1
        assert len(p_fallback_raw.requests) == 1
        switches = [e for e in events if e["event"] == "model_switch"]
        assert len(switches) == 1
        assert switches[0]["strategy"] == "root_synthesis"
        assert switches[0]["model"] == "fallback-4b"
    finally:
        model_recovery.circuits = saved


# ---------------------------------------------------------------------------
# RC-P4-3: Opt-in Cross-Connection Failover (Fail-Closed by Default)
# ---------------------------------------------------------------------------
def test_rc_p4_3_cross_connection_failover_opt_in_and_default_fail_closed():
    primary_cand = Candidate(None, "m-primary", "conn-a", frozenset({"manager_review"}), False)
    cross_cand = Candidate(None, "m-backup", "conn-b", frozenset({"manager_review"}), False)

    # Default remains strictly fail-closed for cross-connection
    assert eligible_after(ProviderUnavailableError("503"), primary_cand, cross_cand) is False
    assert eligible_after(ProviderRateLimitError("429", failure_scope="provider"), primary_cand, cross_cand) is False

    # Opt-in allow_cross_connection=True permits capacity, timeout, and rate_limit across connections
    assert eligible_after(ProviderUnavailableError("503"), primary_cand, cross_cand, allow_cross_connection=True) is True
    assert eligible_after(ProviderTimeoutError("timeout"), primary_cand, cross_cand, allow_cross_connection=True) is True
    assert eligible_after(
        ProviderRateLimitError("429", failure_scope="provider"), primary_cand, cross_cand, allow_cross_connection=True
    ) is True

    # Structured decision emits selection_reason="qualified_cross_connection"
    local_circuits = Circuits()
    saved_mr, saved_so = model_recovery.circuits, structured_output.circuits
    model_recovery.circuits = local_circuits
    structured_output.circuits = local_circuits
    try:
        p1 = governed(
            _ScriptedProvider("p1", "m1", lambda r, m: (_ for _ in ()).throw(ProviderUnavailableError("503"))),
            key=f"cc-p1-{uuid.uuid4()}",
            policy=TrafficPolicy(retries=0),
        )
        p2 = governed(
            _ScriptedProvider("p2", "m2", lambda r, m: ProviderResponse('{"decision":"pass","feedback":"ok"}', "cloud", m)),
            key=f"cc-p2-{uuid.uuid4()}",
            policy=TrafficPolicy(retries=0),
        )
        strat = frozenset({"manager_review"})
        p1.decision_recovery = {
            "mgr-1": RecoveryPolicy(
                primary=Candidate(p1, "m1", "conn-cloud-1", strat),
                candidates=(Candidate(p2, "m2", "conn-cloud-2", strat),),
                run_budget=CallBudget(4),
                allow_cross_connection=True,
            )
        }
        with collect_decision_diagnostics() as events:
            out = _ProviderDecision(p1)._generate("manager_review", "Review", "Check", {"manager": {"id": "mgr-1"}})
        assert out["decision"] == "pass"
        sw = next(e for e in events if e["event"] == "model_switch")
        assert sw["selection_reason"] == "qualified_cross_connection"
        assert sw["connection"] == "conn-cloud-2"
    finally:
        model_recovery.circuits = saved_mr
        structured_output.circuits = saved_so


# ---------------------------------------------------------------------------
# RC-P4-4: Thai Token Estimator (No ~3x UTF-8 Byte Inflation)
# ---------------------------------------------------------------------------
def test_rc_p4_4_thai_text_fits_4096_context_without_false_token_budget_error():
    budget = TokenBudget(context=4096, local_output=2048, context_reserve=64)
    th_text = "ตรวจสอบยอดใบแจ้งหนี้รายการสินค้าคำนวณยอดรวมสุทธิและเปรียบเทียบราคา " * 20  # 1,340 chars (~3,980 UTF-8 bytes)
    req = ProviderRequest(prompt=th_text, metadata={"strategy": "final_review"})
    planned, diag = plan(req, budget, operation="final_review")
    assert len(th_text) >= 1340
    assert diag["input_bytes"] > 3800
    assert diag["estimated_input_tokens"] < 2300
    assert planned.max_tokens >= 1800
    assert diag["estimate_method"] == "char_weighted_with_framing"


# ---------------------------------------------------------------------------
# RC-P4-6: Soft TPM Reserve Protects Final Review / Root Synthesis
# ---------------------------------------------------------------------------
def test_rc_p4_6_soft_tpm_reserve_protects_final_review_from_specialist_starvation():
    now = [1000.0]
    gov = ProviderRequestGovernor(clock=lambda: now[0])
    # TPM=3000 -> soft cap for non-finalization stages (specialist) is 80% = 2400 tokens,
    # preserving 600 tokens (20%) for final_review / root_synthesis!
    raw = _ScriptedProvider(
        "tpm-mock",
        "m-tpm",
        lambda req, m: ProviderResponse("ok", "groq", m),
    )
    provider = GovernedProvider(
        raw,
        key=f"tpm-res-{uuid.uuid4()}",
        governor=gov,
        policy=TrafficPolicy(concurrency=1, tpm=3000, queue_seconds=0.05, retries=0),
        token_budget=TokenBudget(context=8192, local_output=1024),
    )
    # 2 specialist calls consume ~1100 tokens each = ~2200 tokens (under 2400 soft cap)
    provider.generate(ProviderRequest(prompt="specialist work 1", max_tokens=1000, metadata={"strategy": "specialist"}))
    provider.generate(ProviderRequest(prompt="specialist work 2", max_tokens=1000, metadata={"strategy": "specialist"}))

    # A 3rd specialist call needing ~500 tokens would exceed the 2400 soft cap -> deferred
    with pytest.raises(ProviderRateLimitError):
        provider.generate(ProviderRequest(prompt="specialist work 3", max_tokens=450, metadata={"strategy": "specialist"}))

    # Meanwhile final_review / root_synthesis CAN immediately use the reserved 20% headroom!
    final_resp = provider.generate(
        ProviderRequest(prompt="final review check", max_tokens=450, metadata={"strategy": "final_review"})
    )
    assert final_resp.content == "ok"


# ---------------------------------------------------------------------------
# RC-P4-7: Model-Scoped Cooldown for 503 Capacity Failures
# ---------------------------------------------------------------------------
def test_rc_p4_7_503_capacity_cooldown_does_not_delay_healthy_sibling_model():
    now = [500.0]
    gov = ProviderRequestGovernor(clock=lambda: now[0], jitter=lambda a, b: 0.0)
    shared_key = f"shared-conn-{uuid.uuid4()}"

    p_failing = GovernedProvider(
        _ScriptedProvider("fail-a", "model-a", lambda r, m: (_ for _ in ()).throw(ProviderUnavailableError("503"))),
        key=shared_key,
        governor=gov,
        policy=TrafficPolicy(concurrency=2, retries=0, backoff=5, queue_seconds=1.0),
    )
    p_healthy = GovernedProvider(
        _ScriptedProvider("ok-b", "model-b", lambda r, m: ProviderResponse("healthy-b", "ollama", m)),
        key=shared_key,
        governor=gov,
        policy=TrafficPolicy(concurrency=2, retries=0, backoff=5, queue_seconds=0.1),
    )

    with pytest.raises(ProviderUnavailableError):
        p_failing.generate(ProviderRequest("ping"))

    # Model A is in 5s cooldown, but Model B on the SAME connection must dispatch immediately with 0 cooldown wait!
    waits = []
    with traffic_context(observer=lambda k, d: waits.append((k, d)) if "wait." in k else None):
        resp = p_healthy.generate(ProviderRequest("ping"))
    assert resp.content == "healthy-b"
    assert waits == []

    # Advance past model-a's 5s capacity cooldown, then verify provider-scoped 429 STILL cools down the whole connection
    now[0] = 510.0
    p_rl = GovernedProvider(
        _ScriptedProvider(
            "rl-a",
            "model-a",
            lambda r, m: (_ for _ in ()).throw(ProviderRateLimitError("429 account", retry_after=10, failure_scope="provider")),
        ),
        key=shared_key,
        governor=gov,
        policy=TrafficPolicy(concurrency=2, retries=0, queue_seconds=0.1),
    )
    with pytest.raises(ProviderRateLimitError):
        p_rl.generate(ProviderRequest("ping"))
    with pytest.raises(ProviderRateLimitError):
        p_healthy.generate(ProviderRequest("ping"))


# ---------------------------------------------------------------------------
# RC-P4-9: root_synthesis Stage Budget
# ---------------------------------------------------------------------------
def test_rc_p4_9_root_synthesis_is_registered_in_stage_output():
    assert "root_synthesis" in _STAGE_OUTPUT
    assert _STAGE_OUTPUT["root_synthesis"] == 4096
    planned, diag = plan(ProviderRequest("Summarize findings"), TokenBudget(context=16384), operation="root_synthesis")
    assert planned.max_tokens == 4096
    assert diag["operation"] == "root_synthesis"


# ---------------------------------------------------------------------------
# RC-P4-10: Active OperationJournal Records model_switch Without TypeError
# ---------------------------------------------------------------------------
def test_rc_p4_10_specialist_and_root_synthesis_failover_records_event_to_active_operation_journal():
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from agenttree.core.execution_store import ExecutionRecord, ExecutionState, InMemoryExecutionStore
    from agenttree.core.operation_journal import OperationJournal, _active_operation_journal

    local_circuits = Circuits()
    saved = model_recovery.circuits
    model_recovery.circuits = local_circuits
    try:
        store = InMemoryExecutionStore()
        now = datetime.now(timezone.utc)
        exec_id = "rc-p4-10-run"
        store.create(ExecutionRecord(exec_id, ExecutionState.RUNNING, "a" * 64, "{}", now, now))
        journal = OperationJournal(store, exec_id)
        journal.start_phase("execution")
        token = _active_operation_journal.set(journal)
        try:
            p_primary = governed(
                _ScriptedProvider("p-fail", "primary-4b", lambda r, m: (_ for _ in ()).throw(ProviderUnavailableError("503"))),
                key=f"j-p-{uuid.uuid4()}",
                policy=TrafficPolicy(retries=0),
            )
            p_fallback = governed(
                _ScriptedProvider("p-ok", "fallback-4b", lambda r, m: ProviderResponse("ยอดรวมจริง 250 บาท สูงเกิน 10 บาท", "ollama", m)),
                key=f"j-f-{uuid.uuid4()}",
                policy=TrafficPolicy(retries=0),
            )
            strategies = frozenset({"specialist", "root_synthesis"})
            p_primary.decision_recovery = {
                "spec-j": RecoveryPolicy(
                    primary=Candidate(p_primary, "primary-4b", "conn-j", strategies),
                    candidates=(Candidate(p_fallback, "fallback-4b", "conn-j", strategies),),
                    run_budget=CallBudget(10),
                    threshold=1,
                ),
                "root-j": RecoveryPolicy(
                    primary=Candidate(p_primary, "primary-4b", "conn-j", strategies),
                    candidates=(Candidate(p_fallback, "fallback-4b", "conn-j", strategies),),
                    run_budget=CallBudget(10),
                    threshold=1,
                ),
            }

            registry = ProviderRegistry()
            registry.register(p_primary)
            executor = ProviderSpecialistExecutor(
                provider_registry=registry,
                provider_bindings={"spec-j": p_primary.name},
                model_bindings={"spec-j": "primary-4b"},
            )
            task = Task(id="t-j", objective="ตรวจยอดใบแจ้งหนี้")
            subtask = Subtask(id="sub-j", parent_task_id="t-j", manager_id="mgr-j", objective="คำนวณยอด")
            spec = SpecialistAgent(id="spec-j", name="Calc", description="Calc", capabilities=("math",))
            res = executor.execute(task, subtask, spec)
            assert res.success is True
            assert "250" in res.output

            synth = ProviderRootSynthesizer(p_primary)
            root = RootAgent(id="root-j", name="Root", description="Root")
            final_result = SimpleNamespace(
                task_id="t-j",
                status=ExecutionStatus.COMPLETED,
                success=True,
                manager_results=(),
                artifacts=(),
                metadata={},
                trace=ExecutionTrace(task_id="t-j"),
            )
            answer = synth.synthesize(task, root, final_result)
            assert "250" in answer

            stored_events = store.read_events(exec_id, after=0, limit=100)
            switch_events = [e.event for e in stored_events if e.event.event_type == "structured_decision.model_switch"]
            assert len(switch_events) == 2
            assert {e.metadata["strategy"] for e in switch_events} == {"specialist", "root_synthesis"}
            assert {e.actor_id for e in switch_events} == {"spec-j", "root-j"}
            assert all(e.metadata["model"] == "fallback-4b" for e in switch_events)
        finally:
            _active_operation_journal.reset(token)
    finally:
        model_recovery.circuits = saved
