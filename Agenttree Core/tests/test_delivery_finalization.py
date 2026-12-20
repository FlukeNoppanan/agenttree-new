"""Regression for reviewed handoffs without a user-facing deliverable."""

import json
from pathlib import Path
import subprocess
import sys
from threading import Event
from datetime import datetime, timedelta, timezone

import pytest

from agenttree import AgentTree, AgentTreeConfig, ManagerAgent, RootAgent, SpecialistAgent, Task
from agenttree.core import BaseSpecialistExecutor, BaseTaskDecomposer, ProviderFinalReviewer, ProviderRootSynthesizer, ProviderTaskTriage, StaticManagerReviewer
from agenttree.core.execution_runtime import ExecutionRuntime
from agenttree.core.execution_store import ExecutionState, SQLiteExecutionStore
from agenttree.core.manager_output import ProviderManagerSynthesizer
from agenttree.models import AgentResult, ExecutionMode, Subtask
from agenttree.orchestration.backends import LangGraphOrchestrationBackend, SequentialOrchestrationBackend
from agenttree.orchestration.models import FinalStatus
from agenttree.providers import BaseProvider, ProviderConfig, ProviderResponse
from agenttree.providers.exceptions import ProviderUnavailableError


FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "runtime-delivery-handoff.json").read_text())


class DeliveryProvider(BaseProvider):
    def __init__(self, scenario, requests):
        super().__init__(ProviderConfig("delivery-fixture", model="fixture"))
        self.scenario = scenario
        self.requests = requests
        self.review_calls = 0
        self.verification_syntheses = 0

    def generate(self, request):
        strategy = request.metadata["strategy"]
        context = request.context
        self.requests.append((strategy, context))
        if strategy == "triage":
            output = {"objective": FIXTURE["objective"], "required_capabilities": ["preparation"],
                      "required_manager_ids": ["verification-manager"]}
        elif strategy == "manager_synthesis":
            manager_id = context["manager"]["id"]
            if self.scenario == "deadline":
                assert any(item["accepted_outputs"] for item in context["reviewed_subtasks"])
            else:
                assert all(item["accepted_outputs"] for item in context["reviewed_subtasks"])
            if manager_id == "verification-manager":
                self.verification_syntheses += 1
                if self.scenario == "manager_failure":
                    raise ProviderUnavailableError("Fixture Manager synthesis unavailable")
            handoff = manager_id == "prep-manager" and self.scenario != "provider_failure"
            missing = self.scenario == "manager_recovery" and manager_id == "verification-manager" and self.verification_syntheses == 1
            output = {"kind": "handoff" if handoff else "deliverable", "content": "Reviewed preparation handoff"
                      if handoff else FIXTURE["partial_answer"], "missing_requirements": ["Independent verification remains"] if missing else []}
        elif strategy == "root_synthesis":
            assert "status" not in context  # A provisional Result is never a runtime status assertion.
            if self.scenario == "provider_failure":
                return ProviderResponse(content="Truncated draft", finish_reason="length",
                                        provider=self.name, model=self.config.model)
            assert all(item.get("manager_output") or item.get("synthesis_error") for item in context["managers"])
            output = FIXTURE["assembled_answer"]
            if self.scenario == "runtime_status_conflict" and not context.get("revision_feedback"):
                output += "\n\nThe final status in your input is marked as `status: failed`."
            if context.get("revision_feedback"):
                output += "\n\nCorrection applied from reviewed material."
        elif strategy == "final_review":
            self.review_calls += 1
            seen = context["manager_review_result"]
            metadata = seen["metadata"]
            assert seen["manager_results"][0]["manager_output"]["kind"] in {"handoff", "deliverable"}
            assert metadata["review_stage"] in ("final_delivery", "partial_delivery")
            assert metadata["final_candidate"]
            output = {"decision": "pass", "feedback": "Complete and verified"}
            if self.scenario == "provider_failure":
                assert metadata["review_stage"] == "partial_delivery"
                output = {"decision": "revise", "feedback": "The final plan could not be assembled",
                          "metadata": {"partial_delivery_allowed": True}}
            elif self.scenario == "hard_fail":
                output = {"decision": "fail", "feedback": "The work cannot safely be used",
                          "metadata": {"deliverable_usable": False}}
            elif self.scenario not in ("complete", "deadline", "manager_failure", "manager_recovery", "runtime_status_conflict") and self.review_calls == 1:
                directives = {
                    "manager_only": {"revision_scope": "manager_synthesis", "target_manager_ids": ["prep-manager"]},
                    "specialist_changed": {"revision_scope": "specialist", "target_subtask_ids": ["inventory"]},
                    "specialist_unchanged": {"revision_scope": "specialist", "target_subtask_ids": ["inventory"]},
                    "root_only": {"revision_scope": "root_synthesis"},
                    "budget": {"revision_scope": "root_synthesis", "partial_delivery_allowed": True},
                }
                output = {"decision": "revise", "feedback": FIXTURE["initial_root_feedback"],
                          "metadata": directives[self.scenario]}
        else:
            raise AssertionError(f"Unexpected provider strategy {strategy}")
        return ProviderResponse(content=json.dumps(output) if isinstance(output, dict) else output,
                                provider=self.name, model=self.config.model)


class DeliveryWork(BaseTaskDecomposer):
    def decompose(self, task, manager, triage):
        ids = ("inventory", "constraints") if manager.id == "prep-manager" else ("verification",)
        return tuple(Subtask(task.id, manager.id, item, id=item, required_capabilities=("work",),
                             depends_on=("inventory",) if item == "constraints" else ()) for item in ids)


class DeliveryExecutor(BaseSpecialistExecutor):
    def __init__(self, scenario, calls):
        self.scenario = scenario
        self.calls = calls

    def execute(self, task, subtask, specialist):
        self.calls.append(subtask.id)
        result = FIXTURE["reviewed_work"][subtask.id]
        if subtask.id == "inventory" and subtask.metadata.get("revision") and self.scenario == "specialist_changed":
            result += " A missing resource was added to the inventory."
        return AgentResult(specialist.id, True, result)


def build_delivery(scenario="complete", *, backend=None, revisions=1, requests=None, specialist_calls=None):
    provider = DeliveryProvider(scenario, [] if requests is None else requests)
    runtime = AgentTree(
        root_agent=RootAgent(name="Root", id="root"), triage=ProviderTaskTriage(provider),
        decomposer=DeliveryWork(), manager_reviewer=StaticManagerReviewer(), final_reviewer=ProviderFinalReviewer(provider),
        root_synthesizer=ProviderRootSynthesizer(provider), manager_synthesizer=ProviderManagerSynthesizer(provider),
        executor=DeliveryExecutor(scenario, [] if specialist_calls is None else specialist_calls),
        config=AgentTreeConfig(routing_policy="minimal", max_manager_revisions=0, max_final_revisions=revisions),
        orchestration_backend=backend,
    )
    for key, capability in (("prep-manager", "preparation"), ("verification-manager", "verification")):
        manager = ManagerAgent(name=key, id=key, capabilities=(capability,))
        runtime.register_manager(manager)
        runtime.register_specialist(manager, SpecialistAgent(name=key + " specialist", id=key + "-worker", capabilities=("work",)))
    return runtime


def task(mode=ExecutionMode.FAST):
    return Task(objective=FIXTURE["objective"], execution_mode=mode)


@pytest.mark.parametrize("backend", [SequentialOrchestrationBackend, LangGraphOrchestrationBackend])
@pytest.mark.parametrize("mode", list(ExecutionMode))
def test_deliverable_is_synthesized_then_reviewed_on_each_backend(backend, mode):
    requests, calls = [], []
    runtime = build_delivery(backend=backend(), requests=requests, specialist_calls=calls)
    result = runtime.run(task(mode))
    assert result.success and result.final_output == FIXTURE["assembled_answer"]
    assert calls == ["inventory", "constraints", "verification"]
    assert [name for name, _ in requests] == ["triage", "manager_synthesis", "manager_synthesis", "root_synthesis", "final_review"]
    assert requests[-1][1]["manager_review_result"]["metadata"]["final_candidate"] == result.final_output
    assert [item.metadata["manager_output"]["kind"] for item in result.manager_results] == ["handoff", "deliverable"]


@pytest.mark.parametrize("backend", [SequentialOrchestrationBackend, LangGraphOrchestrationBackend])
def test_budget_reserves_review_time_without_approving_deferred_work(backend, monkeypatch):
    from agenttree.core import execution_control
    from dataclasses import replace

    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    now = [start]
    monkeypatch.setattr(execution_control, "_utc_now", lambda: now[0])
    requests, calls = [], []
    runtime = build_delivery("deadline", backend=backend(), revisions=0, requests=requests, specialist_calls=calls)
    original = runtime._executor.execute

    def slow_first(*args):
        outcome = original(*args)
        now[0] = start + timedelta(seconds=45)
        return outcome

    monkeypatch.setattr(runtime._executor, "execute", slow_first)
    control = execution_control.ExecutionControl(Event(), start + timedelta(seconds=70))
    result = runtime.run(replace(task(), metadata={"require_team_execution": True}), _control=control)
    assert calls == ["inventory"]
    assert any(event.event_type == "subtask.dependency.deferred" for event in result.trace.events)
    assert "final_review" in [name for name, _ in requests]
    assert not result.success and result.final_output is None
    assert control.deadline_at == start + timedelta(seconds=70)


@pytest.mark.parametrize(("scenario", "specialists", "manager_calls"), [
    ("manager_only", ["inventory", "constraints", "verification"], ["prep-manager", "verification-manager", "prep-manager"]),
    ("specialist_changed", ["inventory", "constraints", "verification", "inventory", "constraints"], ["prep-manager", "verification-manager", "prep-manager"]),
    ("specialist_unchanged", ["inventory", "constraints", "verification", "inventory"], ["prep-manager", "verification-manager", "prep-manager"]),
    ("root_only", ["inventory", "constraints", "verification"], ["prep-manager", "verification-manager"]),
])
def test_revisions_touch_only_the_affected_work(scenario, specialists, manager_calls):
    requests, calls = [], []
    runtime = build_delivery(scenario, requests=requests, specialist_calls=calls)
    result = runtime.run(task())
    assert result.success and result.revision_count == 1
    assert "Correction applied" in result.final_output
    assert calls == specialists
    assert [data["manager"]["id"] for name, data in requests if name == "manager_synthesis"] == manager_calls
    assert [name for name, _ in requests[-2:]] == ["root_synthesis", "final_review"]


@pytest.mark.parametrize("revisions", [0, 1])
@pytest.mark.parametrize("backend", [SequentialOrchestrationBackend(), LangGraphOrchestrationBackend()])
def test_false_runtime_failure_cannot_pass_delivery_even_when_reviewer_passes(backend, revisions):
    requests, calls = [], []
    runtime = build_delivery("runtime_status_conflict", backend=backend, revisions=revisions,
                             requests=requests, specialist_calls=calls)
    result = runtime.run(task())
    assert result.success == bool(revisions)
    assert len(result.final_reviews) == revisions + 1
    assert calls == ["inventory", "constraints", "verification"]
    assert result.partial_output is None
    if revisions:
        assert "Correction applied" in result.final_output
        assert "status: failed" not in result.final_output
    else:
        assert result.final_output is None
        assert result.metadata["candidate_selection"]["stop_reason"] == "runtime_status_conflict"


def test_scoped_failure_and_fenced_examples_remain_deliverable():
    from agenttree.core.result_integrity import claims_runtime_failure

    assert not claims_runtime_failure("The pressure test failed. The replacement met the load target.\n```yaml\nstatus: failed\n```")
    assert not claims_runtime_failure("## Pressure test\nStatus: failed\n\n## Replacement\nStatus: passed")
    assert claims_runtime_failure("The current execution has failed.")


@pytest.mark.parametrize("scenario", ["budget", "provider_failure"])
def test_explicit_partial_delivery_is_durable_and_never_completed(scenario, tmp_path):
    runtime = build_delivery(scenario, revisions=0)
    store = SQLiteExecutionStore(str(tmp_path / "run.db"))
    worker = ExecutionRuntime(store, max_workers=1)
    try:
        run = runtime.start(task(), runtime=worker)
        result = run.result(timeout=10)
        assert result.status is FinalStatus.PARTIAL and not result.success and result.final_output is None
        assert result.partial_output and result.metadata["partial_delivery"]["limitations"]
        assert result.revision_count == 0 and run.status().state is ExecutionState.FAILED
        assert len(result.final_reviews) == 1
        events = {item.event.event_type for item in run.events(limit=500)}
        assert "output.partial.available" in events and "output.final.available" not in events
        assert store.load_checkpoint(result.task_id).sequence == 5
        assert result.metadata["candidate_selection"]["stop_reason"] == ("revision_budget" if scenario == "budget" else "synthesis_unavailable")
    finally:
        worker.shutdown()
    restarted = ExecutionRuntime(store, max_workers=1)
    try:
        assert restarted.handle(result.task_id).result().partial_output == result.partial_output
    finally:
        restarted.shutdown()


def test_terminal_reject_is_not_revised_or_published():
    requests = []
    result = build_delivery("hard_fail", requests=requests).run(task())
    assert not result.success and not result.final_output and not result.partial_output
    assert result.revision_count == 0 and result.metadata["candidate_selection"]["stop_reason"] == "review_ended"
    assert sum(name == "final_review" for name, _ in requests) == 1


def test_missing_required_manager_prevents_a_final_pass():
    result = build_delivery("manager_failure", revisions=0).run(task())
    assert result.final_review.decision.value == "pass"
    assert not result.success and not result.final_output
    assert result.metadata["candidate_selection"]["stop_reason"] == "revision_budget"
    assert result.manager_results[1].metadata["synthesis_error"] == "ProviderUnavailableError"


def test_structural_gate_repairs_only_missing_manager_output_despite_provider_pass():
    requests, calls = [], []
    result = build_delivery("manager_recovery", requests=requests, specialist_calls=calls).run(task())
    assert result.success and result.revision_count == 1
    assert calls == ["inventory", "constraints", "verification"]
    assert [data["manager"]["id"] for name, data in requests if name == "manager_synthesis"] == [
        "prep-manager", "verification-manager", "verification-manager"]
    assert any(item.event_type == "delivery.requirements.missing" for item in result.trace.events)


def crash_after_manager_synthesis(path):
    from tests.test_operation_journal import ExitAfterOperation
    ExitAfterOperation.target = "manager:prep-manager:synthesis:0"
    worker = ExecutionRuntime(ExitAfterOperation(path), max_workers=1)
    worker.submit(build_delivery(), Task(id="recover-handoff", objective=FIXTURE["objective"]))
    Event().wait(10)


def test_process_restart_reuses_review_and_manager_synthesis(tmp_path):
    path = tmp_path / "abrupt-exit.db"
    command = "import sys; from tests.test_delivery_finalization import crash_after_manager_synthesis; crash_after_manager_synthesis(sys.argv[1])"
    subprocess.run([sys.executable, "-c", command, str(path)], cwd=Path(__file__).parents[1], timeout=8, check=True)
    store = SQLiteExecutionStore(str(path))
    assert store.load_checkpoint("recover-handoff").phase == "manager_review"
    requests, calls = [], []
    worker = ExecutionRuntime(store, max_workers=1)
    try:
        recovered = worker.recover("recover-handoff", build_delivery(requests=requests, specialist_calls=calls))
        result = recovered.result(timeout=10)
        assert result.success and result.final_output == FIXTURE["assembled_answer"]
        assert calls == []
        assert [data["manager"]["id"] for name, data in requests if name == "manager_synthesis"] == ["verification-manager"]
        assert recovered.status().metrics["operations_reused"] >= 1
    finally:
        worker.shutdown()


def test_root_pass_cannot_approve_missing_explicit_json_fields():
    requests, calls = [], []
    tree = build_delivery('complete', backend=SequentialOrchestrationBackend(), revisions=0,
                          requests=requests, specialist_calls=calls)
    job = task(ExecutionMode.FAST)
    job.objective += ' Return a final JSON object with exactly keys subtotal,total.'
    result = tree.run(job)
    assert not result.success and result.final_output is None
    assert any(event.event_type == 'delivery.deterministic_validation_failed' for event in result.trace.events)


def test_hierarchical_deep_deterministic_revision_strips_praising_pass_feedback_and_recovers():
    """Reproduce live hierarchical_deep incident 35d00b83: verbose candidate + praising PASS -> clean revision -> COMPLETED."""
    from agenttree.core.result_integrity import deterministic_acceptance_issues

    prompt = "Calculate 17 + 26. Answer with only the number."
    probe_task = Task(id="probe-numeric", objective=prompt)
    fmt_issues = deterministic_acceptance_issues(probe_task, "43\n\nStep-by-step: 17 + 26 = 43.")
    assert fmt_issues and "Return ONLY the bare numeric value" in fmt_issues[0]
    val_issues = deterministic_acceptance_issues(probe_task, "44")
    assert val_issues and "does not match the independently evaluated arithmetic expression" in val_issues[0]
    assert deterministic_acceptance_issues(probe_task, "43") == []

    praising_feedback = (
        "The final candidate '43' correctly computes 17 + 26 and strictly adheres to the instruction "
        "to 'Answer with only the number.' The deliverable is accurate, safe, and useful."
    )
    observed_root_synthesis: list[tuple[str, dict]] = []

    class _DeepNumericProvider(BaseProvider):
        def __init__(self) -> None:
            super().__init__(ProviderConfig("deep-numeric-fixture", model="fixture"))
            self.root_calls = 0

        def generate(self, request):
            strategy = request.metadata["strategy"]
            context = request.context
            if strategy == "root_planning":
                output = {"delegate": True, "decision_reason": "independent_verification"}
            elif strategy == "triage":
                output = {"objective": prompt, "required_capabilities": ["verification"]}
            elif strategy == "manager_synthesis":
                output = {"kind": "deliverable", "content": "Verified calculation: 17 + 26 = 43.", "missing_requirements": []}
            elif strategy == "root_synthesis":
                self.root_calls += 1
                observed_root_synthesis.append((request.system_prompt or "", dict(context)))
                if self.root_calls == 1:
                    output = "43\n\nStep-by-step breakdown: 17 + 26 = 43."
                else:
                    # Revision 1 must receive clean deterministic remediation without praising PASS text.
                    assert "strictly adheres" not in context.get("revision_feedback", "")
                    assert "Return ONLY the bare numeric value" in context.get("revision_feedback", "")
                    assert "Step-by-step breakdown" in context.get("previous_candidate", "")
                    assert "Mandatory revision feedback to fix in this response:" in (request.system_prompt or "")
                    output = "43"
            elif strategy == "final_review":
                output = {"decision": "pass", "feedback": praising_feedback}
            else:
                raise AssertionError(f"Unexpected strategy {strategy}")
            return ProviderResponse(
                content=json.dumps(output) if isinstance(output, dict) else output,
                provider=self.name,
                model=self.config.model,
            )

    class _CalcDecomposer(BaseTaskDecomposer):
        def decompose(self, task_obj, manager, triage):
            return (Subtask(task_obj.id, manager.id, "Compute and verify 17 + 26", id="calc-1", required_capabilities=("math",)),)

    class _CalcExecutor(BaseSpecialistExecutor):
        def execute(self, task_obj, subtask, specialist):
            return AgentResult(specialist.id, True, "17 + 26 = 43 (independently verified).")

    provider = _DeepNumericProvider()
    root = RootAgent(id="root-deep", name="Root Coordinator")
    manager = ManagerAgent(id="mgr-deep", name="Planning Manager", capabilities=("verification",))
    specialist = SpecialistAgent(id="spec-deep", name="Verification Specialist", capabilities=("math",))
    manager.register_specialist(specialist)

    tree = AgentTree(
        root_agent=root,
        triage=ProviderTaskTriage(provider),
        decomposer=_CalcDecomposer(),
        executor=_CalcExecutor(),
        manager_reviewer=StaticManagerReviewer(),
        final_reviewer=ProviderFinalReviewer(provider),
        manager_synthesizer=ProviderManagerSynthesizer(provider),
        root_synthesizer=ProviderRootSynthesizer(provider),
        orchestration_backend=SequentialOrchestrationBackend(),
        config=AgentTreeConfig(max_final_revisions=1),
    )
    tree.register_manager(manager)
    tree.register_provider(provider)
    for agent in (root, manager):
        tree.bind_provider(agent, provider, model="fixture")

    job = Task(
        id="hierarchical-deep-numeric-recovery",
        objective=prompt,
        execution_mode=ExecutionMode.DEEP,
        metadata={"require_team_execution": True},
    )
    result = tree.run(job)

    assert result.success is True
    assert result.status is FinalStatus.COMPLETED
    assert result.final_output == "43"
    assert result.revision_count == 1
    assert len(observed_root_synthesis) == 2
    rev_events = [e for e in result.trace.events if e.event_type == "orchestration.final_review_revision_requested"]
    assert len(rev_events) == 1
    assert "strictly adheres" not in rev_events[0].metadata["feedback"]
    assert "Return ONLY the bare numeric value" in rev_events[0].metadata["feedback"]
    assert any(e.event_type == "orchestration.final_review_passed" for e in result.trace.events)
