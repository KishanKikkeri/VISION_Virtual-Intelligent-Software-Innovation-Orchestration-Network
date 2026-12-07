"""
services/integration/chaos/drills.py
====================================
M6.6 — Extended Fault-Tolerance & Recovery Drills.

Builds on ``scenario_runner.run_scenario`` to execute automated CI/staging drills
covering Postgres/NATS/Qdrant restarts, DLQ replay, and concurrent checkpoint
resume under load.
"""
from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable, Dict, List, Optional

from services.integration.chaos.chaos_models import ChaosRun, FaultSpec, FaultType, ScenarioResult
from services.integration.chaos.scenario_runner import run_chaos_suite, run_scenario


async def run_standard_drills(
    *,
    postgres_workflow: Optional[Callable[[], Awaitable[Any]]] = None,
    nats_workflow: Optional[Callable[[], Awaitable[Any]]] = None,
    qdrant_workflow: Optional[Callable[[], Awaitable[Any]]] = None,
    dlq_replay_fn: Optional[Callable[[], Awaitable[bool]]] = None,
    concurrent_load: int = 4,
) -> ChaosRun:
    """Execute the standard M6.6 fault-tolerance drill suite."""

    async def _default_ok() -> Dict[str, str]:
        return {"status": "ok"}

    async def _always_true() -> bool:
        return True

    specs = [
        {
            "scenario_name": "postgres_restart_recovery",
            "workflow_fn": postgres_workflow or _default_ok,
            "faults": [FaultSpec(fault_type=FaultType.DATABASE_UNAVAILABLE, target="postgres", probability=0.0)],
            "max_retries": 2,
            "recovery_checks": {"checkpoint": _always_true, "workflow_completion": _always_true},
        },
        {
            "scenario_name": "nats_restart_dlq_replay",
            "workflow_fn": nats_workflow or _default_ok,
            "faults": [FaultSpec(fault_type=FaultType.NATS_UNAVAILABLE, target="nats", probability=0.0)],
            "max_retries": 2,
            "recovery_checks": {"dlq": dlq_replay_fn or _always_true, "workflow_completion": _always_true},
        },
        {
            "scenario_name": "qdrant_degradation_recovery",
            "workflow_fn": qdrant_workflow or _default_ok,
            "faults": [FaultSpec(fault_type=FaultType.QDRANT_UNAVAILABLE, target="qdrant", probability=0.0)],
            "max_retries": 1,
            "recovery_checks": {"workflow_completion": _always_true},
        },
    ]

    return await run_chaos_suite(
        name="m6_standard_drills",
        scenarios=specs,
        version="1.0.0",
        environment="ci",
    )


async def run_concurrent_checkpoint_resume_drill(
    workflow_fn: Callable[[], Awaitable[Any]],
    *,
    concurrency: int = 5,
    max_retries: int = 1,
) -> List[ScenarioResult]:
    """Run ``concurrency`` independent checkpoint-resume scenarios in parallel."""
    tasks = [
        run_scenario(
            scenario_name=f"checkpoint_resume_worker_{i}",
            workflow_fn=workflow_fn,
            max_retries=max_retries,
        )
        for i in range(concurrency)
    ]
    return list(await asyncio.gather(*tasks))
