from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, Index, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.models.entities import Base, TenantRecord, tenant_fk, tenant_key


class Conversation(TenantRecord, Base):
    __tablename__ = 'chat_conversations'
    __table_args__ = (tenant_key(), Index(None, 'tenant_id', 'actor', 'updated_at'))

    actor: Mapped[str] = mapped_column(String(160))
    title: Mapped[str] = mapped_column(String(100))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Turn(TenantRecord, Base):
    __tablename__ = 'chat_turns'
    __table_args__ = (tenant_fk('chat_conversations', 'conversation_id'),
                      UniqueConstraint('conversation_id', 'request_id'), Index(None, 'status', 'created_at'))

    conversation_id: Mapped[UUID]
    request_id: Mapped[UUID]
    message: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default='queued')
    progress: Mapped[str | None] = mapped_column(String(180))
    command: Mapped[dict | None] = mapped_column(JSONB)
    answer: Mapped[dict | None] = mapped_column(JSONB)
    diagnostics: Mapped[dict | None] = mapped_column(JSONB)
    lease: Mapped[UUID | None]
    touched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Subscription(TenantRecord, Base):
    __tablename__ = 'chat_subscriptions'
    __table_args__ = (tenant_fk('chat_conversations', 'conversation_id'), tenant_fk('recovery_executions', 'execution_id'),
                      UniqueConstraint('conversation_id', 'execution_id'), Index(None, 'tenant_id', 'execution_id'))

    conversation_id: Mapped[UUID]
    execution_id: Mapped[UUID]


class Notice(TenantRecord, Base):
    __tablename__ = 'chat_notices'
    __table_args__ = (tenant_fk('chat_conversations', 'conversation_id'), tenant_fk('recovery_executions', 'execution_id'),
                      UniqueConstraint('conversation_id', 'source_key'))

    conversation_id: Mapped[UUID]
    execution_id: Mapped[UUID]
    source_key: Mapped[str] = mapped_column(String(90))
    document: Mapped[dict] = mapped_column(JSONB)
