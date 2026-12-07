"""
infrastructure/auth/rbac.py
===========================
M5.2 — Role-Based Access Control (RBAC), Project Isolation, Plugin Permissions,
and Approval Gates for sensitive operations.
"""
from __future__ import annotations

from enum import Enum
from typing import Dict, Iterable, Optional, Set

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from infrastructure.auth.audit import default_auth_audit
from infrastructure.auth.jwt_auth import TokenPayload, decode_token
from infrastructure.auth.session_store import default_session_store

_bearer = HTTPBearer(auto_error=True)


class Role(str, Enum):
    OWNER = "owner"
    ADMIN = "admin"
    DEVELOPER = "developer"
    REVIEWER = "reviewer"
    OBSERVER = "observer"


class Permission(str, Enum):
    PROJECT_READ = "project:read"
    PROJECT_WRITE = "project:write"
    PROJECT_DELETE = "project:delete"
    WORKFLOW_READ = "workflow:read"
    WORKFLOW_EXECUTE = "workflow:execute"
    WORKFLOW_DESIGN = "workflow:design"
    AGENT_RUN = "agent:run"
    TOOL_EXECUTE = "tool:execute"
    PLUGIN_MANAGE = "plugin:manage"
    PLUGIN_SANDBOX_ADMIN = "plugin:sandbox_admin"
    APPROVAL_GRANT = "approval:grant"
    ADMIN_CONFIG = "admin:config"
    AUDIT_READ = "audit:read"


ROLE_PERMISSIONS: Dict[str, Set[Permission]] = {
    Role.OWNER.value: set(Permission),
    Role.ADMIN.value: set(Permission),
    Role.DEVELOPER.value: {
        Permission.PROJECT_READ,
        Permission.PROJECT_WRITE,
        Permission.WORKFLOW_READ,
        Permission.WORKFLOW_EXECUTE,
        Permission.WORKFLOW_DESIGN,
        Permission.AGENT_RUN,
        Permission.TOOL_EXECUTE,
    },
    Role.REVIEWER.value: {
        Permission.PROJECT_READ,
        Permission.WORKFLOW_READ,
        Permission.APPROVAL_GRANT,
        Permission.AUDIT_READ,
    },
    Role.OBSERVER.value: {
        Permission.PROJECT_READ,
        Permission.WORKFLOW_READ,
    },
}


def permissions_for_role(role: str) -> Set[Permission]:
    return set(ROLE_PERMISSIONS.get(role, set()))


def get_authenticated_payload(
    credentials: HTTPAuthorizationCredentials = Depends(_bearer),
) -> TokenPayload:
    """Validate JWT access token and verify it has not been revoked."""
    payload = decode_token(credentials.credentials)
    if payload.type != "access":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Expected access token",
        )
    if default_session_store.is_access_revoked(payload):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has been revoked",
        )
    return payload


class RequirePermission:
    """FastAPI dependency enforcing one or more RBAC permissions."""

    def __init__(self, *required: Permission) -> None:
        self.required = set(required)

    async def __call__(
        self,
        payload: TokenPayload = Depends(get_authenticated_payload),
    ) -> TokenPayload:
        granted = permissions_for_role(payload.role)
        missing = self.required - granted
        if missing:
            default_auth_audit.record(
                "auth.access.denied",
                "denied",
                user_id=payload.sub,
                detail=f"Missing permissions: {sorted(p.value for p in missing)}",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Insufficient permissions for role '{payload.role}'",
            )
        return payload


def require_project_access(
    *,
    user_id: str,
    role: str,
    project_owner_id: str,
    project_id: str,
    members: Optional[Iterable[str]] = None,
) -> None:
    """Enforce project-level ownership and cross-project isolation."""
    if role in {Role.OWNER.value, Role.ADMIN.value}:
        return
    allowed_users = {project_owner_id, *(members or ())}
    if user_id not in allowed_users:
        default_auth_audit.record(
            "auth.project.denied",
            "denied",
            user_id=user_id,
            resource=f"project:{project_id}",
            detail="Cross-project access denied",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this project",
        )


def require_plugin_permission(
    *,
    user_id: str,
    role: str,
    required_permission: Permission = Permission.PLUGIN_MANAGE,
) -> None:
    """Enforce agent, tool, and plugin permission boundaries."""
    if required_permission not in permissions_for_role(role):
        default_auth_audit.record(
            "auth.plugin.denied",
            "denied",
            user_id=user_id,
            resource=required_permission.value,
            detail=f"Role '{role}' cannot perform {required_permission.value}",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Role '{role}' is not permitted to perform {required_permission.value}",
        )


def require_approval_gate(
    *,
    operation: str,
    approved: bool,
    approver_role: Optional[str] = None,
    user_id: Optional[str] = None,
) -> None:
    """Enforce explicit approval gates for sensitive operations."""
    if not approved:
        default_auth_audit.record(
            "auth.approval.required",
            "denied",
            user_id=user_id,
            resource=operation,
            detail="Sensitive operation requires explicit approval",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Operation '{operation}' requires explicit approval",
        )
    if approver_role is not None and Permission.APPROVAL_GRANT not in permissions_for_role(approver_role):
        default_auth_audit.record(
            "auth.approval.denied",
            "denied",
            user_id=user_id,
            resource=operation,
            detail=f"Approver role '{approver_role}' lacks approval:grant",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Role '{approver_role}' cannot approve sensitive operations",
        )

