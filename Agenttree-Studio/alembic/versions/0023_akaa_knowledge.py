"""Add isolated AKAA memory and audit tables."""
from alembic import op
import sqlalchemy as sa

revision = "0023_akaa_knowledge"
down_revision = "0022_quarantine_qa_model"
branch_labels = None
depends_on = None


def _owner():
    return sa.Column("owner_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)


def _id():
    return sa.Column("id", sa.String(36), primary_key=True)


def upgrade():
    op.create_table("learning_knowledge", _id(), _owner(),
        sa.Column("domain", sa.String(64), nullable=False),
        sa.Column("topic", sa.String(100), nullable=False),
        sa.Column("statement", sa.Text(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("conditions", sa.JSON(), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("embedding", sa.JSON(), nullable=True),
        sa.Column("usage_count", sa.Integer(), nullable=False),
        sa.UniqueConstraint("owner_id", "fingerprint", name="uq_knowledge_owner_fingerprint"), if_not_exists=True)
    op.create_index("ix_learning_knowledge_owner_domain", "learning_knowledge", ["owner_id", "domain", "status"], if_not_exists=True)
    op.create_table("learning_knowledge_sources", _id(),
        sa.Column("knowledge_id", sa.String(36), sa.ForeignKey("learning_knowledge.id", ondelete="CASCADE"), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("knowledge_id", "fingerprint", name="uq_knowledge_source_fingerprint"), if_not_exists=True)
    op.create_index("ix_learning_knowledge_sources_knowledge_id", "learning_knowledge_sources", ["knowledge_id"], if_not_exists=True)
    op.create_table("learning_patterns", _id(), _owner(),
        sa.Column("domain", sa.String(64), nullable=False),
        sa.Column("signature", sa.String(64), nullable=False),
        sa.Column("facts", sa.JSON(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.UniqueConstraint("owner_id", "domain", "signature", name="uq_learning_pattern_signature"), if_not_exists=True)
    op.create_index("ix_learning_patterns_owner_id", "learning_patterns", ["owner_id"], if_not_exists=True)
    op.create_table("learning_knowledge_audits", _id(), _owner(),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), if_not_exists=True)
    op.create_index("ix_learning_knowledge_audit_owner_created", "learning_knowledge_audits", ["owner_id", "created_at"], if_not_exists=True)


def downgrade():
    for name in ("learning_knowledge_audits", "learning_patterns", "learning_knowledge_sources", "learning_knowledge"):
        op.drop_table(name)
