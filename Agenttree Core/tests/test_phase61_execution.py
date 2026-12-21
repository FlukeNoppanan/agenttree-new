import pytest

from agenttree.core.planning_context import compact_planning_request
from agenttree.core.result_integrity import deliverable
from agenttree.core.routing import execution_route
from agenttree.models import Task, TaskContext
from agenttree.providers import ProviderRequest
from agenttree.providers.token_budget import TokenBudget, TokenBudgetError, plan


def test_fast_router_reconciles_contradiction_and_checks_real_team_domains():
    task = Task(objective="Compare three alternatives, calculate financial payback, verify market assumptions and assess risk.")
    assert execution_route(task, False, "simple_request", True, True)[0] == "direct"
    task.metadata["registered_team"] = [{"capabilities": ["financial-analysis"], "specialists": [{"capabilities": ["market-research"]}]}]
    assert execution_route(task, False, "simple_request", True, True) == ("delegate", "independent_verification", "validated_override")
    assert execution_route(task, False, "specialist_expertise", False, True)[:2] == ("direct", "capability_missing")
    assert execution_route(Task("สวัสดี"), False, "specialist_expertise", True, True)[:2] == ("direct", "simple_request")


def test_result_integrity_accepts_analysis_but_rejects_the_prompt_and_envelope():
    task = Task("Process the request", context=TaskContext({"input": "Compare alternatives"}))
    for value in ("", " ", "compare alternatives", '"Compare alternatives"', '{"input":"Compare alternatives"}', "[]", "{}", "null"):
        assert not deliverable(value, task)
    assert deliverable('The phrase "Compare alternatives" calls for a cost and risk comparison. Here are the alternatives.', task)


def test_context_budget_respects_runtime_allocation_and_configured_safety_cap():
    request = ProviderRequest(prompt="ก" * 11000, max_tokens=4096)
    with pytest.raises(TokenBudgetError) as rejected:
        plan(request, TokenBudget(local_context=16384), operation="root_planning")
    diagnostic = rejected.value.diagnostic
    assert diagnostic["estimated_input_tokens"] == 17114
    assert diagnostic["effective_context_limit"] == 16384
    assert diagnostic["estimate_method"] == "char_weighted_with_framing"
    corrected, facts = plan(request, TokenBudget(local_context=32768, configured_context=32768,
                           advertised_context=40960), operation="root_planning")
    assert corrected.max_tokens == 4096
    assert facts["context_policy_source"] == "ollama_model_configuration"
    _, discovered = plan(request, TokenBudget(local_context=16384, configured_context=32768,
                         advertised_context=262144, discovered_context_ceiling=32768))
    assert discovered["effective_context_limit"] == 32768
    with pytest.raises(TokenBudgetError) as runtime:
        plan(request, TokenBudget(local_context=32768, configured_context=32768, allocated_context=16384))
    assert runtime.value.diagnostic["context_policy_source"] == "ollama_runtime_allocation"
    with pytest.raises(TokenBudgetError) as admin:
        plan(request, TokenBudget(local_context=32768, configured_context=32768, local_context_ceiling=16384))
    assert admin.value.diagnostic["limiting_factor"] == "administrator_context"


def test_planning_compacts_redundant_assistant_history_and_keeps_user_material():
    historical = {"role":"assistant", "content":"ข้อมูลเดิม" * 2000}
    user = {"role":"user", "content":"Keep the independent validation requirement."}
    documents = [{"name":"brief.txt", "text_excerpt":"Agreed scope and assumptions"}]
    context = {"task":{"context":{"conversation":[historical, user, historical], "attached_documents":documents}}}
    request = ProviderRequest(prompt="Current request", context=context)
    with pytest.raises(TokenBudgetError):
        plan(request, TokenBudget(local_context=16384))
    compacted, count = compact_planning_request(request)
    _, facts = plan(compacted, TokenBudget(local_context=16384))
    condensed = compacted.context["task"]["context"]
    assert count == 2 and len(condensed["conversation"]) == 2
    assert condensed["conversation"][0] == user
    assert condensed["attached_documents"] == documents and compacted.prompt == request.prompt
    assert facts["context_compacted"]


def test_explicit_deterministic_acceptance_detects_schema_and_arithmetic_errors():
    from agenttree.core.result_integrity import deterministic_acceptance_issues
    from agenttree import Task
    structured = Task('Return a final JSON object with exactly keys alpha, beta, and total.')
    assert deterministic_acceptance_issues(structured, '{"alpha":1,"beta":2,"wrong":3}')
    assert not deterministic_acceptance_issues(structured, '{"alpha":1,"beta":2,"total":3}')
    assert deterministic_acceptance_issues(structured, 'A narrative response')
    numeric = Task('Calculate 1.5 + 2.5. Answer with only the number.')
    assert deterministic_acceptance_issues(numeric, '5')
    assert not deterministic_acceptance_issues(numeric, '4')
    assert not deterministic_acceptance_issues(Task('Explain why 2 + 2 = 4.'), 'A valid explanation.')
    from agenttree.models import TaskContext
    wrapped = Task('Execute team', context=TaskContext(data={'input': numeric.objective}))
    assert deterministic_acceptance_issues(wrapped, '5')
