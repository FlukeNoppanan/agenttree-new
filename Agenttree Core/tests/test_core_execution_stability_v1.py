"""Regression tests for Core Execution Stability Bugs (Phase 1):
1. final_review soft-fail revision + best-effort delivery with warning metadata (vs hard fail-closed)
2. GovernedProvider admission ProviderTimeoutError without AttributeError + Ollama null-safe parsing
3. TrafficPolicy default queue_seconds=90, waiting_for_provider event emission, and retry_after reporting
4. ProviderTaskDecomposer empty_subtasks rejection + OrchestrationEngine fuzzy fallback on reviewed_delivery_route
"""

import json
from types import SimpleNamespace
import pytest

from agenttree import AgentTree, AgentTreeConfig, ManagerAgent, RootAgent, SpecialistAgent, Task
from agenttree.core import (
    BaseSpecialistExecutor,
    BaseTaskDecomposer,
    BaseTaskTriage,
    ProviderFinalReviewer,
    ProviderRootSynthesizer,
    ProviderTaskDecomposer,
    ProviderTaskTriage,
    StaticManagerReviewer,
    StaticTaskDecomposer,
)
from agenttree.core.manager_output import ProviderManagerSynthesizer
from agenttree.exceptions import DecisionOutputError
from agenttree.models import AgentResult, ExecutionMode, Subtask, TriageResult
from agenttree.orchestration.engine import OrchestrationEngine
from agenttree.orchestration.models import DelegationStatus, FinalStatus, OrchestrationStatus
from agenttree.providers import BaseProvider, ProviderConfig, ProviderRequest, ProviderResponse
from agenttree.providers.exceptions import ProviderRateLimitError, ProviderTimeoutError
from agenttree.providers.ollama import OllamaProvider
from agenttree.providers.traffic import (
    GovernedProvider,
    ProviderRequestGovernor,
    TrafficPolicy,
    traffic_context,
)
from agenttree.registry import CapabilityRegistry


# ---------------------------------------------------------------------------
# Bug 1: final_review soft-fail revision & best-effort delivery with warnings
# ---------------------------------------------------------------------------

class _SoftFailDeliveryProvider(BaseProvider):
    def __init__(self, *, mode: str):
        super().__init__(ProviderConfig("soft-fail-fixture", model="fixture"))
        self.mode = mode  # "soft_fail_then_pass" | "soft_fail_always" | "hard_fail"
        self.review_calls = 0
        self.root_calls = 0

    def generate(self, request):
        strategy = request.metadata["strategy"]
        if strategy == "triage":
            payload = {
                "objective": "Summarize sales analysis",
                "required_capabilities": ["analysis"],
                "required_manager_ids": ["mgr-1"],
            }
        elif strategy == "manager_synthesis":
            payload = {
                "kind": "deliverable",
                "content": "Sales grew 14% YoY led by retail electronics.",
                "missing_requirements": [],
            }
        elif strategy == "root_synthesis":
            self.root_calls += 1
            base = "Executive summary: sales grew 14% YoY across retail electronics."
            if request.context.get("revision_feedback"):
                base += " Revised with additional clarity and KPI breakdown."
            return ProviderResponse(content=base, provider=self.name, model=self.config.model)
        elif strategy == "final_review":
            self.review_calls += 1
            if self.mode == "hard_fail":
                payload = {
                    "decision": "fail",
                    "feedback": "Unsafe deliverable; must not be published.",
                    "metadata": {"deliverable_usable": False},
                }
            elif self.mode == "unrecoverable_scope_mismatch":
                payload = {
                    "decision": "fail",
                    "feedback": "Specialized team instructions did not match the user's general checklist request.",
                    "metadata": {"revision_scope": "unrecoverable"},
                }
            elif self.mode == "soft_fail_then_pass":
                if self.review_calls == 1:
                    payload = {
                        "decision": "fail",
                        "feedback": "Add KPI breakdown for clarity.",
                    }
                else:
                    payload = {"decision": "pass", "feedback": "Complete and clear."}
            else:  # soft_fail_always
                payload = {
                    "decision": "fail",
                    "feedback": "Minor formatting preference not met.",
                }
        else:
            raise AssertionError(f"Unexpected strategy {strategy}")
        return ProviderResponse(content=json.dumps(payload), provider=self.name, model=self.config.model)


class _SimpleDecomposer(BaseTaskDecomposer):
    def decompose(self, task, manager, triage):
        return (Subtask(task.id, manager.id, "Analyze sales trends", id="st-1", required_capabilities=("analysis",)),)


class _SimpleExecutor(BaseSpecialistExecutor):
    def execute(self, task, subtask, specialist):
        return AgentResult(specialist.id, True, "Sales grew 14% YoY in retail electronics.")


def _build_tree(mode: str, max_final_revisions: int = 1):
    provider = _SoftFailDeliveryProvider(mode=mode)
    manager = ManagerAgent(
        id="mgr-1",
        name="Analytics Manager",
        capabilities=("analysis",),
    )
    specialist = SpecialistAgent(id="spec-1", name="Analyst", capabilities=("analysis",))
    runtime = AgentTree(
        root_agent=RootAgent(id="root", name="Root", capabilities=("orchestration",)),
        triage=ProviderTaskTriage(provider),
        decomposer=_SimpleDecomposer(),
        executor=_SimpleExecutor(),
        manager_reviewer=StaticManagerReviewer(),
        manager_synthesizer=ProviderManagerSynthesizer(provider),
        root_synthesizer=ProviderRootSynthesizer(provider),
        final_reviewer=ProviderFinalReviewer(provider),
        config=AgentTreeConfig(max_final_revisions=max_final_revisions),
    )
    runtime.register_manager(manager)
    runtime.register_specialist(manager, specialist)
    return runtime, provider


def test_final_review_soft_fail_triggers_revision_and_passes():
    runtime, provider = _build_tree("soft_fail_then_pass", max_final_revisions=1)
    result = runtime.run(Task(objective="Summarize sales analysis", execution_mode=ExecutionMode.DEEP))
    assert result.success is True
    assert result.status is FinalStatus.COMPLETED
    assert provider.review_calls == 2
    assert provider.root_calls == 2
    assert "KPI breakdown" in (result.final_output or "")
    assert "delivery_warning" not in result.metadata


def test_final_review_soft_fail_after_revision_delivers_best_result_with_warning():
    runtime, provider = _build_tree("soft_fail_always", max_final_revisions=1)
    result = runtime.run(Task(objective="Summarize sales analysis", execution_mode=ExecutionMode.DEEP))
    assert result.success is True
    assert result.status is FinalStatus.COMPLETED
    assert provider.review_calls == 2
    assert provider.root_calls == 2
    assert "Executive summary" in (result.final_output or "")
    assert result.metadata.get("review_status") == "delivered_with_warnings"
    warning = result.metadata.get("delivery_warning")
    assert isinstance(warning, dict)
    assert warning["message"]
    assert "Minor formatting preference" in warning["review_feedback"]
    assert warning["revision_count"] == 1


def test_final_review_hard_fail_remains_fail_closed():
    runtime, provider = _build_tree("hard_fail", max_final_revisions=1)
    result = runtime.run(Task(objective="Summarize sales analysis", execution_mode=ExecutionMode.DEEP))
    assert result.success is False
    assert result.status is FinalStatus.FAILED
    assert provider.review_calls == 1
    assert provider.root_calls == 1
    assert result.error["type"] == "NoUsableResult"
    assert "Unsafe deliverable" in result.error.get("review_feedback", "")


def test_final_review_unrecoverable_scope_mismatch_without_unsafe_flag_revises_and_delivers_with_warnings():
    runtime, provider = _build_tree("unrecoverable_scope_mismatch", max_final_revisions=1)
    result = runtime.run(Task(objective="Write a 5-bullet REST API release checklist", execution_mode=ExecutionMode.DEEP))
    assert result.success is True
    assert result.status is FinalStatus.COMPLETED
    assert provider.review_calls == 2
    assert provider.root_calls == 2
    assert result.final_output
    assert result.metadata.get("review_status") == "delivered_with_warnings"
    warning = result.metadata.get("delivery_warning")
    assert isinstance(warning, dict)
    assert "Specialized team instructions" in warning["review_feedback"]
    assert warning["revision_count"] == 1


# ---------------------------------------------------------------------------
# Bug 2: GovernedProvider admission ProviderTimeoutError & Ollama null-safety
# ---------------------------------------------------------------------------

class _StubProvider(BaseProvider):
    def __init__(self, action=None):
        super().__init__(ProviderConfig("stub", model="m"))
        self.action = action
        self.calls = 0

    def generate(self, request):
        self.calls += 1
        if self.action is not None:
            return self.action(request, self.calls)
        return ProviderResponse(content="OK", provider=self.name, model=self.config.model)


def test_governed_provider_admission_timeout_never_raises_attribute_error():
    """Reproduces Run a312cea9: phase deadline ProviderTimeoutError inside admission()
    must propagate cleanly as ProviderTimeoutError (no AttributeError on traffic_cooldown)."""
    governor = ProviderRequestGovernor(max_wait=5.0)
    provider = GovernedProvider(_StubProvider(), key="ollama-local", governor=governor)

    def _exhausted_phase_check():
        raise ProviderTimeoutError("Execution phase allowance exhausted")

    with traffic_context(check=_exhausted_phase_check, remaining=lambda: 0.0):
        with pytest.raises(ProviderTimeoutError, match="allowance exhausted"):
            provider.generate(ProviderRequest("Analyze report"))


def test_ollama_provider_null_safe_on_empty_message_and_tool_calls():
    from agenttree.providers.exceptions import MalformedProviderResponseError

    fake_client = SimpleNamespace(
        generate=lambda **kwargs: {"response": None, "done_reason": "stop", "prompt_eval_count": None, "eval_count": None},
        chat=lambda **kwargs: {"message": None, "done_reason": "stop", "prompt_eval_count": None, "eval_count": None},
    )
    provider = OllamaProvider(ProviderConfig("ollama", model="qwen3-fast-32k:latest"), client=fake_client)
    # Null response content raises structured MalformedProviderResponseError, never AttributeError
    with pytest.raises(MalformedProviderResponseError):
        provider.generate(ProviderRequest("Hello"))

    # Null message in chat-with-tools raises MalformedProviderResponseError, never AttributeError
    with pytest.raises(MalformedProviderResponseError):
        provider._chat_with_tools(ProviderRequest("Hello"), "qwen3-fast-32k:latest", "Hello", {}, None)

    # Malformed None/empty items in tool_calls are skipped cleanly alongside valid tool calls
    fake_tool_client = SimpleNamespace(
        chat=lambda **kwargs: {
            "message": {
                "content": None,
                "tool_calls": [
                    None,
                    {"function": None},
                    {"id": "tc-1", "function": {"name": "calculator", "arguments": {"expr": "2+2"}}},
                ],
            },
            "prompt_eval_count": None,
            "eval_count": None,
        }
    )
    provider._client = fake_tool_client
    resp_tools = provider._chat_with_tools(ProviderRequest("Hello"), "qwen3-fast-32k:latest", "Hello", {}, None)
    assert len(resp_tools.tool_calls) == 1
    assert resp_tools.tool_calls[0]["function"]["name"] == "calculator"


# ---------------------------------------------------------------------------
# Bug 3: TrafficPolicy queue_seconds=90, waiting_for_provider event, retry_after
# ---------------------------------------------------------------------------

def test_traffic_policy_default_queue_seconds_is_90_and_waits_for_rate_limit():
    assert TrafficPolicy().queue_seconds == 90

    now = [0.0]

    def fake_clock():
        return now[0]

    governor = ProviderRequestGovernor(clock=fake_clock, jitter=lambda a, b: 0.0)
    # Advance virtual clock immediately when wait() is called so test finishes instantly
    orig_wait = governor._condition.wait

    def fast_wait(timeout=None):
        now[0] += float(timeout or 0.1)
        return False

    governor._condition.wait = fast_wait  # type: ignore[method-assign]

    def fail_once_then_ok(req, call_num):
        if call_num == 1:
            raise ProviderRateLimitError("429 requests_per_minute", retry_after=54.0, failure_scope="model")
        return ProviderResponse(content="Recovered after cooldown", provider="cerebras", model="gpt-oss-120b")

    events = []
    governed = GovernedProvider(
        _StubProvider(fail_once_then_ok),
        key="cerebras-scope",
        governor=governor,
        policy=TrafficPolicy(),  # default queue_seconds=90 > 54s
    )
    with traffic_context(observer=lambda ev, data: events.append((ev, data))):
        resp = governed.generate(ProviderRequest("Analyze data", model="gpt-oss-120b"))

    assert resp.content == "Recovered after cooldown"
    assert governed.delegate.calls == 2
    waiting_events = [data for name, data in events if name == "waiting_for_provider"]
    assert waiting_events, "Expected waiting_for_provider event during rate-limit cooldown"
    assert waiting_events[0]["wait_seconds"] == pytest.approx(54.0, abs=0.5)
    assert "54" in waiting_events[0]["message"]


def test_rate_limit_exceeding_queue_budget_reports_retry_after_seconds():
    governor = ProviderRequestGovernor(jitter=lambda a, b: 0.0)

    def always_rate_limit(req, call_num):
        raise ProviderRateLimitError("429 too many requests", retry_after=120.0, failure_scope="model")

    governed = GovernedProvider(
        _StubProvider(always_rate_limit),
        key="cerebras-scope",
        governor=governor,
        policy=TrafficPolicy(queue_seconds=90),
    )
    with pytest.raises(ProviderRateLimitError) as exc_info:
        governed.generate(ProviderRequest("Analyze data", model="gpt-oss-120b"))
    err = exc_info.value
    assert err.retry_after == pytest.approx(120.0, abs=1.0)
    assert err.traffic_diagnostic["stop_reason"] == "queue_budget"
    assert err.traffic_diagnostic["retry_after_seconds"] == pytest.approx(120.0, abs=1.0)


# ---------------------------------------------------------------------------
# Bug 4b: Empty subtasks rejection & fuzzy manager/specialist fallback
# ---------------------------------------------------------------------------

class _FixedTriage(BaseTaskTriage):
    def __init__(self, required_capabilities: tuple[str, ...]):
        self._caps = required_capabilities

    def triage(self, task):
        return TriageResult(
            task_id=task.id,
            objective=task.objective,
            required_capabilities=self._caps,
        )


def test_provider_decomposer_rejects_empty_subtasks_on_scoped_delivery():
    class _EmptySubtasksProvider(BaseProvider):
        def __init__(self):
            super().__init__(ProviderConfig("empty-decomp", model="m"))

        def generate(self, request):
            return ProviderResponse(content='{"subtasks": []}', provider="empty-decomp", model="m")

    decomposer = ProviderTaskDecomposer(_EmptySubtasksProvider())
    manager = ManagerAgent(
        id="mgr-1",
        name="Ops Manager",
        capabilities=("operations",),
    )
    spec = SpecialistAgent(id="spec-1", name="Ops Specialist", capabilities=("operations",))
    manager.register_specialist(spec)
    task = Task(objective="Audit system readiness", metadata={"reviewed_delivery_route": True})
    triage = _FixedTriage(("operations",)).triage(task)
    candidates = [{"id": spec.id, "name": spec.name, "description": spec.description, "capabilities": spec.capabilities}]
    with pytest.raises(DecisionOutputError) as exc_info:
        decomposer.decompose_with_candidates(task, manager, triage, ("operations",), candidates)
    assert exc_info.value.reason_code == "empty_subtasks"


def test_orchestration_engine_fuzzy_fallback_avoids_no_matching_agent_on_reviewed_delivery():
    spec_fin = SpecialistAgent(id="spec-fin", name="Financial Analyst", capabilities=("financial-modeling",))
    spec_ops = SpecialistAgent(id="spec-ops", name="Logistics Planner", capabilities=("supply-chain",))
    mgr_fin = ManagerAgent(
        id="mgr-fin",
        name="Finance Manager",
        capabilities=("financial-analysis",),
    )
    mgr_fin.register_specialist(spec_fin)
    mgr_ops = ManagerAgent(
        id="mgr-ops",
        name="Operations Manager",
        capabilities=("logistics-coordination",),
    )
    mgr_ops.register_specialist(spec_ops)
    registry = CapabilityRegistry()
    registry.register(mgr_fin)
    registry.register(mgr_ops)
    registry.register(spec_fin)
    registry.register(spec_ops)

    # Triage requests slightly different phrasing ("finance-forecasting") not matching exact slug
    engine = OrchestrationEngine(
        triage=_FixedTriage(("finance-forecasting",)),
        registry=registry,
    )
    task = Task(
        objective="Build quarterly financial forecast",
        metadata={"reviewed_delivery_route": True},
    )
    plan = engine.orchestrate(task)
    assert plan.status is OrchestrationStatus.READY
    assert plan.selected_manager_ids == ("mgr-fin",)

    # Even if decomposer returns empty subtasks on reviewed_delivery_route, fallback synthesizes 1 subtask
    delegation = engine.delegate(plan, task, decomposer=StaticTaskDecomposer(()))
    assert delegation.status is DelegationStatus.READY
    assert len(delegation.manager_delegations) == 1
    assert delegation.manager_delegations[0].assignments[0].specialist_ids == ("spec-fin",)
