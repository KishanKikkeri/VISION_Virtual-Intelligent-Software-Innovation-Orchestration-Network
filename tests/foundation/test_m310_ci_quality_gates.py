"""
tests/foundation/test_m310_ci_quality_gates.py
==============================================
M3.10 — CI/CD Quality Gates test suite.

Covers:
  - scripts/ci/validate_workflows.py (health + graph lint gate, flags, failure paths)
  - scripts/ci/generate_docs.py (Mermaid doc generation, --check drift detection, UTF-8)
  - services/integration/diagnostics/graph_linter.py baseline comparison
  - .github/workflows/ci.yml & workflow-validation.yml gate wiring
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from services.integration.diagnostics import graph_linter
from services.integration.validators import workflow_validator

REPO_ROOT = Path(__file__).resolve().parents[2]


class TestWorkflowValidationGate:
    """Tests for scripts/ci/validate_workflows.py."""

    def test_validate_workflows_passes(self):
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts/ci/validate_workflows.py")],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "WORKFLOW HEALTH VALIDATION" in proc.stdout
        assert "GRAPH LINT" in proc.stdout
        assert "RESULT: PASS" in proc.stdout

    def test_validate_workflows_health_only(self):
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts/ci/validate_workflows.py"), "--health-only"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "WORKFLOW HEALTH VALIDATION" in proc.stdout
        assert "GRAPH LINT" not in proc.stdout

    def test_validate_workflows_lint_only(self):
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts/ci/validate_workflows.py"), "--lint-only"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "GRAPH LINT" in proc.stdout
        assert "WORKFLOW HEALTH VALIDATION" not in proc.stdout

    def test_validate_workflows_fails_on_unhealthy_report(self):
        from scripts.ci import validate_workflows

        fake_report = workflow_validator.WorkflowReport(
            workflow="broken_wf",
            healthy=False,
            built=False,
            node_count=1,
            edge_count=0,
            graph_depth=0,
            errors=["END is unreachable"],
            warnings=[],
        )
        with (
            patch.object(sys, "argv", ["validate_workflows.py", "--health-only"]),
            patch.object(
                workflow_validator,
                "validate_all_workflows_detailed",
                return_value={"broken_wf": fake_report},
            ),
        ):
            rc = validate_workflows.main()
        assert rc == 1

    def test_validate_workflows_fails_on_new_lint_finding(self):
        from scripts.ci import validate_workflows

        finding = graph_linter.LintFinding(
            workflow="qa",
            rule_id="LINT-E999",
            severity="error",
            message="new unbaselined error",
            node="bad_node",
        )
        lr = graph_linter.LintReport(workflow="qa", findings=[finding])
        comparison = graph_linter.BaselineComparison(new_findings=[finding], known_findings=[])

        with (
            patch.object(sys, "argv", ["validate_workflows.py", "--lint-only"]),
            patch.object(graph_linter, "lint_all_workflows", return_value={"qa": lr}),
            patch.object(graph_linter, "split_against_baseline", return_value=comparison),
        ):
            rc = validate_workflows.main()
        assert rc == 1


class TestGraphLinterBaseline:
    """Tests for lint_baseline.json and baseline comparison."""

    def test_all_workflows_have_zero_new_findings(self):
        lint_reports = graph_linter.lint_all_workflows()
        assert len(lint_reports) == 10
        comparison = graph_linter.split_against_baseline(lint_reports)
        assert comparison.new_findings == []

    def test_baseline_file_exists_and_is_valid_json(self):
        baseline_path = REPO_ROOT / "services/integration/diagnostics/lint_baseline.json"
        assert baseline_path.exists()
        baseline = graph_linter.load_baseline()
        assert isinstance(baseline, (list, dict))


class TestDocsGenerationGate:
    """Tests for scripts/ci/generate_docs.py."""

    def test_generate_docs_check_passes_for_committed_docs(self):
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts/ci/generate_docs.py"), "--check"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "matches freshly generated docs" in proc.stdout

    def test_generate_docs_writes_utf8_files_to_temp_dir(self, tmp_path: Path):
        out_dir = tmp_path / "workflows"
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts/ci/generate_docs.py"), "--out", str(out_dir)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        md_files = list(out_dir.glob("*.md"))
        assert len(md_files) == 11
        for md in md_files:
            content = md.read_text(encoding="utf-8")
            assert len(content) > 0

    def test_generate_docs_check_detects_drift(self, tmp_path: Path):
        out_dir = tmp_path / "workflows"
        shutil.copytree(REPO_ROOT / "docs/workflows", out_dir)
        target = next(out_dir.glob("*.md"))
        target.write_text("# Drifted content\n", encoding="utf-8")

        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts/ci/generate_docs.py"), "--out", str(out_dir), "--check"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert proc.returncode == 1
        assert "FAIL:" in proc.stdout

    def test_generate_docs_check_fails_when_dir_missing(self, tmp_path: Path):
        missing_dir = tmp_path / "does_not_exist"
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts/ci/generate_docs.py"), "--out", str(missing_dir), "--check"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert proc.returncode == 1
        assert "does not exist" in proc.stdout


class TestCIWorkflowDefinitions:
    """Verify GitHub Actions workflow files wire the quality gates."""

    def test_ci_yml_exists_and_runs_pytest(self):
        ci_path = REPO_ROOT / ".github/workflows/ci.yml"
        assert ci_path.exists()
        content = ci_path.read_text(encoding="utf-8")
        assert "pytest tests/" in content
        assert "benchmarks/runner.py" in content
        assert "release_cli.py" in content

    def test_workflow_validation_yml_exists_and_wires_gates(self):
        wf_path = REPO_ROOT / ".github/workflows/workflow-validation.yml"
        assert wf_path.exists()
        content = wf_path.read_text(encoding="utf-8")
        assert "test_m310_workflows.py" in content
        assert "scripts/ci/validate_workflows.py" in content
        assert "scripts/ci/generate_docs.py --check" in content
