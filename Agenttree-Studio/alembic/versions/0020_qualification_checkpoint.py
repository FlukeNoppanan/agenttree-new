"""Persist qualification scheduler checkpoints and deadlines."""
from alembic import op
from sqlalchemy import Column, JSON, inspect

revision = "0020_qualification_checkpoint"
down_revision = "0019_runtime_policy_jobs"
branch_labels = None
depends_on = None


def upgrade():
    tables = inspect(op.get_bind())
    if tables.has_table("qualification_jobs") and not any(
        column["name"] == "checkpoint" for column in tables.get_columns("qualification_jobs")
    ):
        op.add_column("qualification_jobs", Column("checkpoint", JSON(), nullable=True))


def downgrade():
    tables = inspect(op.get_bind())
    if tables.has_table("qualification_jobs") and any(
        column["name"] == "checkpoint" for column in tables.get_columns("qualification_jobs")
    ):
        with op.batch_alter_table("qualification_jobs") as batch:
            batch.drop_column("checkpoint")
