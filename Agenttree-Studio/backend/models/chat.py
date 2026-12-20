"""Private durable conversations; pending turns retain their Run correlation."""
from datetime import datetime
from uuid import uuid4
from sqlalchemy import DateTime, Boolean, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from backend.db.base import Base
from backend.models.common import utc_now

class ChatSession(Base):
    __tablename__ = "chat_sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    tree_id: Mapped[str | None] = mapped_column(ForeignKey("trees.id", ondelete="SET NULL"), index=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False, default="New chat")
    messages_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    assistant_json: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    active_run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.id", ondelete="SET NULL"))
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    create_request_id: Mapped[str | None] = mapped_column(String(36))
    __table_args__ = (Index("uq_conversation_create_request", "user_id", "create_request_id", unique=True),)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, index=True)


class ChatUpload(Base):
    __tablename__ = "chat_uploads"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    session_id: Mapped[str] = mapped_column(ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    media_type: Mapped[str] = mapped_column(String(160), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    excerpt: Mapped[str] = mapped_column(Text, nullable=False, default="")
    extraction_status: Mapped[str] = mapped_column(String(30), nullable=False)
    excerpt_truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class ConversationLifecycle(Base):
    """Authorization and recoverable references for one frozen requirement version."""

    __tablename__ = "conversation_lifecycles"
    __table_args__ = (
        UniqueConstraint("session_id", "requirement_version"),
        UniqueConstraint("session_id", "submission_id"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    session_id: Mapped[str] = mapped_column(ForeignKey("chat_sessions.id", ondelete="CASCADE"), index=True)
    requirement_version: Mapped[int] = mapped_column(Integer, nullable=False)
    submission_id: Mapped[str] = mapped_column(String(36), nullable=False)
    api_token_id: Mapped[str | None] = mapped_column(String(36))
    requirements: Mapped[dict] = mapped_column(JSON, nullable=False)
    authorization: Mapped[dict] = mapped_column(JSON, nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    architect_job_id: Mapped[str | None] = mapped_column(ForeignKey("architect_jobs.id", ondelete="SET NULL"))
    team_id: Mapped[str | None] = mapped_column(String(36))
    team_version_id: Mapped[str | None] = mapped_column(String(36))
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.id", ondelete="SET NULL"), index=True)
    error_code: Mapped[str | None] = mapped_column(String(100))
    details: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    approved_proposal_id: Mapped[str | None] = mapped_column(String(36))
    execute_authorized: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    lease_token: Mapped[str | None] = mapped_column(String(36))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class ConversationEvent(Base):
    __tablename__ = "conversation_events"
    __table_args__ = (UniqueConstraint("session_id", "source", "source_sequence", name="uq_conversation_event_source"),)

    sequence: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("chat_sessions.id", ondelete="CASCADE"), index=True)
    source: Mapped[str | None] = mapped_column(String(100))
    source_sequence: Mapped[int | None] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(80))
    data: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
