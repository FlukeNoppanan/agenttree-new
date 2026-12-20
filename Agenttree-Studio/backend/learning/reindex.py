"""Reindex eligible saved experiences with the configured local Model."""

import argparse
import json

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from backend.db.session import SessionLocal
from backend.learning.contracts import Requirements
from backend.learning.embeddings import OllamaEmbeddings
from backend.learning.retrieval import embedding_input
from backend.learning.store import fixture_bound, visible_cases, write_embedding
from backend.models.auth import User
from backend.models.experience import ExperienceCase, ExperienceEmbedding
from backend.services.auth_service import AuthService


def reindex(db, connector, limit, dry_run):
    identity = connector.identity(6)
    if not identity:
        raise RuntimeError("Configured local Embedding Model was not discovered.")
    stats = dict(examined=0, eligible=0, indexed=0, unchanged=0, excluded=0, unavailable=0)
    # Outer operator scan only selects identifiers. Every record is inspected
    # through its active owner's current permissions before it leaves the DB.
    candidates = db.execute(select(ExperienceCase.id, ExperienceCase.owner_id)
        .where(ExperienceCase.archived.is_(False))
        .order_by(ExperienceCase.created_at, ExperienceCase.id).limit(limit)).all()
    for case_id, owner_id in candidates:
        stats["examined"] += 1
        owner = db.get(User, owner_id)
        row = None
        if owner and owner.is_active and AuthService.has_permission(owner, "manage_trees_agents"):
            row = db.scalar(visible_cases(owner).where(ExperienceCase.id == case_id))
        if row is None or fixture_bound(db, row):
            stats["excluded"] += 1
            continue
        stats["eligible"] += 1
        if db.get(ExperienceEmbedding, (case_id, *identity)):
            stats["unchanged"] += 1
            continue
        text = embedding_input(Requirements.model_validate(row.requirements))
        db.rollback()
        if dry_run:
            continue
        result = connector.embed(text, 20)
        if not result or (result.model, result.digest) != identity:
            stats["unavailable"] += 1
            continue
        current = db.scalar(visible_cases(owner).where(ExperienceCase.id == case_id))
        if not current or current.archived or not owner.is_active or not AuthService.has_permission(
            owner, "manage_trees_agents"
        ) or fixture_bound(db, current):
            stats["excluded"] += 1
            continue
        try:
            write_embedding(db, case_id, result)
            db.commit()
            stats["indexed"] += 1
        except IntegrityError:
            db.rollback()
            stats["unchanged"] += 1
    return {"model": identity[0], "digest": identity[1], **stats}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=1000, choices=range(1, 1001), metavar="1..1000")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    with SessionLocal() as db:
        print(json.dumps(reindex(db, OllamaEmbeddings(), args.limit, args.dry_run)))


if __name__ == "__main__":
    main()
