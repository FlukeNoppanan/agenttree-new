"""Quarantine the historical HTTP QA model without deleting existing bindings."""

from alembic import op
import sqlalchemy as sa

from backend.models.experience import ExperienceCase
from backend.models.runtime_policy import ArchitectJob
from backend.models.tree import AgentConfig

revision = "0022_quarantine_qa_model"
down_revision = "0021_experience_memory"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("provider_models"):
        return
    columns = {column["name"] for column in inspector.get_columns("provider_models")}
    if {"model_id", "is_available", "generation_candidate"} <= columns:
        models = sa.table("provider_models", sa.column("model_id"), sa.column("is_available"),
                          sa.column("generation_candidate"))
        op.execute(models.update().where(models.c.model_id == "fixture-token-adapter")
                   .values(is_available=False, generation_candidate=False))

    if not all(inspector.has_table(name) for name in ("learning_cases", "architect_jobs", "agent_configs")):
        return
    cases = ExperienceCase.__table__
    jobs = ArchitectJob.__table__
    agents = AgentConfig.__table__
    db = op.get_bind()
    linked = db.execute(sa.select(cases.c.id, cases.c.provenance).where(cases.c.tree_version_id.in_(
        sa.select(agents.c.tree_version_id).where(agents.c.model_id == "fixture-token-adapter")
    ))).all()
    draft_jobs = db.execute(sa.select(cases.c.id, cases.c.provenance, jobs.c.result).join(
        jobs, sa.and_(jobs.c.owner == cases.c.owner_id,
                      jobs.c.result["proposal"]["id"].as_string() == cases.c.proposal_id),
    ).where(cases.c.tree_version_id.is_(None))).all()
    confirmed = dict(linked)
    for case_id, provenance, result in draft_jobs:
        bindings = ((result or {}).get("proposal", {}).get("draft") or {}).get("agents", [])
        if any(binding.get("model_id") == "fixture-token-adapter" for binding in bindings):
            confirmed[case_id] = provenance
    for case_id, provenance in confirmed.items():
        db.execute(cases.update().where(cases.c.id == case_id).values(
            provenance={**provenance, "learning_quarantine": "fixture_binding"}, revision=cases.c.revision + 1,
        ))


def downgrade():
    # Historical qualification evidence is untouched. Downgrading must not
    # automatically advertise the test model again.
    pass
