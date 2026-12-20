"""Add a reversible archive flag to owned conversations."""

import sqlalchemy as sa
from alembic import op

revision = "0030_chat_archive"
down_revision = "0029_conversation_lifecycle"
branch_labels = None
depends_on = None


def upgrade():
    if "archived_at" not in {column["name"] for column in sa.inspect(op.get_bind()).get_columns("chat_sessions")}:
        op.add_column("chat_sessions", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("chat_sessions", "archived_at")
