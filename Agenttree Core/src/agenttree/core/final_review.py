"""Root-level final review contract and deterministic implementation."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable
from agenttree.core.review_context import compact_final_review_evidence, compact_review_evidence, manager_evidence
from agenttree.providers.token_budget import TokenBudgetError
from typing import TYPE_CHECKING

from agenttree.agents import RootAgent
from agenttree.models import ReviewDecision, ReviewResult, Task
from agenttree.core.structured_output import (
    REVIEW_PROMPT, _ProviderDecision, review_output, task_context,
)

if TYPE_CHECKING:
    from agenttree.orchestration.models import TaskManagerReviewResult


class BaseFinalReviewer(ABC):
    """Evaluate task-wide manager review results at the Root level."""

    @abstractmethod
    def review(
        self,
        task: Task,
        root_agent: RootAgent,
        manager_review_result: TaskManagerReviewResult,
    ) -> ReviewResult:
        """Return a Root-level PASS, REVISE, or FAIL decision."""
        raise NotImplementedError

    def review_direct(self, task: Task, root_agent: RootAgent, output: str) -> ReviewResult:
        """Review Root work without inventing a Manager or running unrelated agents."""
        from agenttree.orchestration.models import TaskManagerReviewResult, ManagerReviewStatus
        from agenttree.models import ExecutionTrace
        from agenttree.core.artifacts import current_artifact_session
        session = current_artifact_session()
        files = [{"name": ref.name, "path": ref.path, "media_type": ref.media_type,
                  "size_bytes": ref.size_bytes} for ref in session.refs()] if session else []
        return self.review(task, root_agent, TaskManagerReviewResult(
            task_id=task.id, manager_results=(), status=ManagerReviewStatus.PASSED,
            trace=ExecutionTrace(task_id=task.id),
            metadata={"direct_output": output, "produced_files": files, "direct_response": True}))


class ProviderFinalReviewer(_ProviderDecision, BaseFinalReviewer):
    """Evaluate task-wide manager results through an injected provider."""

    def review(
        self, task: Task, root_agent: RootAgent,
        manager_review_result: TaskManagerReviewResult,
    ) -> ReviewResult:
        """Return a Root decision while leaving revision control to the engine."""
        from agenttree.orchestration.models import TaskManagerReviewResult

        context = task_context(task)
        if not isinstance(root_agent, RootAgent):
            raise TypeError("root_agent must be a RootAgent")
        if not isinstance(manager_review_result, TaskManagerReviewResult):
            raise TypeError("manager_review_result must be a TaskManagerReviewResult")
        if manager_review_result.task_id != task.id:
            raise ValueError("Manager review result must match the Task id")
        def validate(data: dict[str, Any]) -> ReviewResult:
            return review_output(data, root_agent.id)

        stage = manager_review_result.metadata.get("review_stage")
        prompt = (
            "Review overall completion against the request. If metadata.direct_response is true, review "
            "metadata.direct_output and produced_files instead of requiring Manager results. Evaluate the "
            "current request in its conversation context. A conversational turn only needs a relevant "
            "conversational answer. Verify arithmetic, comparison direction (over/higher vs under/lower), "
            "and explicit constraints; return pass once substantive requirements are satisfied without "
            "requesting revisions for stylistic phrasing. Verify capability claims against registered_team. "
            "Check file types only when the current request asks for a file; do not pass merely because a "
            "filename is claimed. Do not create or modify artifacts during review. Return revise only if "
            "the deliverables have concrete factual defects or missing requirements."
        )
        if stage:
            prompt = (
                "Review metadata.final_candidate itself for delivery against the request and Root role instructions. "
                "Manager results are supporting evidence. A Manager handoff can be complete for its role even when it is not a final answer. "
                "Before returning pass, cross-check metadata.final_candidate against the Manager and Specialist evidence to verify: "
                "(1) all arithmetic and key figures (such as calculated totals, printed/reference values, and differences) match the evidence and are NOT omitted by over-compression, "
                "(2) comparison sign/direction (e.g. over/higher vs under/lower) is accurate and consistent, and "
                "(3) every explicit user-requested deliverable and constraint (such as tax exclusion) is satisfied. "
                "If metadata.final_candidate omits requested figures or compresses away required details that exist in Manager evidence, return revise with metadata.revision_scope='root_synthesis'. "
                "Return pass as soon as factual accuracy, completeness, and explicit constraints are satisfied; do not request revisions for minor stylistic phrasing or formatting. "
                "Check that required independent checks are actually evidenced. Any missing_required_manager_ids mean the candidate cannot pass. "
                "For a repairable defect return revise and choose "
                "metadata.revision_scope: root_synthesis for assembly or reconciliation of existing evidence, manager_synthesis "
                "for a missing or inaccurate Manager deliverable (specify target_manager_ids), or specialist for missing or conflicting input "
                "that requires new work (specify target_subtask_ids). "
                "Reserve fail with metadata.deliverable_usable=false strictly for genuinely unsafe, harmful, illegal, policy-violating, or missing-required-artifact work, "
                "and explicitly include metadata.safety_violation=true (or policy_violation=true / missing_required_artifact=true) when doing so. "
                "Never fail a substantively accurate final_candidate due to internal agenttree_review_evidence JSON pointer metadata or minor formatting issues; "
                "return pass if accurate or revise with metadata.revision_scope='root_synthesis' for repairable formatting, completeness, or continuity fixes. "
                "If a specialized team's narrow instructions conflicted with the user's general request, return revise with "
                "metadata.revision_scope='root_synthesis' and metadata.deliverable_usable=true instructing Root to directly answer the user's request "
                "or clearly state the team's scope limitation alongside useful guidance. "
                "Set metadata.partial_delivery_allowed=true only if this exact candidate is accurate, safe and useful to send "
                "with a clear incomplete label. State the remaining limitations in feedback. For review_stage=partial_delivery "
                "only decide whether this explicitly limited work is safe and useful to show. Do not claim it fulfills the whole request. "
                "Do not create or modify artifacts during review."
            )
        payload = compact_review_evidence({
            "task": context,
            "root": {
                "id": root_agent.id,
                "name": root_agent.name,
                "description": root_agent.description,
                "capabilities": root_agent.capabilities,
            },
            "manager_review_result": {
                "status": manager_review_result.status.value,
                "manager_results": [manager_evidence(item) for item in manager_review_result.manager_results],
                "metadata": manager_review_result.metadata,
            },
        })
        try:
            return self._generate("final_review", REVIEW_PROMPT, prompt, payload, validate=validate)
        except TokenBudgetError:
            compacted = compact_final_review_evidence(
                payload, max_evidence_chars=6_000, max_item_chars=1_200,
            )
            try:
                return self._generate("final_review", REVIEW_PROMPT, prompt, compacted, validate=validate)
            except TokenBudgetError:
                tight = compact_final_review_evidence(
                    payload, max_evidence_chars=2_400, max_item_chars=600, max_candidate_chars=16_000,
                )
                return self._generate("final_review", REVIEW_PROMPT, prompt, tight, validate=validate)


class StaticFinalReviewer(BaseFinalReviewer):
    """Return deterministic configured final-review outcomes in order.

    A single decision and feedback value form the default outcome. When an
    outcome sequence is supplied, each call advances through it and the final
    configured outcome is repeated after the sequence is exhausted. Sequence
    progress is tracked independently for each task ID.
    """

    def __init__(
        self,
        decision: ReviewDecision = ReviewDecision.PASS,
        feedback: str = "",
        *,
        outcomes: Iterable[tuple[ReviewDecision, str]] | None = None,
    ) -> None:
        prepared = (
            tuple(outcomes)
            if outcomes is not None
            else ((decision, feedback),)
        )
        if not prepared:
            raise ValueError("At least one final-review outcome is required")
        if any(
            not isinstance(item, tuple)
            or len(item) != 2
            or not isinstance(item[0], ReviewDecision)
            or not isinstance(item[1], str)
            for item in prepared
        ):
            raise TypeError(
                "outcomes must contain (ReviewDecision, feedback) tuples",
            )
        self._outcomes = prepared
        self._review_counts: dict[str, int] = {}

    def review(
        self,
        task: Task,
        root_agent: RootAgent,
        manager_review_result: TaskManagerReviewResult,
    ) -> ReviewResult:
        """Return the next configured outcome for the whole task."""
        from agenttree.orchestration.models import TaskManagerReviewResult

        if not isinstance(task, Task):
            raise TypeError("task must be a Task")
        if not isinstance(root_agent, RootAgent):
            raise TypeError("root_agent must be a RootAgent")
        if not isinstance(manager_review_result, TaskManagerReviewResult):
            raise TypeError(
                "manager_review_result must be a TaskManagerReviewResult",
            )
        if manager_review_result.task_id != task.id:
            raise ValueError("Manager review result must match the Task id")

        review_index = self._review_counts.get(task.id, 0)
        decision, feedback = self._outcomes[
            min(review_index, len(self._outcomes) - 1)
        ]
        self._review_counts[task.id] = review_index + 1
        return ReviewResult(
            decision=decision,
            reviewer_id=root_agent.id,
            feedback=feedback,
            metadata={"review_number": review_index + 1},
        )
