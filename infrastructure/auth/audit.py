"""
infrastructure/auth/audit.py
============================
M5.2 — Security & Auth Audit Trail.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import structlog
from pydantic import BaseModel, Field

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
    """In-memory security audit log (also emits structured logs)."""

    def __init__(self, max_events: int = 1000) -> None:
        self._max_events = max_events
        self._events: List[AuthAuditEvent] = []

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
        items = self._events
        if user_id is not None:
            items = [e for e in items if e.user_id == user_id]
        return list(reversed(items[-limit:]))

    def clear(self) -> None:
        self._events.clear()


default_auth_audit = AuthAuditLog()

