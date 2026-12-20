"""Isolated staging verification, including rollback of all fixture writes."""

from datetime import timedelta
from time import monotonic
from uuid import uuid4
import json

from sqlalchemy import select, text
from sqlalchemy.orm import Session
from backend.db.session import engine
from backend.learning import knowledge
from backend.learning.native_retrieval import search
from backend.learning.contracts import LearningPolicy
from backend.learning.embeddings import Vector
from backend.models.auth import User
from backend.models.common import utc_now
from backend.models.knowledge import KnowledgeItem
from backend.models.experience import ExperienceCase, ExperienceEmbedding


def main():
    with Session(engine) as db:
        assert db.scalar(text("SELECT current_database()")) in {
            "retrieval_stage",
            "retrieval_app_stage",
        }

        def owner():
            key = uuid4().hex
            user = User(username=key, username_key=key, password_hash="disabled")
            db.add(user)
            db.flush()
            return user

        user, other = owner(), owner()
        v = Vector("fixture", "fixture-build", [1.0] + [0.0] * 1023)
        embedded = {"model": v.model, "digest": v.digest, "values": v.values}
        now = utc_now()

        def item(who, statement, embedding=None, status="active", expiry=1, days=0):
            obj = KnowledgeItem(
                owner_id=who.id,
                domain="network",
                topic="test",
                statement=statement,
                embedding=embedding,
                fingerprint=uuid4().hex,
                status=status,
                verified_at=now - timedelta(days=days),
                expires_at=now + timedelta(days=expiry),
            )
            db.add(obj)
            return obj

        old = item(user, "เครื่องมือทดสอบ VLAN-802.1 v2.5", embedded, days=300)
        wrong = item(other, old.statement, embedded)
        expired = item(user, old.statement, embedded, expiry=-1)
        quarantined = item(user, old.statement, embedded, status="quarantined")
        invalid = item(user, "invalid", dict(embedded, values=[0.0] * 1024))
        for i in range(260):
            item(user, "other topic %d" % i)
        case = ExperienceCase(
            owner_id=user.id,
            requirements={"objective": old.statement},
            blueprint={},
            provenance={},
            origin="generated",
            fingerprint=uuid4().hex,
        )
        db.add(case)
        db.flush()
        db.add(
            ExperienceEmbedding(
                case_id=case.id,
                model=v.model,
                digest=v.digest,
                dimensions=1024,
                vector=v.values,
            )
        )
        db.flush()
        policy = LearningPolicy(retrieval_profile="native")

        def run(kind, q, vector):
            return search(db, user, kind, q, vector, policy, monotonic() + 10)

        recent = db.scalars(
            select(KnowledgeItem.id)
            .where(KnowledgeItem.owner_id == user.id)
            .order_by(KnowledgeItem.verified_at.desc())
            .limit(240)
        ).all()
        assert old.id not in recent
        hit = run("knowledge", "เครื่องมือ VLAN-802.1", v)
        assert hit.ids == [old.id], hit.diagnostics
        assert run("knowledge", "เครื่องมือ", None).ids == [old.id]
        assert run("experience", "VLAN-802.1", v).ids == [case.id]
        state = db.scalar(
            text("SELECT native_state FROM learning_knowledge WHERE id=:id"),
            {"id": invalid.id},
        )
        assert state == "invalid"
        assert (
            db.scalar(
                text(
                    "SELECT native_embedding <=> CAST(:q AS vector) FROM learning_knowledge WHERE id=:id"
                ),
                {"id": old.id, "q": str(v.values)},
            )
            == 0.0
        )
        old.status = "quarantined"
        db.flush()
        assert not run("knowledge", "เครื่องมือ", v).ids
        db.delete(old)
        db.flush()
        assert not run("knowledge", "เครื่องมือ", v).ids
        db.rollback()
        print(
            json.dumps(
                {
                    "old_relevant_in_legacy": False,
                    "native": hit.diagnostics,
                    "knowledge_rank": 1,
                    "lexical_only_thai": True,
                    "case_access": True,
                    "invalid_vector": state,
                    "cosine_delta": 0,
                    "quarantine_delete_visible": False,
                    "fixture_writes": "rolled_back",
                }
            )
        )


if __name__ == "__main__":
    main()
