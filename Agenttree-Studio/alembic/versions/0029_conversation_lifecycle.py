"""Persist authorization and execution references for conversation-created Teams."""

import sqlalchemy as sa
from alembic import op

revision = "0029_conversation_lifecycle"
down_revision = "0028_primary_assistant"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("trees") and "conversation_owner_id" not in {
        column["name"] for column in inspector.get_columns("trees")
    }:
        op.add_column("trees", sa.Column("conversation_owner_id", sa.String(36)))
    if inspector.has_table("conversation_lifecycles"):
        return
    op.create_table(
        "conversation_lifecycles",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), sa.ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("requirement_version", sa.Integer, nullable=False),
        sa.Column("submission_id", sa.String(36), nullable=False),
        sa.Column("requirements", sa.JSON, nullable=False),
        sa.Column("authorization", sa.JSON, nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("architect_job_id", sa.String(36), sa.ForeignKey("architect_jobs.id", ondelete="SET NULL")),
        sa.Column("team_id", sa.String(36)),
        sa.Column("team_version_id", sa.String(36)),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id", ondelete="SET NULL")),
        sa.Column("error_code", sa.String(100)),
        sa.Column("details", sa.JSON),
        sa.Column("approved_proposal_id", sa.String(36)),
        sa.Column("execute_authorized", sa.Boolean, nullable=False),
        sa.Column("cancel_requested", sa.Boolean, nullable=False),
        sa.Column("lease_token", sa.String(36)),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("session_id", "requirement_version"),
        sa.UniqueConstraint("session_id", "submission_id"),
    )
    for col in ("session_id", "state", "run_id"):
        op.create_index(f"ix_conversation_lifecycles_{col}", "conversation_lifecycles", [col])


def downgrade():
    inspector = sa.inspect(op.get_bind())
    owner_column = inspector.has_table("trees") and "conversation_owner_id" in {
        column["name"] for column in inspector.get_columns("trees")
    }
    if owner_column and op.get_bind().execute(sa.text(
        "SELECT 1 FROM trees WHERE conversation_owner_id IS NOT NULL LIMIT 1"
    )).first():
        raise RuntimeError("Restore a pre-lifecycle backup before downgrading private Teams")
    if inspector.has_table("conversation_lifecycles"):
        op.drop_table("conversation_lifecycles")
    if owner_column:
        op.drop_column("trees", "conversation_owner_id")
