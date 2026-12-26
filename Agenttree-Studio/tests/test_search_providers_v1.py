"""Unit tests for SearXNG resilience, Brave Search API (BYOK), Auto-Fallback, encrypted key storage, and readiness."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import select

from backend.learning import research as learning_research
from backend.learning import store as learning_store
from backend.learning.contracts import LearningPolicy
from backend.learning.embeddings import OllamaEmbeddings
from backend.learning.research import (
    BraveSearch,
    FallbackSearchProvider,
    ResearchDiagnostics,
    SearchAuthError,
    SearchHit,
    SearchInfrastructureUnavailable,
    SearchRateLimitError,
    SearXNG,
    configured_search,
    research,
    search_provider_display_name,
)
from backend.models.runtime_policy import PolicyChange, RuntimePolicy
from tests.test_public_api import clients  # noqa: F401


def _mock_httpx_client(monkeypatch, handler):
    real_client = httpx.Client

    def factory(**options):
        return real_client(transport=httpx.MockTransport(handler), **options)

    monkeypatch.setattr(learning_research.httpx, "Client", factory)


# ---------------------------------------------------------------------------
# 1. SearXNG normal search, retry/backoff, and diagnostics
# ---------------------------------------------------------------------------

def test_searxng_retries_once_on_transient_unresponsive_engines_and_succeeds(monkeypatch):
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        assert request.url.path == "/search"
        assert request.url.params["format"] == "json"
        assert request.url.params["safesearch"] == "1"
        if calls["n"] == 1:
            return httpx.Response(200, json={"results": [], "unresponsive_engines": [["bing", "timeout"]]})
        return httpx.Response(200, json={
            "results": [
                {"title": "Python REST API Best Practices", "url": "https://docs.python.org/3/"},
                {"title": "FastAPI Docs", "url": "https://fastapi.tiangolo.com/"},
            ],
            "unresponsive_engines": [],
        })

    _mock_httpx_client(monkeypatch, handler)
    provider = SearXNG("http://searxng:8080")
    hits = provider.search("python rest api best practices", timeout=3.0)
    assert calls["n"] == 2
    assert len(hits) == 2
    assert hits[0].title == "Python REST API Best Practices"
    assert hits[0].url == "https://docs.python.org/3/"


def test_searxng_raises_detailed_unavailable_when_all_attempts_fail(monkeypatch):
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "results": [],
            "unresponsive_engines": [["duckduckgo", "CAPTCHA"], ["google cse", "too many requests"]],
        })

    _mock_httpx_client(monkeypatch, handler)
    provider = SearXNG("http://searxng:8080")
    with pytest.raises(SearchInfrastructureUnavailable) as exc_info:
        provider.search("retail analytics", timeout=1.5)
    assert "duckduckgo:CAPTCHA" in str(exc_info.value)


# ---------------------------------------------------------------------------
# 2. Brave Search API connector (parsing, headers, 429/402/401, no key leak)
# ---------------------------------------------------------------------------

def test_brave_search_parses_results_sends_subscription_header_and_masks_repr(monkeypatch):
    seen_headers = {}
    seen_params = {}
    secret_key = "BSA-test-super-secret-token-12345"

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.update(dict(request.headers))
        seen_params.update(dict(request.url.params))
        return httpx.Response(200, json={
            "web": {
                "results": [
                    {"title": "ISO 22000 Food Safety Management", "url": "https://www.iso.org/standard/65464.html"},
                    {"title": "Codex HACCP Guidelines", "url": "https://www.fao.org/fao-who-codexalimentarius/"},
                ],
            },
        })

    _mock_httpx_client(monkeypatch, handler)
    brave = BraveSearch(secret_key)
    assert secret_key not in repr(brave)
    assert brave.ready() is True

    hits = brave.search("ISO 22000 HACCP", timeout=3.0)
    assert seen_headers.get("x-subscription-token") == secret_key
    assert seen_params["q"] == "ISO 22000 HACCP"
    assert seen_params["safesearch"] == "moderate"
    assert len(hits) == 2
    assert hits[0] == SearchHit("ISO 22000 Food Safety Management", "https://www.iso.org/standard/65464.html")


@pytest.mark.parametrize("status_code,expected_exc", [
    (429, SearchRateLimitError),
    (402, SearchRateLimitError),
    (401, SearchAuthError),
    (403, SearchAuthError),
])
def test_brave_search_classifies_rate_limit_and_auth_errors(monkeypatch, status_code, expected_exc):
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json={"message": "rejected"})

    _mock_httpx_client(monkeypatch, handler)
    brave = BraveSearch("BSA-test-token")
    with pytest.raises(expected_exc):
        brave.search("test query", timeout=2.0)


# ---------------------------------------------------------------------------
# 3. Bidirectional Auto-Fallback (Brave <-> SearXNG)
# ---------------------------------------------------------------------------

class _StubProvider:
    def __init__(self, name: str, display: str, *, hits=None, error=None, is_ready: bool = True):
        self.provider_name = name
        self.display_name = display
        self._hits = hits or []
        self._error = error
        self._is_ready = is_ready
        self.calls = 0

    def ready(self, timeout: float = 2.0) -> bool:
        return self._is_ready

    def search(self, query: str, timeout: float) -> list[SearchHit]:
        self.calls += 1
        if self._error is not None:
            raise self._error
        return list(self._hits)


def test_auto_fallback_brave_429_switches_to_searxng():
    brave = _StubProvider("brave", "Brave Search", error=SearchRateLimitError("HTTP 429"))
    searx = _StubProvider("searxng", "SearXNG", hits=[SearchHit("Fallback Result", "https://www.nist.gov/")])
    provider = FallbackSearchProvider(brave, searx, fallback_enabled=True)

    hits = provider.search("cybersecurity framework", timeout=5.0)
    assert brave.calls == 1
    assert searx.calls == 1
    assert provider.fallback_triggered is True
    assert provider.last_provider_used == "searxng"
    assert search_provider_display_name(provider) == "SearXNG"
    assert hits == [SearchHit("Fallback Result", "https://www.nist.gov/")]


def test_auto_fallback_searxng_unavailable_switches_to_brave():
    searx = _StubProvider("searxng", "SearXNG", error=SearchInfrastructureUnavailable("CAPTCHA"))
    brave = _StubProvider("brave", "Brave Search", hits=[SearchHit("Brave Hit", "https://docs.python.org/3/")])
    provider = FallbackSearchProvider(searx, brave, fallback_enabled=True)

    hits = provider.search("python async patterns", timeout=5.0)
    assert searx.calls == 1
    assert brave.calls == 1
    assert provider.fallback_triggered is True
    assert provider.last_provider_used == "brave"
    assert search_provider_display_name(provider) == "Brave Search"
    assert hits == [SearchHit("Brave Hit", "https://docs.python.org/3/")]


def test_fallback_disabled_propagates_primary_error_without_calling_secondary():
    brave = _StubProvider("brave", "Brave Search", error=SearchRateLimitError("HTTP 429"))
    searx = _StubProvider("searxng", "SearXNG", hits=[SearchHit("Should not run", "https://example.com/")])
    provider = FallbackSearchProvider(brave, searx, fallback_enabled=False)

    with pytest.raises(SearchRateLimitError):
        provider.search("test query", timeout=5.0)
    assert brave.calls == 1
    assert searx.calls == 0


def test_research_diagnostics_records_rate_limit_error_code():
    brave = _StubProvider("brave", "Brave Search", error=SearchRateLimitError("HTTP 429"))
    diagnostics = ResearchDiagnostics()
    policy = LearningPolicy(research_enabled=True, search_queries=1, request_seconds=3)

    sources = research(brave, ["iso 9001"], policy, deadline=10**12, check=lambda: None, diagnostics=diagnostics)
    assert sources == []
    assert diagnostics.queries[0].outcome == "failed"
    assert diagnostics.queries[0].error == "search_rate_limited"
    assert diagnostics.service_error == "unreachable"


# ---------------------------------------------------------------------------
# 4. Encrypted storage, masking, policy, and /readiness API
# ---------------------------------------------------------------------------

def test_brave_key_encrypted_storage_masking_and_readiness_endpoints(clients, monkeypatch):
    admin, anonymous, factory = clients
    monkeypatch.setenv("AGENTTREE_LEARNING_SEARXNG_ORIGIN", "http://searxng:8080")
    monkeypatch.delenv("AGENTTREE_LEARNING_BRAVE_API_KEY", raising=False)
    monkeypatch.setattr(SearXNG, "ready", lambda self, timeout=2.0: True)
    monkeypatch.setattr(OllamaEmbeddings, "identity", lambda self, timeout=2.0: ("qwen3-embedding:0.6b", "sha256:abc"))

    # Anonymous access is rejected
    assert anonymous.put("/api/runtime-settings/learning/search-credentials", json={"brave_api_key": "BSA-nope"}).status_code == 401
    assert anonymous.delete("/api/runtime-settings/learning/search-credentials").status_code == 401

    # Enable research and keep default SearXNG
    current = admin.get("/api/runtime-settings/learning").json()
    values = {**current["values"], "research_enabled": True, "search_provider": "searxng", "search_fallback_enabled": True}
    save_res = admin.put("/api/runtime-settings/learning", json={"revision": current["revision"], "values": values})
    assert save_res.status_code == 200
    assert save_res.json()["values"]["search_provider"] == "searxng"
    assert save_res.json()["values"]["search_fallback_enabled"] is True

    # Readiness before Brave key configured
    r1 = admin.get("/api/architect/experience/readiness")
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["search"] == "ready"
    assert body1["search_provider"] == "searxng"
    assert body1["search_fallback_enabled"] is True
    assert body1["search_fallback_available"] is False
    assert body1["brave_api_key_configured"] is False

    # Save Brave API Key via encrypted endpoint
    plaintext_key = "BSA-secret-live-key-do-not-expose-987654"
    put_key = admin.put("/api/runtime-settings/learning/search-credentials", json={"brave_api_key": plaintext_key})
    assert put_key.status_code == 200
    assert put_key.json() == {"brave_api_key_configured": True}
    assert plaintext_key not in put_key.text

    # Verify DB stores ciphertext only and PolicyChange audit log never stores plaintext
    with factory() as database:
        cred_row = database.get(RuntimePolicy, learning_store.SEARCH_CREDENTIALS_SCOPE)
        assert cred_row is not None
        stored_cipher = cred_row.values["brave_api_key_encrypted"]
        assert stored_cipher != plaintext_key
        assert plaintext_key not in str(cred_row.values)
        assert learning_store.get_brave_api_key(database) == plaintext_key

        audit_rows = list(database.scalars(
            select(PolicyChange).where(PolicyChange.scope == learning_store.SEARCH_CREDENTIALS_SCOPE)
        ))
        assert audit_rows
        for row in audit_rows:
            assert plaintext_key not in str(row.changes)

    # Readiness now reports fallback available and brave_api_key_configured=True (never exposing key)
    r2 = admin.get("/api/architect/experience/readiness")
    assert r2.status_code == 200
    body2 = r2.json()
    assert plaintext_key not in r2.text
    assert body2["search"] == "ready"
    assert body2["search_provider"] == "searxng"
    assert body2["search_fallback_available"] is True
    assert body2["brave_api_key_configured"] is True

    # configured_search(db) builds FallbackSearchProvider(SearXNG -> BraveSearch)
    with factory() as database:
        active = configured_search(database)
        assert isinstance(active, FallbackSearchProvider)
        assert isinstance(active.primary, SearXNG)
        assert isinstance(active.fallback, BraveSearch)

    # Switch primary to Brave Search API
    current2 = admin.get("/api/runtime-settings/learning").json()
    assert plaintext_key not in str(current2)
    save_brave = admin.put(
        "/api/runtime-settings/learning",
        json={"revision": current2["revision"], "values": {**current2["values"], "search_provider": "brave"}},
    )
    assert save_brave.status_code == 200

    with factory() as database:
        active_brave = configured_search(database)
        assert isinstance(active_brave, FallbackSearchProvider)
        assert isinstance(active_brave.primary, BraveSearch)
        assert isinstance(active_brave.fallback, SearXNG)

    r3 = admin.get("/api/architect/experience/readiness")
    assert r3.status_code == 200
    body3 = r3.json()
    assert body3["search"] == "ready"
    assert body3["search_provider"] == "brave"
    assert body3["search_fallback_available"] is True
    assert body3["brave_api_key_configured"] is True

    # Clear Brave key + disable fallback -> readiness becomes unconfigured
    del_key = admin.delete("/api/runtime-settings/learning/search-credentials")
    assert del_key.status_code == 200
    assert del_key.json() == {"brave_api_key_configured": False}
    with factory() as database:
        assert learning_store.get_brave_api_key(database) is None

    current3 = admin.get("/api/runtime-settings/learning").json()
    admin.put(
        "/api/runtime-settings/learning",
        json={"revision": current3["revision"], "values": {**current3["values"], "search_fallback_enabled": False}},
    )
    r4 = admin.get("/api/architect/experience/readiness")
    assert r4.status_code == 200
    body4 = r4.json()
    assert body4["search"] == "unconfigured"
    assert body4["search_provider"] == "brave"
    assert body4["brave_api_key_configured"] is False
    assert body4["search_fallback_available"] is False


def test_learning_policy_round_trip_persists_search_provider_with_max_response_bytes(clients, monkeypatch):
    admin, _anonymous, _factory = clients
    monkeypatch.setenv("AGENTTREE_LEARNING_SEARXNG_ORIGIN", "http://searxng:8080")
    monkeypatch.setattr(SearXNG, "ready", lambda self, timeout=2.0: True)
    monkeypatch.setattr(OllamaEmbeddings, "identity", lambda self, timeout=2.0: ("qwen3-embedding:0.6b", "sha256:abc"))

    # Configure Brave API key
    assert admin.put("/api/runtime-settings/learning/search-credentials", json={"brave_api_key": "BSA-roundtrip-key"}).status_code == 200

    # Round-trip GET -> PUT with 2 MiB response_bytes (2097152) and search_provider="brave"
    initial = admin.get("/api/runtime-settings/learning")
    assert initial.status_code == 200
    initial_body = initial.json()
    updated_values = {
        **initial_body["values"],
        "research_enabled": True,
        "search_provider": "brave",
        "search_fallback_enabled": True,
        "response_bytes": 2097152,
    }
    put_res = admin.put(
        "/api/runtime-settings/learning",
        json={"revision": initial_body["revision"], "values": updated_values},
    )
    assert put_res.status_code == 200, put_res.text
    saved = put_res.json()
    assert saved["revision"] > initial_body["revision"]
    assert saved["values"]["search_provider"] == "brave"
    assert saved["values"]["search_fallback_enabled"] is True
    assert saved["values"]["response_bytes"] == 2097152

    # Fresh GET confirms persistence across requests
    reloaded = admin.get("/api/runtime-settings/learning")
    assert reloaded.status_code == 200
    reloaded_body = reloaded.json()
    assert reloaded_body["revision"] == saved["revision"]
    assert reloaded_body["values"]["search_provider"] == "brave"
    assert reloaded_body["values"]["search_fallback_enabled"] is True
    assert reloaded_body["values"]["response_bytes"] == 2097152

    # Readiness reflects Brave Search as active primary with SearXNG fallback ready
    readiness_res = admin.get("/api/architect/experience/readiness")
    assert readiness_res.status_code == 200
    readiness_body = readiness_res.json()
    assert readiness_body["search"] == "ready"
    assert readiness_body["search_provider"] == "brave"
    assert readiness_body["search_fallback_enabled"] is True
    assert readiness_body["search_fallback_available"] is True
    assert readiness_body["brave_api_key_configured"] is True

