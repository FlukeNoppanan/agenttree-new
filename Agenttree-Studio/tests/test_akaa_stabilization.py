"""Phase 6.2.1 integration checks for provider and knowledge recovery."""

import json
import os
from pathlib import Path
from threading import Event
from time import monotonic
from uuid import uuid4

import httpx
import pytest
from agenttree.providers import CerebrasProvider, ProviderConfig, ProviderResponse
from agenttree.providers.exceptions import ProviderRateLimitError
from agenttree.providers.traffic import TrafficPolicy, governed
from agenttree.providers.traffic_failure import RateLimitSignal

from backend.learning import engine
from backend.learning.contracts import LearningOptions
from backend.learning.research import SearXNG, SearchInfrastructureUnavailable
from backend.models.runtime_policy import RuntimePolicy
from backend.services import team_architect
from backend.services.errors import RunRequestError
from tests.test_team_architect import ScriptedArchitect, architecture, design  # noqa: F401


def test_searx_distinguishes_empty_results_from_unresponsive_engines(monkeypatch):
    response = {"results": [], "unresponsive_engines": []}
    http_client = httpx.Client

    def client(**options):
        return http_client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=response)), **options)

    monkeypatch.setattr("backend.learning.research.httpx.Client", client)
    search = SearXNG("http://searxng:8080")
    assert search.search("document review", 1) == []
    response["unresponsive_engines"] = [["google cse", "HTTP connection error"]]
    with pytest.raises(SearchInfrastructureUnavailable):
        search.search("document review", 1)
    response["results"] = [{"title": "Reference", "url": "https://www.nist.gov/"}]
    assert len(search.search("document review", 1)) == 1


def test_studio_recovers_from_quota_without_repeating_learning(database, architecture, monkeypatch):
    models, user, request = architecture
    request = request.model_copy(update={"requirements":"Build a team that must verify offline software delivery.",
        "max_agents":3, "preferred_model_id":models.role, "learning":LearningOptions(knowledge_mode="akaa", external_research=True)})
    database.add(RuntimePolicy(scope="studio:experience-memory", values={"research_enabled":True}))
    database.commit()
    ran = {"embedding":0, "search":0}

    def embed(*args):
        ran["embedding"] += 1

    def research(_search, _queries, _budget, _deadline, _check, diagnostics):
        ran["search"] += 1
        diagnostics.queries_attempted += 1
        diagnostics.service_error = "unreachable"
        return []

    monkeypatch.setattr(engine, "embed", embed)
    monkeypatch.setattr(engine, "configured_search", object)
    monkeypatch.setattr(engine, "research", research)
    limited = RateLimitSignal(http_status=429, retry_after=.05)
    provider = ScriptedArchitect([ProviderRateLimitError("sensitive vendor response", signal=limited)] * 2)
    monkeypatch.setattr(team_architect, "create_generation_provider", lambda *_: governed(
        provider, key=str(uuid4()), policy=TrafficPolicy(retries=1, queue_seconds=2), exact_model=True))
    values = []
    phases = []
    checkpoints = []

    def progress(state, *_):
        phases.append(state)

    progress.event = progress.detail = lambda _, detail: values.append(detail)
    progress.checkpoint = checkpoints.append
    with pytest.raises(RunRequestError) as captured:
        team_architect.TeamArchitect(database, user).generate(request, Event(), progress=progress)
    assert captured.value.error_code == "ARCHITECT_RATE_LIMIT"
    assert len(provider.requests) == 2 and "waiting_for_provider" in phases
    assert values[-1]["provider_http_status"] == 429
    assert values[-1]["provider_requests"] == 2
    assert values[-1]["provider_retryable"]
    assert "sensitive" not in str(values)
    assert len(checkpoints) == 1 and checkpoints[0]["evidence"]["research"] == "unavailable"

    provider = ScriptedArchitect([design("Offline Software", [("verification", "offline-delivery")])])
    phases.clear()
    values.clear()
    result = team_architect.TeamArchitect(database, user).generate(request, Event(), progress=progress,
                                                                   learning_checkpoint=checkpoints[0])
    assert ran == {"embedding":0, "search":1}
    assert result.proposal.learning.akaa["decision"]["coverage"] == 0
    assert result.proposal.validation.valid
    assert "retrieving" not in phases and "researching" not in phases
    assert any(value.get("learning_checkpoint_reused") for value in values)


def test_compare_architect_modes_with_same_cerebras_adapter(database, architecture, monkeypatch):
    models, user, base = architecture
    brief = "Design a team that must verify offline software delivery for a fictional hospital."
    output = design("Offline Documentation", [("verification", "offline-delivery")])
    provider = CerebrasProvider(ProviderConfig("fixture", model="qwen-3.8-27b"), api_key="fixture-only")
    bodies = []

    def transport(_path, body, **kwargs):
        bodies.append(body)
        return {"choices":[{"finish_reason":"stop", "message":{"content":json.dumps(output)}}],
                "usage":{"prompt_tokens":500, "completion_tokens":250}}

    def with_policy(*args):
        return governed(provider, key=str(uuid4()), policy=TrafficPolicy(retries=0), exact_model=True)

    monkeypatch.setattr(provider, "_json_request", transport)
    monkeypatch.setattr(team_architect, "create_generation_provider", with_policy)
    monkeypatch.setattr(engine, "embed", lambda *_: None)
    rows = []
    for label, options in [("architect_only", None), ("legacy", LearningOptions(knowledge_mode="legacy", retain=False)),
                           ("akaa", LearningOptions(knowledge_mode="akaa", retain=False))]:
        diagnostics = []
        def stage(*_):
            pass
        stage.event = stage.detail = lambda _, detail: diagnostics.append(detail)
        before = len(bodies)
        began = monotonic()
        proposal = team_architect.TeamArchitect(database, user).generate(base.model_copy(update={
            "requirements":brief,"max_agents":3,"preferred_model_id":models.role,"learning":options}), Event(), progress=stage).proposal
        assert proposal.validation.valid
        requests = bodies[before:]
        assert len(requests) == 1
        request = requests[0]
        system, user_input = (message["content"] for message in request["messages"] if message["role"] in {"system", "user"})
        trace = json.loads(user_input)["input"]
        assert trace["requirements"] == brief
        rows.append({"mode":label, "fixture_calls":len(requests), "elapsed_ms":round((monotonic()-began)*1000,2),
            "system_bytes":len(system.encode()),"prompt_bytes":len(user_input.encode()),
            "advisory_bytes":len(json.dumps(trace.get("advisory_learning_context", {}),separators=(",",":")).encode()),
            "schema_request":request.get("response_format", {}).get("type"), "output_budget":request["max_completion_tokens"],
            "fixture_input_tokens":500,"fixture_output_tokens":250,
            "compact_input_bytes_saved":next(row["compact_input_bytes_saved"] for row in diagnostics if "compact_input_bytes_saved" in row)})
    assert rows[-1]["compact_input_bytes_saved"] > 0
    dest = os.getenv("AGENTTREE621_COMPARISON_OUTPUT")
    if dest:
        Path(dest).write_text(json.dumps({"mode":"Cerebras adapter with scripted transport, never makes outbound calls","samples":rows},
                                         indent=2) + "\n")
