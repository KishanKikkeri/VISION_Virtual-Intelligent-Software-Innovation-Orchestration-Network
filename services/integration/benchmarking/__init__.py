"""
services/integration/benchmarking/
==================================
Lightweight timing helpers shared by benchmarks and chaos scenario execution.
"""
from services.integration.benchmarking.benchmark_runner import atime_call, time_call

__all__ = ["atime_call", "time_call"]

