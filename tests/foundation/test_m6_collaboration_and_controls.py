"""
tests/foundation/test_m6_collaboration_and_controls.py
====================================================
M6.1–M6.3 tests:
  - M6.1: Multi-user project sharing & membership roles
  - M6.2: Granular agent/tool permissions, path scoping, domain allowlists
  - M6.3: ContainerSandboxRunner hardened Docker CLI command & execution
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from core.config.settings import get_settings
from infrastructure.auth.audit import default_auth_audit
from infrastructure.auth.rbac import Role
from infrastructure.auth.session_store import default_session_store
from infrastructure.auth.tool_permissions import AgentToolPolicy, ToolPermissionEvaluator
from services.integration.api.auth import default_identity_store, router as auth_router
from services.integration.plugin_sdk.sandbox import sandbox_ipc
from services.integration.plugin_sdk.sandbox.sandbox_container import (
    ContainerSandboxRunner,
    build_docker_command,
)
from services.integration.plugin_sdk.sandbox.sandbox_models import (
    SandboxLimits,
    SandboxPolicy,
    SandboxRequest,
    SandboxResult,
)


@pytest.fixture(autouse=True)
def _reset_state(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "m6-test-secret-key-at-least-32-chars")
    get_settings.cache_clear()
    default_identity_store.clear()
    default_auth_audit.clear()
    default_session_store._refresh_tokens.clear()
    default_session_store._revoked_access_jtis.clear()
    default_session_store._revoked_families.clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(auth_router)
    return TestClient(app)


class TestM61ProjectSharing:
    def test_owner_shares_and_revokes_project_membership(self, client: TestClient):
        owner = default_identity_store.create_user("owner1@example.com", "Pass12345!", role=Role.DEVELOPER.value)
        collab = default_identity_store.create_user("collab@example.com", "Pass12345!", role=Role.DEVELOPER.value)
        outsider = default_identity_store.create_user("outsider@example.com", "Pass12345!", role=Role.DEVELOPER.value)

        default_identity_store.register_project("proj-shared", owner_id=owner.id)
        owner_tok = default_session_store.issue_session(owner.id, owner.role).access_token
        collab_tok = default_session_store.issue_session(collab.id, collab.role).access_token
        outsider_tok = default_session_store.issue_session(outsider.id, outsider.role).access_token

        # Before sharing, collab cannot access
        assert client.get("/auth/projects/proj-shared", headers={"Authorization": f"Bearer {collab_tok}"}).status_code == 403

        # Outsider cannot add members
        assert (
            client.post(
                "/auth/projects/proj-shared/members",
                json={"user_id": collab.id, "project_role": "editor"},
                headers={"Authorization": f"Bearer {outsider_tok}"},
            ).status_code
            == 403
        )

        # Owner adds collab
        added = client.post(
            "/auth/projects/proj-shared/members",
            json={"user_id": collab.id, "project_role": "editor"},
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert added.status_code == 200
        assert added.json()["member_roles"][collab.id] == "editor"

        # Collab can now read project and list members
        assert client.get("/auth/projects/proj-shared", headers={"Authorization": f"Bearer {collab_tok}"}).status_code == 200
        members = client.get("/auth/projects/proj-shared/members", headers={"Authorization": f"Bearer {collab_tok}"})
        assert members.status_code == 200

        # Owner revokes collab
        removed = client.delete(
            f"/auth/projects/proj-shared/members/{collab.id}",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert removed.status_code == 200
        assert client.get("/auth/projects/proj-shared", headers={"Authorization": f"Bearer {collab_tok}"}).status_code == 403

        # Cannot remove owner
        assert (
            client.delete(
                f"/auth/projects/proj-shared/members/{owner.id}",
                headers={"Authorization": f"Bearer {owner_tok}"},
            ).status_code
            == 400
        )


class TestM62ToolPermissions:
    def test_tool_policy_allow_deny_path_domain_and_approval(self):
        ev = ToolPermissionEvaluator()
        ev.register_policy(
            AgentToolPolicy(
                agent_id="eng-agent",
                allowed_tools={"read_file", "http_get", "deploy"},
                denied_tools={"deploy"},
                allowed_path_prefixes=["/workspace/src"],
                allowed_domains={"api.github.com"},
                require_approval_for={"http_get"},
            )
        )

        # Unregistered agent denied
        assert ev.evaluate("unknown", "read_file").allowed is False

        # Explicit deny overrides allow
        assert ev.evaluate("eng-agent", "deploy").allowed is False

        # Path scoping and traversal protection
        assert ev.evaluate("eng-agent", "read_file", path="/workspace/src/main.py").allowed is True
        assert ev.evaluate("eng-agent", "read_file", path="/etc/passwd").allowed is False
        assert ev.evaluate("eng-agent", "read_file", path="/workspace/src/../secret").allowed is False

        # Approval + domain allowlist
        assert ev.evaluate("eng-agent", "http_get", domain="api.github.com", approved=False).allowed is False
        assert ev.evaluate("eng-agent", "http_get", domain="evil.example", approved=True).allowed is False
        assert ev.evaluate("eng-agent", "http_get", domain="api.github.com", approved=True).allowed is True

        # enforce() raises 403 on denial
        with pytest.raises(HTTPException) as exc:
            ev.enforce("eng-agent", "deploy")
        assert exc.value.status_code == 403


class TestM63ContainerSandbox:
    def test_build_docker_command_has_hardened_flags(self):
        policy = SandboxPolicy(
            plugin_id="hello",
            limits=SandboxLimits(wall_timeout_seconds=10.0, max_memory_mb=128, cpu_timeout_seconds=5.0),
        )
        cmd = build_docker_command(image="vision-sandbox:1.0", ipc_dir="/tmp/ipc", policy=policy)
        assert cmd[:4] == ["docker", "run", "--rm", "--network=none"]
        assert "--read-only" in cmd
        assert "--cap-drop=ALL" in cmd
        assert "--security-opt=no-new-privileges" in cmd
        assert "--memory" in cmd and "128m" in cmd

    def test_container_runner_graceful_when_docker_missing(self):
        runner = ContainerSandboxRunner()
        req = SandboxRequest(plugin_id="hello", hook="on_load", plugins_dir="/tmp/plugins")
        policy = SandboxPolicy(plugin_id="hello")
        with patch("services.integration.plugin_sdk.sandbox.sandbox_container.docker_available", return_value=False):
            res = runner.execute(req, policy)
        assert res.success is False
        assert "Docker CLI is not available" in (res.error or "")

    def test_container_runner_executes_and_handles_timeout(self):
        runner = ContainerSandboxRunner()
        req = SandboxRequest(plugin_id="hello", hook="on_load", plugins_dir="/tmp/plugins")
        policy = SandboxPolicy(plugin_id="hello", limits=SandboxLimits(wall_timeout_seconds=2.0))

        def _fake_run(cmd, **kwargs):
            # Extract ipc_dir from -v <dir>:/ipc:rw
            vol_arg = cmd[cmd.index("-v") + 1]
            ipc_dir = Path(vol_arg.split(":/ipc")[0])
            out_res = SandboxResult(
                plugin_id="hello",
                hook="on_load",
                success=True,
                result={"ok": True},
            )
            sandbox_ipc.write_result(ipc_dir / "result.json", out_res)
            return MagicMock(returncode=0, stdout="ok", stderr="")

        with (
            patch("services.integration.plugin_sdk.sandbox.sandbox_container.docker_available", return_value=True),
            patch("services.integration.plugin_sdk.sandbox.sandbox_container.subprocess.run", side_effect=_fake_run),
        ):
            res = runner.execute(req, policy)
        assert res.success is True
        assert res.result == {"ok": True}

        with (
            patch("services.integration.plugin_sdk.sandbox.sandbox_container.docker_available", return_value=True),
            patch(
                "services.integration.plugin_sdk.sandbox.sandbox_container.subprocess.run",
                side_effect=subprocess.TimeoutExpired(cmd="docker", timeout=2.0),
            ),
        ):
            res_to = runner.execute(req, policy)
        assert res_to.success is False
        assert res_to.timed_out is True

    def test_sandbox_manager_dispatches_container_mode(self):
        from services.integration.plugin_sdk.plugin_models import HookType, PluginManifest, PluginRecord
        from services.integration.plugin_sdk.plugin_runtime import PluginContext
        from services.integration.plugin_sdk.sandbox.sandbox_runtime import SandboxManager

        manifest = PluginManifest(id="hello", name="Hello", version="0.1.0", author="vision", entrypoint="plugin:on_load")
        record = PluginRecord(manifest=manifest)
        policy = SandboxPolicy(plugin_id="hello", use_container=True, container_image="vision-sandbox:test")
        manager = SandboxManager(plugins_dir="/tmp/plugins")

        def _fake_run(cmd, **kwargs):
            assert "vision-sandbox:test" in cmd
            vol_arg = cmd[cmd.index("-v") + 1]
            ipc_dir = Path(vol_arg.split(":/ipc")[0])
            sandbox_ipc.write_result(
                ipc_dir / "result.json",
                SandboxResult(plugin_id="hello", hook="startup", success=True, result={"via": "container"}),
            )
            return MagicMock(returncode=0, stdout="", stderr="")

        with (
            patch("services.integration.plugin_sdk.sandbox.sandbox_container.docker_available", return_value=True),
            patch("services.integration.plugin_sdk.sandbox.sandbox_container.subprocess.run", side_effect=_fake_run),
        ):
            res = manager.execute(record, None, HookType.STARTUP, PluginContext(), policy)

        assert res.success is True
        assert res.result == {"via": "container"}
