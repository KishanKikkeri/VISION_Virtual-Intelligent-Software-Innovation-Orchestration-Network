"""
infrastructure/auth/audit.py
============================
M5.2 — Security & Auth Audit Trail (supports durable SQLAlchemy persistence).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import structlog
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from infrastructure.database.auth_models import AuthAuditRecord

log = structlog.get_logger(__name__)


class AuthAuditEvent(BaseModel):
    event_type: str
    outcome: str  # "success" | "failure" | "denied"
    user_id: Optional[str] = None
    email: Optional[str] = None
    resource: Optional[str] = None
    detail: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    occurred_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class AuthAuditLog:
    """Security audit log (DB-backed when engine is configured, in-memory fallback)."""

    def __init__(self, max_events: int = 1000, engine: Optional[Any] = None) -> None:
        self._max_events = max_events
        self._engine = engine
        self._events: List[AuthAuditEvent] = []

    def configure_engine(self, engine: Optional[Any]) -> None:
        self._engine = engine

    def record(
        self,
        event_type: str,
        outcome: str,
        *,
        user_id: Optional[str] = None,
        email: Optional[str] = None,
        resource: Optional[str] = None,
        detail: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> AuthAuditEvent:
        ev = AuthAuditEvent(
            event_type=event_type,
            outcome=outcome,
            user_id=user_id,
            email=email,
            resource=resource,
            detail=detail,
            metadata=metadata or {},
        )
        if self._engine is not None:
            with Session(self._engine) as db:
                db.add(
                    AuthAuditRecord(
                        event_type=ev.event_type,
                        outcome=ev.outcome,
                        user_id=ev.user_id,
                        email=ev.email,
                        resource=ev.resource,
                        detail=ev.detail,
                        metadata_json=json.dumps(ev.metadata),
                        occurred_at=ev.occurred_at,
                    )
                )
                db.commit()
        else:
            self._events.append(ev)
            if len(self._events) > self._max_events:
                self._events = self._events[-self._max_events :]

        log.info(
            "security_audit_event",
            event_type=event_type,
            outcome=outcome,
            user_id=user_id,
            resource=resource,
        )
        return ev

    def list_events(self, *, user_id: Optional[str] = None, limit: int = 100) -> List[AuthAuditEvent]:
        if self._engine is not None:
            with Session(self._engine) as db:
                stmt = select(AuthAuditRecord)
                if user_id is not None:
                    stmt = stmt.where(AuthAuditRecord.user_id == user_id)
                stmt = stmt.order_by(desc(AuthAuditRecord.occurred_at)).limit(limit)
                rows = db.scalars(stmt).all()
                return [
                    AuthAuditEvent(
                        event_type=r.event_type,
                        outcome=r.outcome,
                        user_id=r.user_id,
                        email=r.email,
                        resource=r.resource,
                        detail=r.detail,
                        metadata=json.loads(r.metadata_json) if r.metadata_json else {},
                        occurred_at=r.occurred_at,
                    )
                    for r in rows
                ]

        items = self._events
        if user_id is not None:
            items = [e for e in items if e.user_id == user_id]
        return list(reversed(items[-limit:]))

    def clear(self) -> None:
        self._events.clear()


default_auth_audit = AuthAuditLog()
