"""Add owner-scoped durable chat sessions without changing existing Runs."""
from alembic import op
import sqlalchemy as sa
revision = "0015_chat_sessions"
down_revision = "0014_resource_history"
branch_labels = None
depends_on = None

def upgrade():
    # The existing baseline also adopts create_all databases with current metadata.
    if "chat_sessions" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table("chat_sessions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("tree_id", sa.String(36), sa.ForeignKey("trees.id", ondelete="SET NULL")),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("messages_json", sa.JSON(), nullable=False),
        sa.Column("active_run_id", sa.String(36), sa.ForeignKey("runs.id", ondelete="SET NULL")),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False))
    for column in ("user_id", "tree_id", "updated_at"):
        op.create_index("ix_chat_sessions_" + column, "chat_sessions", [column])

def downgrade():
    op.drop_table("chat_sessions")
