from types import SimpleNamespace
from time import monotonic

import httpx
import pytest

from backend.learning.knowledge import _claim_compatible
from backend.learning.local_reranker import rerank
from backend.learning.native_retrieval import allocate_evidence, reciprocal_ranks


def test_rrf_deduplicates_per_list_and_breaks_ties_by_id():
    assert reciprocal_ranks([["c", "b", "b"], ["b", "a"]], 2) == ["b", "c"]
    assert reciprocal_ranks([["b"], ["a"]], 2) == ["a", "b"]


def test_native_knowledge_search_keeps_cosine_scores_through_cache(monkeypatch):
    from backend.learning import native_retrieval
    from backend.learning.contracts import LearningPolicy
    from backend.learning.embeddings import Vector

    user = SimpleNamespace(id="search-owner", is_active=True, is_admin=True, tree_access_mode="all")
    rows = [("close", .12), ("related", .28), ("distant", .83)]
    calls = []

    class FixtureSession:
        new, dirty, deleted = (), (), ()
        get_bind = lambda self: self
        get = lambda self, *_args, **_kwargs: user
        execute = lambda self, *_: SimpleNamespace(one=lambda: ("snapshot", None))
        scalars = lambda self, *_: iter(key for key, _ in rows)

    def nearest(*_):
        calls.append(True)
        return rows, "exact", []

    monkeypatch.setattr(native_retrieval, "_nearest", nearest)
    db = FixtureSession()
    policy = LearningPolicy(native_rank_mode="dense", native_ann_enabled=False)
    vector = Vector("fixture-model", "generation", [1.] * 1024)
    first = native_retrieval.search(db, user, "knowledge", "water quality", vector, policy, monotonic()+3, limit=3)
    cached = native_retrieval.search(db, user, "knowledge", "water quality", vector, policy, monotonic()+3, limit=3)
    assert first.ids == cached.ids == ["close", "related", "distant"]
    assert first.semantic_scores == cached.semantic_scores == pytest.approx({"close": .88, "related": .72, "distant": .17})
    assert cached.diagnostics["result_cache_hit"] and len(calls) == 2  # active and auxiliary generations


@pytest.mark.parametrize(
    ("one", "two"),
    [
        ("no support", "support"),
        ("5 ms", "5 s"),
        ("0.50", "0.05"),
        ("before", "after"),
        ("enable", "disable"),
        ("v2.1", "v3.1"),
        ("-5 kg", "+5 kg"),
        ("ต้องเปิด", "ห้ามเปิด"),
    ],
)
def test_similar_vectors_cannot_override_conflicting_constraints(one, two):
    prefix = "Device operating policy for the network must use "
    assert not _claim_compatible(prefix + one, prefix + two)


def test_coverage_reserves_room_for_second_mandatory_requirement():
    rows = [
        SimpleNamespace(id=t, text=t)
        for t in ["vlan isolation", "vlan", "address mask", "bonus"]
    ]

    def req(description, required, weight):
        return SimpleNamespace(
            id=description, description=description, is_required=required, weight=weight
        )

    requirements = [
        req("vlan isolation", True, 5),
        req("address mask", True, 3),
        req("bonus", False, 9),
    ]
    chosen = allocate_evidence(
        rows,
        requirements,
        lambda r, x: True,
        lambda r, x: None,
        lambda s: set(s.split()),
        2,
        64,
    )
    assert [x.text for x in chosen] == ["vlan isolation", "address mask"]


def test_reranker_timeout_preserves_rrf(monkeypatch):
    monkeypatch.setenv("AGENTTREE_RERANK_ORIGIN", "http://127.0.0.1:8080")
    rows = [SimpleNamespace(statement="bounded local query")]

    def timeout(_):
        raise httpx.ReadTimeout("fixture")

    assert rerank(
        "test", rows, monotonic() + 2, transport=httpx.MockTransport(timeout)
    ) == (rows, "timeout")


def test_adaptive_rank_mode_prioritizes_literal_identifiers():
    from backend.learning.native_retrieval import _rank_mode

    assert (
        _rank_mode("TLS1.3 and 10 ms", "adaptive", True, "critical", False)
        == "weighted_rrf"
    )
    assert (
        _rank_mode("background discussion", "adaptive", True, "optional", False)
        == "dense"
    )
    assert (
        _rank_mode("background discussion", "adaptive", True, "optional", True) == "rrf"
    )
    assert (
        _rank_mode("background discussion", "dense", False, "required", False)
        == "lexical"
    )
    assert reciprocal_ranks([["dense"], ["literal"]], 2, weights=(1, 1.5)) == [
        "literal",
        "dense",
    ]
