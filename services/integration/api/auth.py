"""
services/integration/api/auth.py
================================
M5.2 — Authentication, Session Management, RBAC & Audit API Router.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from infrastructure.auth.audit import default_auth_audit
from infrastructure.auth.jwt_auth import (
    LoginRequest,
    RegisterRequest,
    TokenPair,
    TokenPayload,
    hash_password,
    verify_password,
)
from infrastructure.auth.rate_limiter import default_rate_limiter
from infrastructure.auth.rbac import (
    Permission,
    RequirePermission,
    Role,
    get_authenticated_payload,
    permissions_for_role,
    require_approval_gate,
    require_plugin_permission,
    require_project_access,
)
from infrastructure.auth.session_store import default_session_store

router = APIRouter(prefix="/auth", tags=["Authentication & Authorization"])
_optional_bearer = HTTPBearer(auto_error=False)


# ── In-memory identity & project registry (swappable with DB in app lifespan) ─

@dataclass
class UserRecord:
    id: str
    email: str
    password_hash: str
    full_name: Optional[str]
    role: str
    is_active: bool = True


class InMemoryIdentityStore:
    def __init__(self) -> None:
        self._users_by_email: Dict[str, UserRecord] = {}
        self._users_by_id: Dict[str, UserRecord] = {}
        self._projects: Dict[str, Dict[str, Any]] = {}

    def create_user(
        self,
        email: str,
        password: str,
        full_name: Optional[str] = None,
        role: str = Role.DEVELOPER.value,
    ) -> UserRecord:
        norm_email = email.strip().lower()
        if norm_email in self._users_by_email:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email already registered",
            )
        rec = UserRecord(
            id=str(uuid.uuid4()),
            email=norm_email,
            password_hash=hash_password(password),
            full_name=full_name,
            role=role,
        )
        self._users_by_email[norm_email] = rec
        self._users_by_id[rec.id] = rec
        return rec

    def get_by_email(self, email: str) -> Optional[UserRecord]:
        return self._users_by_email.get(email.strip().lower())

    def get_by_id(self, user_id: str) -> Optional[UserRecord]:
        return self._users_by_id.get(user_id)

    def register_project(self, project_id: str, owner_id: str, members: Optional[List[str]] = None) -> None:
        self._projects[project_id] = {
            "project_id": project_id,
            "owner_id": owner_id,
            "members": list(members or []),
        }

    def get_project(self, project_id: str) -> Optional[Dict[str, Any]]:
        return self._projects.get(project_id)

    def clear(self) -> None:
        self._users_by_email.clear()
        self._users_by_id.clear()
        self._projects.clear()


default_identity_store = InMemoryIdentityStore()


# ── Request / Response schemas ────────────────────────────────────────────────

class RefreshRequest(BaseModel):
    refresh_token: str


class LogoutRequest(BaseModel):
    refresh_token: Optional[str] = None


class SensitiveActionRequest(BaseModel):
    operation: str
    approved: bool = False
    approver_role: Optional[str] = None


class UserProfileResponse(BaseModel):
    user_id: str
    email: Optional[str] = None
    role: str
    permissions: List[str] = Field(default_factory=list)


# ── Routes ────────────────────────────────────────────────────────────────────

_SELF_REGISTER_ROLES = {Role.DEVELOPER.value, Role.REVIEWER.value, Role.OBSERVER.value}


@router.post("/register", response_model=TokenPair, status_code=status.HTTP_201_CREATED)
async def register(body: RegisterRequest) -> TokenPair:
    if len(body.password) < 8:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Password must be at least 8 characters",
        )
    if body.role not in _SELF_REGISTER_ROLES:
        default_auth_audit.record(
            "auth.register",
            "denied",
            email=body.email,
            detail=f"Disallowed self-registration role: {body.role}",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Cannot self-register with privileged role '{body.role}'",
        )
    user = default_identity_store.create_user(
        email=body.email,
        password=body.password,
        full_name=body.full_name,
        role=body.role,
    )
    pair = default_session_store.issue_session(user.id, user.role)
    default_auth_audit.record("auth.register", "success", user_id=user.id, email=user.email)
    return pair


@router.post("/login", response_model=TokenPair)
async def login(body: LoginRequest, request: Request) -> TokenPair:
    client_host = request.client.host if request.client else "unknown"
    rate_key = f"{body.email.strip().lower()}:{client_host}"
    default_rate_limiter.check_allowed(rate_key)

    user = default_identity_store.get_by_email(body.email)
    if user is None or not user.is_active or not verify_password(body.password, user.password_hash):
        locked = default_rate_limiter.record_failure(rate_key)
        default_auth_audit.record(
            "auth.login.locked_out" if locked else "auth.login.failure",
            "failure",
            email=body.email,
            detail="Invalid credentials" if not locked else "Account rate-limited after repeated failures",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    default_rate_limiter.record_success(rate_key)
    pair = default_session_store.issue_session(user.id, user.role)
    default_auth_audit.record("auth.login.success", "success", user_id=user.id, email=user.email)
    return pair


@router.post("/refresh", response_model=TokenPair)
async def refresh(body: RefreshRequest) -> TokenPair:
    try:
        pair = default_session_store.rotate_refresh_token(body.refresh_token)
    except HTTPException as exc:
        default_auth_audit.record("auth.token.refresh", "failure", detail=str(exc.detail))
        raise
    default_auth_audit.record("auth.token.refresh", "success")
    return pair


@router.post("/logout", status_code=status.HTTP_200_OK)
async def logout(
    body: Optional[LogoutRequest] = None,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_optional_bearer),
) -> Dict[str, str]:
    access_tok = credentials.credentials if credentials else None
    refresh_tok = body.refresh_token if body else None
    default_session_store.logout(access_token=access_tok, refresh_token=refresh_tok)
    default_auth_audit.record("auth.logout", "success")
    return {"status": "logged_out"}


@router.post("/logout-all", status_code=status.HTTP_200_OK)
async def logout_all(payload: TokenPayload = Depends(get_authenticated_payload)) -> Dict[str, Any]:
    revoked = default_session_store.revoke_all_for_user(payload.sub)
    default_auth_audit.record("auth.logout_all", "success", user_id=payload.sub, metadata={"revoked": revoked})
    return {"status": "all_sessions_revoked", "revoked_sessions": revoked}


@router.get("/me", response_model=UserProfileResponse)
async def me(payload: TokenPayload = Depends(get_authenticated_payload)) -> UserProfileResponse:
    user = default_identity_store.get_by_id(payload.sub)
    perms = sorted(p.value for p in permissions_for_role(payload.role))
    return UserProfileResponse(
        user_id=payload.sub,
        email=user.email if user else None,
        role=payload.role,
        permissions=perms,
    )


@router.get("/audit")
async def get_audit_events(
    limit: int = 100,
    payload: TokenPayload = Depends(RequirePermission(Permission.AUDIT_READ)),
) -> Dict[str, Any]:
    events = [e.model_dump() for e in default_auth_audit.list_events(limit=limit)]
    return {"count": len(events), "events": events}


@router.get("/admin/config")
async def get_admin_config(
    payload: TokenPayload = Depends(RequirePermission(Permission.ADMIN_CONFIG)),
) -> Dict[str, Any]:
    return {"status": "ok", "actor": payload.sub, "role": payload.role}


@router.get("/projects/{project_id}")
async def get_project_scoped(
    project_id: str,
    payload: TokenPayload = Depends(RequirePermission(Permission.PROJECT_READ)),
) -> Dict[str, Any]:
    proj = default_identity_store.get_project(project_id)
    if proj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    require_project_access(
        user_id=payload.sub,
        role=payload.role,
        project_owner_id=proj["owner_id"],
        project_id=project_id,
        members=proj.get("members"),
    )
    return proj


@router.post("/plugins/manage")
async def manage_plugin_action(
    body: SensitiveActionRequest,
    payload: TokenPayload = Depends(get_authenticated_payload),
) -> Dict[str, Any]:
    require_plugin_permission(
        user_id=payload.sub,
        role=payload.role,
        required_permission=Permission.PLUGIN_MANAGE,
    )
    require_approval_gate(
        operation=body.operation,
        approved=body.approved,
        approver_role=body.approver_role,
        user_id=payload.sub,
    )
    return {"status": "executed", "operation": body.operation, "actor": payload.sub}

