"""Add Studio runtime policies, audit changes and generation jobs."""
from alembic import op
from sqlalchemy import inspect
from backend.models.runtime_policy import ArchitectJob, PolicyChange, QualificationJob, RuntimePolicy

revision = "0019_runtime_policy_jobs"
down_revision = "0018_architect_provenance"
branch_labels = None
depends_on = None


def upgrade():
    for table in (RuntimePolicy.__table__, PolicyChange.__table__, QualificationJob.__table__, ArchitectJob.__table__):
        if all(inspect(op.get_bind()).has_table(fk.column.table.name) for fk in table.foreign_keys):
            table.create(op.get_bind(), checkfirst=True)


def downgrade():
    for table in (ArchitectJob.__table__, QualificationJob.__table__, PolicyChange.__table__, RuntimePolicy.__table__):
        table.drop(op.get_bind(), checkfirst=True)
