from types import SimpleNamespace

import pytest

from agenttree.agents import ManagerAgent
from agenttree.core.model_recovery import CallBudget, Candidate, Circuits, RecoveryPolicy, eligible_after
from agenttree.core.review import ProviderManagerReviewer
from agenttree.core.structured_output import collect_decision_diagnostics
from agenttree.models import ReviewDecision, Subtask, Task
from agenttree.providers import BaseProvider, ProviderConfig, ProviderResponse
from agenttree.providers.exceptions import MalformedProviderResponseError, ProviderRateLimitError, ProviderUnavailableError
from agenttree.providers.token_budget import TokenBudget
from agenttree.providers.traffic import GovernedProvider, TrafficPolicy


class Script(BaseProvider):
    def __init__(self, name, responses):
        super().__init__(ProviderConfig(name, model=name))
        self.responses = iter(responses)
        self.requests = []

    def generate(self, request):
        self.requests.append(request)
        value = next(self.responses)
        if isinstance(value, Exception):
            raise value
        return ProviderResponse(value, self.name, self.config.model)


def test_manager_review_recovers_provider_extraction_error_without_accepting_it():
    primary = Script("primary", [MalformedProviderResponseError("private vendor content"),
                                 '{"decision":"revise","feedback":"more evidence required"}'])
    task = Task(id="task", objective="Review evidence")
    manager = ManagerAgent(id="manager", name="Manager")
    subtask = Subtask(id="subtask", parent_task_id=task.id, manager_id=manager.id, objective="Check")
    with collect_decision_diagnostics() as evidence:
        result = ProviderManagerReviewer(primary).review(task, subtask, manager, ())
    assert result.decision is ReviewDecision.REVISE
    assert primary.requests[1].context["structured_decision_repair"]["reason_code"] == "malformed_response"
    assert "private vendor content" not in str(evidence)


def test_failover_is_one_affected_decision_and_preserves_evidence_and_identity():
    primary = Script("primary", ["not json", "still not json"])
    secondary = Script("secondary", ['{"decision":"fail","feedback":"evidence inadequate"}'])
    strategies = frozenset({"manager_review"})
    policy = RecoveryPolicy(Candidate(primary, "primary", "test-connection", strategies),
                            (Candidate(secondary, "secondary", "test-connection", strategies),),
                            CallBudget(3), attempts=3)
    primary.decision_recovery = {"agent": policy}
    task = Task(id="task", objective="Review all evidence")
    manager = ManagerAgent(id="agent", name="Manager")
    subtask = Subtask(id="one", parent_task_id=task.id, manager_id=manager.id, objective="Review inherited evidence")
    with collect_decision_diagnostics() as evidence:
        result = ProviderManagerReviewer(primary).review(task, subtask, manager, ())
    transition = next(item for item in evidence if item["event"] == "model_switch")
    assert transition["model"] == "secondary" and result.decision is ReviewDecision.FAIL
    assert result.reviewer_id == manager.id and policy.run_budget.remaining == 0
    assert primary.requests[0].context["subtask"] == secondary.requests[0].context["subtask"]


def test_circuit_half_open_and_quota_scope_are_bounded():
    time = [10]
    registry = Circuits(clock=lambda: time[0])
    candidate = Candidate(None, "m1", "connection", frozenset())
    config = SimpleNamespace(threshold=2, cooldown=10)
    for _ in range(2):
        assert registry.allow(candidate)
        registry.finish(candidate, ProviderUnavailableError("fixture"), config)
    assert registry.health(candidate) == "open" and not registry.allow(candidate)
    time[0] = 21
    assert registry.health(candidate) == "half_open" and registry.allow(candidate)
    assert not registry.allow(candidate)
    registry.finish(candidate, None, config)
    assert registry.health(candidate) == "closed" and registry.allow(candidate)
    shared = ProviderRateLimitError("fixture", failure_scope="provider")
    model = ProviderRateLimitError("fixture", failure_scope="model")
    independent = Candidate(None, "m2", "connection", frozenset(), True)
    assert not eligible_after(shared, candidate, independent)
    assert eligible_after(model, candidate, independent)
    assert not eligible_after(model, candidate, Candidate(None, "m3", "other", frozenset(), True))


def test_review_context_can_use_qualified_larger_model_but_not_bypass_admin_ceiling():
    from agenttree.core.structured_output import _ProviderDecision
    from agenttree.providers.exceptions import ProviderConfigurationError
    evidence = {"manager":{"id":"reviewer"},"report":"evidence " * 750}
    strategy = frozenset({"manager_review"})
    for administrator_cap in (None, 4096):
        primary_raw = Script("primary", [])
        alternate_raw = Script("alternate", ['{"decision":"revise","feedback":"keep all evidence"}'])
        primary = GovernedProvider(primary_raw, token_budget=TokenBudget(context=4096, local_context_ceiling=administrator_cap))
        alternate = GovernedProvider(alternate_raw, token_budget=TokenBudget(context=16384))
        primary.decision_recovery = {"reviewer":RecoveryPolicy(
            Candidate(primary,"primary","same-context-fixture",strategy),
            (Candidate(alternate,"alternate","same-context-fixture",strategy),),CallBudget(2))}
        reviewer=_ProviderDecision(primary)
        with collect_decision_diagnostics() as trace:
            if administrator_cap:
                with pytest.raises(ProviderConfigurationError):
                    reviewer._generate("manager_review","check","review",evidence)
                assert not alternate_raw.requests
            else:
                result=reviewer._generate("manager_review","check","review",evidence)
                assert result["decision"] == "revise" and any(event["event"]=="model_switch" for event in trace)
                assert alternate_raw.requests[0].context==evidence
        assert not primary_raw.requests


def test_local_queue_wait_does_not_open_model_circuit():
    from agenttree.providers.exceptions import ProviderTimeoutError

    time = [100]
    registry = Circuits(clock=lambda: time[0])
    candidate = Candidate(None, "local-model", "ollama-conn", frozenset({"primary_assistant"}))
    config = SimpleNamespace(threshold=2, cooldown=120)

    for stop_reason in ("queue_budget", "queue_full", "deadline"):
        for _ in range(4):
            err = ProviderTimeoutError(f"local {stop_reason}")
            err.traffic_diagnostic = {"stop_reason": stop_reason}
            registry.finish(candidate, err, config)
            assert registry.health(candidate) == "closed"
            assert registry.allow(candidate) is True

    # Real remote provider failures must still open the circuit after threshold.
    for _ in range(2):
        registry.finish(candidate, ProviderUnavailableError("remote outage"), config)
    assert registry.health(candidate) == "open"
    assert registry.allow(candidate) is False
