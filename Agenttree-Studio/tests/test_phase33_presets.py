from datetime import datetime, timedelta, timezone
import json
from threading import Event

import pytest
from agenttree.providers import ProviderResponse
from backend.models.provider import ProviderConnection, ProviderModel
from backend.models.runtime_policy import RuntimePolicy
from backend.services.model_presets import model_metadata, specification
from backend.services.runtime_policy import describe, provider_policy
from backend.services import team_architect
from backend.services.errors import RunRequestError
from tests.test_team_architect import architecture, design, ScriptedArchitect


def test_presets_exact_alias_tier_and_stale_discovery():
    now = datetime(2026, 11, 27, tzinfo=timezone.utc)
    assert specification("cerebras", "qwen-3.8-27b").completion is None
    assert specification("groq", "qwen-3.8-27b") is None
    assert specification("openai", "gpt-5-mini-2025-08-07").lifecycle == "deprecated"
    groq = model_metadata("groq", "qwen/qwen3.8-27b", now=now)
    assert groq["effective"] == {"completion": 16384, "context": 131072}
    assert ("Free", "organization_model", "tpm", 8000) in groq["bundled"]["published_tiers"]
    assert groq["account_quota"] is None and groq["recommended"]["provider_tpm"] == 6800
    payload = {"reported_context_window": 100000, "reported_completion_limit": True}
    current = model_metadata("groq", "qwen/qwen3.8-27b", payload, now, now=now)
    assert current["effective"] == {"completion": 16384, "context": 100000}
    expired = model_metadata("groq", "qwen/qwen3.8-27b", payload, now - timedelta(days=121), now=now)
    assert expired["discovery_stale"] and expired["effective"]["context"] == 131072
    assert model_metadata("openrouter", "openai/gpt-5-mini", now=now)["effective"] == {}


def test_existing_zero_and_preview_restore_are_independent(database):
    p = ProviderConnection(name="Groq", provider_type="groq")
    database.add(p)
    database.flush()
    m = ProviderModel(provider_connection_id=p.id, model_id="qwen/qwen3.8-27b")
    database.add(m)
    database.flush()
    scope = "model/" + m.id
    initial = provider_policy(database, p.id, m.id)
    assert initial["profile_mode"] == 0 and initial["provider_tpm"] == 6800
    assert initial["_traffic_layers"][-1][1]["provider_tpm"] == 6800
    database.add(RuntimePolicy(scope=scope, values={"provider_tpm":0,"output_tokens":7500}))
    database.commit()
    legacy = provider_policy(database, p.id, m.id)
    assert (legacy["profile_mode"], legacy["provider_tpm"], legacy["architect_output_ceiling"]) == (2, 0, 7500)
    preview = describe(database, scope, overrides={"profile_mode":0})
    assert preview["controls"]["provider_tpm"]["value"] == 6800
    assert describe(database, scope)["overrides"] == {"provider_tpm":0,"output_tokens":7500}


def test_architect_larger_retry_and_model_cap(architecture, database, monkeypatch):
    ids, user, request = architecture
    truncated = ProviderResponse(content="{", provider="mock", finish_reason="length")
    provider = ScriptedArchitect([truncated, design("Recovered", [("review", "specialist")])])
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *args: provider)
    service = team_architect.TeamArchitect(database, user)
    assert service.generate(request, Event()).proposal.provenance.attempts == 2
    assert 0 < provider.requests[0].max_tokens < provider.requests[1].max_tokens <= 8192
    policy = provider_policy(database, ids.connection, ids.architect)
    policy.update(staged_architect=0, _model_metadata={"effective":{"completion":2048}})
    provider = ScriptedArchitect([truncated])
    with pytest.raises(RunRequestError, match="available ceiling"):
        service.generate(request, Event(), policy=policy)
    assert [request.max_tokens for request in provider.requests] == [2048]


def test_staged_generation_validates_keys_and_preserves_structure(architecture, database, monkeypatch):
    _, user, request = architecture
    outline = design("Detailed", [(f"review{i}", f"specialist{i}") for i in range(4)])
    details = {"agents":[{"key": a["key"], "instructions": "Detailed instructions for " + a["key"]}
                         for a in outline["agents"]]}
    provider = ScriptedArchitect([outline, details])
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *args: provider)
    proposal = team_architect.TeamArchitect(database, user).generate(
        request.model_copy(update={"max_agents":12}), Event()).proposal
    assert len(proposal.draft.agents) == len(outline["agents"]) == 9
    assert proposal.provenance.attempts == 2
    second = json.loads(provider.requests[1].prompt)
    assert second["input"]["validated_team"]["agents"][0]["key"] == outline["agents"][0]["key"]
    assert "Detailed instructions for root" in proposal.draft.agents[0].system_instruction
