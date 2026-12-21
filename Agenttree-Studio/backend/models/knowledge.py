"""Owner-scoped atomic knowledge, source observations, patterns and RKSA decisions."""
from datetime import datetime
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from backend.db.base import Base
from backend.models.common import utc_now


def _uuid():
    return str(uuid4())


class KnowledgeItem(Base):
    __tablename__ = "learning_knowledge"
    __table_args__ = (
        UniqueConstraint("owner_id", "fingerprint", name="uq_knowledge_owner_fingerprint"),
        Index("ix_learning_knowledge_owner_domain", "owner_id", "domain", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    domain: Mapped[str] = mapped_column(String(64))
    topic: Mapped[str] = mapped_column(String(100))
    statement: Mapped[str] = mapped_column(Text)
    fingerprint: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="active")
    conditions: Mapped[list] = mapped_column(JSON, default=list)
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    embedding: Mapped[dict | None] = mapped_column(JSON)
    usage_count: Mapped[int] = mapped_column(Integer, default=0)
    scope_tree_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    scope_room_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)


class KnowledgeSource(Base):
    __tablename__ = "learning_knowledge_sources"
    __table_args__ = (UniqueConstraint("knowledge_id", "fingerprint", name="uq_knowledge_source_fingerprint"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    knowledge_id: Mapped[str] = mapped_column(ForeignKey("learning_knowledge.id", ondelete="CASCADE"), index=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    evidence: Mapped[dict] = mapped_column(JSON)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class KnowledgePattern(Base):
    __tablename__ = "learning_patterns"
    __table_args__ = (UniqueConstraint("owner_id", "domain", "signature", name="uq_learning_pattern_signature"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    domain: Mapped[str] = mapped_column(String(64))
    signature: Mapped[str] = mapped_column(String(64))
    facts: Mapped[dict] = mapped_column(JSON)
    version: Mapped[int] = mapped_column(Integer, default=1)


class KnowledgeAudit(Base):
    __tablename__ = "learning_knowledge_audits"
    __table_args__ = (Index("ix_learning_knowledge_audit_owner_created", "owner_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    result: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
