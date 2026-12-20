"""Add private chat uploads; preserve existing sessions and Runs."""
from alembic import op
import sqlalchemy as sa
revision = "0016_chat_uploads"
down_revision = "0015_chat_sessions"
branch_labels = None
depends_on = None
def upgrade():
    if "chat_uploads" not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table("chat_uploads",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("session_id", sa.String(36), sa.ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("name", sa.String(180), nullable=False),
            sa.Column("media_type", sa.String(160), nullable=False),
            sa.Column("size_bytes", sa.Integer(), nullable=False),
            sa.Column("sha256", sa.String(64), nullable=False),
            sa.Column("excerpt", sa.Text(), nullable=False),
            sa.Column("extraction_status", sa.String(30), nullable=False),
            sa.Column("excerpt_truncated", sa.Boolean(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
        op.create_index("ix_chat_uploads_session_id", "chat_uploads", ["session_id"])
def downgrade():
    op.drop_table("chat_uploads")
