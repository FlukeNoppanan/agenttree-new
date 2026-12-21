"""Optional per-tree and per-room scope namespace columns on learning_knowledge."""

import sqlalchemy as sa
from alembic import op

revision = "0032_knowledge_scope"
down_revision = "0031_conversation_api"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("learning_knowledge"):
        return
    existing_cols = {item["name"] for item in inspector.get_columns("learning_knowledge")}
    for col in (
        sa.Column("scope_tree_id", sa.String(36), nullable=True),
        sa.Column("scope_room_id", sa.String(36), nullable=True),
    ):
        if col.name not in existing_cols:
            op.add_column("learning_knowledge", col)
    existing_idx = {row["name"] for row in inspector.get_indexes("learning_knowledge")}
    for idx_name, col_name in (
        ("ix_learning_knowledge_scope_tree_id", "scope_tree_id"),
        ("ix_learning_knowledge_scope_room_id", "scope_room_id"),
    ):
        if idx_name not in existing_idx:
            op.create_index(idx_name, "learning_knowledge", [col_name], unique=False)


def downgrade():
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("learning_knowledge"):
        return
    existing_idx = {row["name"] for row in inspector.get_indexes("learning_knowledge")}
    for idx_name in ("ix_learning_knowledge_scope_room_id", "ix_learning_knowledge_scope_tree_id"):
        if idx_name in existing_idx:
            op.drop_index(idx_name, table_name="learning_knowledge")
    existing_cols = {item["name"] for item in inspector.get_columns("learning_knowledge")}
    for col_name in ("scope_room_id", "scope_tree_id"):
        if col_name in existing_cols:
            op.drop_column("learning_knowledge", col_name)
