"""
tests/foundation/test_m6_4_to_m6_9.py
======================================
Tests for M6.4–M6.9:
  - M6.4: Workflow execution monitor & node highlighting
  - M6.5: Cost/token/latency attribution & budget utilization
  - M6.6: Standard chaos recovery drills & concurrent checkpoint resume
  - M6.7: Plugin scaffolding & strict zip validation
  - M6.8: Concurrency benchmarking & regression thresholds
  - M6.9: Backup/restore, Alembic graph, and deployment manifest verification
"""
from __future__ import annotations

import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.ops.verify_ops import (
    verify_alembic_graph,
    verify_alembic_upgrade,
    verify_backup_restore,
    verify_deployment_manifests,
)
from services.integration.benchmarking.benchmark_runner import (
    check_regression,
    run_concurrency_benchmark,
)
from services.integration.chaos.drills import (
    run_concurrent_checkpoint_resume_drill,
    run_standard_drills,
)
from services.integration.dashboard.cost_accounting import compute_cost_attribution
from services.integration.plugin_sdk.scaffold import scaffold_plugin, validate_plugin_zip
from services.integration.replay.replay_engine import build_trace_from_audit_trail
from services.integration.workflow_designer.execution_monitor import build_execution_overlay

REPO_ROOT = Path(__file__).resolve().parents[2]


class TestM64ExecutionMonitor:
    def test_build_execution_overlay_highlights_nodes(self):
        events = [
            SimpleNamespace(event_type="plan", recorded_at="2026-01-01T00:00:00Z", payload={"current_node": "plan", "step": 1}),
            SimpleNamespace(event_type="code", recorded_at="2026-01-01T00:01:00Z", payload={"current_node": "code", "step": 2}),
        ]
        trace = build_trace_from_audit_trail("proj-1", events)
        overlay = build_execution_overlay("engineering", trace, all_nodes=["plan", "code", "test"])

        assert overlay.active_node == "code"
        assert overlay.visited_nodes == ["plan", "code"]
        status_map = {h.node_id: h.status for h in overlay.highlights}
        assert status_map == {"plan": "completed", "code": "active", "test": "pending"}


class TestM65CostAccounting:
    def test_compute_cost_attribution_and_budget(self):
        entries = [
            {"project_id": "p1", "agent_id": "arch", "model": "claude-sonnet-4-6", "input_tokens": 100, "output_tokens": 50, "cost_usd": 0.4, "latency_ms": 120.0},
            {"project_id": "p1", "agent_id": "qa", "model": "claude-haiku-4-5", "total_tokens": 200, "cost_usd": 0.6, "latency_ms": 80.0},
            {"project_id": "other", "agent_id": "qa", "model": "claude-haiku-4-5", "total_tokens": 999, "cost_usd": 9.9, "latency_ms": 50.0},
        ]
        report = compute_cost_attribution("p1", entries, budget_limit_usd=1.0)
        assert report.total_tokens == 350
        assert report.total_cost_usd == 1.0
        assert report.budget_utilization_pct == 100.0
        assert report.budget_exceeded is True
        assert len(report.by_agent) == 2
        assert len(report.by_model) == 2


class TestM66ChaosDrills:
    async def test_run_standard_drills_and_concurrent_resume(self):
        run = await run_standard_drills()
        assert run.name == "m6_standard_drills"
        assert len(run.scenarios) == 3
        assert all(s.success for s in run.scenarios)

        async def _resume():
            return {"resumed": True}

        results = await run_concurrent_checkpoint_resume_drill(_resume, concurrency=3)
        assert len(results) == 3
        assert all(r.success for r in results)


class TestM67PluginScaffoldAndValidation:
    def test_scaffold_and_zip_validation(self, tmp_path: Path):
        pdir = scaffold_plugin(tmp_path, "sample_plugin", permissions=["read_artifacts"])
        assert (pdir / "manifest.json").exists()
        assert (pdir / "plugin.py").exists()

        good_zip = tmp_path / "good.zip"
        with zipfile.ZipFile(good_zip, "w") as zf:
            for f in pdir.iterdir():
                zf.write(f, arcname=f.name)
        assert validate_plugin_zip(good_zip) == []

        bad_zip = tmp_path / "bad.zip"
        with zipfile.ZipFile(bad_zip, "w") as zf:
            zf.writestr("../../evil.txt", "oops")
        errs = validate_plugin_zip(bad_zip)
        assert any("Unsafe archive member path" in e for e in errs)
        assert any("missing manifest.json" in e for e in errs)


class TestM68ConcurrencyBenchmark:
    async def test_concurrency_benchmark_and_regression_check(self):
        async def _noop():
            return 1

        res = await run_concurrency_benchmark("noop", _noop, concurrency=3, iterations_per_worker=4)
        assert res.total_calls == 12
        assert res.p95_ms >= res.p50_ms
        assert res.throughput_ops_per_sec > 0

        ok = check_regression(current_ms=11.0, baseline_ms=10.0, max_regression_pct=20.0)
        assert ok.passed is True
        fail = check_regression(current_ms=15.0, baseline_ms=10.0, max_regression_pct=20.0)
        assert fail.passed is False


class TestM69OperationalAutomation:
    def test_backup_restore_alembic_and_manifests(self):
        assert verify_backup_restore() is True
        heads = verify_alembic_graph(REPO_ROOT)
        assert heads == ["0015_m5_2_auth_sessions_and_sharing"]
        applied = verify_alembic_upgrade(REPO_ROOT)
        assert applied == "0015_m5_2_auth_sessions_and_sharing"
        manifests = verify_deployment_manifests(REPO_ROOT)
        assert all(manifests.values()), f"Missing manifests: {manifests}"
