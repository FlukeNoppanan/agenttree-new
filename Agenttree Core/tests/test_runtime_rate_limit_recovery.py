"""The 429 occurs after Manager review, inside one durable provider operation."""
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
import os
import subprocess
import sys
from threading import Event
from types import SimpleNamespace

import pytest

from agenttree import AgentTree, AgentTreeConfig, ManagerAgent, RootAgent, SpecialistAgent, Task
from agenttree.core import (
    ExecutionRuntime, InMemoryExecutionStore, SQLiteExecutionStore,
    ProviderFinalReviewer, ProviderManagerReviewer, ProviderRootPlanner,
    ProviderRootSynthesizer, ProviderTaskDecomposer, RuleBasedTaskTriage,
)
from agenttree.core.execution_runtime import ExecutionFailed
from agenttree.core.execution_store import OperationState
from agenttree.models import ReviewDecision
from agenttree.orchestration.backends import LangGraphOrchestrationBackend
from agenttree.providers import BaseProvider, ProviderConfig, ProviderResponse
from agenttree.providers.exceptions import normalize_provider_error
from agenttree.providers.traffic import GovernedProvider, ProviderRequestGovernor, TrafficPolicy, traffic_context


@contextmanager
def runtime_using(store):
    runtime = ExecutionRuntime(store)
    try:
        yield runtime
    finally:
        runtime.shutdown()

def rate_limit(seconds=60):
    return normalize_provider_error(SimpleNamespace(
        status_code=429, headers={"Retry-After": str(seconds)},
        body={"error": {"message": "Tokens per minute (TPM) exceeded"}}))


class Script(BaseProvider):
    def __init__(self, calls, clock, failures, wait=60):
        super().__init__(ProviderConfig("incident-provider", model="fixture-review"))
        self.calls, self.clock, self.failures, self.wait = calls, clock, failures, wait
        self.attempts = []

    def generate(self, request):
        stage = request.metadata.get("strategy", "specialist")
        self.calls(stage)
        if stage == "final_review":
            self.attempts.append(self.clock())
            if len(self.attempts) <= self.failures:
                raise rate_limit(self.wait)
        payloads = {
            "root_planning": '{"delegate":true,"decision_reason":"dependencies"}',
            "decomposition": '{"subtasks":[{"objective":"Define API","required_capabilities":["backend"]},'
                             '{"objective":"Build UI contract","required_capabilities":["frontend"],"depends_on":[0]}]}',
            "manager_review": '{"decision":"pass","feedback":"Evidence checked"}',
            "final_review": '{"decision":"pass","feedback":"Requirements checked"}',
            "specialist": "Accepted evidence",
            "root_synthesis": "API contract then UI that follows that contract.",
        }
        return ProviderResponse(payloads[stage], self.name, self.config.model)


def build_tree(calls, *, clock, failures, wait=60, backend=None, observer=None, token_budget=None, final_reviewer=None):
    raw = Script(calls, clock, failures, wait)

    class ObservedProvider(GovernedProvider):
        def generate(self, request):
            with traffic_context(observer=observer):
                return super().generate(request)

    provider = ObservedProvider(raw, key="runtime-incident", governor=ProviderRequestGovernor(clock=clock),
                                policy=TrafficPolicy(queue_seconds=600, retries=2),
                                policy_source={"queue_seconds": "provider", "provider_retries": "default"},
                                token_budget=token_budget)
    tree = AgentTree(root_agent=RootAgent(id="root", name="Root"),
        config=AgentTreeConfig(agent_turn_timeout=900, provider_streaming=False),
        triage=RuleBasedTaskTriage({}, fallback_capabilities=("delivery",)),
        root_planner=ProviderRootPlanner(provider), decomposer=ProviderTaskDecomposer(provider),
        manager_reviewer=ProviderManagerReviewer(provider), final_reviewer=(final_reviewer or ProviderFinalReviewer)(provider),
        root_synthesizer=ProviderRootSynthesizer(provider), orchestration_backend=backend)
    manager = ManagerAgent(id="manager", name="Manager", capabilities=("delivery",))
    tree.register_manager(manager)
    tree.register_provider(provider)
    for capability in ("backend", "frontend"):
        worker = SpecialistAgent(id=capability, name=capability, capabilities=(capability,))
        tree.register_specialist(manager, worker)
        tree.bind_provider(worker, provider)
    return tree, raw


@pytest.mark.parametrize("ceiling", [None, 32768])
def test_large_final_review_has_real_manager_checkpoint_and_no_specialist_replay(ceiling):
    from dataclasses import replace
    from agenttree.providers.token_budget import TokenBudget

    class LargeReview(ProviderFinalReviewer):
        def review(self, task, root_agent, manager_review_result):
            evidence = {"fixture_attachment": "evidence-" * 4200}
            return super().review(task, root_agent, replace(manager_review_result,
                metadata={**manager_review_result.metadata, **evidence}))

    calls = Counter()
    store = InMemoryExecutionStore()
    tree, _ = build_tree(lambda stage: calls.update([stage]), clock=lambda: 100.0, failures=0,
        token_budget=TokenBudget(context=131072, completion=40960, local_context_ceiling=ceiling),
        final_reviewer=LargeReview)
    with runtime_using(store) as runtime:
        handle = runtime.submit(tree, Task("Coordinate API and UI", execution_mode="deep"), timeout=60)
        if ceiling:
            with pytest.raises(ExecutionFailed):
                handle.result(timeout=5)
            assert store.load_checkpoint(handle.execution_id).phase == "manager_review"
            assert calls["final_review"] == calls["root_synthesis"] == 0
        else:
            assert handle.result(timeout=5).final_review.decision is ReviewDecision.PASS
            assert calls["final_review"] == calls["root_synthesis"] == 1
        events = [row.event for row in handle.events(limit=1000)]
        assert any(event.event_type == "execution.checkpoint.saved" and event.metadata.get("phase") == "manager_review"
                   for event in events)
        assert calls["specialist"] == 2 and calls["manager_review"] == 2


@pytest.mark.parametrize("backend", [None, "langgraph"])
def test_recovery_retries_only_root_review_with_sixty_second_cooldown(backend):
    now = [100.0]
    calls = Counter()
    waits = []

    def observe(event, data):
        if event == "wait.started":
            waits.append((data["wait_seconds"], data["attempt"], data["queue_seconds"]))
            now[0] += data["wait_seconds"]

    if backend:
        pytest.importorskip("langgraph")
        backend = LangGraphOrchestrationBackend()
    tree, provider = build_tree(lambda role: calls.update([role]), clock=lambda: now[0],
                                failures=1, backend=backend, observer=observe)
    store = InMemoryExecutionStore()
    with runtime_using(store) as runtime:
        handle = runtime.submit(tree, Task("Coordinate API and UI", execution_mode="deep"), timeout=300)
        result = handle.result(timeout=5)
        assert result.success and result.final_output == "API contract then UI that follows that contract."
        assert result.final_review.decision is ReviewDecision.PASS
        assert calls == {"root_planning":1, "decomposition":1, "specialist":2,
                         "manager_review":2, "final_review":2, "root_synthesis":1}
        assert provider.attempts == [100, 160]
        assert waits == [(60, 2, 600)]
        assert handle.status().metrics["provider_retries"] == 1
        assert handle.status().metrics["operations_retried"] == 0
        events = [entry.event for entry in handle.events(limit=1000)]
        assert any(event.event_type == "subtask.dependency.completed" for event in events)


@pytest.mark.parametrize(("lifetime", "reason", "calls_expected"), [(45, "deadline", 1), (400, "retry_budget", 3)])
def test_terminal_review_preserves_checkpoint_without_approving_output(lifetime, reason, calls_expected):
    now = [100.0]
    calls = Counter()

    def observe(event, data):
        if event == "wait.started":
            now[0] += data["wait_seconds"]

    store = InMemoryExecutionStore()
    tree, _ = build_tree(lambda role: calls.update([role]), clock=lambda: now[0], failures=3, observer=observe)
    with runtime_using(store) as runtime:
        handle = runtime.submit(tree, Task("Coordinate API and UI", execution_mode="deep"), timeout=lifetime)
        with pytest.raises(ExecutionFailed):
            handle.result(timeout=5)
        assert calls["final_review"] == calls_expected and calls["specialist"] == 2
        assert calls["root_synthesis"] == 0
        assert handle.status().metrics["provider_retries"] == calls_expected - 1
        assert store.get(handle.execution_id).result_json is None
        assert store.load_checkpoint(handle.execution_id).phase == "manager_review"
        failed = [i.event for i in handle.events(limit=1000) if i.event.event_type == "execution.failed"]
        assert len(failed) == 1
        assert failed[0].metadata["stop_reason"] == reason
        assert failed[0].metadata["strategy"] == "final_review"
        assert failed[0].metadata["rate_limit"]["scope"] == "unknown"
        assert failed[0].metadata["checkpoint_phase"] == "manager_review"


class StopAfterRetryScheduled(SQLiteExecutionStore):
    def append_event(self, execution_id, event):
        saved = super().append_event(execution_id, event)
        if event.event_type == "provider.retry.scheduled":
            os._exit(0)
        return saved


def child_cooldown(db, log):
    def mark(role):
        with Path(log).open("a") as writable:
            writable.write(role + "\n")
    tree, _ = build_tree(mark, clock=lambda: 100, failures=1)
    runtime = ExecutionRuntime(StopAfterRetryScheduled(db))
    runtime.submit(tree, Task("Coordinate API and UI", id="restart-rate-limit", execution_mode="deep"),
                   timeout=300)
    Event().wait(10)


def test_restart_recovers_affected_operation_and_respects_recorded_cooldown(tmp_path):
    db, log = tmp_path / "store.sqlite", tmp_path / "calls.log"
    subprocess.run([sys.executable, "-c", "from tests.test_runtime_rate_limit_recovery import child_cooldown; "
                    "import sys; child_cooldown(*sys.argv[1:])", str(db), str(log)], timeout=8, check=True)
    assert log.read_text().splitlines().count("specialist") == 2
    assert log.read_text().splitlines().count("final_review") == 1
    now = [100.]
    waits = []

    def observe(event, data):
        if event == "wait.started":
            waits.append(data)
            now[0] += data["wait_seconds"] + 1

    calls = Counter()
    tree, _ = build_tree(lambda role: calls.update([role]), clock=lambda: now[0],
                         failures=0, observer=observe)
    with runtime_using(SQLiteExecutionStore(db)) as runtime:
        handle = runtime.recover("restart-rate-limit", tree)
        assert handle.result(timeout=6).success
        assert calls == {"final_review": 1, "root_synthesis": 1}
        assert waits[0]["reason"] == "cooldown" and waits[0]["attempt"] == 2
        assert waits[0]["wait_seconds"] > 50
        assert handle.status().metrics["provider_retries"] == 1
        assert any(operation.attempt == 2 and operation.state is OperationState.COMMITTED
                   for operation in runtime.store.list_operations(handle.execution_id))
