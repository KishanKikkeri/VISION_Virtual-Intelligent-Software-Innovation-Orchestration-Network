# VISION Plugin Developer Guide (M6.7)

## Quick Start

1. Scaffold a new plugin using `services.integration.plugin_sdk.scaffold.scaffold_plugin(...)` or copy an example from `plugins/examples/hello_plugin/`.
2. Define `manifest.json` with `id`, `name`, `version`, `entrypoint`, `permissions`, and `hooks`.
3. Implement hook handlers (`on_load`, `on_workflow_start`, etc.) accepting `(ctx, **kwargs)`.
4. Validate your packaged `.zip` with `validate_plugin_zip(...)` before publishing.

## Sandboxing & Permissions

- Plugins run in `NONE` (in-process) or `PROCESS` (subprocess JSON IPC) mode via `dispatch_hook_sandboxed(...)`.
- For OS/container isolation, use `ContainerSandboxRunner` (`services/integration/plugin_sdk/sandbox/sandbox_container.py`).
- Request only the minimal permissions required; undeclared capability access raises `SandboxPermissionError`.

