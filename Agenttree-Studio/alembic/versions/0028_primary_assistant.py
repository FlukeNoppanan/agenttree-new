"""Add private Primary Assistant state to the existing conversations."""

import sqlalchemy as sa
from alembic import op

revision = "0028_primary_assistant"
down_revision = "0027_knowledge_history"
branch_labels = None
depends_on = None


def _present(inspector, table, key):
    if not inspector.has_table(table):
        return None
    return any(column["name"] == key for column in inspector.get_columns(table))


def upgrade():
    inspector = sa.inspect(op.get_bind())
    # Earlier bootstrap migrations use current ORM tables on empty databases.
    if _present(inspector, "chat_sessions", "assistant_json") is False:
        op.add_column("chat_sessions", sa.Column("assistant_json", sa.JSON(none_as_null=True)))
    if _present(inspector, "users", "assistant_model_id") is False:
        op.add_column("users", sa.Column("assistant_model_id", sa.String(36)))


def downgrade():
    inspector = sa.inspect(op.get_bind())
    # Neither column is referenced by keys or indexes. A native drop keeps the
    # parent tables in place and avoids cascading deletes of legacy rows.
    if _present(inspector, "chat_sessions", "assistant_json"):
        op.drop_column("chat_sessions", "assistant_json")
    if _present(inspector, "users", "assistant_model_id"):
        op.drop_column("users", "assistant_model_id")
