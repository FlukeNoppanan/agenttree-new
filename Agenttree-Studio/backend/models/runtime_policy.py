"""Administrator policies and owner-bound background work."""
from datetime import datetime
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from backend.db.base import Base
from backend.models.common import utc_now


class RuntimePolicy(Base):
    __tablename__ = "runtime_policies"
    scope: Mapped[str] = mapped_column(String(100), primary_key=True)
    values: Mapped[dict] = mapped_column(JSON)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    __mapper_args__ = {"version_id_col": revision}


class PolicyChange(Base):
    __tablename__ = "runtime_policy_changes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    actor: Mapped[str] = mapped_column(String(36))
    scope: Mapped[str] = mapped_column(String(100))
    changes: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ArchitectJob(Base):
    __tablename__ = "architect_jobs"
    __table_args__ = (UniqueConstraint("owner", "submission"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    owner: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    submission: Mapped[str] = mapped_column(String(36))
    digest: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(300))
    provider: Mapped[str] = mapped_column(String(120))
    policy: Mapped[dict] = mapped_column(JSON)
    state: Mapped[str] = mapped_column(String(24), index=True)
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    history: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    heartbeat: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text)
    learning_checkpoint: Mapped[dict | None] = mapped_column(JSON)


class QualificationJob(Base):
    """Latest server-side batch per connection. Model evidence lives on ProviderModel."""
    __tablename__ = "qualification_jobs"
    provider_id: Mapped[str] = mapped_column(ForeignKey("provider_connections.id", ondelete="CASCADE"), primary_key=True)
    id: Mapped[str] = mapped_column(String(36), unique=True)
    owner: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    state: Mapped[str] = mapped_column(String(24))
    models: Mapped[list] = mapped_column(JSON)
    current: Mapped[str | None] = mapped_column(String(300))
    completed: Mapped[int] = mapped_column(Integer, default=0)
    started: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    finished: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    checkpoint: Mapped[dict | None] = mapped_column(JSON, nullable=True)
