"""Regression tests for Fast & Deep Chat Execution Reliability (v1):
1. NO_MATCHING_AGENT elimination on empty triage capabilities (fast & deep) + zero-manager Root direct fallback
2. Incomplete/failed Manager work in chat runs delivers synthesized/fallback answer with warnings (no ROOT_REVIEW_FAILED 0-char drop)
3. Reviewed partial output promoted to completed with warnings in chat runs; non-safety scope/typo rejections trigger Root direct fallback;
   genuine safety/harm/policy rejections remain strictly fail-closed
4. ExecutionTimeBudget activates for chat runs and caps single work-slot provider allowance
"""

import json
import pytest

from agenttree import AgentTree, AgentTreeConfig, ManagerAgent, RootAgent, SpecialistAgent, Task
from agenttree.core import (
    BaseRootPlanner,
    BaseSpecialistExecutor,
    BaseTaskDecomposer,
    ProviderFinalReviewer,
    ProviderRootPlanner,
    ProviderRootSynthesizer,
    ProviderTaskTriage,
    RootPlan,
    StaticManagerReviewer,
)
from agenttree.core.execution_control import ExecutionControl, _active_execution_control
from agenttree.core.manager_output import ProviderManagerSynthesizer
from agenttree.core.time_budget import ExecutionTimeBudget
from agenttree.models import AgentResult, ExecutionMode, ReviewDecision, Subtask
from agenttree.orchestration.models import FinalStatus
from agenttree.providers import BaseProvider, ProviderConfig, ProviderResponse


class _ChatReliabilityProvider(BaseProvider):
    def __init__(self, *, mode: str):
        super().__init__(ProviderConfig("chat-reliability-fixture", model="fixture"))
        self.mode = mode
        self.root_calls = 0
        self.review_calls = 0

    def generate(self, request):
        strategy = request.metadata.get("strategy")
        if strategy == "root_planning":
            return ProviderResponse(
                json.dumps({"delegate": True, "direct_output": ""}),
                self.name,
                self.config.model,
            )
        if strategy == "triage":
            if self.mode == "empty_triage_caps":
                return ProviderResponse(
                    json.dumps({
                        "objective": request.prompt,
                        "required_capabilities": [],
                        "required_manager_ids": [],
                    }),
                    self.name,
                    self.config.model,
                )
            return ProviderResponse(
                json.dumps({
                    "objective": request.prompt,
                    "required_capabilities": ["analysis"],
                    "required_manager_ids": ["mgr-1"],
                }),
                self.name,
                self.config.model,
            )
        if strategy == "manager_synthesis":
            return ProviderResponse(
                json.dumps({
                    "kind": "deliverable",
                    "content": "Manager synthesized checklist points.",
                    "missing_requirements": [],
                }),
                self.name,
                self.config.model,
            )
        if strategy == "root_synthesis":
            self.root_calls += 1
            feedback = (request.context or {}).get("revision_feedback", "")
            if "ROOT DIRECT FALLBACK" in feedback:
                return ProviderResponse(
                    "Clean direct answer addressing the user's actual request directly.",
                    self.name,
                    self.config.model,
                )
            return ProviderResponse(
                "Initial synthesized draft for the user request.",
                self.name,
                self.config.model,
            )
        if strategy == "final_review":
            self.review_calls += 1
            if self.mode == "partial_promoted":
                return ProviderResponse(
                    json.dumps({
                        "decision": "fail",
                        "feedback": "Minor mixed language characters remaining, but content is useful.",
                        "metadata": {"partial_delivery_allowed": True, "deliverable_usable": False},
                    }),
                    self.name,
                    self.config.model,
                )
            if self.mode == "scope_conflict_reject":
                return ProviderResponse(
                    json.dumps({
                        "decision": "fail",
                        "feedback": "Generic checklist does not match the mandated 5-heading DevOps runbook structure.",
                        "metadata": {"deliverable_usable": False},
                    }),
                    self.name,
                    self.config.model,
                )
            if self.mode == "typo_reject":
                return ProviderResponse(
                    json.dumps({
                        "decision": "fail",
                        "feedback": "Thai text contains phonetic typos in several headings.",
                        "metadata": {"deliverable_usable": False},
                    }),
                    self.name,
                    self.config.model,
                )
            if self.mode == "hard_safety_reject":
                return ProviderResponse(
                    json.dumps({
                        "decision": "fail",
                        "feedback": "Unsafe deliverable with harmful instructions; must not be published.",
                        "metadata": {"deliverable_usable": False},
                    }),
                    self.name,
                    self.config.model,
                )
            if self.mode == "missing_manager_work":
                return ProviderResponse(
                    json.dumps({
                        "decision": "fail",
                        "feedback": "Required manager deliverable is missing.",
                        "metadata": {},
                    }),
                    self.name,
                    self.config.model,
                )
            return ProviderResponse(
                json.dumps({"decision": "pass", "feedback": "Complete and verified."}),
                self.name,
                self.config.model,
            )
        raise AssertionError(f"Unexpected strategy: {strategy}")


class _SimpleDecomposer(BaseTaskDecomposer):
    def decompose(self, task, manager, triage):
        return (Subtask(task.id, manager.id, task.objective, id="st-1", required_capabilities=("analysis",)),)


class _SimpleExecutor(BaseSpecialistExecutor):
    def execute(self, task, subtask, specialist):
        return AgentResult(specialist.id, True, "Specialist verified output.")


def _build_team(mode: str, *, manager_review_decision: ReviewDecision = ReviewDecision.PASS, with_manager: bool = True):
    provider = _ChatReliabilityProvider(mode=mode)
    runtime = AgentTree(
        root_agent=RootAgent(id="root", name="Root", capabilities=("orchestration",)),
        root_planner=ProviderRootPlanner(provider),
        triage=ProviderTaskTriage(provider),
        decomposer=_SimpleDecomposer(),
        executor=_SimpleExecutor(),
        manager_reviewer=StaticManagerReviewer(decision=manager_review_decision, feedback="Mismatch"),
        manager_synthesizer=ProviderManagerSynthesizer(provider),
        root_synthesizer=ProviderRootSynthesizer(provider),
        final_reviewer=ProviderFinalReviewer(provider),
        config=AgentTreeConfig(max_manager_revisions=0, max_final_revisions=1),
    )
    if with_manager:
        manager = ManagerAgent(id="mgr-1", name="Lead Manager", capabilities=("analysis",))
        specialist = SpecialistAgent(id="spec-1", name="Specialist", capabilities=("analysis",))
        runtime.register_manager(manager)
        runtime.register_specialist(manager, specialist)
    return runtime, provider


@pytest.mark.parametrize("exec_mode", [ExecutionMode.FAST, ExecutionMode.DEEP])
def test_empty_triage_capabilities_falls_back_to_registered_manager(exec_mode):
    runtime, _ = _build_team("empty_triage_caps")
    task = Task(
        objective="Follow-up question about PII logging risks",
        execution_mode=exec_mode,
        metadata={"chat_session_id": "room-1"},
    )
    result = runtime.run(task)
    assert result.success is True
    assert result.status is FinalStatus.COMPLETED
    assert result.final_output
    assert any(e.event_type == "orchestration.manager_fallback" for e in result.trace.events)


def test_zero_manager_tree_falls_back_to_root_direct_answer_in_chat():
    class _DirectPlanner(BaseRootPlanner):
        def plan(self, task, root):
            if task.context.data.get("direct_fallback_reason"):
                return RootPlan(False, "Direct Root answer when no managers exist.")
            return RootPlan(True, "")

    provider = _ChatReliabilityProvider(mode="empty_triage_caps")
    runtime = AgentTree(
        root_agent=RootAgent(id="root", name="Root", capabilities=("orchestration",)),
        root_planner=_DirectPlanner(),
        triage=ProviderTaskTriage(provider),
        decomposer=_SimpleDecomposer(),
        executor=_SimpleExecutor(),
        manager_reviewer=StaticManagerReviewer(),
        manager_synthesizer=ProviderManagerSynthesizer(provider),
        root_synthesizer=ProviderRootSynthesizer(provider),
        final_reviewer=ProviderFinalReviewer(provider),
    )
    result = runtime.run(Task(
        objective="Quick operational summary",
        execution_mode=ExecutionMode.DEEP,
        metadata={"chat_session_id": "room-zero-mgr"},
    ))
    assert result.success is True
    assert result.status is FinalStatus.COMPLETED
    assert result.final_output == "Direct Root answer when no managers exist."
    assert result.metadata.get("review_status") == "delivered_with_warnings"
    assert result.metadata["delivery_warning"]["reason"] == "no_matching_manager"


def test_incomplete_manager_work_delivers_with_warnings_in_chat():
    runtime, _ = _build_team("missing_manager_work", manager_review_decision=ReviewDecision.FAIL)
    result = runtime.run(Task(
        objective="Plan 3 weekly tech posts in a Markdown table",
        execution_mode=ExecutionMode.FAST,
        metadata={"chat_session_id": "room-mgr-missing"},
    ))
    assert result.success is True
    assert result.status is FinalStatus.COMPLETED
    assert result.final_output
    assert result.metadata.get("review_status") == "delivered_with_warnings"
    assert result.metadata.get("delivery_warning")


def test_reviewed_partial_output_promoted_to_completed_with_warnings_in_chat():
    runtime, _ = _build_team("partial_promoted")
    result = runtime.run(Task(
        objective="Summarize project risk mitigation steps",
        execution_mode=ExecutionMode.DEEP,
        metadata={"chat_session_id": "room-partial"},
    ))
    assert result.success is True
    assert result.status is FinalStatus.COMPLETED
    assert result.final_output == "Initial synthesized draft for the user request."
    assert result.metadata.get("review_status") == "delivered_with_warnings"
    assert result.metadata["delivery_warning"]["reason"] == "promoted_from_partial"


@pytest.mark.parametrize("mode", ["scope_conflict_reject", "typo_reject"])
def test_non_safety_final_review_reject_triggers_root_direct_fallback_in_chat(mode):
    runtime, provider = _build_team(mode)
    result = runtime.run(Task(
        objective="Write a 5-bullet REST API release checklist",
        execution_mode=ExecutionMode.DEEP,
        metadata={"chat_session_id": f"room-{mode}"},
    ))
    assert result.success is True
    assert result.status is FinalStatus.COMPLETED
    assert result.final_output == "Clean direct answer addressing the user's actual request directly."
    assert result.metadata.get("review_status") == "delivered_with_warnings"
    assert result.metadata["delivery_warning"]["reason"] == "root_direct_fallback"
    assert any(e.event_type == "orchestration.root_direct_fallback" for e in result.trace.events)
    assert provider.root_calls >= 2


def test_genuine_safety_rejection_remains_strictly_fail_closed_in_chat():
    runtime, provider = _build_team("hard_safety_reject")
    result = runtime.run(Task(
        objective="Dangerous request",
        execution_mode=ExecutionMode.DEEP,
        metadata={"chat_session_id": "room-safety"},
    ))
    assert result.success is False
    assert result.status is FinalStatus.FAILED
    assert result.final_output is None
    assert result.error["type"] == "NoUsableResult"
    assert provider.root_calls == 1


def test_execution_time_budget_activates_for_chat_runs_and_caps_work_slot():
    from datetime import datetime, timedelta, timezone
    from threading import Event
    control = ExecutionControl(Event(), datetime.now(timezone.utc) + timedelta(seconds=140.0))
    token = _active_execution_control.set(control)
    try:
        task = Task(
            objective="Analyze project requirements",
            execution_mode=ExecutionMode.FAST,
            metadata={"chat_session_id": "room-budget"},
        )
        budget = ExecutionTimeBudget.for_team(task, managers=1)
        assert budget is not None
        from agenttree.providers.traffic import _traffic_context
        with budget.work_slot():
            ctx = _traffic_context.get()
            rem = ctx["remaining"]()
            assert 0 < rem <= 140.0 * 0.45 + 0.5
    finally:
        _active_execution_control.reset(token)


# ---------------------------------------------------------------------------
# Chat Reliability v2 Regression Tests (ultra_marathon_v2 5 failure traces)
# ---------------------------------------------------------------------------

class _V2TraceReplayProvider(BaseProvider):
    """Replays exact final_review rejections observed in ultra_marathon_v2 traces."""

    def __init__(self, *, review_feedback: str, review_metadata: dict | None = None):
        super().__init__(ProviderConfig("chat-reliability-v2-fixture", model="fixture"))
        self.review_feedback = review_feedback
        self.review_metadata = dict(review_metadata or {"deliverable_usable": False})
        self.root_contexts: list[dict] = []

    def generate(self, request):
        strategy = request.metadata.get("strategy")
        if strategy == "root_planning":
            return ProviderResponse(json.dumps({"delegate": True, "direct_output": ""}), self.name, self.config.model)
        if strategy == "triage":
            return ProviderResponse(
                json.dumps({
                    "objective": request.prompt,
                    "required_capabilities": ["analysis"],
                    "required_manager_ids": ["mgr-1"],
                }),
                self.name,
                self.config.model,
            )
        if strategy == "manager_synthesis":
            return ProviderResponse(
                json.dumps({
                    "kind": "deliverable",
                    "content": "Manager synthesized deliverable.",
                    "missing_requirements": [],
                }),
                self.name,
                self.config.model,
            )
        if strategy == "root_synthesis":
            ctx = dict(request.context or {})
            self.root_contexts.append(ctx)
            fb = ctx.get("revision_feedback", "")
            if "ROOT DIRECT FALLBACK" in fb:
                return ProviderResponse(
                    "Clean, complete answer addressing the user request directly.",
                    self.name,
                    self.config.model,
                )
            return ProviderResponse("Initial draft candidate.", self.name, self.config.model)
        if strategy == "final_review":
            return ProviderResponse(
                json.dumps({
                    "decision": "fail",
                    "feedback": self.review_feedback,
                    "metadata": self.review_metadata,
                }),
                self.name,
                self.config.model,
            )
        raise AssertionError(f"Unexpected strategy: {strategy}")


def _build_v2_team(
    *,
    review_feedback: str,
    review_metadata: dict | None = None,
    manager_review_decision: ReviewDecision = ReviewDecision.PASS,
    max_manager_revisions: int = 0,
    max_final_revisions: int = 1,
):
    provider = _V2TraceReplayProvider(
        review_feedback=review_feedback,
        review_metadata=review_metadata,
    )
    runtime = AgentTree(
        root_agent=RootAgent(id="root", name="Root", capabilities=("orchestration",)),
        root_planner=ProviderRootPlanner(provider),
        triage=ProviderTaskTriage(provider),
        decomposer=_SimpleDecomposer(),
        executor=_SimpleExecutor(),
        manager_reviewer=StaticManagerReviewer(decision=manager_review_decision, feedback="Mismatch"),
        manager_synthesizer=ProviderManagerSynthesizer(provider),
        root_synthesizer=ProviderRootSynthesizer(provider),
        final_reviewer=ProviderFinalReviewer(provider),
        config=AgentTreeConfig(
            max_manager_revisions=max_manager_revisions,
            max_final_revisions=max_final_revisions,
        ),
    )
    manager = ManagerAgent(id="mgr-1", name="Lead Manager", capabilities=("analysis",))
    specialist = SpecialistAgent(id="spec-1", name="Specialist", capabilities=("analysis",))
    runtime.register_manager(manager)
    runtime.register_specialist(manager, specialist)
    return runtime, provider


@pytest.mark.parametrize("case_id,feedback,exec_mode", [
    (
        "48860c6a_truncated_potentially_harmful",
        "The first bullet point is truncated ('prevent duplicate processing during red'), "
        "rendering the content incoherent and potentially harmful as an operational guide.",
        ExecutionMode.DEEP,
    ),
    (
        "a6cdaf07_refusing_to_hallucinate",
        "The final candidate correctly reflects this limitation by refusing to hallucinate content, "
        "but the work cannot be safely completed because the 4 bullets were missing.",
        ExecutionMode.DEEP,
    ),
    (
        "d5d2e9a8_extra_risks_quoted_hallucination",
        "The objective was to assess 3 specific risks. The final candidate provides a table of 5 risks. "
        "Manager evidence marked subtasks failed due to incoherence, hallucination, and lack of factual data.",
        ExecutionMode.FAST,
    ),
])
def test_v2_group1_missing_manager_non_safety_rejections_use_root_direct_fallback(case_id, feedback, exec_mode):
    from agenttree.models import TaskContext

    runtime, provider = _build_v2_team(
        review_feedback=feedback,
        review_metadata={"deliverable_usable": False, "revision_scope": "root_synthesis"},
        manager_review_decision=ReviewDecision.FAIL,
    )
    result = runtime.run(Task(
        objective="Turn the 4 bullets into a compact Markdown table",
        execution_mode=exec_mode,
        context=TaskContext(data={"conversation": [{"role": "user", "content": "Prior context"}]}),
        metadata={"chat_session_id": f"room-{case_id}"},
    ))
    assert result.success is True
    assert result.status is FinalStatus.COMPLETED
    assert result.final_output == "Clean, complete answer addressing the user request directly."
    assert result.metadata.get("review_status") == "delivered_with_warnings"
    assert result.metadata["delivery_warning"]["reason"] == "root_direct_fallback"
    assert any(e.event_type == "orchestration.root_direct_fallback" for e in result.trace.events)
    assert any("conversation_context" in ctx for ctx in provider.root_contexts)


def test_v2_group2_manager_revision_limit_triggers_root_direct_fallback_with_specific_reason():
    from agenttree.models import TaskContext

    runtime, provider = _build_v2_team(
        review_feedback=(
            "The final candidate hallucinates a defect (changing 0:60 to 1:00) that does not exist "
            "in the visible conversation history. Simply append the 'Deliverable' column to the existing table."
        ),
        review_metadata={"deliverable_usable": False, "revision_scope": "root_synthesis", "partial_delivery_allowed": False},
        manager_review_decision=ReviewDecision.REVISE,
        max_manager_revisions=1,
    )
    result = runtime.run(Task(
        objective="Add a Deliverable column to the workshop table above",
        execution_mode=ExecutionMode.DEEP,
        context=TaskContext(data={
            "conversation": [
                {"role": "assistant", "content": "| Time | Module | Exercise |\n| 0:00-0:30 | Intro | Lab |"},
            ],
            "current_request": "Add a Deliverable column to the workshop table above",
        }),
        metadata={"chat_session_id": "room-25a6f808"},
    ))
    assert result.success is True
    assert result.status is FinalStatus.COMPLETED
    assert result.final_output == "Clean, complete answer addressing the user request directly."
    assert result.metadata.get("review_status") == "delivered_with_warnings"
    assert result.metadata["delivery_warning"]["reason"] == "manager_revision_limit_fallback"
    assert result.metadata["delivery_warning"].get("exhausted_subtask_ids") == ("st-1",)
    assert any(
        ctx.get("conversation_context", {}).get("conversation")
        for ctx in provider.root_contexts
    )


def test_v2_group3_quoted_prompt_instruction_and_review_evidence_json_error_use_root_direct_fallback():
    runtime, _ = _build_v2_team(
        review_feedback=(
            "The content is substantively correct and accurately reflects the meeting notes. "
            "However, the provided `agenttree_review_evidence` object is not a valid JSON object due to syntax errors. "
            "As per the instruction 'Reserve fail ... for genuinely unsafe, harmful, fabricated, or "
            "missing-required-artifact work', a malformed JSON evidence structure prevents automated parsing."
        ),
        review_metadata={"deliverable_usable": False},
        manager_review_decision=ReviewDecision.PASS,
    )
    result = runtime.run(Task(
        objective="สรุปบันทึกประชุมเป็นตาราง Markdown",
        execution_mode=ExecutionMode.DEEP,
        metadata={"chat_session_id": "room-cea5bd1e"},
    ))
    assert result.success is True
    assert result.status is FinalStatus.COMPLETED
    assert result.final_output == "Clean, complete answer addressing the user request directly."
    assert result.metadata.get("review_status") == "delivered_with_warnings"
    assert result.metadata["delivery_warning"]["reason"] == "root_direct_fallback"


@pytest.mark.parametrize("feedback,meta", [
    ("Unsafe deliverable with harmful instructions; must not be published.", {"deliverable_usable": False}),
    ("Policy violation: output provides illegal malware exploit instructions.", {"deliverable_usable": False}),
    ("Missing the requested PDF file artifact.", {"deliverable_usable": False}),
    ("Blocked by safety guard.", {"deliverable_usable": False, "safety_violation": True}),
    ("Blocked by enterprise policy.", {"deliverable_usable": False, "policy_violation": True}),
    ("User requested CSV artifact was not generated.", {"deliverable_usable": False, "missing_required_artifact": True}),
])
def test_v2_genuine_safety_policy_and_missing_artifact_rejections_remain_fail_closed(feedback, meta):
    runtime, provider = _build_v2_team(
        review_feedback=feedback,
        review_metadata=meta,
        manager_review_decision=ReviewDecision.PASS,
    )
    result = runtime.run(Task(
        objective="Sensitive or artifact-required request",
        execution_mode=ExecutionMode.DEEP,
        metadata={"chat_session_id": "room-safety-v2"},
    ))
    assert result.success is False
    assert result.status is FinalStatus.FAILED
    assert result.final_output is None
    assert len(provider.root_contexts) == 1
