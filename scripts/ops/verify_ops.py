"""
scripts/ops/verify_ops.py
=========================
M6.9 — Operational Automation Checks:
  - SQLite / DB backup-and-restore round-trip verification
  - Alembic single-head migration graph verification
  - Helm / Docker Compose / Kubernetes manifest presence checks
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List

from alembic.config import Config
from alembic.script import ScriptDirectory


def verify_backup_restore(repo_root: Path | None = None) -> bool:
    """Create a SQLite DB, back it up via sqlite3.backup, and verify restored data."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        src_db = tmp_path / "source.db"
        bak_db = tmp_path / "backup.db"
        restored_db = tmp_path / "restored.db"

        conn = sqlite3.connect(src_db)
        conn.execute("CREATE TABLE ops_probe (id INTEGER PRIMARY KEY, val TEXT)")
        conn.execute("INSERT INTO ops_probe (id, val) VALUES (1, 'verified')")
        conn.commit()

        bak_conn = sqlite3.connect(bak_db)
        conn.backup(bak_conn)
        bak_conn.close()
        conn.close()

        shutil.copy2(bak_db, restored_db)
        r_conn = sqlite3.connect(restored_db)
        row = r_conn.execute("SELECT val FROM ops_probe WHERE id = 1").fetchone()
        r_conn.close()
        return row == ("verified",)


def verify_alembic_graph(repo_root: Path) -> List[str]:
    """Return Alembic head revisions; a healthy graph has exactly 1 head."""
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    return list(script.get_heads())


def verify_alembic_upgrade(repo_root: Path) -> str:
    """Run ``alembic upgrade head`` against a fresh temporary SQLite database.

    Returns the applied revision ID recorded in ``alembic_version``.
    """
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "fresh_alembic.db"
        env = os.environ.copy()
        env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path.as_posix()}"
        env.setdefault("JWT_SECRET", "ops-verify-alembic-secret-32-chars")
        proc = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=str(repo_root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if proc.returncode != 0:
            raise RuntimeError(f"alembic upgrade head failed:\n{proc.stdout}\n{proc.stderr}")

        conn = sqlite3.connect(db_path)
        row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        conn.close()
        if not row:
            raise RuntimeError("alembic_version table is empty after upgrade head")
        return str(row[0])


def verify_deployment_manifests(repo_root: Path) -> Dict[str, bool]:
    """Check presence of core Docker Compose, Kubernetes, and Helm manifests."""
    required = {
        "docker_compose": repo_root / "docker/docker-compose.yml",
        "helm_chart": repo_root / "deploy/helm/aasc/Chart.yaml",
        "helm_values": repo_root / "deploy/helm/aasc/values.yaml",
        "k8s_deployment": repo_root / "deploy/k8s/deployment.yaml",
        "k8s_service": repo_root / "deploy/k8s/service.yaml",
        "ops_runbook": repo_root / "docs/operations/operations_runbook.md",
    }
    return {name: path.exists() and path.stat().st_size > 0 for name, path in required.items()}

