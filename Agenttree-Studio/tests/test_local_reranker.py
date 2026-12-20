from time import monotonic
from types import SimpleNamespace
import httpx
from backend.learning.local_reranker import rerank


def test_tei_adapter_uses_index_and_ignores_remote_text(monkeypatch):
    monkeypatch.setenv("AGENTTREE_RERANK_ORIGIN", "http://reranker:8080")

    def respond(request):
        if request.url.path == "/info":
            return httpx.Response(200, json={"model_id": "Qwen/Qwen3-Reranker-0.6B"})
        return httpx.Response(
            200, json=[{"index": 1, "score": 0.8}, {"index": 0, "score": 0.1}]
        )

    a, b = [SimpleNamespace(statement=s) for s in ("a", "b")]
    assert rerank(
        "q", [a, b], monotonic() + 1, transport=httpx.MockTransport(respond)
    ) == ([b, a], "reranked")
