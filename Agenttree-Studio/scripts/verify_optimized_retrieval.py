"""Exercise opt-in queueing, rollback and index-availability fallback on isolated staging."""

from datetime import timedelta
import json
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.db.session import engine
from backend.learning.contracts import LearningPolicy, SourceEvidence
from backend.learning.embeddings import Vector
from backend.learning.knowledge import persist
from backend.learning.native_retrieval import search
from backend.models.auth import User
from backend.models.common import utc_now


def main():
    with Session(engine) as db:
        if db.scalar(text("SELECT current_database()")) != "retrieval_app_stage":
            raise RuntimeError("Requires isolated app staging")
        name = uuid4().hex
        user = User(username=name, username_key=name, password_hash="disabled")
        db.add(user)
        db.flush()
        req = SimpleNamespace(
            domain="testing", topic="freshwater", id="r1", title="Freshwater"
        )
        claim = "Wetland plants stabilize shoreline soil and filter runoff."
        source = SourceEvidence(
            title="CC0 local fixture",
            url="https://example.org/wetlands",
            query="fixture",
            content_hash="f" * 64,
            retrieved_at=utc_now().isoformat(),
            license="CC0-1.0",
            reliability="primary",
            excerpt=claim
            + " The licensed staging fixture provides extra context about freshwater plant habitats.",
        )
        model, digest = "fixture-embedding", "queue-v3"
        item, created = persist(
            db, user.id, req, source, claim, 30, count=0, generation=(model, digest)
        )
        same, duplicate_created = persist(
            db, user.id, req, source, claim, 30, count=1, generation=(model, digest)
        )
        assert created and same == item and not duplicate_created

        def jobs():
            return db.scalar(
                text("SELECT count(*) FROM learning_index_jobs WHERE knowledge_id=:id"),
                {"id": item},
            )

        assert jobs() == 1
        vector = Vector(model, digest, [1.0] + [0.0] * 1023)
        db.execute(
            text("""UPDATE learning_knowledge SET embedding=json_build_object('model',CAST(:m AS text),'digest',CAST(:d AS text),'values',
         CAST(:v AS json)),verified_at=:old,expires_at=:future WHERE id=:id"""),
            {
                "m": model,
                "d": digest,
                "v": str(vector.values),
                "id": item,
                "old": utc_now() - timedelta(days=350),
                "future": utc_now() + timedelta(days=1),
            },
        )
        policy = LearningPolicy(native_ann_enabled=True, native_rank_mode="rrf")
        found = search(
            db, user, "knowledge", "wetland", vector, policy, monotonic() + 3
        )
        assert found.ids == [item] and found.diagnostics["dense"] == "exact"
        db.execute(
            text(
                "UPDATE learning_knowledge SET expires_at=now()-interval '1 min' WHERE id=:id"
            ),
            {"id": item},
        )
        assert not search(
            db, user, "knowledge", "wetland", vector, policy, monotonic() + 3
        ).ids
        db.execute(
            text("UPDATE learning_knowledge SET status='quarantined' WHERE id=:id"),
            {"id": item},
        )
        previous = db.execute(
            text(
                "SELECT status,statement FROM learning_knowledge_history WHERE knowledge_id=:id"
            ),
            {"id": item},
        ).one()
        assert previous == ("active", claim)
        db.rollback()
    with Session(engine) as db:
        assert jobs() == 0
    print(
        json.dumps(
            {
                "auto_enqueued_once": True,
                "old_valid_selected": True,
                "expired_removed": True,
                "no_configured_index": "exact",
                "queue_rollback": True,
                "prior_revision_retained": True,
            }
        )
    )


if __name__ == "__main__":
    main()
