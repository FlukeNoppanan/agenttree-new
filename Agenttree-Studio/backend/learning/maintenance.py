"""Idempotent TTL retention pruning for expired KnowledgeItems and stale candidate ExperienceCases."""

from datetime import datetime, timedelta, timezone
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.learning.knowledge import timestamp
from backend.models.common import utc_now
from backend.models.experience import ExperienceCase, ExperienceEmbedding
from backend.models.knowledge import KnowledgeItem, KnowledgeSource


def _aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def prune_learning_data(
    db: Session,
    *,
    candidate_max_age_days: int = 30,
    mode: Literal["delete", "archive"] = "delete",
    dry_run: bool = False,
    now: datetime | None = None,
) -> dict:
    """Prune expired active KnowledgeItems and stale unapproved candidate ExperienceCases.

    Safe and idempotent: when ``dry_run=True`` no database writes are performed.
    """
    if candidate_max_age_days < 0:
        raise ValueError("candidate_max_age_days must be >= 0")
    if mode not in ("delete", "archive"):
        raise ValueError("mode must be 'delete' or 'archive'")

    current = _aware_utc(now) if now is not None else utc_now()
    cutoff = current - timedelta(days=candidate_max_age_days)

    active_items = list(db.scalars(select(KnowledgeItem).where(KnowledgeItem.status == "active")))
    expired_items = [
        item for item in active_items
        if item.expires_at is not None and timestamp(item.expires_at) <= current
    ]

    candidate_rows = list(db.scalars(select(ExperienceCase).where(
        ExperienceCase.origin == "generated",
        ExperienceCase.tree_version_id.is_(None),
        ExperienceCase.rating.is_(None),
    )))
    stale_candidates = [
        case for case in candidate_rows
        if (case.provenance or {}).get("experience_lifecycle") == "candidate"
        and case.updated_at is not None
        and _aware_utc(case.updated_at) <= cutoff
    ]

    expired_pruned = 0
    sources_pruned = 0
    candidates_pruned = 0
    embeddings_pruned = 0

    if not dry_run:
        for item in expired_items:
            if mode == "archive":
                item.status = "archived"
            else:
                for src in db.scalars(select(KnowledgeSource).where(KnowledgeSource.knowledge_id == item.id)):
                    db.delete(src)
                    sources_pruned += 1
                db.delete(item)
            expired_pruned += 1

        for case in stale_candidates:
            if mode == "archive":
                if not case.archived:
                    case.archived = True
                    candidates_pruned += 1
            else:
                for emb in db.scalars(select(ExperienceEmbedding).where(ExperienceEmbedding.case_id == case.id)):
                    db.delete(emb)
                    embeddings_pruned += 1
                db.delete(case)
                candidates_pruned += 1
        db.commit()

    return {
        "dry_run": dry_run,
        "mode": mode,
        "candidate_max_age_days": candidate_max_age_days,
        "expired_knowledge_found": len(expired_items),
        "expired_knowledge_pruned": expired_pruned,
        "knowledge_sources_pruned": sources_pruned,
        "stale_candidates_found": len(stale_candidates),
        "stale_candidates_pruned": candidates_pruned,
        "embeddings_pruned": embeddings_pruned,
    }
