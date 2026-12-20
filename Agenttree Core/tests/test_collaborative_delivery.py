"""Deterministic coverage for bounded improvement, selection, and delivery."""

from datetime import datetime, timedelta, timezone
from threading import Event

import pytest

from agenttree import AgentTreeConfig, Task
from agenttree.core import ExecutionRuntime, StaticFinalReviewer, StaticManagerReviewer
from agenttree.core.execution_runtime import ExecutionFailed
from agenttree.core.execution_store import SQLiteExecutionStore
from agenttree.core.root import BaseRootSynthesizer
from agenttree.models import ReviewDecision
from agenttree.providers import MockProvider, ProviderResponse
from agenttree.providers.exceptions import ProviderAuthenticationError, ProviderInvalidRequestError
from tests.test_root_runtime import bind_workers, make_tree
from tests.test_routing_dependencies import Reviewer, tree as dependency_tree


class RevisionProvider(MockProvider):
    def __init__(self, revised):
        super().__init__(response_content="Initial complete floor plan")
        self.revised = revised

    def generate(self, request):
        result = super().generate(request)
        revision = request.context["subtask"]["metadata"].get("revision")
        if revision is None:
            return result
        assert revision["feedback"] == "Check the width of the doorway."
        assert "Initial complete floor plan" in revision["previous_work"]["excerpt"]
        if isinstance(self.revised, Exception):
            raise self.revised
        return ProviderResponse(self.revised, self.name, "fixture")


@pytest.mark.parametrize("revised", ["Doorway only", ProviderInvalidRequestError("fixture")])
def test_earlier_coherent_candidate_survives_regression_and_restart(tmp_path, revised):
    root = StaticFinalReviewer(outcomes=((ReviewDecision.REVISE, "Check the width of the doorway."),
                                         (ReviewDecision.FAIL, "Later work omitted important sections.")))
    tree, workers = make_tree(final_reviewer=root)
    provider = RevisionProvider(revised)
    bind_workers(tree, workers, provider)
    task = Task("Provide the floor plan.")
    path = tmp_path / "execution.sqlite"
    runtime = ExecutionRuntime(SQLiteExecutionStore(path))
    try:
        handle = runtime.submit(tree, task)
        result = handle.result(timeout=5)
        assert result.status.value == "completed"
        assert result.final_output == "Initial complete floor plan"
        assert result.final_reviews[-1].decision is ReviewDecision.FAIL
        assert result.metadata["candidate_selection"]["selected_round"] == 0
        assert result.revisions[0].manager_review_result is not None
        assert len(provider.requests) == 2
    finally:
        runtime.shutdown()
    reopened = ExecutionRuntime(SQLiteExecutionStore(path))
    try:
        recovered = reopened.handle(task.id).result(timeout=0)
        assert recovered.final_output == result.final_output
        assert recovered.metadata["initial_manager_results"]
        assert recovered.revisions[0].feedback == "Check the width of the doorway."
    finally:
        reopened.shutdown()


def test_root_can_prefer_earlier_candidate_on_a_tied_review():
    class EvidenceReviewer(StaticFinalReviewer):
        def review(self, *args):
            review = super().review(*args)
            snapshot = args[2].metadata.get("comparison_candidate")
            if snapshot:
                assert "Initial complete floor plan" in snapshot["excerpt"]
                review.metadata["preferred_revision"] = 0
            return review

    tree, workers = make_tree(final_reviewer=EvidenceReviewer(ReviewDecision.REVISE, "Check the width of the doorway."))
    bind_workers(tree, workers, RevisionProvider("Doorway plus annotation"))
    result = tree.run(Task("Provide the floor plan."))
    assert result.final_output == "Initial complete floor plan"


def test_related_same_manager_findings_are_bounded_revision_context():
    tree, executor = dependency_tree(depends=False, reviewer=Reviewer())
    result = tree.run(Task("Use the linked evidence."))
    assert result.success
    revision = next(metadata["revision"] for _, metadata, _ in executor.calls if metadata.get("revision"))
    assert revision["related_findings"][0]["subtask_id"] == "child"
    assert "initial evidence" in revision["related_findings"][0]["evidence"]["excerpt"]
    assert [subtask for subtask, _, _ in executor.calls].count("child") == 1


class SlowSynthesis(BaseRootSynthesizer):
    def __init__(self):
        self.started = Event()
        self.release = Event()
        self.calls = 0

    def synthesize(self, task, root, result):
        self.calls += 1
        self.started.set()
        self.release.wait(3)
        return "Too late"


@pytest.mark.parametrize("expire_at_commit", [False, True], ids=["watchdog", "journal_commit"])
def test_deadline_returns_only_candidate_committed_before_hard_limit(tmp_path, monkeypatch, expire_at_commit):
    from agenttree.core import execution_control, execution_runtime, execution_store

    # Move the UTC clock across the same hard limit only after synthesis starts.
    # Setup and SQLite fsync scheduling are independent of the boundary under test.
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for module, attribute in ((execution_control, "_utc_now"), (execution_runtime, "utc_now"),
                              (execution_store, "utc_now")):
        monkeypatch.setattr(module, attribute, lambda: now)
    slow = SlowSynthesis()
    tree, workers = make_tree(synthesizer=slow)
    worker = MockProvider(response_content="Complete reviewed brief")
    bind_workers(tree, workers, worker)
    class DeadlineStore(SQLiteExecutionStore):
        def transition_operation(self, execution_id, operation_key, expected_version, state, **kwargs):
            nonlocal now
            if expire_at_commit and state.value == "committed":
                operation = self.get_operation(execution_id, operation_key)
                if operation.operation_type == "root.synthesis":
                    now += timedelta(milliseconds=500)
            return super().transition_operation(execution_id, operation_key, expected_version, state, **kwargs)

    runtime = ExecutionRuntime(DeadlineStore(tmp_path / "deadline.sqlite"))
    try:
        handle = runtime.submit(tree, Task("Provide a brief."), timeout=0.5)
        assert slow.started.wait(2)
        assert any(op.operation_type == "result.delivery_candidate" and op.state.value == "committed"
                   for op in handle.operations())
        if expire_at_commit:
            slow.release.set()
        else:
            now += timedelta(milliseconds=500)
        result = handle.result(timeout=2)
        assert result.final_output == "Complete reviewed brief"
        assert result.metadata["termination_reason"] == "deadline"
        assert handle.status().state.value == "completed"
        assert slow.calls == len(worker.requests) == 1
        assert any(row.event.event_type == "execution.deadline.reached" for row in handle.events())
        slow.release.set()
        runtime.shutdown()
        assert handle.result(timeout=0).final_output == "Complete reviewed brief"
        synthesis = [op for op in handle.operations() if op.operation_type == "root.synthesis"]
        assert [op.state.value for op in synthesis] == ["cancelled"]
    finally:
        slow.release.set()
        runtime.shutdown()


def test_provider_authorization_error_is_never_treated_as_quality_dissatisfaction():
    class DeniedSynthesis(BaseRootSynthesizer):
        def synthesize(self, task, root, result):
            raise ProviderAuthenticationError("fixture permission revoked")

    tree, workers = make_tree(synthesizer=DeniedSynthesis())
    bind_workers(tree, workers, MockProvider(response_content="Coherent draft"))
    runtime = ExecutionRuntime()
    try:
        handle = runtime.submit(tree, Task("Provide a brief."))
        with pytest.raises(ExecutionFailed, match="ProviderAuthenticationError"):
            handle.result(timeout=4)
        assert handle.status().state.value == "failed"
    finally:
        runtime.shutdown()


def test_budget_exhaustion_skips_unnecessary_synthesis_round():
    slow = SlowSynthesis()
    tree, workers = make_tree(synthesizer=slow, final_reviewer=StaticFinalReviewer(ReviewDecision.REVISE))
    tree._config = AgentTreeConfig(max_final_revisions=0)
    bind_workers(tree, workers, MockProvider(response_content="Complete brief"))
    result = tree.run(Task("Provide a brief."))
    assert result.final_output == "Complete brief"
    assert result.metadata["candidate_selection"]["stop_reason"] == "revision_budget"
    assert slow.calls == 0


def test_root_does_not_record_a_revision_that_never_started():
    tree, executor = dependency_tree(
        depends=False, final=StaticFinalReviewer(ReviewDecision.REVISE, "General feedback.")
    )
    result = tree.run(Task("Report the findings."))
    assert result.success and result.revision_count == 0
    assert result.metadata["candidate_selection"]["stop_reason"] == "no_targeted_work"
    assert len(executor.calls) == 2
    assert not result.trace.events_by_type("orchestration.final_revision_started")
