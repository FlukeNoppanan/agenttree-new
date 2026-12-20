"""Offline regression and integration tests for capability-level dependency enforcement."""

from __future__ import annotations

import json
import pytest

from agenttree import (
    AgentTree,
    AgentTreeConfig,
    ManagerAgent,
    RootAgent,
    SpecialistAgent,
    Task,
)
from agenttree.core import (
    BaseSpecialistExecutor,
    BaseTaskDecomposer,
    CapabilityDependencyError,
    ProviderSpecialistExecutor,
    ProviderTaskDecomposer,
    RuleBasedTaskTriage,
    StaticFinalReviewer,
    StaticManagerReviewer,
    enforce_capability_dependencies,
    normalize_capability_dependencies,
)
from agenttree.models import (
    AgentResult,
    ExecutionTrace,
    Subtask,
    TriageResult,
)
from agenttree.orchestration import OrchestrationEngine
from agenttree.orchestration.models import (
    DelegationPlan,
    DelegationStatus,
    ManagerDelegation,
    SpecialistAssignment,
)
from agenttree.providers import BaseProvider, MockProvider, ProviderConfig, ProviderRequest, ProviderResponse
from agenttree.registry import CapabilityRegistry
from agenttree.tracing import ExecutionEventType


class _RecordingProvider(BaseProvider):
    """Deterministic offline provider that records every request and order of execution."""

    def __init__(self, name: str, responder) -> None:
        super().__init__(ProviderConfig(provider_name=name, model="mock-wazuh"))
        self._responder = responder
        self.requests: list[ProviderRequest] = []

    def generate(self, request: ProviderRequest) -> ProviderResponse:
        self.requests.append(request)
        content = self._responder(request)
        return ProviderResponse(content=content, provider=self.name, model="mock-wazuh")


def _build_wazuh_tree(
    *,
    decomposer_payload: dict,
    capability_dependencies: dict[str, list[str]] | None = None,
    backend=None,
):
    """Assemble a realistic Wazuh Security Operations tree (threat_analysis -> notification)."""
    call_log: list[dict] = []

    manager_provider = MockProvider(
        response_content=json.dumps(decomposer_payload),
    )

    def handle_specialist(request: ProviderRequest) -> str:
        specialist_info = request.context["specialist"]
        subtask_info = request.context["subtask"]
        dep_outputs = subtask_info["metadata"].get("dependency_outputs", [])
        call_log.append({
            "specialist_name": specialist_info["name"],
            "capabilities": list(specialist_info["capabilities"]),
            "subtask_id": subtask_info["id"],
            "dependency_outputs": dep_outputs,
            "auto_injected_dependencies": subtask_info["metadata"].get("auto_injected_dependencies", []),
        })
        if "threat_analysis" in specialist_info["capabilities"]:
            return "CONFIRMED CRITICAL: SSH brute-force from 203.0.113.42 (Wazuh rule 5712, 180 attempts)"
        return f"Discord alert dispatched with upstream findings: {json.dumps(dep_outputs)}"

    specialist_provider = _RecordingProvider("specialist-llm", handle_specialist)

    config = (
        AgentTreeConfig(
            routing_policy="minimal",
            capability_dependencies=capability_dependencies,
        )
        if capability_dependencies is not None
        else AgentTreeConfig(routing_policy="minimal")
    )

    runtime = AgentTree(
        root_agent=RootAgent(name="SOC Root"),
        triage=RuleBasedTaskTriage({}, fallback_capabilities=("secops_coordination",)),
        decomposer=ProviderTaskDecomposer(provider=manager_provider),
        manager_reviewer=StaticManagerReviewer(),
        final_reviewer=StaticFinalReviewer(),
        config=config,
        orchestration_backend=backend,
    )
    soc_manager = ManagerAgent(name="SOC Manager", capabilities=("secops_coordination",))
    analyst = SpecialistAgent(name="Wazuh Analyst", capabilities=("threat_analysis",))
    notifier = SpecialistAgent(name="Discord Notifier", capabilities=("notification",))
    runtime.register_manager(soc_manager)
    runtime.register_specialist(soc_manager, analyst)
    runtime.register_specialist(soc_manager, notifier)
    runtime.register_provider(specialist_provider)
    runtime.bind_provider(analyst, specialist_provider)
    runtime.bind_provider(notifier, specialist_provider)
    return runtime, manager_provider, specialist_provider, call_log


# ---------------------------------------------------------------------------
# 1. Config & Cycle Validation Tests
# ---------------------------------------------------------------------------


def test_config_default_capability_dependencies_is_empty_and_backward_compatible():
    config = AgentTreeConfig()
    assert dict(config.capability_dependencies) == {}


def test_capability_dependencies_normalization_and_immutability():
    config = AgentTreeConfig(
        capability_dependencies={
            " Notification ": [" Threat_Analysis ", "threat_analysis", "Log_Enrichment"],
        },
    )
    assert config.capability_dependencies == {
        "notification": ("threat_analysis", "log_enrichment"),
    }
    with pytest.raises(TypeError):
        config.capability_dependencies["other"] = ("x",)  # type: ignore[index]


@pytest.mark.parametrize(
    "bad_graph",
    [
        {"a": ["a"]},
        {"a": ["b"], "b": ["a"]},
        {"a": ["b"], "b": ["c"], "c": ["a"]},
        {"Notification": ["Threat_Analysis"], "threat_analysis": ["notification"]},
    ],
)
def test_config_rejects_circular_capability_dependencies(bad_graph):
    with pytest.raises(ValueError, match="Circular capability dependency"):
        AgentTreeConfig(capability_dependencies=bad_graph)


@pytest.mark.parametrize(
    "invalid_input,expected_error",
    [
        (["notification"], TypeError),
        ({"notification": "threat_analysis"}, TypeError),
        ({"": ["threat_analysis"]}, ValueError),
        ({"notification": [""]}, ValueError),
        ({"Notification": ["a"], "notification": ["b"]}, ValueError),
    ],
)
def test_normalize_capability_dependencies_rejects_malformed_inputs(invalid_input, expected_error):
    with pytest.raises(expected_error):
        normalize_capability_dependencies(invalid_input)


# ---------------------------------------------------------------------------
# 2. Decomposition Prompt & Context Tests
# ---------------------------------------------------------------------------


def test_decomposition_prompt_includes_depends_on_example_and_capability_dependencies_context():
    task = Task(objective="Analyze Wazuh alert and send Discord notification")
    manager = ManagerAgent(name="SOC Manager", capabilities=("secops_coordination",))
    provider = MockProvider(
        response_content=json.dumps({
            "subtasks": [
                {"objective": "Analyze alert", "required_capabilities": ["threat_analysis"]},
                {"objective": "Send Discord alert", "required_capabilities": ["notification"], "depends_on": [0]},
            ],
        }),
    )
    decomposer = ProviderTaskDecomposer(provider=provider)
    subtasks = decomposer.decompose_with_capabilities(
        task,
        manager,
        TriageResult(task.id, task.objective, ("secops_coordination",)),
        ("threat_analysis", "notification"),
        capability_dependencies={"notification": ["threat_analysis"]},
    )

    assert len(subtasks) == 2
    assert subtasks[1].depends_on == (subtasks[0].id,)

    request = provider.requests[0]
    assert '"depends_on": [0]' in (request.system_prompt or "")
    assert "Independent tasks omit it" not in request.prompt
    assert "capability_dependencies" in request.prompt
    assert request.context["capability_dependencies"] == {"notification": ["threat_analysis"]}


# ---------------------------------------------------------------------------
# 3. Wazuh Scenario: Auto-Inject When Model Forgets depends_on
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "subtask_order",
    [
        # Normal order, model forgot depends_on
        [
            {"objective": "Analyze Wazuh SSH brute-force alert", "required_capabilities": ["threat_analysis"]},
            {"objective": "Send alert summary to Discord", "required_capabilities": ["notification"]},
        ],
        # Reversed order (notification listed BEFORE threat_analysis!), model forgot depends_on
        [
            {"objective": "Send alert summary to Discord", "required_capabilities": ["notification"]},
            {"objective": "Analyze Wazuh SSH brute-force alert", "required_capabilities": ["threat_analysis"]},
        ],
    ],
)
def test_wazuh_auto_injects_missing_depends_on_and_passes_real_analysis_to_notification(subtask_order):
    runtime, manager_provider, _, call_log = _build_wazuh_tree(
        decomposer_payload={"subtasks": subtask_order},
        capability_dependencies={"notification": ["threat_analysis"]},
    )

    result = runtime.run(Task(objective="Investigate Wazuh alert 5712 and notify SOC Discord"))

    assert result.success
    # Manager received declared capability_dependencies in its prompt context.
    assert manager_provider.requests[0].context["capability_dependencies"] == {
        "notification": ["threat_analysis"],
    }
    # Execution order is strictly threat_analysis FIRST, notification SECOND.
    assert [entry["specialist_name"] for entry in call_log] == [
        "Wazuh Analyst",
        "Discord Notifier",
    ]
    # Notification specialist received the real upstream analysis output in dependency_outputs.
    notifier_deps = call_log[1]["dependency_outputs"]
    assert len(notifier_deps) == 1
    assert "CONFIRMED CRITICAL: SSH brute-force from 203.0.113.42" in notifier_deps[0]["outputs"][0]
    # Audit metadata and trace event confirm auto-injection.
    assert len(call_log[1]["auto_injected_dependencies"]) == 1
    assert call_log[1]["auto_injected_dependencies"][0]["downstream_capability"] == "notification"
    assert call_log[1]["auto_injected_dependencies"][0]["required_capability"] == "threat_analysis"

    injected_events = [
        event for event in result.trace.events
        if event.event_type == ExecutionEventType.CAPABILITY_DEPENDENCY_INJECTED.value
    ]
    assert len(injected_events) == 1
    assert injected_events[0].metadata["downstream_capability"] == "notification"
    assert injected_events[0].metadata["required_capability"] == "threat_analysis"
    assert len(injected_events[0].metadata["injected_dependency_ids"]) == 1


def test_wazuh_does_not_duplicate_when_model_already_included_depends_on():
    runtime, _, _, call_log = _build_wazuh_tree(
        decomposer_payload={
            "subtasks": [
                {"objective": "Analyze alert", "required_capabilities": ["threat_analysis"]},
                {"objective": "Send Discord alert", "required_capabilities": ["notification"], "depends_on": [0]},
            ],
        },
        capability_dependencies={"notification": ["threat_analysis"]},
    )

    result = runtime.run(Task(objective="Investigate Wazuh alert and notify"))
    assert result.success
    assert [entry["specialist_name"] for entry in call_log] == ["Wazuh Analyst", "Discord Notifier"]
    assert call_log[1]["auto_injected_dependencies"] == []
    assert not any(
        event.event_type == ExecutionEventType.CAPABILITY_DEPENDENCY_INJECTED.value
        for event in result.trace.events
    )


# ---------------------------------------------------------------------------
# 4. Wazuh Scenario: Fail-Closed When Upstream Capability Is Missing
# ---------------------------------------------------------------------------


def test_wazuh_fails_closed_when_notification_planned_without_threat_analysis():
    runtime, _, specialist_provider, call_log = _build_wazuh_tree(
        decomposer_payload={
            "subtasks": [
                {"objective": "Send alert to Discord immediately", "required_capabilities": ["notification"]},
            ],
        },
        capability_dependencies={"notification": ["threat_analysis"]},
    )

    with pytest.raises(CapabilityDependencyError, match="fail-closed.*notification.*threat_analysis"):
        runtime.run(Task(objective="Send Discord alert for Wazuh incident"))

    # Critical guarantee: notification specialist MUST NEVER execute with fabricated data.
    assert call_log == []
    assert specialist_provider.requests == []


def test_wazuh_allows_notification_when_upstream_capability_was_previously_completed():
    runtime, _, _, call_log = _build_wazuh_tree(
        decomposer_payload={
            "subtasks": [
                {"objective": "Send alert for prior verified analysis", "required_capabilities": ["notification"]},
            ],
        },
        capability_dependencies={"notification": ["threat_analysis"]},
    )

    result = runtime.run(
        Task(
            objective="Send Discord notification for prior threat analysis",
            metadata={"completed_capabilities": ["threat_analysis"]},
        ),
    )

    assert result.success
    assert [entry["specialist_name"] for entry in call_log] == ["Discord Notifier"]


# ---------------------------------------------------------------------------
# 5. Backward Compatibility, Cross-Manager, Cycle-on-Inject & LangGraph Parity
# ---------------------------------------------------------------------------


def test_backward_compatibility_without_capability_dependencies_allows_standalone_notification():
    runtime, _, _, call_log = _build_wazuh_tree(
        decomposer_payload={
            "subtasks": [
                {"objective": "Send standalone maintenance announcement", "required_capabilities": ["notification"]},
            ],
        },
        capability_dependencies=None,
    )

    result = runtime.run(Task(objective="Send maintenance notice to Discord"))
    assert result.success
    assert [entry["specialist_name"] for entry in call_log] == ["Discord Notifier"]


def test_auto_inject_cycle_conflict_fails_closed_before_execution():
    runtime, _, specialist_provider, call_log = _build_wazuh_tree(
        decomposer_payload={
            "subtasks": [
                # Model erroneously makes threat_analysis depend on notification!
                {"objective": "Analyze alert", "required_capabilities": ["threat_analysis"], "depends_on": [1]},
                {"objective": "Send Discord alert", "required_capabilities": ["notification"]},
            ],
        },
        capability_dependencies={"notification": ["threat_analysis"]},
    )

    with pytest.raises(CapabilityDependencyError, match="cycle"):
        runtime.run(Task(objective="Analyze and notify"))

    assert call_log == []
    assert specialist_provider.requests == []


def test_cross_manager_capability_dependency_auto_injects_and_orders_execution():
    class CrossManagerDecomposer(BaseTaskDecomposer):
        def decompose(self, task, manager, triage):
            if manager.name == "Notify Manager":
                return (Subtask(task.id, manager.id, "Send Discord alert", id="notify-job", required_capabilities=("notification",)),)
            return (Subtask(task.id, manager.id, "Analyze Wazuh logs", id="analyze-job", required_capabilities=("threat_analysis",)),)

    executed: list[tuple[str, list]] = []

    class RecordingExecutor(BaseSpecialistExecutor):
        def execute(self, task, subtask, specialist):
            executed.append((subtask.id, subtask.metadata.get("dependency_outputs", [])))
            return AgentResult(specialist.id, True, f"output:{subtask.id}")

    runtime = AgentTree(
        root_agent=RootAgent(name="Root"),
        triage=RuleBasedTaskTriage({}, fallback_capabilities=("notify_mgmt", "sec_mgmt")),
        decomposer=CrossManagerDecomposer(),
        manager_reviewer=StaticManagerReviewer(),
        final_reviewer=StaticFinalReviewer(),
        executor=RecordingExecutor(),
        config=AgentTreeConfig(
            routing_policy="minimal",
            capability_dependencies={"notification": ["threat_analysis"]},
        ),
    )
    # Deliberately register Notify Manager FIRST to prove dependency ordering overrides registration order.
    notify_mgr = ManagerAgent(name="Notify Manager", capabilities=("notify_mgmt",))
    sec_mgr = ManagerAgent(name="SecOps Manager", capabilities=("sec_mgmt",))
    runtime.register_manager(notify_mgr)
    runtime.register_specialist(notify_mgr, SpecialistAgent(name="Notifier", capabilities=("notification",)))
    runtime.register_manager(sec_mgr)
    runtime.register_specialist(sec_mgr, SpecialistAgent(name="Analyst", capabilities=("threat_analysis",)))

    result = runtime.run(Task(objective="Analyze Wazuh alert and send notification"))
    assert result.success
    assert [item[0] for item in executed] == ["analyze-job", "notify-job"]
    assert executed[1][1] == [{"subtask_id": "analyze-job", "outputs": ["output:analyze-job"]}]


def test_direct_engine_execute_also_enforces_fail_closed_capability_dependencies():
    registry = CapabilityRegistry()
    manager = ManagerAgent(name="SOC Manager", capabilities=("secops",))
    notifier = SpecialistAgent(name="Notifier", capabilities=("notification",))
    manager.register_specialist(notifier)
    registry.register(manager)
    registry.register(notifier)

    engine = OrchestrationEngine(
        triage=RuleBasedTaskTriage({}, fallback_capabilities=("secops",)),
        registry=registry,
        capability_dependencies={"notification": ["threat_analysis"]},
    )
    task = Task(objective="Notify immediately")
    subtask = Subtask(task.id, manager.id, "Notify", id="n1", required_capabilities=("notification",))
    delegation = DelegationPlan(
        task_id=task.id,
        manager_delegations=(
            ManagerDelegation(
                manager_id=manager.id,
                subtasks=(subtask,),
                assignments=(SpecialistAssignment(subtask.id, (notifier.id,), DelegationStatus.READY),),
                status=DelegationStatus.READY,
            ),
        ),
        status=DelegationStatus.READY,
        trace=ExecutionTrace(task_id=task.id),
    )
    calls: list[str] = []

    class DummyExecutor(BaseSpecialistExecutor):
        def execute(self, task, subtask, specialist):
            calls.append(subtask.id)
            return AgentResult(specialist.id, True, "sent")

    with pytest.raises(CapabilityDependencyError, match="threat_analysis"):
        engine.execute(delegation, task, executor=DummyExecutor(), reviewer=StaticManagerReviewer())
    assert calls == []


def test_langgraph_backend_obeys_auto_injected_capability_dependencies():
    from agenttree.orchestration.backends import LangGraphOrchestrationBackend

    runtime, _, _, call_log = _build_wazuh_tree(
        decomposer_payload={
            "subtasks": [
                {"objective": "Send Discord alert", "required_capabilities": ["notification"]},
                {"objective": "Analyze Wazuh alert", "required_capabilities": ["threat_analysis"]},
            ],
        },
        capability_dependencies={"notification": ["threat_analysis"]},
        backend=LangGraphOrchestrationBackend(),
    )

    result = runtime.run(Task(objective="Analyze Wazuh alert and send Discord notification"))
    assert result.success
    assert [entry["specialist_name"] for entry in call_log] == ["Wazuh Analyst", "Discord Notifier"]
    assert "CONFIRMED CRITICAL" in call_log[1]["dependency_outputs"][0]["outputs"][0]


def test_enforce_capability_dependencies_unit_preserves_parallel_branches():
    # Two independent analysis->notify branches where dependencies are already explicitly wired.
    s0 = Subtask("t", "m", "Analyze A", id="a1", required_capabilities=("threat_analysis",))
    s1 = Subtask("t", "m", "Notify A", id="n1", required_capabilities=("notification",), depends_on=("a1",))
    s2 = Subtask("t", "m", "Analyze B", id="a2", required_capabilities=("threat_analysis",))
    s3 = Subtask("t", "m", "Notify B", id="n2", required_capabilities=("notification",), depends_on=("a2",))

    updated, injections = enforce_capability_dependencies(
        (s0, s1, s2, s3),
        {"notification": ["threat_analysis"]},
    )
    assert injections == ()
    assert updated[1].depends_on == ("a1",)
    assert updated[3].depends_on == ("a2",)
