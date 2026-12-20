"""Compare current-size and aged Knowledge lookups in isolated PostgreSQL."""

import json
from datetime import timedelta
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from backend.db.session import engine
from backend.learning import knowledge
from backend.learning.contracts import LearningPolicy
from backend.learning.embeddings import Vector
from backend.learning.native_retrieval import search
from backend.models.auth import User
from backend.models.common import utc_now
from backend.models.knowledge import KnowledgeItem


def main():
    with Session(engine) as db:
        if db.scalar(text("SELECT current_database()")) != "retrieval_app_stage":
            raise RuntimeError("Requires isolated retrieval_app_stage")
        users = [
            User(
                username=uuid4().hex, username_key=uuid4().hex, password_hash="fixture"
            )
            for _ in range(2)
        ]
        db.add_all(users)
        db.flush()
        owner, other = users
        query = Vector("fixture", "shadow-v1", [1.0] + [0.0] * 1023)
        ordinary = Vector(query.model, query.digest, [0.0, 1.0] + [0.0] * 1022)
        scope = SimpleNamespace(
            domains=("network",), domain_descriptors=(), intent_analysis={}
        )
        now = utc_now()

        def item(user, i, vector=ordinary, *, days=0, expired=False, quarantined=False):
            row = KnowledgeItem(
                owner_id=user.id,
                domain="network",
                topic="review",
                status="quarantined" if quarantined else "active",
                fingerprint=uuid4().hex,
                statement=f"fixture review {i}",
                verified_at=now - timedelta(days=days),
                expires_at=now + timedelta(days=-1 if expired else 1),
                embedding=vars(vector),
            )
            db.add(row)
            return row

        target = item(owner, "old valid", query, days=330)
        forbidden = [
            item(other, "foreign", query),
            item(owner, "expired", query, expired=True),
            item(owner, "quarantined", query, quarantined=True),
        ]
        for i in range(16):
            item(owner, i)
        db.flush()
        evidence = []
        for size in (17, 301, 3001):
            existing = db.scalar(
                select(func.count(KnowledgeItem.id)).where(
                    KnowledgeItem.owner_id == owner.id,
                    KnowledgeItem.status == "active",
                    KnowledgeItem.expires_at > now,
                )
            )
            for i in range(size - existing):
                item(owner, i)
            db.flush()
            legacy_ms, native_ms = [], []
            for _ in range(15):
                start = monotonic()
                legacy_ids = [
                    r.id for r in knowledge.retrieve(db, owner.id, scope, 240)
                ]
                legacy_ms.append((monotonic() - start) * 1000)
                start = monotonic()
                result = search(
                    db,
                    owner,
                    "knowledge",
                    "fixture review",
                    query,
                    LearningPolicy(native_rank_mode="dense"),
                    monotonic() + 3,
                )
                native_ms.append((monotonic() - start) * 1000)
                assert (
                    result.ids[0] == target.id
                    and result.diagnostics["dense"] == "exact"
                )
                assert not ({r.id for r in forbidden} & set(result.ids))
            assert (target.id in legacy_ids) == (size < 240)
            evidence.append(
                dict(
                    eligible=size,
                    runs=15,
                    legacy_old_recall=target.id in legacy_ids,
                    native_old_rank=1,
                    native_ms=native_ms,
                    legacy_ms=legacy_ms,
                    leak=False,
                    route="exact",
                )
            )
        db.rollback()
        print(json.dumps(evidence))


if __name__ == "__main__":
    main()
