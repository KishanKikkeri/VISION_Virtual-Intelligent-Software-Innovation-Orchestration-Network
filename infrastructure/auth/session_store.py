"""
infrastructure/auth/session_store.py
====================================
M5.2 — Session & Token Lifecycle Management.

Tracks issued refresh-token families and revoked token IDs (JTIs) so:
  - Refresh tokens are single-use (rotated on each `/auth/refresh` call).
  - Reusing an already-rotated or revoked refresh token revokes the entire
    token family (theft / replay detection).
  - Logout invalidates both the current access token JTI and the refresh
    token family.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, Optional, Set

from fastapi import HTTPException, status

from infrastructure.auth.jwt_auth import (
    TokenPair,
    TokenPayload,
    create_token_pair,
    decode_token,
)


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
    """In-memory session and token-revocation store."""

    def __init__(self) -> None:
        self._refresh_tokens: Dict[str, RefreshSessionRecord] = {}
        self._revoked_access_jtis: Set[str] = set()
        self._revoked_families: Set[str] = set()

    def issue_session(self, user_id: str, role: str, *, family_id: Optional[str] = None) -> TokenPair:
        """Create a new TokenPair and register its refresh token in the store."""
        pair = create_token_pair(user_id, role)
        refresh_payload = decode_token(pair.refresh_token)
        jti = refresh_payload.jti or str(uuid.uuid4())
        fam = family_id or str(uuid.uuid4())
        self._refresh_tokens[jti] = RefreshSessionRecord(
            jti=jti,
            family_id=fam,
            user_id=user_id,
            role=role,
            expires_at=refresh_payload.exp,
        )
        return pair

    def is_access_revoked(self, payload: TokenPayload) -> bool:
        return bool(payload.jti and payload.jti in self._revoked_access_jtis)

    def revoke_access_token(self, token: str) -> None:
        try:
            payload = decode_token(token)
        except HTTPException:
            return
        if payload.jti:
            self._revoked_access_jtis.add(payload.jti)

    def revoke_family(self, family_id: str) -> None:
        self._revoked_families.add(family_id)
        for rec in self._refresh_tokens.values():
            if rec.family_id == family_id:
                rec.revoked = True

    def revoke_all_for_user(self, user_id: str) -> int:
        """Invalidate all refresh sessions belonging to ``user_id``."""
        count = 0
        for rec in self._refresh_tokens.values():
            if rec.user_id == user_id and not rec.revoked:
                rec.revoked = True
                self._revoked_families.add(rec.family_id)
                count += 1
        return count

    def rotate_refresh_token(self, refresh_token: str) -> TokenPair:
        """Validate ``refresh_token``, revoke it, and issue a fresh TokenPair.

        Raises 401 if the token is not a refresh token, is unknown, or was
        already revoked/rotated (in which case the entire family is revoked).
        """
        payload = decode_token(refresh_token)
        if payload.type != "refresh":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Expected refresh token",
            )
        jti = payload.jti
        rec = self._refresh_tokens.get(jti) if jti else None
        if rec is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Refresh session not found or expired",
            )

        if rec.revoked or rec.family_id in self._revoked_families:
            # Reuse detected: revoke the entire family to contain compromise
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
                rec = self._refresh_tokens.get(payload.jti or "")
                if rec is not None:
                    self.revoke_family(rec.family_id)
            except HTTPException:
                pass


default_session_store = SessionStore()

