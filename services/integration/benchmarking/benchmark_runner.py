"""
services/integration/benchmarking/benchmark_runner.py
===================================================
M6.8 — Timing helpers, concurrency/throughput benchmarking, and CI regression
threshold checks.
"""
from __future__ import annotations

import asyncio
import math
import time
from typing import Awaitable, Callable, List, Tuple, TypeVar

from pydantic import BaseModel

T = TypeVar("T")


class ConcurrencyBenchmarkResult(BaseModel):
    name: str
    concurrency: int
    total_calls: int
    total_wall_ms: float
    p50_ms: float
    p95_ms: float
    throughput_ops_per_sec: float


class RegressionCheckResult(BaseModel):
    passed: bool
    current_ms: float
    baseline_ms: float
    regression_pct: float
    max_regression_pct: float


async def atime_call(fn: Callable[[], Awaitable[T]]) -> Tuple[T, float]:
    """Execute an async zero-arg callable and return ``(result, elapsed_ms)``."""
    start = time.perf_counter()
    result = await fn()
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    return result, elapsed_ms


def time_call(fn: Callable[[], T]) -> Tuple[T, float]:
    """Execute a sync zero-arg callable and return ``(result, elapsed_ms)``."""
    start = time.perf_counter()
    result = fn()
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    return result, elapsed_ms


def _percentile(sorted_vals: List[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, math.ceil((pct / 100.0) * len(sorted_vals)) - 1))
    return sorted_vals[idx]


async def run_concurrency_benchmark(
    name: str,
    fn: Callable[[], Awaitable[Any]],
    *,
    concurrency: int = 4,
    iterations_per_worker: int = 5,
) -> ConcurrencyBenchmarkResult:
    """Measure p50/p95 latency and throughput under concurrent async execution."""
    latencies: List[float] = []

    async def _worker() -> None:
        for _ in range(iterations_per_worker):
            _, ms = await atime_call(fn)
            latencies.append(ms)

    wall_start = time.perf_counter()
    await asyncio.gather(*(_worker() for _ in range(concurrency)))
    total_wall_ms = (time.perf_counter() - wall_start) * 1000.0

    latencies.sort()
    total_calls = len(latencies)
    throughput = (total_calls / (total_wall_ms / 1000.0)) if total_wall_ms > 0 else 0.0
    return ConcurrencyBenchmarkResult(
        name=name,
        concurrency=concurrency,
        total_calls=total_calls,
        total_wall_ms=round(total_wall_ms, 3),
        p50_ms=round(_percentile(latencies, 50.0), 3),
        p95_ms=round(_percentile(latencies, 95.0), 3),
        throughput_ops_per_sec=round(throughput, 2),
    )


def check_regression(
    current_ms: float,
    baseline_ms: float,
    *,
    max_regression_pct: float = 20.0,
) -> RegressionCheckResult:
    """Return whether ``current_ms`` stays within ``max_regression_pct`` of ``baseline_ms``."""
    if baseline_ms <= 0:
        return RegressionCheckResult(
            passed=True,
            current_ms=current_ms,
            baseline_ms=baseline_ms,
            regression_pct=0.0,
            max_regression_pct=max_regression_pct,
        )
    pct = ((current_ms - baseline_ms) / baseline_ms) * 100.0
    return RegressionCheckResult(
        passed=pct <= max_regression_pct,
        current_ms=current_ms,
        baseline_ms=baseline_ms,
        regression_pct=round(pct, 2),
        max_regression_pct=max_regression_pct,
    )
