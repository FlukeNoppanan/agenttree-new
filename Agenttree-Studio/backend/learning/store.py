"""Owner-scoped experience retention and execution evidence from existing Runs."""

from collections import Counter
from hashlib import sha256
import json
import os

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from backend.learning.contracts import LearningPolicy, LearningRecommendation
from backend.learning.embeddings import Vector
from backend.learning.requirements import analyse, private_text
from backend.models.common import utc_now
from backend.models.experience import ExperienceCase, ExperienceEmbedding
from backend.models.run import Run, TraceEvent
from backend.models.runtime_policy import PolicyChange, RuntimePolicy
from backend.models.tree import AgentConfig, Tree, TreeVersion
from backend.services.errors import ServiceConfigurationError
from backend.services.model_capabilities import RESERVED_TEST_MODELS
from backend.services.auth_service import AuthService
from backend.services.secret_service import SecretService

_FINISHED = ("completed", "failed", "cancelled")
_REVISIONS = {
    "orchestration.manager_review_revision_requested",
    "orchestration.final_review_revision_requested",
}
POLICY_SCOPE = "studio:experience-memory"
SEARCH_CREDENTIALS_SCOPE = "studio:learning-search-credentials"


def brave_api_key_configured(db: Session | None = None) -> bool:
    """Return True if a Brave Search API key is stored (encrypted) or set via env."""
    if db is not None:
        row = db.get(RuntimePolicy, SEARCH_CREDENTIALS_SCOPE)
        if row and isinstance(row.values, dict) and isinstance(row.values.get("brave_api_key_encrypted"), str) and row.values["brave_api_key_encrypted"].strip():
            return True
    return bool(os.getenv("AGENTTREE_LEARNING_BRAVE_API_KEY", "").strip())


def get_brave_api_key(db: Session | None = None) -> str | None:
    """Internal-only decryption of the configured Brave Search API key. Never return to clients."""
    if db is not None:
        row = db.get(RuntimePolicy, SEARCH_CREDENTIALS_SCOPE)
        encrypted = (row.values or {}).get("brave_api_key_encrypted") if row and isinstance(row.values, dict) else None
        if isinstance(encrypted, str) and encrypted.strip():
            try:
                decrypted = SecretService._cipher().decrypt(encrypted.encode("utf-8")).decode("utf-8").strip()
                if decrypted:
                    return decrypted
            except Exception:
                return None
    env_key = os.getenv("AGENTTREE_LEARNING_BRAVE_API_KEY", "").strip()
    return env_key or None


def set_brave_api_key(db: Session, api_key: str, actor_id: str) -> None:
    """Encrypt and store the Brave Search API key using Studio's Fernet cipher."""
    cleaned = api_key.strip()
    if not cleaned:
        raise ValueError("Brave Search API key cannot be empty")
    encrypted = SecretService._cipher().encrypt(cleaned.encode("utf-8")).decode("utf-8")
    row = db.get(RuntimePolicy, SEARCH_CREDENTIALS_SCOPE)
    was_configured = bool(row and isinstance(row.values, dict) and row.values.get("brave_api_key_encrypted"))
    if row is None:
        row = RuntimePolicy(scope=SEARCH_CREDENTIALS_SCOPE, values={})
        db.add(row)
    row.values = {
        **(row.values if isinstance(row.values, dict) else {}),
        "brave_api_key_encrypted": encrypted,
        "updated_at": utc_now().isoformat(),
    }
    flag_modified(row, "values")
    db.add(PolicyChange(
        scope=SEARCH_CREDENTIALS_SCOPE,
        actor=actor_id,
        changes={"brave_api_key": ["configured" if was_configured else "unset", "configured"]},
    ))
    db.commit()


def clear_brave_api_key(db: Session, actor_id: str) -> None:
    """Remove the stored encrypted Brave Search API key."""
    row = db.get(RuntimePolicy, SEARCH_CREDENTIALS_SCOPE)
    was_configured = bool(row and isinstance(row.values, dict) and row.values.get("brave_api_key_encrypted"))
    if row is not None and isinstance(row.values, dict) and "brave_api_key_encrypted" in row.values:
        updated = {k: v for k, v in row.values.items() if k != "brave_api_key_encrypted"}
        updated["updated_at"] = utc_now().isoformat()
        row.values = updated
        flag_modified(row, "values")
    if was_configured:
        db.add(PolicyChange(
            scope=SEARCH_CREDENTIALS_SCOPE,
            actor=actor_id,
            changes={"brave_api_key": ["configured", "cleared"]},
        ))
    db.commit()


_ENV_BOOL_TRUE = {"1", "true", "yes", "on"}
_ENV_BOOL_FALSE = {"0", "false", "no", "off"}


def _parse_env_bool(name: str) -> bool | None:
    raw = os.getenv(name)
    if raw is None:
        return None
    normalized = raw.strip().lower()
    if normalized in _ENV_BOOL_TRUE:
        return True
    if normalized in _ENV_BOOL_FALSE:
        return False
    return None


def _is_poor_outcome(rating: int | None, completed: int, failed: int) -> bool:
    if rating is not None and rating <= 2:
        return True
    if failed >= 1 and completed == 0:
        return True
    total = completed + failed
    if failed >= 2 and total > 0 and (failed / total) >= 0.5:
        return True
    return False


def policy(db: Session) -> LearningPolicy:
    row = db.get(RuntimePolicy, POLICY_SCOPE)
    data = dict(row.values) if row and isinstance(row.values, dict) else {}
    for env_name, field in (
        ("AGENTTREE_STUDIO_MEMORY_ENABLED", "memory_enabled"),
        ("AGENTTREE_STUDIO_KNOWLEDGE_RETENTION", "knowledge_retention"),
        ("AGENTTREE_STUDIO_RESEARCH_ENABLED", "research_enabled"),
    ):
        override = _parse_env_bool(env_name)
        if override is not None:
            data[field] = override
    return LearningPolicy.model_validate(data)


def permitted_versions(user):
    return select(TreeVersion.id).where(AuthService.tree_access_filter(user, TreeVersion.tree_id))


def visible_cases(user):
    return select(ExperienceCase).where(
        ExperienceCase.owner_id == user.id,
        or_(ExperienceCase.tree_version_id.in_(permitted_versions(user)), (
            ExperienceCase.tree_version_id.is_(None) & (ExperienceCase.origin == "generated")
            & ~select(Tree.id).where(Tree.id == ExperienceCase.proposal_id).exists()
        )),
    )


def fixture_bound(db, case: ExperienceCase) -> bool:
    if case.provenance.get("learning_quarantine"):
        return True
    return bool(case.tree_version_id and db.scalar(select(AgentConfig.id).where(
        AgentConfig.tree_version_id == case.tree_version_id,
        AgentConfig.model_id.in_(RESERVED_TEST_MODELS),
    ).limit(1)))


def _fingerprint(value) -> str:
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


_SOFT_APPROVAL_CODES = frozenset({
    "architect_tool_approval_required",
    "architect_model_feature_required",
})


def validation_has_hard_blockers(validation) -> bool:
    """Return True if validation failed due to real blockers rather than pending user tool approval."""
    if validation is None or getattr(validation, "valid", True):
        return False
    errors = getattr(validation, "errors", None) or ()
    if not errors:
        return True
    return any(getattr(err, "code", None) not in _SOFT_APPROVAL_CODES for err in errors)


def retain_proposal(db, user, proposal, design, recommendation: LearningRecommendation, vector: Vector | None):
    effective = policy(db)
    if not effective.memory_enabled or not effective.knowledge_retention:
        return False
    validation = getattr(proposal, "validation", None)
    if validation_has_hard_blockers(validation):
        return False
    proposal_id = str(proposal.id)
    evidence = recommendation.evidence.model_dump(mode="json")
    evidence["retained"] = True
    evidence["retention_outcome"] = "saved"
    # Prevent self-learning feedback loop: unapproved/unexecuted drafts stay Candidates, never Accepted Experience.
    evidence["experience_lifecycle"] = "candidate"
    blueprint = {
        "title": private_text(design.name, 160),
        "summary": private_text(design.description, 400),
        "objectives": [private_text(value, 300) for value in design.objectives],
        "review": design.execution.model_dump(include={"max_manager_revisions", "max_final_revisions"}),
        "agents": [{
            "key": agent.key, "parent": agent.parent, "role": agent.role.value, "name": private_text(agent.name, 120),
            "responsibilities": [private_text(value, 300) for value in agent.responsibilities],
            "review": private_text(agent.review, 300),
            "capabilities": [private_text(value, 100) for value in agent.capabilities],
            "model_requirement": private_text(agent.model_requirement, 300),
            "tool_kind": agent.tool_need.kind if agent.tool_need else None,
        } for agent in design.agents],
    }
    requirement = recommendation.requirements.model_dump(mode="json")
    row = ExperienceCase(owner_id=user.id, proposal_id=proposal_id, origin="generated",
        fingerprint=_fingerprint([requirement, blueprint]), requirements=requirement,
        blueprint=blueprint, provenance=evidence)
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
            if vector:
                write_embedding(db, row.id, vector)
    except IntegrityError:
        return False
    return True


def write_embedding(db, case_id: str, vector: Vector) -> None:
    key = (case_id, vector.model, vector.digest)
    row = db.get(ExperienceEmbedding, key)
    if row is None:
        db.add(ExperienceEmbedding(case_id=case_id, model=vector.model, digest=vector.digest,
                                  dimensions=len(vector.values), vector=vector.values))
    else:
        row.dimensions, row.vector = len(vector.values), vector.values
        flag_modified(row, "vector")


def link_draft(db, user, proposal_id: str, version_id: str) -> None:
    if not policy(db).memory_enabled:
        return
    row = db.scalar(select(ExperienceCase).where(
        ExperienceCase.owner_id == user.id, ExperienceCase.proposal_id == proposal_id,
    ))
    if row:
        row.tree_version_id = version_id
        row.origin = "saved"


def _version_blueprint(tree, version):
    selected = sorted(version.agents, key=lambda agent: (
        {"root": 0, "manager": 1, "specialist": 2}.get(agent.agent_type, 3), agent.id,
    ))[:12]
    positions = {agent.id: str(i) for i, agent in enumerate(selected)}
    agent_tool_kind: dict[str, str] = {}
    for binding in version.tool_assignments:
        conn = getattr(binding, "tool_connection", None)
        identity = getattr(binding, "tool_identity_json", None) or {}
        kind = (
            getattr(conn, "tool_type", None)
            or identity.get("resource_type")
            or "http_api"
        )
        agent_tool_kind.setdefault(binding.agent_config_id, str(kind))
    return {
        "title": private_text(tree.name, 160), "summary": private_text(tree.description, 400),
        "agents": [
            {"key": positions[agent.id], "parent": positions.get(agent.parent_agent_id),
             "role": agent.agent_type, "name": private_text(agent.name, 120), "responsibilities": [private_text(agent.description, 300)],
             "capabilities": [private_text(value, 100) for value in agent.capabilities_json[:8]],
             "tool_kind": agent_tool_kind.get(agent.id)}
            for agent in selected
        ],
    }


def record_approved_blueprint(db, user, tree, version):
    """Freeze the version that was actually approved after potential draft edits."""
    if not policy(db).memory_enabled:
        return
    row = db.scalar(visible_cases(user).where(ExperienceCase.tree_version_id == version.id))
    if row is not None:
        snapshot = _version_blueprint(tree, version)
        if row.origin == "saved":
            snapshot["review"] = row.blueprint.get("review", {})
        row.provenance = {
            **row.provenance,
            "approved_blueprint_hash": _fingerprint(snapshot),
            "experience_lifecycle": "approved",
        }
        row.blueprint = snapshot


def import_experiences(db: Session, user, tree_ids: list[str]) -> int:
    effective = policy(db)
    if not effective.memory_enabled or not effective.knowledge_retention:
        return 0
    trees = list(db.scalars(select(Tree).where(
        Tree.id.in_(tree_ids), AuthService.tree_access_filter(user),
    )))
    count = 0
    for tree in trees:
        version = tree.current_version
        if not version or len(version.agents) < 3 or any(
            agent.model_id in RESERVED_TEST_MODELS for agent in version.agents
        ):
            continue
        existing = db.scalar(select(ExperienceCase.id).where(
            ExperienceCase.owner_id == user.id, ExperienceCase.tree_version_id == version.id,
        ))
        if existing:
            continue
        objective = " ".join(part for part in (tree.name, tree.description) if part)
        requirement = analyse(objective, min(len(version.agents), 12))
        blueprint = _version_blueprint(tree, version)
        try:
            with db.begin_nested():
                db.add(ExperienceCase(owner_id=user.id, tree_version_id=version.id, origin="imported",
                    fingerprint=_fingerprint(["imported", version.id]), requirements=requirement.model_dump(mode="json"),
                    blueprint=blueprint, provenance={"imported": True}))
            count += 1
        except IntegrityError:
            continue
    db.commit()
    return count


def ranking_outcomes(db, cases, user):
    """Quality features for prefiltered, non-fixture cases, sampling 30 runs per version."""
    versions = {case.tree_version_id for case in cases if case.tree_version_id}
    approved = set()
    totals = {}
    if versions:
        approved = set(db.scalars(select(TreeVersion.id).where(
            TreeVersion.id.in_(versions), TreeVersion.status == "ready")))
        ranked = select(Run.tree_version_id, Run.status, func.row_number().over(
            partition_by=Run.tree_version_id, order_by=(Run.created_at.desc(), Run.id)
        ).label("position")).where(Run.tree_version_id.in_(versions),
            Run.submitted_by_user_id == user.id, Run.status.in_(_FINISHED)).subquery()
        for version, status, count in db.execute(select(ranked.c.tree_version_id, ranked.c.status,
                func.count()).where(ranked.c.position <= 30).group_by(ranked.c.tree_version_id, ranked.c.status)):
            totals.setdefault(version, Counter())[status] = count
    results = {}
    for case in cases:
        runs = totals.get(case.tree_version_id, Counter())
        poor = _is_poor_outcome(case.rating, runs["completed"], runs["failed"])
        state = ("poor" if poor else "validated" if (case.rating or 0) >= 4 and runs["completed"] else
                 "evaluated" if case.rating is not None else "executed" if runs else
                 "approved" if case.tree_version_id in approved else "generated")
        results[case.id] = {"state":state, "failed":runs["failed"], "completed":runs["completed"]}
    return results


def outcomes(db, case, user) -> dict:
    approved = False
    runs = []
    if case.tree_version_id:
        version = db.get(TreeVersion, case.tree_version_id)
        approved = version is not None and version.status == "ready"
        # Public token Runs also carry the submitting owner. Anonymous and
        # service-triggered runs do not become an individual's experience.
        runs = list(db.execute(select(
            Run.id, Run.status, Run.duration_ms, Run.usage_json, Run.error_code, Run.started_at,
        ).where(
            Run.tree_version_id == case.tree_version_id, Run.submitted_by_user_id == user.id,
            Run.status.in_(_FINISHED),
        ).order_by(Run.created_at.desc()).limit(30)))
    totals = Counter(run.status for run in runs)
    trace = Counter()
    if runs:
        trace.update(db.scalars(select(TraceEvent.event_type).where(
            TraceEvent.run_id.in_([run.id for run in runs]),
            or_(TraceEvent.event_type.in_(_REVISIONS),
                TraceEvent.event_type.startswith("execution.recovery."),
                TraceEvent.event_type.startswith("provider.")),
        ).limit(1500)))
    poor = _is_poor_outcome(case.rating, totals["completed"], totals["failed"])
    state = ("archived" if case.archived else "quarantined" if fixture_bound(db, case) else "poor" if poor else
             "validated" if (case.rating or 0) >= 4 and totals["completed"] else
             "evaluated" if case.rating is not None else "executed" if runs else
             "approved" if approved else "generated")
    durations = [run.duration_ms for run in runs if run.duration_ms is not None]
    usage = Counter()
    for run in runs:
        for key in ("prompt_tokens", "completion_tokens", "total_tokens", "input_tokens", "output_tokens"):
            count = (run.usage_json or {}).get(key)
            if type(count) is int and count >= 0:
                usage[key] += count
    return {"state": state, "completed": totals["completed"], "failed": totals["failed"],
            "cancelled": totals["cancelled"], "latest_run": runs[0].id if runs else None,
            "last_run_at": runs[0].started_at if runs else None, "team_approved": approved,
            "sampled_runs": len(runs),
            "mean_duration_ms": round(sum(durations) / len(durations)) if durations else None,
            "usage": dict(usage), "revisions": sum(trace[name] for name in _REVISIONS),
            "recovery_events": {event: count for event, count in trace.items() if "recovery" in event},
            "provider_events": {event: count for event, count in trace.items() if event.startswith("provider.")},
            "errors": dict(Counter(run.error_code for run in runs if run.error_code))}
