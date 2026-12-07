"""
tests/foundation/test_m5_2_auth_rbac.py
=======================================
M5.2 — Authentication, Session Lifecycle, RBAC, Project Isolation,
Approval Gates, Rate Limiting, and Security Audit Tests.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.config.settings import get_settings
from infrastructure.auth.audit import default_auth_audit
from infrastructure.auth.jwt_auth import create_access_token, decode_token
from infrastructure.auth.rate_limiter import default_rate_limiter
from infrastructure.auth.rbac import Role
from infrastructure.auth.session_store import default_session_store
from services.integration.api.auth import default_identity_store, router as auth_router


@pytest.fixture(autouse=True)
def _reset_auth_state(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "m52-test-secret-key-at-least-32-chars")
    get_settings.cache_clear()
    default_identity_store.clear()
    default_auth_audit.clear()
    default_session_store._refresh_tokens.clear()
    default_session_store._revoked_access_jtis.clear()
    default_session_store._revoked_families.clear()
    default_rate_limiter._failures.clear()
    default_rate_limiter._locked_until.clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(auth_router)
    return TestClient(app)


class TestRegistrationAndLogin:
    def test_register_and_login_flow(self, client: TestClient):
        reg = client.post(
            "/auth/register",
            json={"email": "dev@example.com", "password": "StrongPassword!123", "full_name": "Dev User"},
        )
        assert reg.status_code == 201
        tokens = reg.json()
        assert "access_token" in tokens
        assert "refresh_token" in tokens

        me = client.get("/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"})
        assert me.status_code == 200
        assert me.json()["email"] == "dev@example.com"
        assert me.json()["role"] == "developer"

        login = client.post(
            "/auth/login",
            json={"email": "dev@example.com", "password": "StrongPassword!123"},
        )
        assert login.status_code == 200
        assert "access_token" in login.json()

    def test_duplicate_registration_rejected(self, client: TestClient):
        payload = {"email": "dup@example.com", "password": "StrongPassword!123"}
        assert client.post("/auth/register", json=payload).status_code == 201
        assert client.post("/auth/register", json=payload).status_code == 409

    def test_privilege_escalation_on_register_blocked(self, client: TestClient):
        for role in ("admin", "owner"):
            res = client.post(
                "/auth/register",
                json={"email": f"{role}@example.com", "password": "StrongPassword!123", "role": role},
            )
            assert res.status_code == 403

    def test_short_password_rejected(self, client: TestClient):
        res = client.post("/auth/register", json={"email": "short@example.com", "password": "123"})
        assert res.status_code == 422


class TestTokenLifecycleAndKeyRotation:
    def test_refresh_token_rotation_and_reuse_detection(self, client: TestClient):
        reg = client.post(
            "/auth/register",
            json={"email": "rot@example.com", "password": "StrongPassword!123"},
        )
        rt1 = reg.json()["refresh_token"]

        ref1 = client.post("/auth/refresh", json={"refresh_token": rt1})
        assert ref1.status_code == 200
        rt2 = ref1.json()["refresh_token"]
        assert rt2 != rt1

        # Reusing rt1 must fail AND revoke the entire family (so rt2 also fails)
        reuse = client.post("/auth/refresh", json={"refresh_token": rt1})
        assert reuse.status_code == 401

        after_reuse = client.post("/auth/refresh", json={"refresh_token": rt2})
        assert after_reuse.status_code == 401

    def test_logout_revokes_access_and_refresh_tokens(self, client: TestClient):
        reg = client.post(
            "/auth/register",
            json={"email": "out@example.com", "password": "StrongPassword!123"},
        ).json()
        access_tok = reg["access_token"]
        refresh_tok = reg["refresh_token"]

        out = client.post(
            "/auth/logout",
            json={"refresh_token": refresh_tok},
            headers={"Authorization": f"Bearer {access_tok}"},
        )
        assert out.status_code == 200

        # Revoked access token rejected
        assert client.get("/auth/me", headers={"Authorization": f"Bearer {access_tok}"}).status_code == 401
        # Revoked refresh token rejected
        assert client.post("/auth/refresh", json={"refresh_token": refresh_tok}).status_code == 401

    def test_logout_all_invalidates_all_sessions(self, client: TestClient):
        client.post(
            "/auth/register",
            json={"email": "multi@example.com", "password": "StrongPassword!123"},
        )
        s1 = client.post("/auth/login", json={"email": "multi@example.com", "password": "StrongPassword!123"}).json()
        s2 = client.post("/auth/login", json={"email": "multi@example.com", "password": "StrongPassword!123"}).json()

        res = client.post("/auth/logout-all", headers={"Authorization": f"Bearer {s1['access_token']}"})
        assert res.status_code == 200
        assert res.json()["revoked_sessions"] >= 2

        assert client.post("/auth/refresh", json={"refresh_token": s1["refresh_token"]}).status_code == 401
        assert client.post("/auth/refresh", json={"refresh_token": s2["refresh_token"]}).status_code == 401

    def test_key_rotation_accepts_previous_secret(self, monkeypatch):
        old_secret = "old-secret-before-rotation-32chars"
        new_secret = "new-secret-after-rotation-32-chars"

        monkeypatch.setenv("JWT_SECRET", old_secret)
        get_settings.cache_clear()
        old_token = create_access_token("user-1", "developer", kid="v1")

        monkeypatch.setenv("JWT_SECRET", new_secret)
        get_settings.cache_clear()
        decoded = decode_token(old_token, previous_secrets=[old_secret])
        assert decoded.sub == "user-1"
        assert decoded.kid == "v1"


class TestRateLimitingAndAudit:
    def test_brute_force_lockout_and_audit_trail(self, client: TestClient):
        client.post(
            "/auth/register",
            json={"email": "brute@example.com", "password": "StrongPassword!123"},
        )
        for _ in range(5):
            r = client.post("/auth/login", json={"email": "brute@example.com", "password": "wrong"})
            assert r.status_code == 401

        locked = client.post("/auth/login", json={"email": "brute@example.com", "password": "StrongPassword!123"})
        assert locked.status_code == 429

        admin = default_identity_store.create_user("admin@example.com", "AdminPass!123", role=Role.ADMIN.value)
        admin_tok = default_session_store.issue_session(admin.id, admin.role).access_token
        audit_res = client.get("/auth/audit", headers={"Authorization": f"Bearer {admin_tok}"})
        assert audit_res.status_code == 200
        event_types = {e["event_type"] for e in audit_res.json()["events"]}
        assert "auth.login.locked_out" in event_types


class TestRBACProjectIsolationAndApprovalGates:
    def test_admin_endpoints_reject_non_admin(self, client: TestClient):
        dev_tok = client.post(
            "/auth/register",
            json={"email": "dev2@example.com", "password": "StrongPassword!123"},
        ).json()["access_token"]

        assert client.get("/auth/admin/config", headers={"Authorization": f"Bearer {dev_tok}"}).status_code == 403
        assert client.get("/auth/audit", headers={"Authorization": f"Bearer {dev_tok}"}).status_code == 403

        admin = default_identity_store.create_user("admin2@example.com", "AdminPass!123", role=Role.ADMIN.value)
        admin_tok = default_session_store.issue_session(admin.id, admin.role).access_token
        assert client.get("/auth/admin/config", headers={"Authorization": f"Bearer {admin_tok}"}).status_code == 200

    def test_cross_project_isolation(self, client: TestClient):
        u1 = default_identity_store.create_user("u1@example.com", "Pass12345!", role=Role.DEVELOPER.value)
        u2 = default_identity_store.create_user("u2@example.com", "Pass12345!", role=Role.DEVELOPER.value)
        default_identity_store.register_project("proj-alpha", owner_id=u1.id)

        t1 = default_session_store.issue_session(u1.id, u1.role).access_token
        t2 = default_session_store.issue_session(u2.id, u2.role).access_token

        assert client.get("/auth/projects/proj-alpha", headers={"Authorization": f"Bearer {t1}"}).status_code == 200
        assert client.get("/auth/projects/proj-alpha", headers={"Authorization": f"Bearer {t2}"}).status_code == 403

    def test_plugin_permission_and_approval_gate(self, client: TestClient):
        dev = default_identity_store.create_user("dev3@example.com", "Pass12345!", role=Role.DEVELOPER.value)
        admin = default_identity_store.create_user("admin3@example.com", "Pass12345!", role=Role.ADMIN.value)
        dev_tok = default_session_store.issue_session(dev.id, dev.role).access_token
        admin_tok = default_session_store.issue_session(admin.id, admin.role).access_token

        # Developer lacks PLUGIN_MANAGE
        assert (
            client.post(
                "/auth/plugins/manage",
                json={"operation": "install_plugin", "approved": True, "approver_role": "admin"},
                headers={"Authorization": f"Bearer {dev_tok}"},
            ).status_code
            == 403
        )

        # Admin without approval is blocked by approval gate
        assert (
            client.post(
                "/auth/plugins/manage",
                json={"operation": "install_plugin", "approved": False},
                headers={"Authorization": f"Bearer {admin_tok}"},
            ).status_code
            == 403
        )

        # Admin with valid approval succeeds
        ok = client.post(
            "/auth/plugins/manage",
            json={"operation": "install_plugin", "approved": True, "approver_role": "admin"},
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert ok.status_code == 200
        assert ok.json()["status"] == "executed"

