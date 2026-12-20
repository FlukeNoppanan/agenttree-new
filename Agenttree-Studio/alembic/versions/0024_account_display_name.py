"""Add the optional self-service display name.

Revision ID: 0024_account_display_name
Revises: 0023_akaa_knowledge
"""
from alembic import op
import sqlalchemy as sa

revision = "0024_account_display_name"
down_revision = "0023_akaa_knowledge"
branch_labels = None
depends_on = None


def upgrade():
    if _has_display_name() is False:
        op.add_column("users", sa.Column("display_name", sa.String(120), nullable=True))


def downgrade():
    if _has_display_name() is True:
        op.drop_column("users", "display_name")


def _has_display_name() -> bool | None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("users"):
        return None
    return any(column["name"] == "display_name" for column in inspector.get_columns("users"))
