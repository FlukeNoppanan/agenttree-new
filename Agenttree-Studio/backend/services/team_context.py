"""Preflight an estimate using the same token policy as runtime generation."""

from agenttree.providers import ProviderRequest
from agenttree.providers.token_budget import TokenBudgetError, plan

from backend.providers.generation import generation_budget
from backend.providers.ollama import ollama_context_limits
from backend.services.runtime_policy import provider_policy


def insufficient_context(db, connection, model_id, provider_model_id, prompt, role, *, instructions="",
                         tools=(), incoming=1, observe_local=False):
    values = provider_policy(db, connection.id, provider_model_id)
    facts = ollama_context_limits(connection.base_url, model_id) if observe_local and connection.provider_type == "ollama" else {}
    budget = generation_budget(values, facts)
    explicit_ceiling = values.get("_context_policy_source") not in (None, "default", "recommended")
    if not (budget.context or budget.input_limit or facts or explicit_ceiling):
        return None  # The runtime governor still protects unmeasured models.
    # Budget for orchestration framing and bounded excerpts from direct children.
    # The system retains the original prompt and does normal per-call compaction later.
    framing = 768 + min(incoming, 8) * 384
    stage = {"root": "final_review", "manager": "manager_review", "specialist": "specialist"}[role]
    reserve = min(1024, budget.stage_output.get(stage, budget.local_output), budget.completion or 1024)
    request = ProviderRequest(prompt=prompt, system_prompt=instructions, max_tokens=reserve,
                              context={"estimated_framing": "x" * framing, "tool_schemas": tools})
    try:
        allowed, _ = plan(request, budget, operation=stage)
    except TokenBudgetError as error:
        return error.diagnostic
    if allowed.max_tokens < reserve:
        return {"operation": stage, "effective_output_tokens": allowed.max_tokens, "requested_output_tokens": reserve}
    return None
