"""
services/integration/benchmarking/benchmark_runner.py
===================================================
Timing helpers (`atime_call`, `time_call`) used by chaos scenario runs and
benchmark runners.
"""
from __future__ import annotations

import time
from typing import Any, Awaitable, Callable, Tuple, TypeVar

T = TypeVar("T")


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

