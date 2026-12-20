from types import SimpleNamespace
import pytest
from pydantic import ValidationError
from backend.learning.contracts import LearningPolicy
from backend.learning.native_retrieval import allocate_evidence


def test_pinned_generation_needs_both_fields_and_default_quota_is_preserved():
    with pytest.raises(ValidationError):
        LearningPolicy(native_model="new-build")
    assert LearningPolicy().active_knowledge_quota == 1000
    assert (
        LearningPolicy(native_model="qwen", native_digest="abc").native_digest == "abc"
    )


def test_expansion_retains_verified_contradictions_within_budget():
    req = SimpleNamespace(id="r", description="new", is_required=True, weight=5)
    old = SimpleNamespace(id="old", text="conflict")
    new = SimpleNamespace(id="new", text="new")
    chosen = allocate_evidence(
        [new, old],
        [req],
        lambda r, x: True,
        lambda r, x: None,
        lambda t: {t},
        1,
        8,
        verified_ids={"old"},
    )
    assert chosen == [old]
