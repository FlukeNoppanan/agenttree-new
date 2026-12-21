"""Tests for H3 (final_review context compaction) and H4 (final_review retry & graceful fallback)."""

from __future__ import annotations

import json
from dataclasses import dataclass

import pytest

from agenttree import (
    AgentTree,
    ManagerAgent,
    RootAgent,
    SpecialistAgent,
    Task,
)
from agenttree.core import BaseSpecialistExecutor, BaseTaskDecomposer, BaseTaskTriage, StaticManagerReviewer
from agenttree.models import AgentResult, ExecutionTrace, ReviewDecision, ReviewResult, Subtask, TriageResult
from agenttree.providers import ProviderConfig
from agenttree.core.final_review import BaseFinalReviewer, ProviderFinalReviewer
from agenttree.core.manager_output import BaseManagerSynthesizer, normalize_manager_output
from agenttree.core.review_context import compact_final_review_evidence
from agenttree.core.root import BaseRootSynthesizer
from agenttree.exceptions import DecisionOutputError
from agenttree.orchestration.models import (
    ExecutionStatus,
    FinalStatus,
    ManagerReviewResult,
    ManagerReviewStatus,
    SpecialistExecution,
    SubtaskReviewOutcome,
    TaskManagerReviewResult,
)
from agenttree.providers.base import BaseProvider, ProviderCapabilities, ProviderRequest, ProviderResponse
from agenttree.providers.token_budget import TokenBudgetError


class _BudgetLimitedReviewProvider(BaseProvider):
    """Raises TokenBudgetError when prompt exceeds max_chars, then PASSes once compacted."""

    def __init__(self, max_chars: int) -> None:
        super().__init__(ProviderConfig("budget-fixture", model="test-model"))
        self.max_chars = max_chars
        self.prompt_lengths: list[int] = []

    @property
    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(structured_output=False)

    def generate(self, request: ProviderRequest) -> ProviderResponse:
        size = len(json.dumps(request.context or {}, ensure_ascii=False)) + len(request.prompt or "")
        self.prompt_lengths.append(size)
        if size > self.max_chars:
            raise TokenBudgetError("Estimated tokens exceed context window")
        return ProviderResponse(
            content=json.dumps({
                "decision": "pass",
                "feedback": "Verified against compacted evidence.",
                "metadata": {"deliverable_usable": True},
            }),
            provider=self.name,
            model=request.model,
        )


def test_h3_final_review_compacts_large_evidence_and_avoids_token_budget_error() -> None:
    """Large specialist + manager artifacts compact cleanly and succeed on retry."""
    task = Task(objective="Design a notification and webhook delivery architecture with DLQ")
    root = RootAgent(id="root-1", name="Lead", description="Lead architect")
    huge_specialist = "# Architecture Details\n" + ("Retries: 5 attempts, backoff 2x, SLA 99.95%.\n" * 600)
    huge_manager = "# Manager Handoff\n" + ("Queue depth 10000, HMAC-SHA256 verification required.\n" * 500)
    candidate = "# Final Notification Architecture\nRetries: 5 attempts, backoff 2x, SLA 99.95%, HMAC-SHA256."

    execution = SpecialistExecution(
        subtask_id="sub-1",
        specialist_id="spec-1",
        status=ExecutionStatus.COMPLETED,
        agent_result=AgentResult(agent_id="spec-1", success=True, output=huge_specialist),
    )
    outcome = SubtaskReviewOutcome(
        subtask_id="sub-1",
        manager_id="mgr-1",
        status=ManagerReviewStatus.PASSED,
        decision=ReviewDecision.PASS,
        feedback="Looks complete",
        revision_count=0,
        executions=(execution,),
        reviews=(ReviewResult(ReviewDecision.PASS, "mgr-1", "Looks complete"),),
        revisions=(),
    )
    group = ManagerReviewResult(
        manager_id="mgr-1",
        status=ManagerReviewStatus.PASSED,
        subtask_outcomes=(outcome,),
        metadata={"manager_output": {"kind": "handoff", "content": huge_manager, "missing_requirements": []}},
    )
    review_input = TaskManagerReviewResult(
        task_id=task.id,
        manager_results=(group,),
        status=ManagerReviewStatus.PASSED,
        trace=ExecutionTrace(task_id=task.id),
        metadata={"review_stage": "final_delivery", "final_candidate": candidate},
    )

    provider = _BudgetLimitedReviewProvider(max_chars=12_000)
    reviewer = ProviderFinalReviewer(provider)
    result = reviewer.review(task, root, review_input)

    assert result.decision is ReviewDecision.PASS
    assert len(provider.prompt_lengths) >= 2
    assert provider.prompt_lengths[0] > 12_000
    assert provider.prompt_lengths[-1] <= 12_000


def test_h3_compact_final_review_evidence_preserves_candidate_and_numeric_facts() -> None:
    payload = {
        "manager_review_result": {
            "manager_results": [{
                "manager_id": "m1",
                "manager_output": {"kind": "handoff", "content": "# Summary\nTotal: 42000\n" + ("x" * 10000), "missing_requirements": []},
                "subtask_outcomes": [{
                    "subtask_id": "s1",
                    "executions": [{"agent_result": {"success": True, "output": "# Metrics\nLatency 95ms\n" + ("y" * 10000)}}],
                }],
            }],
            "metadata": {"final_candidate": "Final deliverable with Total: 42000 and Latency 95ms"},
        }
    }
    compacted = compact_final_review_evidence(payload, max_evidence_chars=3000, max_item_chars=900)
    assert compacted["manager_review_result"]["metadata"]["final_candidate"] == payload["manager_review_result"]["metadata"]["final_candidate"]
    assert compacted["agenttree_review_evidence"]["compacted"] is True
    m_content = compacted["manager_review_result"]["manager_results"][0]["manager_output"]["content"]
    assert "42000" in m_content
    assert len(m_content) <= 900


def test_h4_normalize_manager_output_strips_placeholder_missing_requirements() -> None:
    out = normalize_manager_output({
        "kind": "handoff",
        "content": "Verified analysis complete.",
        "missing_requirements": ["None", "ไม่มี", "N/A", "  ", "All requirements met."],
    })
    assert out["missing_requirements"] == []

    real_gap = normalize_manager_output({
        "kind": "handoff",
        "content": "Partial work.",
        "missing_requirements": ["None", "Missing database schema section"],
    })
    assert real_gap["missing_requirements"] == ["Missing database schema section"]


class _StaticManagerSynth(BaseManagerSynthesizer):
    def synthesize(self, task, manager, work, *, feedback="", previous=None):
        return {"kind": "deliverable", "content": "Verified webhook architecture with DLQ and HMAC.", "missing_requirements": []}


class _StaticRootSynth(BaseRootSynthesizer):
    def synthesize(self, task, root, snapshot):
        return "# Webhook Architecture\nComplete verified design with Exponential Backoff, DLQ, and HMAC-SHA256."


class _FlakyFinalReviewer(BaseFinalReviewer):
    def __init__(self, fail_times: int) -> None:
        self.fail_times = fail_times
        self.calls = 0

    def review(self, task, root_agent, manager_review_result):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise DecisionOutputError("Malformed final review JSON")
        return ReviewResult(ReviewDecision.PASS, root_agent.id, "Approved on retry", {"deliverable_usable": True})


class _StaticTriage(BaseTaskTriage):
    def triage(self, task):
        return TriageResult(
            task_id=task.id,
            objective=task.objective,
            required_capabilities=("architecture",),
            metadata={"required_manager_ids": ("mgr-1",)},
        )


class _StaticDecomposer(BaseTaskDecomposer):
    def decompose(self, task, manager, triage):
        return (Subtask(task.id, manager.id, "Design webhook delivery", id="sub-1", required_capabilities=("architecture",)),)


class _StaticSpecialistExecutor(BaseSpecialistExecutor):
    def execute(self, task, subtask, specialist):
        return AgentResult(
            agent_id=specialist.id,
            success=True,
            output="Specialist verified webhook architecture with DLQ and HMAC-SHA256.",
        )


def _make_simple_engine(final_reviewer: BaseFinalReviewer, *, manager_synth=None) -> tuple[AgentTree, Task]:
    root = RootAgent(id="root-1", name="Root", description="Lead", capabilities=("coordination",))
    mgr = ManagerAgent(id="mgr-1", name="Manager", description="Manage", capabilities=("architecture",))
    spec = SpecialistAgent(id="spec-1", name="Specialist", description="Design", capabilities=("architecture",))
    tree = AgentTree(
        root_agent=root,
        triage=_StaticTriage(),
        decomposer=_StaticDecomposer(),
        executor=_StaticSpecialistExecutor(),
        manager_reviewer=StaticManagerReviewer(ReviewDecision.PASS, "Verified"),
        manager_synthesizer=manager_synth or _StaticManagerSynth(),
        root_synthesizer=_StaticRootSynth(),
        final_reviewer=final_reviewer,
    )
    tree.register_manager(mgr)
    tree.register_specialist(mgr, spec)
    return tree, Task(objective="Design webhook delivery architecture")


def test_h4_final_review_retries_once_and_passes_on_transient_malformed_json() -> None:
    reviewer = _FlakyFinalReviewer(fail_times=1)
    engine, task = _make_simple_engine(reviewer)
    result = engine.run(task)
    assert result.success is True
    assert result.status is FinalStatus.COMPLETED
    assert reviewer.calls == 2
    assert any(ev.event_type == "orchestration.final_review_retry" for ev in result.trace.events)


def test_h4_final_review_graceful_fallback_delivers_valid_synthesis_with_warning_metadata() -> None:
    reviewer = _FlakyFinalReviewer(fail_times=5)
    engine, task = _make_simple_engine(reviewer)
    result = engine.run(task)
    assert result.success is True
    assert result.status is FinalStatus.COMPLETED
    assert "HMAC-SHA256" in (result.final_output or "")
    assert reviewer.calls == 2
    assert result.final_review.metadata.get("review_fallback") is True
    assert result.final_review.metadata.get("review_performed") is False
    assert any(ev.event_type == "orchestration.final_review_fallback" for ev in result.trace.events)


def test_h4_final_review_stays_fail_closed_when_required_manager_work_is_truly_missing() -> None:
    class _MissingReqManagerSynth(BaseManagerSynthesizer):
        def synthesize(self, task, manager, work, *, feedback="", previous=None):
            return {"kind": "handoff", "content": "Partial handoff.", "missing_requirements": ["Missing DLQ schema"]}

    reviewer = _FlakyFinalReviewer(fail_times=5)
    engine, task = _make_simple_engine(reviewer, manager_synth=_MissingReqManagerSynth())
    result = engine.run(task)
    assert result.success is False
    assert result.status is FinalStatus.FAILED
    assert result.metadata["candidate_selection"]["stop_reason"] == "review_unavailable"
