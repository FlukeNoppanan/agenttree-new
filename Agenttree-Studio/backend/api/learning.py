"""Learning Memory API, separated from execution and protected by Studio grants."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import Field
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified
from sqlalchemy.orm.exc import StaleDataError

from backend.api.auth import current_user
from backend.db.session import get_db
from backend.learning.contracts import Contract, ExperienceFeedback, LearningPolicy, Requirements
from backend.learning.embeddings import OllamaEmbeddings
from backend.learning.engine import embed
from backend.learning.research import FallbackSearchProvider, configured_search
from backend.learning.semantic_index import native_available
from backend.learning.requirements import private_text
from backend.learning.retrieval import embedding_input, tokens
from backend.learning.store import (
    POLICY_SCOPE, brave_api_key_configured, clear_brave_api_key, fixture_bound,
    import_experiences, outcomes, policy, set_brave_api_key, visible_cases, write_embedding,
)
from backend.models.common import utc_now
from backend.models.experience import ExperienceCase, ExperienceEmbedding
from backend.models.knowledge import KnowledgeItem
from backend.models.runtime_policy import PolicyChange, RuntimePolicy
from backend.services.errors import ResourceNotFoundError, ServiceConfigurationError

memory = APIRouter(prefix="/architect/experience", tags=["experience memory"])
settings = APIRouter(prefix="/runtime-settings/learning", tags=["learning settings"])


class ImportSelection(Contract):
    tree_ids: list[UUID] = Field(min_length=1, max_length=25)


class PolicyChangeRequest(Contract):
    revision: int = Field(ge=0)
    values: LearningPolicy


class SearchCredentialsRequest(Contract):
    brave_api_key: str = Field(min_length=1, max_length=512)


def _case(db, user, identity):
    case = db.scalar(visible_cases(user).where(ExperienceCase.id == str(identity)))
    if case is None:
        raise ResourceNotFoundError("Experience not found.")
    return case


def _read(db, user, case, detailed=False):
    evidence = outcomes(db, case, user)
    excluded = evidence["state"] == "quarantined" or (case.archived and fixture_bound(db, case))
    eligibility = ("excluded" if excluded else "archived" if case.archived else
                   "needs_review" if evidence["state"] == "poor" else
                   "validated" if evidence["state"] == "validated" else "provisional")
    return {"id": case.id, "title": case.blueprint["title"], "summary": case.blueprint["summary"],
            "category": case.requirements["category"],
            "presentation_domain": _experience_domain(case),
            "agent_count": len(case.blueprint.get("agents") or []),
            "approved": evidence["team_approved"],
            "outcomes": evidence, "eligibility": eligibility,
            "origin": case.origin, "created_at": case.created_at, "updated_at": case.updated_at,
            "revision": case.revision, "archived": case.archived, "rating": case.rating,
            "feedback": case.feedback, **({
                "requirements": case.requirements, "blueprint": case.blueprint, "provenance": case.provenance,
                "reuse_history": _reuse_history(db, user, case.id),
                "indexes": [{"model": row.model, "digest": row.digest, "dimensions": row.dimensions}
                            for row in db.scalars(select(ExperienceEmbedding).where(ExperienceEmbedding.case_id == case.id))],
            } if detailed else {})}


def _experience_domain(case):
    from backend.learning.requirements import domain

    stored = case.requirements["category"]
    if stored in {"document", "general"} and domain(case.requirements.get("objective") or "") == "rpg_open":
        return "rpg_open"
    return stored


def _reuse_history(db, user, case_id):
    # These are retained proposals visible to this owner, not a global usage counter.
    rows = db.execute(visible_cases(user).with_only_columns(
        ExperienceCase.id, ExperienceCase.blueprint, ExperienceCase.provenance, ExperienceCase.created_at,
    ).order_by(ExperienceCase.created_at.desc(), ExperienceCase.id).limit(240))
    return [{"id": identity, "title": blueprint["title"], "created_at": created}
            for identity, blueprint, provenance, created in rows
            if case_id in (provenance.get("selected_case_ids") or [])][:12]


@memory.get("")
def list_memory(request: Request, db: Session = Depends(get_db), query: Annotated[str, Query(max_length=120)] = "",
                limit: Annotated[int, Query(ge=1, le=50)] = 24):
    user = current_user(request, db)
    cases = db.scalars(visible_cases(user).order_by(ExperienceCase.updated_at.desc(), ExperienceCase.id)
                      .limit(policy(db).candidate_limit if query else limit))
    terms = tokens(query)
    rows = []
    for case in cases:
        if terms and not terms.intersection(tokens(
                f"{case.blueprint['title']} {case.blueprint['summary']} {case.requirements['objective']}")):
            continue
        rows.append(_read(db, user, case))
        if len(rows) >= limit:
            break
    return rows


@memory.post("/import")
def import_memory(payload: ImportSelection, request: Request, db: Session = Depends(get_db)):
    if not policy(db).memory_enabled:
        raise HTTPException(409, "Experience Memory is disabled.")
    return {"imported": import_experiences(db, current_user(request, db), [str(item) for item in payload.tree_ids])}


_EXPECTED_NATIVE_DIMS = 1024
_KNOWN_NON_1024_MODELS = ("nomic-embed-text", "all-minilm", "mxbai-embed-large", "bge-small", "text-embedding-3-large")


def _dimension_warning(db: Session, configured_model: str | None) -> str | None:
    if configured_model:
        lowered = configured_model.lower()
        for pattern in _KNOWN_NON_1024_MODELS:
            if pattern in lowered:
                return (
                    f"Configured embedding model '{configured_model}' typically does not emit "
                    f"{_EXPECTED_NATIVE_DIMS} dimensions required by native pgvector vector({_EXPECTED_NATIVE_DIMS})."
                )
        bad_dims = list(db.scalars(
            select(ExperienceEmbedding.dimensions)
            .where(ExperienceEmbedding.model == configured_model, ExperienceEmbedding.dimensions != _EXPECTED_NATIVE_DIMS)
            .distinct()
            .limit(5)
        ))
        if bad_dims:
            return (
                f"Embedding model '{configured_model}' produced dimension(s) {bad_dims}, "
                f"which do not match pgvector vector({_EXPECTED_NATIVE_DIMS})."
            )
    else:
        bad_dims = list(db.scalars(
            select(ExperienceEmbedding.dimensions)
            .where(ExperienceEmbedding.dimensions != _EXPECTED_NATIVE_DIMS)
            .distinct()
            .limit(5)
        ))
        if bad_dims:
            return (
                f"Stored embeddings contain dimension(s) {bad_dims}, "
                f"which do not match pgvector vector({_EXPECTED_NATIVE_DIMS})."
            )
    return None


@memory.get("/readiness")
def readiness(db: Session = Depends(get_db)):
    effective = policy(db)
    native = native_available(db)
    db.rollback()
    embeddings = OllamaEmbeddings()
    configured_model = embeddings.model if embeddings.origin and embeddings.model else None
    identity = embeddings.identity(2) if effective.memory_enabled else None
    brave_configured = brave_api_key_configured(db)
    search_fallback_available = False
    if not effective.research_enabled:
        search_status = "disabled"
    else:
        try:
            search = configured_search(db)
        except TypeError:
            search = configured_search()
        if search is None:
            search_status = "unconfigured"
        elif isinstance(search, FallbackSearchProvider):
            primary_ready = search.primary.ready()
            fallback_ready = search.fallback.ready() if search.fallback is not None else False
            search_fallback_available = fallback_ready
            if primary_ready or (effective.search_fallback_enabled and fallback_ready):
                search_status = "ready"
            else:
                search_status = "unavailable"
        else:
            search_status = "ready" if search.ready() else "unavailable"
    dim_warning = _dimension_warning(db, configured_model) if effective.memory_enabled else None
    return {
        "memory_enabled": effective.memory_enabled,
        "research_enabled": effective.research_enabled,
        "search": search_status,
        "search_provider": effective.search_provider,
        "search_fallback_enabled": effective.search_fallback_enabled,
        "search_fallback_available": search_fallback_available,
        "brave_api_key_configured": brave_configured,
        "embedding_model": configured_model,
        "embedding_available": identity is not None,
        "native_vector": native,
        "expected_native_dimensions": _EXPECTED_NATIVE_DIMS,
        "dimension_warning": dim_warning,
    }


@memory.get("/{identity}")
def read_memory(identity: UUID, request: Request, db: Session = Depends(get_db)):
    user = current_user(request, db)
    return _read(db, user, _case(db, user, identity), detailed=True)


@memory.patch("/{identity}")
def update_memory(identity: UUID, payload: ExperienceFeedback, request: Request, db: Session = Depends(get_db)):
    user = current_user(request, db)
    row = _case(db, user, identity)
    if row.revision != payload.expected_revision:
        raise HTTPException(409, "Experience changed. Reload before editing.")
    values = payload.model_dump(exclude_unset=True, exclude={"expected_revision"})
    if row.archived and values.get("archived") is False and fixture_bound(db, row):
        raise HTTPException(409, "An experience excluded from learning cannot be restored to the active library.")
    prior = {"rating": row.rating, "feedback": row.feedback, "archived": row.archived}
    for key, value in values.items():
        if key == "archived" and value is None:
            continue
        setattr(row, key, private_text(value, 600) if key == "feedback" and value else value)
    if any(getattr(row, key) != value for key, value in prior.items()):
        last = row.provenance.get("feedback_history", [])[-19:]
        row.provenance = {**row.provenance, "feedback_history": [
            *last, {**prior, "revision": row.revision, "changed_at": utc_now().isoformat()},
        ]}
    try:
        db.commit()
    except StaleDataError:
        db.rollback()
        raise HTTPException(409, "Experience changed. Reload before editing.") from None
    return _read(db, user, row, detailed=True)


@memory.delete("/{identity}", status_code=204)
def delete_memory(identity: UUID, request: Request, db: Session = Depends(get_db)):
    row = _case(db, current_user(request, db), identity)
    if not row.archived:
        raise HTTPException(409, "Archive an experience before deleting it.")
    # Explicitly delete child indexes as well, including legacy SQLite hosts
    # whose foreign-key enforcement may have been disabled.
    for child in db.scalars(select(ExperienceEmbedding).where(ExperienceEmbedding.case_id == row.id)):
        db.delete(child)
    db.delete(row)
    try:
        db.commit()
    except StaleDataError:
        db.rollback()
        raise HTTPException(409, "Experience changed. Reload before deleting.") from None
    return Response(status_code=204)


@memory.post("/{identity}/reindex")
def reindex_memory(identity: UUID, request: Request, db: Session = Depends(get_db)):
    user = current_user(request, db)
    row = _case(db, user, identity)
    effective = policy(db)
    if not effective.memory_enabled or row.archived or fixture_bound(db, row):
        raise HTTPException(409, "Indexing is unavailable for this experience.")
    requirement = Requirements.model_validate(row.requirements)
    case_id, revision = row.id, row.revision
    db.rollback()
    configured = OllamaEmbeddings()
    pinned = effective.retrieval_profile=="native" and bool(effective.native_model)
    if pinned:
        configured.model = effective.native_model
    model = configured.identity(4)
    if pinned and (not model or model[1]!=effective.native_digest):
        raise HTTPException(409,"Configured embedding build does not match the selected generation")
    if model:
        current = db.get(ExperienceEmbedding, (case_id, *model))
        reusable = bool(current)
        if reusable and effective.retrieval_profile=="native":
            from backend.learning.native_retrieval import available
            if available(db):
                reusable = db.scalar(text("""SELECT native_state='ready' FROM learning_embeddings
                    WHERE case_id=:id AND model=:model AND digest=:digest"""),
                    {"id":case_id,"model":model[0],"digest":model[1]})
        if reusable and not fixture_bound(db, _case(db, user, identity)):
            return {"model": current.model, "digest": current.digest, "dimensions": current.dimensions, "reused": True}
    db.rollback()
    result = embed(embedding_input(requirement), 16, **({"model":effective.native_model,"digest":effective.native_digest} if pinned else {}))
    if result is None:
        raise HTTPException(503, "The configured local embedding model did not return a vector.")
    row = db.scalar(visible_cases(user).where(ExperienceCase.id==case_id).with_for_update()
                    .execution_options(populate_existing=True))
    if row is None or row.revision != revision or row.archived or fixture_bound(db, row):
        raise HTTPException(409, "This experience is no longer available for indexing.")
    try:
        write_embedding(db, row.id, result)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "The embedding index changed during indexing.") from None
    return {"model": result.model, "digest": result.digest, "dimensions": len(result.values), "reused": False}


@settings.get("")
def read_policy(db: Session = Depends(get_db)):
    row = db.get(RuntimePolicy, POLICY_SCOPE)
    return {"revision": row.revision if row else 0, "values": policy(db), "defaults": LearningPolicy()}


@settings.get("/indexing")
def indexing_progress(request: Request, db: Session = Depends(get_db)):
    from backend.learning.native_retrieval import telemetry
    if not current_user(request, db).is_admin:
        raise HTTPException(403, "Administrator access required")
    effective = policy(db)
    embeddings = OllamaEmbeddings()
    configured_model = effective.native_model or (embeddings.model if embeddings.origin and embeddings.model else None)
    result = {
        "profile": effective.retrieval_profile,
        "traffic": telemetry(),
        "projections": {},
        "queue": {},
        "expected_native_dimensions": _EXPECTED_NATIVE_DIMS,
        "dimension_warning": _dimension_warning(db, configured_model),
    }
    if db.get_bind().dialect.name != "postgresql":
        return result
    if db.scalar(text("SELECT to_regclass('learning_index_jobs') IS NULL")):
        return result
    for name in ("learning_embeddings","learning_knowledge"):
        result["projections"][name] = dict(db.execute(text(f"SELECT native_state,count(*) FROM {name} GROUP BY 1")).all())
    if result["projections"].get("learning_embeddings", {}).get("invalid") and not result["dimension_warning"]:
        result["dimension_warning"] = (
            f"Some rows in learning_embeddings have native_state='invalid' "
            f"(likely dimension mismatch with pgvector vector({_EXPECTED_NATIVE_DIMS}))."
        )
    result["queue"] = dict(db.execute(text("SELECT state,count(*) FROM learning_index_jobs GROUP BY 1")).all())
    return result


@settings.put("")
def save_policy(payload: PolicyChangeRequest, request: Request, db: Session = Depends(get_db)):
    actor = current_user(request, db)
    if not actor.is_admin:
        raise HTTPException(403, "Administrator access required")
    row = db.get(RuntimePolicy, POLICY_SCOPE)
    if (row.revision if row else 0) != payload.revision:
        raise HTTPException(409, "Learning settings changed. Reload before saving.")
    prior = policy(db).model_dump()
    values = payload.values.model_dump()
    sensitive = ("retrieval_profile","active_knowledge_quota","native_model","native_digest","native_ann_enabled","native_exact_limit","native_ef_search","native_ivf_probes","native_search_ms","native_rank_mode","native_candidates","evidence_items")
    if not actor.is_admin and any(prior[key]!=values[key] for key in sensitive):
        raise HTTPException(403, "Administrator access required for retrieval configuration")
    if values["retrieval_profile"]=="native" and prior["retrieval_profile"]!="native":
        postgres = db.get_bind().dialect.name=="postgresql"
        if not postgres or not db.scalar(text("SELECT to_regclass('learning_index_jobs') IS NOT NULL")):
            raise HTTPException(409, "Native retrieval migrations are required")
    changes = {key: [prior[key], value] for key, value in values.items() if prior[key] != value}
    if changes:
        if row is None:
            row = RuntimePolicy(scope=POLICY_SCOPE)
            db.add(row)
        row.values = values
        flag_modified(row, "values")
        db.add(PolicyChange(scope=POLICY_SCOPE, actor=actor.id, changes=changes))
        try:
            db.commit()
        except (IntegrityError, StaleDataError):
            db.rollback()
            raise HTTPException(409, "Learning settings changed. Reload before saving.") from None
    return read_policy(db)


@settings.put("/search-credentials")
def save_search_credentials(payload: SearchCredentialsRequest, request: Request, db: Session = Depends(get_db)):
    actor = current_user(request, db)
    if not actor.is_admin:
        raise HTTPException(403, "Administrator access required")
    try:
        set_brave_api_key(db, payload.brave_api_key, actor.id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except ServiceConfigurationError as exc:
        raise HTTPException(503, str(exc)) from None
    return {"brave_api_key_configured": True}


@settings.delete("/search-credentials")
def remove_search_credentials(request: Request, db: Session = Depends(get_db)):
    actor = current_user(request, db)
    if not actor.is_admin:
        raise HTTPException(403, "Administrator access required")
    clear_brave_api_key(db, actor.id)
    return {"brave_api_key_configured": False}


knowledge_memory = APIRouter(prefix="/architect/knowledge", tags=["knowledge intelligence"])


@knowledge_memory.get("")
def knowledge_workspace(
    request: Request, db: Session = Depends(get_db),
    query: Annotated[str, Query(max_length=120)] = "",
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
    domain: Annotated[str, Query(max_length=64)] = "",
    status: Annotated[str, Query(max_length=20)] = "",
    source: Annotated[str, Query(max_length=120)] = "",
    sort: Annotated[str, Query(pattern="^(recent|reuse)$")] = "recent",
    reused_only: bool = False,
):
    from sqlalchemy import or_
    from backend.learning import knowledge
    from backend.learning.analytics import audit_session, workspace_analytics
    from backend.models.knowledge import KnowledgeAudit, KnowledgePattern, KnowledgeSource

    user = current_user(request, db)
    statement = knowledge.list_items(user.id)
    now = utc_now()
    if query.strip():
        statement = statement.where(or_(*(column.icontains(query.strip(), autoescape=True)
                                     for column in (KnowledgeItem.topic, KnowledgeItem.domain, KnowledgeItem.statement))))
    if domain:
        statement = statement.where(KnowledgeItem.domain == domain)
    if status in {"active", "stale", "quarantined", "archived"}:
        statement = statement.where(KnowledgeItem.status == ("active" if status == "stale" else status))
        if status in {"active", "stale"}:
            statement = statement.where(KnowledgeItem.expires_at < now if status == "stale" else KnowledgeItem.expires_at >= now)
    if source.strip():
        statement = statement.where(KnowledgeItem.id.in_(select(KnowledgeSource.knowledge_id).where(
            KnowledgeSource.evidence["url"].as_string().icontains(source.strip(), autoescape=True),
        )))
    if reused_only:
        statement = statement.where(KnowledgeItem.usage_count > 0)
    order = (KnowledgeItem.usage_count.desc(),) if sort == "reuse" else ()
    items = list(db.scalars(statement.order_by(*order, KnowledgeItem.verified_at.desc(),
                                              KnowledgeItem.id).offset(offset).limit(26)))
    sources = knowledge.sources_for(db, [row.id for row in items[:25]])
    patterns = list(db.scalars(select(KnowledgePattern).where(KnowledgePattern.owner_id == user.id)
                              .order_by(KnowledgePattern.id).offset(offset).limit(26)))
    audits = list(db.scalars(select(KnowledgeAudit).where(KnowledgeAudit.owner_id == user.id)
                            .order_by(KnowledgeAudit.created_at.desc(), KnowledgeAudit.id).offset(offset).limit(26)))
    visible = {row[0] for row in db.execute(visible_cases(user).with_only_columns(ExperienceCase.id).where(
        ExperienceCase.archived.is_(False), ExperienceCase.rating >= 4))}
    summary = workspace_analytics(db, user, now)
    return {
        "items": [{"id": row.id, "domain": row.domain, "topic": row.topic, "statement": row.statement,
                   "status": row.status if row.status != "active" or knowledge.timestamp(row.expires_at) >= now else "stale",
                   "conditions": row.conditions, "verified_at": row.verified_at, "expires_at": row.expires_at,
                   "usage_count": row.usage_count, "fingerprint": row.fingerprint,
                   "has_embedding": bool(row.embedding),
                   "embedding_model": row.embedding.get("model") if isinstance(row.embedding, dict) else None,
                   "embedding_dimensions": (
                       len(row.embedding["values"])
                       if isinstance(row.embedding, dict) and isinstance(row.embedding.get("values"), list)
                       else None
                   ),
                   "sources": sources.get(row.id, [])} for row in items[:25]],
        "patterns": [{"id": row.id, "domain": row.domain, "version": row.version, **row.facts,
                      "experience_ids": [key for key in row.facts["experience_ids"] if key in visible],
                      "observations": sum(key in visible for key in row.facts["experience_ids"]),
                      "status": (row.facts["status"] if all(key in visible for key in row.facts["experience_ids"]) else "needs_revalidation")}
                     for row in patterns[:25]],
        "activity": [audit_session(row) for row in audits[:25]],
        "readiness": summary.pop("readiness"),
        "overview": summary,
        "has_more": {"knowledge": len(items) > 25, "patterns": len(patterns) > 25, "activity": len(audits) > 25},
    }


@knowledge_memory.get("/audit/{identity}")
def knowledge_audit(identity: UUID, request: Request, db: Session = Depends(get_db)):
    from backend.models.knowledge import KnowledgeAudit

    user = current_user(request, db)
    row = db.scalar(select(KnowledgeAudit).where(KnowledgeAudit.id == str(identity), KnowledgeAudit.owner_id == user.id))
    if row is None:
        raise ResourceNotFoundError("Knowledge audit not found.")
    return row.result


@knowledge_memory.patch("/{identity}")
def archive_knowledge(identity: UUID, request: Request, db: Session = Depends(get_db)):
    from backend.learning.knowledge import list_items

    user = current_user(request, db)
    row = db.scalar(list_items(user.id).where(KnowledgeItem.id == str(identity)))
    if row is None:
        raise ResourceNotFoundError("Knowledge not found.")
    row.status = "archived"
    db.commit()
    return {"id": row.id, "status": row.status}


@knowledge_memory.delete("/{identity}", status_code=204)
def delete_knowledge(identity: UUID, request: Request, db: Session = Depends(get_db)):
    from sqlalchemy import delete
    from backend.learning.knowledge import list_items
    from backend.models.knowledge import KnowledgeSource

    user = current_user(request, db)
    row = db.scalar(list_items(user.id).where(KnowledgeItem.id == str(identity)))
    if row is None:
        raise ResourceNotFoundError("Knowledge not found.")
    if row.status != "archived":
        raise HTTPException(409, "Archive knowledge before deleting it.")
    db.execute(delete(KnowledgeSource).where(KnowledgeSource.knowledge_id == row.id))
    db.delete(row)
    db.commit()
    return Response(status_code=204)

