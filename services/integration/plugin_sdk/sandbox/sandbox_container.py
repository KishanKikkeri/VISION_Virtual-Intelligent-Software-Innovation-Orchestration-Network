"""
services/integration/plugin_sdk/sandbox/sandbox_container.py
==========================================================
M6.3 — Container-Level Plugin Sandbox Runner.

Implements ``SandboxRunnerProtocol`` using ``docker run`` with hardened
defaults (``--network=none``, ``--read-only``, ``--cap-drop=ALL``,
``--security-opt=no-new-privileges``, memory/CPU limits, and mounted IPC dir).
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, List, Optional

from services.integration.plugin_sdk.plugin_models import HookType, PluginRecord
from services.integration.plugin_sdk.plugin_runtime import PluginContext
from services.integration.plugin_sdk.sandbox import sandbox_ipc, sandbox_limits
from services.integration.plugin_sdk.sandbox.sandbox_context import build_context_payload
from services.integration.plugin_sdk.sandbox.sandbox_models import (
    SandboxPolicy,
    SandboxRequest,
    SandboxResult,
)


def docker_available() -> bool:
    """Return True if the ``docker`` CLI binary is present on PATH."""
    return shutil.which("docker") is not None


def build_docker_command(
    *,
    image: str,
    ipc_dir: str,
    policy: SandboxPolicy,
) -> List[str]:
    """Build a hardened ``docker run`` command list for executing ``sandbox_runner``."""
    cmd = [
        "docker",
        "run",
        "--rm",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
    ]
    if policy.limits.max_memory_mb:
        cmd.extend(["--memory", f"{policy.limits.max_memory_mb}m"])
    if policy.limits.cpu_timeout_seconds:
        cmd.extend(["--cpus", "1.0"])
    cmd.extend([
        "-v",
        f"{ipc_dir}:/ipc:rw",
        image,
        "python",
        "-m",
        "services.integration.plugin_sdk.sandbox.sandbox_runner",
        "/ipc/request.json",
        "/ipc/result.json",
    ])
    return cmd


class ContainerSandboxRunner:
    """Executes a plugin inside an isolated Docker container."""

    def __init__(self, image: str = "vision-plugin-sandbox:latest", plugins_dir: str = "") -> None:
        self.image = image
        self.plugins_dir = plugins_dir

    def run(
        self,
        record: PluginRecord,
        hook: HookType,
        base_context: PluginContext,
        policy: SandboxPolicy,
        **kwargs: Any,
    ) -> SandboxResult:
        request = SandboxRequest(
            plugin_id=record.manifest.id,
            hook=hook.value,
            plugins_dir=self.plugins_dir,
            kwargs=kwargs,
            context=build_context_payload(base_context, policy),
            limits=policy.limits,
        )
        return self.execute(request, policy, manifest=record.manifest)

    def execute(
        self,
        request: SandboxRequest,
        policy: SandboxPolicy,
        manifest: Optional[Any] = None,
    ) -> SandboxResult:
        if not docker_available():
            return SandboxResult(
                plugin_id=request.plugin_id,
                hook=request.hook,
                success=False,
                error="Docker CLI is not available on this host for container sandboxing",
            )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            req_path = tmp_path / "request.json"
            res_path = tmp_path / "result.json"
            sandbox_ipc.write_request(req_path, request)

            cmd = build_docker_command(image=self.image, ipc_dir=str(tmp_path), policy=policy)
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=policy.limits.wall_timeout_seconds,
                    encoding="utf-8",
                    errors="replace",
                )
            except subprocess.TimeoutExpired:
                return SandboxResult(
                    plugin_id=request.plugin_id,
                    hook=request.hook,
                    success=False,
                    timed_out=True,
                    error=f"Container execution exceeded wall timeout ({policy.limits.wall_timeout_seconds}s)",
                )

            stdout = sandbox_limits.truncate_output(proc.stdout or "", policy.limits.max_stdout_bytes)
            stderr = sandbox_limits.truncate_output(proc.stderr or "", policy.limits.max_stderr_bytes)

            if res_path.exists():
                result = sandbox_ipc.read_result(res_path, request.plugin_id, request.hook)
                result.stdout = stdout
                result.stderr = stderr
                return result

            return SandboxResult(
                plugin_id=request.plugin_id,
                hook=request.hook,
                success=False,
                crashed=(proc.returncode != 0),
                stdout=stdout,
                stderr=stderr,
                error=f"Container exited with code {proc.returncode} without writing result.json",
            )
