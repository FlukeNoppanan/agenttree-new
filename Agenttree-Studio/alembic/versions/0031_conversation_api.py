"""Opt-in conversational API grants, request identity and replay journal."""

import sqlalchemy as sa
from alembic import op

revision = "0031_conversation_api"
down_revision = "0030_chat_archive"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    for table, column in (
        ("api_tokens", sa.Column("conversation_scopes", sa.JSON())),
        ("chat_sessions", sa.Column("create_request_id", sa.String(36))),
        ("conversation_lifecycles", sa.Column("api_token_id", sa.String(36))),
    ):
        if inspector.has_table(table) and column.name not in {item["name"] for item in inspector.get_columns(table)}:
            op.add_column(table, column)
    if "uq_conversation_create_request" not in {row["name"] for row in inspector.get_indexes("chat_sessions")}:
        op.create_index("uq_conversation_create_request", "chat_sessions", ["user_id", "create_request_id"], unique=True)
    if not inspector.has_table("conversation_events"):
        op.create_table(
            "conversation_events",
            sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("session_id", sa.String(36), sa.ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("source", sa.String(100)), sa.Column("source_sequence", sa.Integer()),
            sa.Column("kind", sa.String(80), nullable=False), sa.Column("data", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("session_id", "source", "source_sequence", name="uq_conversation_event_source"),
        )
        op.create_index("ix_conversation_events_session_id", "conversation_events", ["session_id"])


def downgrade():
    bind = op.get_bind()
    has_tokens = sa.inspect(bind).has_table("api_tokens")
    if bind.execute(sa.text("SELECT 1 FROM conversation_lifecycles WHERE api_token_id IS NOT NULL LIMIT 1")).first():
        raise RuntimeError("Preserve API lifecycle authorization by retaining schema 0031 during application rollback")
    if has_tokens and bind.execute(sa.text(
        "SELECT 1 FROM api_tokens WHERE conversation_scopes IS NOT NULL AND revoked_at IS NULL LIMIT 1"
    )).first():
        raise RuntimeError("Revoke opt-in conversation keys before removing their version restriction")
    rooms = sa.table("chat_sessions", sa.column("assistant_json", sa.JSON()))
    if bind.execute(sa.select(sa.literal(1)).select_from(rooms).where(
        rooms.c.assistant_json["active"]["api_scope"]["token_id"].as_string().is_not(None),
    ).limit(1)).first():
        raise RuntimeError("Finish or cancel active API Assistant turns before removing conversation replay")
    op.drop_table("conversation_events")
    op.drop_index("uq_conversation_create_request", table_name="chat_sessions")
    op.drop_column("conversation_lifecycles", "api_token_id")
    op.drop_column("chat_sessions", "create_request_id")
    if has_tokens:
        op.drop_column("api_tokens", "conversation_scopes")
