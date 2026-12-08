"""
infrastructure/auth/session_store.py
====================================
M5.2 — Session & Token Lifecycle Management.

Supports both durable SQLAlchemy persistence (``configure_engine`` / ``engine=``)
and in-memory storage when no database engine is bound.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Set

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from infrastructure.auth.jwt_auth import (
    TokenPair,
    TokenPayload,
    create_token_pair,
    decode_token,
)
from infrastructure.database.auth_models import AuthRefreshSession, AuthRevokedToken


@dataclass
class RefreshSessionRecord:
    jti: str
    family_id: str
    user_id: str
    role: str
    expires_at: int
    revoked: bool = False
    replaced_by: Optional[str] = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class SessionStore:
    """Session and token-revocation store (DB-backed when engine is configured)."""

    def __init__(self, engine: Optional[Any] = None) -> None:
        self._engine = engine
        self._refresh_tokens: Dict[str, RefreshSessionRecord] = {}
        self._revoked_access_jtis: Set[str] = set()
        self._revoked_families: Set[str] = set()

    def configure_engine(self, engine: Optional[Any]) -> None:
        self._engine = engine

    def issue_session(self, user_id: str, role: str, *, family_id: Optional[str] = None) -> TokenPair:
        """Create a new TokenPair and register its refresh token in the store."""
        pair = create_token_pair(user_id, role)
        refresh_payload = decode_token(pair.refresh_token)
        jti = refresh_payload.jti or str(uuid.uuid4())
        fam = family_id or str(uuid.uuid4())

        if self._engine is not None:
            with Session(self._engine) as db:
                db.add(
                    AuthRefreshSession(
                        jti=jti,
                        family_id=fam,
                        user_id=user_id,
                        role=role,
                        expires_at=refresh_payload.exp,
                        revoked=False,
                    )
                )
                db.commit()
            return pair

        self._refresh_tokens[jti] = RefreshSessionRecord(
            jti=jti,
            family_id=fam,
            user_id=user_id,
            role=role,
            expires_at=refresh_payload.exp,
        )
        return pair

    def is_access_revoked(self, payload: TokenPayload) -> bool:
        if not payload.jti:
            return False
        if self._engine is not None:
            with Session(self._engine) as db:
                row = db.get(AuthRevokedToken, payload.jti)
                return row is not None
        return payload.jti in self._revoked_access_jtis

    def revoke_access_token(self, token: str) -> None:
        try:
            payload = decode_token(token)
        except HTTPException:
            return
        if not payload.jti:
            return
        if self._engine is not None:
            with Session(self._engine) as db:
                if db.get(AuthRevokedToken, payload.jti) is None:
                    db.add(AuthRevokedToken(jti=payload.jti, user_id=payload.sub))
                    db.commit()
            return
        self._revoked_access_jtis.add(payload.jti)

    def revoke_family(self, family_id: str) -> None:
        if self._engine is not None:
            with Session(self._engine) as db:
                db.execute(
                    update(AuthRefreshSession)
                    .where(AuthRefreshSession.family_id == family_id)
                    .values(revoked=True)
                )
                db.commit()
            return
        self._revoked_families.add(family_id)
        for rec in self._refresh_tokens.values():
            if rec.family_id == family_id:
                rec.revoked = True

    def revoke_all_for_user(self, user_id: str) -> int:
        """Invalidate all refresh sessions belonging to ``user_id``."""
        if self._engine is not None:
            with Session(self._engine) as db:
                rows = db.scalars(
                    select(AuthRefreshSession).where(
                        AuthRefreshSession.user_id == user_id,
                        AuthRefreshSession.revoked.is_(False),
                    )
                ).all()
                count = len(rows)
                for row in rows:
                    row.revoked = True
                db.commit()
                return count

        count = 0
        for rec in self._refresh_tokens.values():
            if rec.user_id == user_id and not rec.revoked:
                rec.revoked = True
                self._revoked_families.add(rec.family_id)
                count += 1
        return count

    def rotate_refresh_token(self, refresh_token: str) -> TokenPair:
        """Validate ``refresh_token``, revoke it, and issue a fresh TokenPair."""
        payload = decode_token(refresh_token)
        if payload.type != "refresh":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Expected refresh token",
            )
        jti = payload.jti
        if not jti:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Refresh session not found or expired",
            )

        if self._engine is not None:
            with Session(self._engine) as db:
                rec = db.get(AuthRefreshSession, jti)
                if rec is None:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Refresh session not found or expired",
                    )
                family_revoked = db.scalar(
                    select(AuthRefreshSession.jti).where(
                        AuthRefreshSession.family_id == rec.family_id,
                        AuthRefreshSession.revoked.is_(True),
                        AuthRefreshSession.replaced_by.is_(None),
                    )
                )
                if rec.revoked or family_revoked is not None:
                    db.execute(
                        update(AuthRefreshSession)
                        .where(AuthRefreshSession.family_id == rec.family_id)
                        .values(revoked=True)
                    )
                    db.commit()
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Refresh token revoked or reused; session invalidated",
                    )
                rec.revoked = True
                family_id = rec.family_id
                user_id = rec.user_id
                role = rec.role
                db.commit()

            new_pair = self.issue_session(user_id, role, family_id=family_id)
            new_refresh_payload = decode_token(new_pair.refresh_token)
            with Session(self._engine) as db:
                db.execute(
                    update(AuthRefreshSession)
                    .where(AuthRefreshSession.jti == jti)
                    .values(replaced_by=new_refresh_payload.jti)
                )
                db.commit()
            return new_pair

        rec = self._refresh_tokens.get(jti)
        if rec is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Refresh session not found or expired",
            )

        if rec.revoked or rec.family_id in self._revoked_families:
            self.revoke_family(rec.family_id)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Refresh token revoked or reused; session invalidated",
            )

        rec.revoked = True
        new_pair = self.issue_session(rec.user_id, rec.role, family_id=rec.family_id)
        new_refresh_payload = decode_token(new_pair.refresh_token)
        rec.replaced_by = new_refresh_payload.jti
        return new_pair

    def logout(self, access_token: Optional[str] = None, refresh_token: Optional[str] = None) -> None:
        """Invalidate the caller's access token and/or refresh token family."""
        if access_token:
            self.revoke_access_token(access_token)
        if refresh_token:
            try:
                payload = decode_token(refresh_token)
                jti = payload.jti or ""
                if self._engine is not None:
                    with Session(self._engine) as db:
                        rec = db.get(AuthRefreshSession, jti)
                        if rec is not None:
                            db.execute(
                                update(AuthRefreshSession)
                                .where(AuthRefreshSession.family_id == rec.family_id)
                                .values(revoked=True, replaced_by=None)
                            )
                            db.commit()
                else:
                    rec = self._refresh_tokens.get(jti)
                    if rec is not None:
                        self.revoke_family(rec.family_id)
            except HTTPException:
                pass


default_session_store = SessionStore()
