"""
services/integration/dashboard/cost_accounting.py
=================================================
M6.5 — Agent Observability & Cost/Token Accounting.

Unifies TokenLedger entries, BudgetLimit thresholds, and latency metrics into
per-project, per-agent, and per-model cost/latency attribution reports.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, Iterable, List, Optional

from pydantic import BaseModel, Field


class AgentCostSummary(BaseModel):
    agent_id: str
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    avg_latency_ms: float = 0.0
    call_count: int = 0


class ModelCostSummary(BaseModel):
    model: str
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    avg_latency_ms: float = 0.0
    call_count: int = 0


class CostAttributionReport(BaseModel):
    project_id: str
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    budget_limit_usd: Optional[float] = None
    budget_utilization_pct: Optional[float] = None
    budget_exceeded: bool = False
    by_agent: List[AgentCostSummary] = Field(default_factory=list)
    by_model: List[ModelCostSummary] = Field(default_factory=list)


def _get_field(entry: Any, name: str, default: Any = None) -> Any:
    if isinstance(entry, dict):
        return entry.get(name, default)
    return getattr(entry, name, default)


def compute_cost_attribution(
    project_id: str,
    ledger_entries: Iterable[Any],
    *,
    budget_limit_usd: Optional[float] = None,
) -> CostAttributionReport:
    """Aggregate TokenLedger-shaped records into per-agent and per-model summaries."""
    agent_buckets: Dict[str, Dict[str, float]] = defaultdict(
        lambda: {"tokens": 0.0, "cost": 0.0, "latency": 0.0, "count": 0.0}
    )
    model_buckets: Dict[str, Dict[str, float]] = defaultdict(
        lambda: {"tokens": 0.0, "cost": 0.0, "latency": 0.0, "count": 0.0}
    )

    total_tokens = 0
    total_cost = 0.0

    for entry in ledger_entries:
        entry_proj = _get_field(entry, "project_id")
        if entry_proj is not None and entry_proj != project_id:
            continue

        agent_id = str(_get_field(entry, "agent_id", "unknown"))
        model = str(_get_field(entry, "model", "unknown"))
        tokens = int(_get_field(entry, "total_tokens", None) or (
            int(_get_field(entry, "input_tokens", 0) or 0) + int(_get_field(entry, "output_tokens", 0) or 0)
        ))
        cost = float(_get_field(entry, "cost_usd", 0.0) or 0.0)
        latency = float(_get_field(entry, "latency_ms", 0.0) or 0.0)

        total_tokens += tokens
        total_cost += cost

        for bucket in (agent_buckets[agent_id], model_buckets[model]):
            bucket["tokens"] += tokens
            bucket["cost"] += cost
            bucket["latency"] += latency
            bucket["count"] += 1

    by_agent = [
        AgentCostSummary(
            agent_id=aid,
            total_tokens=int(b["tokens"]),
            total_cost_usd=round(b["cost"], 6),
            avg_latency_ms=round(b["latency"] / b["count"], 2) if b["count"] else 0.0,
            call_count=int(b["count"]),
        )
        for aid, b in sorted(agent_buckets.items())
    ]
    by_model = [
        ModelCostSummary(
            model=m,
            total_tokens=int(b["tokens"]),
            total_cost_usd=round(b["cost"], 6),
            avg_latency_ms=round(b["latency"] / b["count"], 2) if b["count"] else 0.0,
            call_count=int(b["count"]),
        )
        for m, b in sorted(model_buckets.items())
    ]

    util_pct: Optional[float] = None
    exceeded = False
    if budget_limit_usd is not None and budget_limit_usd > 0:
        util_pct = round((total_cost / budget_limit_usd) * 100.0, 2)
        exceeded = total_cost >= budget_limit_usd

    return CostAttributionReport(
        project_id=project_id,
        total_tokens=total_tokens,
        total_cost_usd=round(total_cost, 6),
        budget_limit_usd=budget_limit_usd,
        budget_utilization_pct=util_pct,
        budget_exceeded=exceeded,
        by_agent=by_agent,
        by_model=by_model,
    )

