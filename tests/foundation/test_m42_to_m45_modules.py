"""
tests/foundation/test_m42_to_m45_modules.py
=========================================
Verification tests for M4.1–M4.5 integration modules:
  - M4.2: services/integration/versioning (VersionRegistry, check_compatibility)
  - M4.3: services/integration/dashboard (DashboardCache, dashboard_service)
  - M4.4: services/integration/replay (state_diff, replay_engine)
  - M4.5: services/integration/chaos & benchmarking (atime_call, run_scenario)
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from services.integration.benchmarking import atime_call, time_call
from services.integration.chaos.chaos_models import FaultSpec, FaultType
from services.integration.chaos.scenario_runner import run_scenario
from services.integration.dashboard.dashboard_cache import DashboardCache
from services.integration.dashboard import dashboard_service
from services.integration.replay.replay_engine import (
    build_trace_from_audit_trail,
)
from services.integration.replay.state_diff import diff_states
from services.integration.versioning.compatibility_checker import check_compatibility
from services.integration.versioning.version_registry import VersionRegistry


# ── M4.2 Versioning ──────────────────────────────────────────────────────────

class TestM42Versioning:
    def test_register_and_deduplicate_identical_signature(self):
        reg = VersionRegistry()
        r1 = reg.register("qa", nodes=["start", "run", "end"])
        r2 = reg.register("qa", nodes=["start", "run", "end"])
        assert r1.version == r2.version
        assert len(reg.list_versions("qa")) == 1

    def test_non_breaking_addition_vs_breaking_removal(self):
        reg = VersionRegistry()
        v1 = reg.register("qa", nodes=["a", "b"])
        v2 = reg.register("qa", nodes=["a", "b", "c"])
        assert v2.is_breaking_from_previous is False

        v3 = reg.register("qa", nodes=["a", "c"])
        assert v3.is_breaking_from_previous is True
        diff = reg.diff_versions("qa", v2.version, v3.version)
        assert diff is not None
        assert diff.removed_nodes == ["b"]
        assert diff.is_breaking is True

    def test_compatibility_checker(self):
        reg = VersionRegistry()
        v1 = reg.register("engineering", nodes=["plan", "code", "test"])
        v2 = reg.register("engineering", nodes=["plan", "test"])

        missing = check_compatibility("engineering", "9.9", v1.version, registry=reg)
        assert missing.compatible is False

        same = check_compatibility("engineering", v1.version, v1.version, registry=reg)
        assert same.compatible is True

        preserved_ckpt = check_compatibility(
            "engineering", v1.version, v2.version, checkpoint_node="plan", registry=reg
        )
        assert preserved_ckpt.compatible is True

        lost_ckpt = check_compatibility(
            "engineering", v1.version, v2.version, checkpoint_node="code", registry=reg
        )
        assert lost_ckpt.compatible is False


# ── M4.3 Dashboard ───────────────────────────────────────────────────────────

class TestM43Dashboard:
    def test_dashboard_cache_set_get_invalidate(self):
        cache = DashboardCache()
        cache.set("k1", {"ok": True}, ttl_seconds=60.0)
        assert cache.get("k1") == {"ok": True}
        cache.invalidate("k1")
        assert cache.get("k1") is None

    async def test_fetch_workflow_reports_returns_all_10(self):
        reports = await dashboard_service._fetch_workflow_reports()
        assert reports is not None
        assert len(reports) == 10


# ── M4.4 Replay ──────────────────────────────────────────────────────────────

class TestM44Replay:
    def test_diff_states_nested_dict_and_identical(self):
        d_same = diff_states({"a": 1, "nested": {"x": 10}}, {"a": 1, "nested": {"x": 10}})
        assert d_same.identical is True

        d_diff = diff_states({"a": 1, "nested": {"x": 10}}, {"a": 1, "nested": {"x": 20}, "b": 2})
        assert d_diff.identical is False
        assert "nested.x" in d_diff.changed_paths
        assert "b" in d_diff.keys_added

    def test_build_trace_from_audit_trail(self):
        events = [
            SimpleNamespace(event_type="step_1", recorded_at="2026-01-01T00:00:00Z", payload={"phase": "init"}),
            SimpleNamespace(event_type="step_2", recorded_at="2026-01-01T00:01:00Z", payload={"phase": "done"}),
        ]
        trace = build_trace_from_audit_trail("proj-1", events)
        assert trace.subject_id == "proj-1"
        assert trace.step_count == 2
        assert trace.steps[0].diff_from_previous is None
        assert trace.steps[1].diff_from_previous is not None
        assert "phase" in trace.steps[1].diff_from_previous.changed_paths


# ── M4.5 Chaos & Benchmarking ────────────────────────────────────────────────

class TestM45ChaosAndBenchmarking:
    def test_time_call_sync(self):
        val, ms = time_call(lambda: 40 + 2)
        assert val == 42
        assert ms >= 0.0

    async def test_atime_call_async(self):
        async def _work():
            return "ok"

        val, ms = await atime_call(_work)
        assert val == "ok"
        assert ms >= 0.0

    async def test_run_scenario_clean_success(self):
        async def _wf():
            return {"status": "ok"}

        res = await run_scenario("clean_run", _wf)
        assert res.success is True
        assert res.benchmark["attempts"] == 1

    async def test_run_scenario_with_fault_and_retries(self):
        calls = 0

        async def _flaky_wf():
            nonlocal calls
            calls += 1
            if calls < 2:
                raise RuntimeError("transient")
            return "recovered"

        res = await run_scenario("retry_run", _flaky_wf, max_retries=2)
        assert res.success is True
        assert res.benchmark["attempts"] == 2

    async def test_run_scenario_with_injected_fault(self):
        async def _wf():
            return "ok"

        spec = FaultSpec(fault_type=FaultType.DATABASE_UNAVAILABLE, target="postgres", probability=1.0)
        res = await run_scenario("db_down", _wf, faults=[spec], max_retries=0)
        assert res.success is False
        assert len(res.faults) == 1
