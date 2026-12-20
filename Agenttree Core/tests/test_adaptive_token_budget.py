from dataclasses import replace

import pytest

from agenttree.core.execution import _dependency_evidence
from agenttree.providers import MockProvider, ProviderConfig, ProviderRequest, ProviderResponse
from agenttree.providers.exceptions import ProviderConfigurationError
from agenttree.providers.token_budget import TokenBudget, TokenBudgetError, plan
from agenttree.providers.traffic import GovernedProvider, ProviderRequestGovernor, TrafficPolicy, traffic_context
from agenttree.providers.traffic_budget import TrafficLedger


def test_operation_budgets_scale_and_preserve_full_review_input():
    request = ProviderRequest("review", context={"evidence": "x" * 25000})
    budget = TokenBudget(context=36000, completion=9000)
    planning, _ = plan(ProviderRequest("plan"), budget, operation="root_planning")
    review, diagnostic = plan(request, budget, operation="final_review")
    assert planning.max_tokens == 3072
    assert review.max_tokens == 5120
    assert review.context == request.context
    assert diagnostic["estimated_input_tokens"] > 25000
    with pytest.raises(TokenBudgetError) as error:
        plan(request, budget, quota=24000, operation="final_review")
    assert error.value.diagnostic["limiting_factor"] == "quota"
    assert request.context["evidence"] == "x" * 25000


def test_combined_context_and_completion_admission():
    request = ProviderRequest("x" * 1000, max_tokens=4096)
    planned, diagnostic = plan(request, TokenBudget(context=4096, completion=1024))
    assert planned.max_tokens == diagnostic["model_completion_limit"] == 1024
    _, quota = plan(request, TokenBudget(context=4096, completion=1024), quota=1700)
    assert quota["limiting_factor"] == "quota"
    with pytest.raises(TokenBudgetError) as rejected:
        plan(request, TokenBudget(input_limit=800, completion=4096))
    assert rejected.value.diagnostic["limiting_factor"] == "model_input"


def test_governor_rejects_impossible_review_before_dispatch():
    original = MockProvider(ProviderConfig("test", model="fixture"))
    provider = GovernedProvider(original, governor=ProviderRequestGovernor(),
        policy=TrafficPolicy(tpm=2000), token_budget=TokenBudget(context=65536))
    events = []
    with traffic_context(observer=lambda kind, data: events.append((kind, data))):
        with pytest.raises(ProviderConfigurationError, match="Required evidence"):
            provider.generate(ProviderRequest("final review", context={"evidence": "x" * 3000}))
    assert not original.requests
    assert [kind for kind, _ in events] == ["token_budget.rejected", "retry.stopped"]
    assert events[0][1]["quota_token_limit"] == 2000


def test_automatic_can_tighten_supported_limit_and_ignores_remaining_as_limit():
    governor = ProviderRequestGovernor()
    endpoint = MockProvider(ProviderConfig("test", model="fixture"))
    provider = GovernedProvider(endpoint, key="private", governor=governor, headroom=85,
                               policy=TrafficPolicy(tpm=12000), token_budget=TokenBudget(context=30000))
    response = ProviderResponse("ok", "test", "fixture", metadata={"traffic_headers":{
        "x-ratelimit-limit-tokens":"4000", "x-ratelimit-remaining-tokens":"10"}})
    with traffic_context(headroom=85, provider="openai"):
        governor.observe("private", "fixture", response)
        governor.observe("private", "fixture", replace(response, metadata={"traffic_headers":{"x-ratelimit-limit-tokens":"8000"}}))
    _, evidence = provider.plan_generation(ProviderRequest("test", max_tokens=8192))
    assert evidence["quota_token_limit"] == 3400
    assert 3000 < evidence["effective_output_tokens"] < 3400
    assert provider.plan_generation(ProviderRequest("test", model="other"))[1]["quota_token_limit"] == 12000


def test_hour_and_day_ceilings_and_exact_dependency_references():
    ledger = TrafficLedger()
    policy = TrafficPolicy(rph=1, tph=1200)
    ledger.record(0, policy, None, 400, 400)
    assert ledger.delay(65, policy, 400, 400)[0] == 3595
    assert ledger.delay(3660, policy, 1201, 1201)[1:] == ("total_tokens", 1200, 1201)
    evidence = "a" * 1200
    raw = {"dependency_outputs":[{"subtask_id":"a","outputs":[evidence]},
           {"subtask_id":"b","outputs":[evidence,"independent finding"]}]}
    data = _dependency_evidence(raw, ("a", "b"))["dependency_outputs"]
    assert data[1]["outputs"] == [None, "independent finding"]
    ref = data[1]["output_references"][0]["duplicate_of"]
    assert data[0]["subtask_id"] == ref["subtask_id"]
    assert data[0]["outputs"][ref["output_index"]] == raw["dependency_outputs"][1]["outputs"][0]


def test_thai_estimate_and_identical_review_evidence_recover_before_dispatch():
    from agenttree.core.review_context import compact_review_evidence
    from agenttree.core.structured_output import _ProviderDecision, collect_decision_diagnostics
    text = "ผลตรวจเอกสารอ้างอิง " * 60
    executions = [
        {"subtask_id":str(index),"agent_result":{"success":True,"output":text}}
        for index in range(3)
    ]
    context={"manager":{"id":"manager"},"specialist_executions":executions}
    unbounded = TokenBudget(context=65536)
    _, original = plan(ProviderRequest("review",context=context),unbounded)
    assert original["input_bytes"] > 3 * len(text)
    compact = compact_review_evidence(context)
    assert compact["specialist_executions"][0]["agent_result"]["output"] == text
    assert len(compact["agenttree_review_evidence"]["identical_output_at"]) == 2
    assert all(item["agent_result"]["output"] == text for item in context["specialist_executions"])
    fixture=MockProvider(ProviderConfig("test",model="fixture"),response_content='{"decision":"revise","feedback":"check the references"}')
    governed=GovernedProvider(fixture,token_budget=TokenBudget(context=6000),governor=ProviderRequestGovernor())
    with collect_decision_diagnostics() as events:
        result=_ProviderDecision(governed)._generate("manager_review","Review only","review",context)
    assert result["decision"] == "revise"
    assert len(fixture.requests) == 1 and len(fixture.requests[0].context["agenttree_review_evidence"]["identical_output_at"]) == 2
    assert any(event["event"] == "context_compacted" for event in events)


def test_review_compaction_preserves_candidate_and_duplicate_feedback():
    from agenttree.core.review_context import compact_review_evidence
    feedback = "Independent finding with source evidence. " * 80
    context = {"manager_review_result": {"manager_results": [],
               "metadata": {"feedback": feedback, "final_candidate": {"text": feedback}}},
               "review": {"feedback": feedback}}
    compact = compact_review_evidence(context)
    assert compact["manager_review_result"]["metadata"]["final_candidate"]["text"] == feedback
    assert compact["review"]["feedback"] is None
    assert compact["agenttree_review_evidence"]["identical_output_at"]["/review/feedback"].endswith("/final_candidate/text")
    assert context["review"]["feedback"] == feedback
