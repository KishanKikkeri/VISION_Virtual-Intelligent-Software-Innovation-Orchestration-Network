"""
services/integration/workflow_designer/execution_monitor.py
=========================================================
M6.4 — Live Workflow Visualization & Execution Monitoring.

Bridges ``replay_engine`` (LangGraph checkpointer history from MemorySaver or
PostgresSaver, or audit-trail fallback) with workflow designer layouts to
produce active/visited node highlights and step-by-step state inspection.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from services.integration.replay import replay_engine


class NodeExecutionHighlight(BaseModel):
    node_id: str
    status: str  # "completed" | "active" | "pending"
    step_index: Optional[int] = None
    state_diff_paths: List[str] = Field(default_factory=list)


class WorkflowExecutionOverlay(BaseModel):
    workflow: str
    subject_id: str
    source: str
    current_step: int
    total_steps: int
    active_node: Optional[str] = None
    visited_nodes: List[str] = Field(default_factory=list)
    highlights: List[NodeExecutionHighlight] = Field(default_factory=list)


def build_execution_overlay(
    workflow: str,
    trace: replay_engine.ReplayTrace,
    *,
    all_nodes: Optional[List[str]] = None,
    step_index: Optional[int] = None,
) -> WorkflowExecutionOverlay:
    """Build node highlight state for a workflow designer canvas from a ReplayTrace."""
    if trace.step_count == 0:
        highlights = [NodeExecutionHighlight(node_id=n, status="pending") for n in (all_nodes or [])]
        return WorkflowExecutionOverlay(
            workflow=workflow,
            subject_id=trace.subject_id,
            source=trace.source,
            current_step=0,
            total_steps=0,
            highlights=highlights,
        )

    idx = (trace.step_count - 1) if step_index is None else max(0, min(step_index, trace.step_count - 1))
    visited: List[str] = []
    diffs_by_node: Dict[str, List[str]] = {}

    for step in trace.steps[: idx + 1]:
        node_name = str(step.state.get("current_node") or step.state.get("node") or step.label)
        if node_name not in visited:
            visited.append(node_name)
        if step.diff_from_previous is not None:
            diffs_by_node[node_name] = list(step.diff_from_previous.changed_paths)

    active_node = visited[-1] if visited else None
    node_universe = list(all_nodes or visited)
    for v in visited:
        if v not in node_universe:
            node_universe.append(v)

    highlights: List[NodeExecutionHighlight] = []
    for n in node_universe:
        if n == active_node:
            status = "active"
        elif n in visited:
            status = "completed"
        else:
            status = "pending"
        highlights.append(
            NodeExecutionHighlight(
                node_id=n,
                status=status,
                step_index=visited.index(n) if n in visited else None,
                state_diff_paths=diffs_by_node.get(n, []),
            )
        )

    return WorkflowExecutionOverlay(
        workflow=workflow,
        subject_id=trace.subject_id,
        source=trace.source,
        current_step=idx,
        total_steps=trace.step_count,
        active_node=active_node,
        visited_nodes=visited,
        highlights=highlights,
    )


def inspect_checkpointer_overlay(
    workflow: str,
    checkpointer: Any,
    config: Dict[str, Any],
    *,
    all_nodes: Optional[List[str]] = None,
    step_index: Optional[int] = None,
) -> WorkflowExecutionOverlay:
    """Build an execution overlay directly from a LangGraph checkpointer (MemorySaver / PostgresSaver)."""
    trace = replay_engine.build_trace_from_checkpoints(checkpointer, config)
    return build_execution_overlay(workflow, trace, all_nodes=all_nodes, step_index=step_index)

