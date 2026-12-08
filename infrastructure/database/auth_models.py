"""
infrastructure/database/auth_models.py
======================================
M5.2 / M6.1 — Durable Authentication, Session Revocation, Project Sharing,
and Security Audit ORM Models.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from infrastructure.database.connection import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class AuthRefreshSession(Base):
    __tablename__ = "auth_refresh_sessions"

    jti:         Mapped[str]           = mapped_column(String(64), primary_key=True)
    family_id:   Mapped[str]           = mapped_column(String(64), nullable=False, index=True)
    user_id:     Mapped[str]           = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role:        Mapped[str]           = mapped_column(String(50), nullable=False)
    expires_at:  Mapped[int]           = mapped_column(Integer, nullable=False)
    revoked:     Mapped[bool]          = mapped_column(Boolean, nullable=False, default=False)
    replaced_by: Mapped[Optional[str]] = mapped_column(String(64))
    created_at:  Mapped[datetime]      = mapped_column(DateTime(timezone=True), default=_utcnow)


class AuthRevokedToken(Base):
    __tablename__ = "auth_revoked_tokens"

    jti:        Mapped[str]           = mapped_column(String(64), primary_key=True)
    user_id:    Mapped[Optional[str]] = mapped_column(String(36), index=True)
    revoked_at: Mapped[datetime]      = mapped_column(DateTime(timezone=True), default=_utcnow)


class ProjectMember(Base):
    __tablename__ = "project_members"

    id:           Mapped[str]      = mapped_column(String(36), primary_key=True, default=_uuid)
    project_id:   Mapped[str]      = mapped_column(String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id:      Mapped[str]      = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    project_role: Mapped[str]      = mapped_column(String(32), nullable=False, default="editor")
    created_at:   Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    __table_args__ = (
        UniqueConstraint("project_id", "user_id", name="uq_project_members_project_user"),
    )


class AuthAuditRecord(Base):
    __tablename__ = "auth_audit_events"

    id:            Mapped[str]           = mapped_column(String(36), primary_key=True, default=_uuid)
    event_type:    Mapped[str]           = mapped_column(String(100), nullable=False, index=True)
    outcome:       Mapped[str]           = mapped_column(String(32), nullable=False)
    user_id:       Mapped[Optional[str]] = mapped_column(String(36), index=True)
    email:         Mapped[Optional[str]] = mapped_column(String(255))
    resource:      Mapped[Optional[str]] = mapped_column(String(255))
    detail:        Mapped[Optional[str]] = mapped_column(Text)
    metadata_json: Mapped[Optional[str]] = mapped_column(Text)
    occurred_at:   Mapped[str]           = mapped_column(String(64), nullable=False)
