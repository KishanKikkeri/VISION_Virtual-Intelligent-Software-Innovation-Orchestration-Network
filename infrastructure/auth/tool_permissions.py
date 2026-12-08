"""
infrastructure/auth/tool_permissions.py
=======================================
M6.2 — Granular Agent & Tool Permission Management.

Provides per-agent and per-tool capability allowlists/denylists, filesystem
path-prefix scoping, network domain allowlists, and sensitive-tool approval
checks.
"""
from __future__ import annotations

from pathlib import PurePosixPath
from typing import Dict, List, Optional, Set

from fastapi import HTTPException, status
from pydantic import BaseModel, Field

from infrastructure.auth.audit import default_auth_audit


class AgentToolPolicy(BaseModel):
    agent_id: str
    allowed_tools: Set[str] = Field(default_factory=set)
    denied_tools: Set[str] = Field(default_factory=set)
    allowed_path_prefixes: List[str] = Field(default_factory=list)
    allowed_domains: Set[str] = Field(default_factory=set)
    require_approval_for: Set[str] = Field(default_factory=set)


class ToolAccessDecision(BaseModel):
    allowed: bool
    reason: str


class ToolPermissionEvaluator:
    """Evaluates whether an agent may invoke a tool with given target parameters."""

    def __init__(self) -> None:
        self._policies: Dict[str, AgentToolPolicy] = {}

    def register_policy(self, policy: AgentToolPolicy) -> None:
        self._policies[policy.agent_id] = policy

    def get_policy(self, agent_id: str) -> Optional[AgentToolPolicy]:
        return self._policies.get(agent_id)

    def clear(self) -> None:
        self._policies.clear()

    def evaluate(
        self,
        agent_id: str,
        tool_name: str,
        *,
        path: Optional[str] = None,
        domain: Optional[str] = None,
        approved: bool = False,
    ) -> ToolAccessDecision:
        policy = self._policies.get(agent_id)
        if policy is None:
            return ToolAccessDecision(allowed=False, reason=f"No tool policy registered for agent '{agent_id}'")

        if tool_name in policy.denied_tools:
            return ToolAccessDecision(allowed=False, reason=f"Tool '{tool_name}' is explicitly denied")

        if tool_name not in policy.allowed_tools:
            return ToolAccessDecision(allowed=False, reason=f"Tool '{tool_name}' is not in allowed_tools")

        if tool_name in policy.require_approval_for and not approved:
            return ToolAccessDecision(allowed=False, reason=f"Tool '{tool_name}' requires explicit approval")

        if path is not None:
            norm = PurePosixPath(path.replace("\\", "/"))
            if ".." in norm.parts:
                return ToolAccessDecision(allowed=False, reason="Path traversal ('..') is not permitted")
            if not policy.allowed_path_prefixes:
                return ToolAccessDecision(allowed=False, reason="No filesystem path prefixes allowed")
            norm_str = str(norm)
            if not any(norm_str.startswith(prefix.rstrip("/") + "/") or norm_str == prefix.rstrip("/") for prefix in policy.allowed_path_prefixes):
                return ToolAccessDecision(allowed=False, reason=f"Path '{path}' is outside allowed_path_prefixes")

        if domain is not None:
            norm_domain = domain.strip().lower()
            if norm_domain not in {d.lower() for d in policy.allowed_domains}:
                return ToolAccessDecision(allowed=False, reason=f"Domain '{domain}' is not in allowed_domains")

        return ToolAccessDecision(allowed=True, reason="permitted")

    def enforce(
        self,
        agent_id: str,
        tool_name: str,
        *,
        path: Optional[str] = None,
        domain: Optional[str] = None,
        approved: bool = False,
    ) -> None:
        decision = self.evaluate(agent_id, tool_name, path=path, domain=domain, approved=approved)
        if not decision.allowed:
            default_auth_audit.record(
                "auth.tool.denied",
                "denied",
                user_id=agent_id,
                resource=tool_name,
                detail=decision.reason,
            )
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=decision.reason)


default_tool_evaluator = ToolPermissionEvaluator()

