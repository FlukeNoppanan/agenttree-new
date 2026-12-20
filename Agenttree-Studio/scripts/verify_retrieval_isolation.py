"""Public synthetic staging records, actual concurrent sessions and native query plans."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from time import monotonic
from uuid import uuid4
from unittest.mock import patch

from sqlalchemy import event, text
from sqlalchemy.orm import Session
from backend.db.session import engine
from backend.learning.contracts import LearningPolicy
from backend.learning.embeddings import Vector
from backend.learning.native_retrieval import search
from backend.models.auth import User
from backend.models.common import utc_now
from backend.models.knowledge import KnowledgeItem, KnowledgeSource
from scripts import index_learning_knowledge

v = Vector("fixture-q", "generation-A", [1.0] + [0.0] * 1023)
policy = LearningPolicy(retrieval_profile="native")


def main():
    with Session(engine) as db:
        assert db.scalar(text("select current_database()")) == "retrieval_app_stage"
        name = uuid4().hex
        user = User(username=name, username_key=name, password_hash="disabled")
        db.add(user)
        db.flush()
        owner = user.id
        row = KnowledgeItem(
            owner_id=owner,
            statement="CC0 staging knowledge on aquatic plants.",
            fingerprint=uuid4().hex,
            domain="wetland",
            topic="plants",
            verified_at=utc_now(),
            expires_at=utc_now() + timedelta(days=2),
        )
        db.add(row)
        db.flush()
        identity = row.id
        db.add(
            KnowledgeSource(
                knowledge_id=row.id,
                fingerprint=uuid4().hex,
                retrieved_at=utc_now(),
                evidence={"supporting_quote": row.statement, "license": "CC0-1.0"},
            )
        )
        db.commit()

    def retrieve():
        with Session(engine) as db:
            return search(
                db,
                db.get(User, owner),
                "knowledge",
                "aquatic plants",
                v,
                policy,
                monotonic() + 5,
            )

    first = retrieve()
    second = retrieve()
    assert first.ids == [identity] and second.diagnostics["result_cache_hit"]
    with Session(engine) as db:
        db.get(KnowledgeItem, identity).status = "quarantined"
        db.commit()
    assert not retrieve().ids
    with Session(engine) as db:
        db.get(KnowledgeItem, identity).status = "active"
        db.commit()

    class Encoder:
        def identity(self, _timeout):
            return v.model, v.digest

        def embed(self, _text, _timeout):
            return v

    args = [
        "index_learning_knowledge",
        "--owner",
        owner,
        "--model",
        v.model,
        "--digest",
        v.digest,
        "--limit",
        "1",
    ]
    dsn = os.environ["AGENTTREE_STUDIO_DATABASE_URL"]
    with (
        patch.dict(os.environ, {"RETRIEVAL_MAINTENANCE_DSN": dsn}),
        patch("sys.argv", args),
        patch.object(index_learning_knowledge, "OllamaEmbeddings", Encoder),
    ):
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda _: index_learning_knowledge.main(), range(2)))
    hit = retrieve()
    assert hit.dense_ids == (identity,)
    with Session(engine) as db:
        n = db.scalar(
            text(
                "select count(*) from learning_knowledge_vectors where knowledge_id=:i"
            ),
            {"i": identity},
        )
        assert n == 1
        db.get(KnowledgeItem, identity).statement = "Change under test."
        db.commit()
    assert not retrieve().ids
    print(
        json.dumps(
            {
                "parallel_dense_sparse": first.diagnostics["parallel"],
                "cache_hit": True,
                "revocation_visible": False,
                "concurrent_workers": 2,
                "generation_rows": n,
                "after_statement_change": 0,
                "provider": "deterministic worker fixture",
            }
        )
    )


if __name__ == "__main__":
    main()
