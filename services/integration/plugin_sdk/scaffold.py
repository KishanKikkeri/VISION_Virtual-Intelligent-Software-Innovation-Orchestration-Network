"""
services/integration/plugin_sdk/scaffold.py
===========================================
M6.7 — Plugin Scaffolding & Strict Bundle Validation.
"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path, PurePosixPath
from typing import List, Optional


def scaffold_plugin(
    target_dir: Path,
    plugin_id: str,
    name: Optional[str] = None,
    version: str = "0.1.0",
    permissions: Optional[List[str]] = None,
) -> Path:
    """Create a runnable plugin skeleton under ``target_dir / plugin_id``."""
    plugin_dir = Path(target_dir) / plugin_id
    plugin_dir.mkdir(parents=True, exist_ok=True)

    manifest = {
        "id": plugin_id,
        "name": name or plugin_id.replace("_", " ").title(),
        "version": version,
        "entrypoint": "plugin:register",
        "permissions": permissions or [],
        "hooks": ["on_load"],
    }
    (plugin_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (plugin_dir / "plugin.py").write_text(
        '"""Generated plugin entrypoint."""\n\n\n'
        "def on_load(ctx, **kwargs):\n"
        f'    return {{"plugin_id": "{plugin_id}", "status": "loaded"}}\n',
        encoding="utf-8",
    )
    (plugin_dir / "README.md").write_text(
        f"# {manifest['name']}\n\nGenerated with VISION Plugin SDK scaffolder.\n",
        encoding="utf-8",
    )
    return plugin_dir


def validate_plugin_zip(zip_path: Path) -> List[str]:
    """Validate a plugin zip archive for path traversal and manifest presence.

    Returns a list of validation errors (empty list = valid).
    """
    errors: List[str] = []
    if not zip_path.exists():
        return [f"Archive does not exist: {zip_path}"]

    has_manifest = False
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            norm = PurePosixPath(info.filename.replace("\\", "/"))
            if norm.is_absolute() or ".." in norm.parts:
                errors.append(f"Unsafe archive member path: {info.filename}")
            if norm.name == "manifest.json":
                has_manifest = True
                try:
                    data = json.loads(zf.read(info).decode("utf-8"))
                    if not isinstance(data, dict) or not data.get("id"):
                        errors.append("manifest.json must be a JSON object with 'id'")
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"Invalid manifest.json: {exc}")

    if not has_manifest:
        errors.append("Archive is missing manifest.json")
    return errors

