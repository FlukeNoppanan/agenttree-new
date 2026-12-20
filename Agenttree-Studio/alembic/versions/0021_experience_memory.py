"""Create isolated Studio learning tables without changing existing records."""

from alembic import op
import sqlalchemy as sa

revision = "0021_experience_memory"
down_revision = "0020_qualification_checkpoint"
branch_labels = None
depends_on = None


def upgrade():
    # Revision 0001 creates current metadata on fresh databases.
    inspector = sa.inspect(op.get_bind())
    if all(inspector.has_table(name) for name in ("users", "tree_versions")) and not inspector.has_table("learning_cases"):
        op.create_table(
            "learning_cases",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("owner_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("fingerprint", sa.String(64), nullable=False),
            sa.Column("origin", sa.String(16), nullable=False),
            sa.Column("proposal_id", sa.String(36), unique=True),
            sa.Column("tree_version_id", sa.String(36), sa.ForeignKey("tree_versions.id", ondelete="SET NULL")),
            sa.Column("requirements", sa.JSON(), nullable=False),
            sa.Column("blueprint", sa.JSON(), nullable=False),
            sa.Column("provenance", sa.JSON(), nullable=False),
            sa.Column("rating", sa.Integer()),
            sa.Column("feedback", sa.String(600)),
            sa.Column("archived", sa.Boolean(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("revision", sa.Integer(), nullable=False),
            sa.UniqueConstraint("owner_id", "fingerprint", name="uq_learning_owner_fingerprint"),
        )
        op.create_index("ix_learning_cases_owner_id", "learning_cases", ["owner_id"])
        op.create_index("ix_learning_cases_tree_version_id", "learning_cases", ["tree_version_id"])
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("learning_cases") and not inspector.has_table("learning_embeddings"):
        op.create_table(
            "learning_embeddings",
            sa.Column("case_id", sa.String(36), sa.ForeignKey("learning_cases.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("model", sa.String(200), primary_key=True),
            sa.Column("digest", sa.String(100), primary_key=True),
            sa.Column("dimensions", sa.Integer(), nullable=False),
            sa.Column("vector", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
    if inspector.has_table("architect_jobs") and "learning_checkpoint" not in {
        column["name"] for column in inspector.get_columns("architect_jobs")
    }:
        op.add_column("architect_jobs", sa.Column("learning_checkpoint", sa.JSON()))


def downgrade():
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("architect_jobs") and "learning_checkpoint" in {
        column["name"] for column in inspector.get_columns("architect_jobs")
    }:
        with op.batch_alter_table("architect_jobs") as batch:
            batch.drop_column("learning_checkpoint")
    for name in ("learning_embeddings", "learning_cases"):
        if inspector.has_table(name):
            op.drop_table(name)
