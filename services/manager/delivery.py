"""Single-host delivery worker for VISION's tracker application profile."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import html
import json
import os
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Literal
from urllib.request import urlopen

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.config.settings import get_settings
from core.contracts import LLMMessage
from core.llm.providers.ollama import QWEN3_CODER_MODEL, OllamaProvider
from infrastructure.auth.jwt_auth import decode_token
from services.manager.graphs import lifecycle as manager


class FieldSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    label: str = Field(min_length=1, max_length=50)
    kind: Literal["text", "number", "date", "email"]


class Blueprint(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=80)
    item: str = Field(min_length=1, max_length=60)
    fields: list[FieldSpec] = Field(default_factory=list, max_length=5)
    categories: list[str] = Field(min_length=2, max_length=6)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def save(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as out:
        json.dump(value, out, indent=2)
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, path)


def read(path):
    return json.loads(path.read_text()) if path.exists() else {}


async def design(brief, provider):
    model = provider.default_model
    health = await provider.health_check()
    if not health["healthy"]:
        raise RuntimeError("Ollama unavailable")
    if not health["model_available"]:
        aliases = ["qwen3-coder:30b", "qwen3-coder:30b-a3b-q4_K_M"]
        model = (
            next((m for m in aliases if m in health["available_models"]), None)
            if model == QWEN3_CODER_MODEL
            else None
        )
        if not model:
            raise RuntimeError("Requested Ollama model is not installed")
    prompt = (
        "Design a browser record management app for this brief. Return a title, item input hint "
        "and 2-6 distinct short category names. Add useful extra fields based on the brief, such as quantity for inventory or date for schedules. JSON only. Brief: "
        + brief
    )
    total = 0
    started = time.monotonic()
    for attempt in range(2):
        reply = await provider.complete(
            [LLMMessage(role="user", content=prompt)],
            model=model,
            format=Blueprint.model_json_schema(),
            max_tokens=256,
            temperature=0.1,
        )
        total += reply.total_tokens
        try:
            spec = Blueprint.model_validate_json(reply.content)
            if any(not 1 <= len(c) <= 48 for c in spec.categories) or len(
                set(spec.categories)
            ) != len(spec.categories):
                raise ValueError("invalid categories")
            return spec.model_dump(), dict(
                model=model,
                tokens=total,
                attempts=attempt + 1,
                inference_ms=round(1000 * (time.monotonic() - started)),
            )
        except (ValidationError, ValueError):
            prompt += "\nCorrect the previous invalid schema. Include exactly three different nonempty categories."
    raise ValueError("Model did not produce a valid tracker blueprint")


def render(state):
    spec = state["spec"]
    page = Path(__file__).with_name("templates").joinpath("tracker.html").read_text()
    values = {
        "TITLE": html.escape(spec["title"]),
        "ITEM": html.escape(spec["item"]),
        "OPTIONS": "".join(
            "<option>" + html.escape(c) + "</option>" for c in spec["categories"]
        ),
        "FIELDS": "".join(
            f'<label>{html.escape(field.label)} <input data-extra type="{field.kind}" maxlength="160" step="any"></label>'
            for field in (
                FieldSpec.model_validate(raw) for raw in spec.get("fields", [])
            )
        ),
        "ID": state["project_id"],
    }
    import re

    page = re.sub(r"__(TITLE|ITEM|OPTIONS|ID|FIELDS)__", lambda m: values[m[1]], page)
    return {
        "index.html": page,
        "spec.json": json.dumps(spec, indent=2),
        "README.md": "# Generated tracker\n\nRun python -m unittest and python -m http.server 8080 --bind 127.0.0.1. Data stays in browser storage.\n",
        "test_tracker.py": """import unittest, html, json
from pathlib import Path

class TestPage(unittest.TestCase):
    def test_render(self):
        spec = json.loads(Path('spec.json').read_text())
        page = Path('index.html').read_text()
        self.assertIn('<title>'+html.escape(spec['title'])+'</title>', page)
        for category in spec['categories']:
            self.assertIn('<option>'+html.escape(category)+'</option>', page)
        self.assertEqual(page.count('<script>'), 1)
""",
    }


def build(root, files):
    release = root / digest(files)
    if not release.exists():
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            for name, body in files.items():
                (repo / name).write_text(body)

            def run(*args):
                subprocess.run(
                    args, cwd=repo, check=True, timeout=30, stdout=subprocess.PIPE
                )

            run(sys.executable, "-I", "-B", "-m", "unittest", "discover")
            run("git", "init", "-q", "-b", "main")
            run("git", "add", ".")
            run(
                "git",
                "-c",
                "user.name=VISION",
                "-c",
                "user.email=vision@localhost",
                "commit",
                "-qm",
                "Generate verified tracker",
            )
            repo.rename(release)
    verify(root, release.name)
    return release.name


def verify(root, revision):
    repo = root / revision
    files = {p.name: p.read_text() for p in repo.iterdir() if p.name != ".git"}
    if digest(files) != revision:
        raise ValueError("Release changed after validation")
    return files["index.html"].encode()


class Handler(BaseHTTPRequestHandler):
    def __init__(self, root, *args):
        self.root = root
        super().__init__(*args)

    def do_GET(self):
        try:
            rev = read(self.root / "stage.json")["active"]
            page = verify(self.root, rev)
        except (KeyError, OSError, ValueError):
            return self.send_error(503)
        if self.path not in ("/", "/index.html"):
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)


@contextmanager
def staging(root, port=0):
    with ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, root)) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield "http://127.0.0.1:%d/" % server.server_port
        finally:
            server.shutdown()
            worker.join()


def probe(root, revision):
    with staging(root) as url, urlopen(url, timeout=5) as response:
        if response.read() != verify(root, revision):
            raise RuntimeError("Stage content mismatch")


def authorize(token, roles):
    user = decode_token(token)
    if user.type != "access" or user.role not in roles:
        raise PermissionError("Access token with a permitted role required")
    return user.sub


async def deliver(
    root, action, token, *, brief="", approval="", provider=None, check=probe
):
    import fcntl

    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (root / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path, stage = root / "run.json", root / "stage.json"
        state = read(path)
        admin = {"owner", "admin"}
        actor = authorize(
            token, admin | ({"developer"} if action == "start" else set())
        )
        started = time.monotonic()

        async def node(callback):
            result = await callback(state)
            state.update(result)
            state["events"].append(
                {"node": callback.__name__, "at": time.time(), "actor": actor}
            )

        def checkpoint(phase):
            state["phase"] = phase
            state["elapsed_ms"] += round(1000 * (time.monotonic() - started))
            save(path, state)
            return state

        async def gate(name, callback, artifact):
            await node(callback)
            state["approval"] = digest([state["run_id"], name, artifact])
            return checkpoint(name)

        if action == "start":
            if state and state["phase"] not in {
                "completed",
                "rejected",
                "rolled_back",
                "failed",
            }:
                raise RuntimeError("Finish the active delivery first")
            if not 1 <= len(brief.strip()) <= 4000:
                raise ValueError("Provide a brief of 1–4000 characters")
            if state:
                save(root / (state["run_id"] + ".json"), state)
            state = dict(
                project_id=digest(brief),
                run_id=os.urandom(16).hex(),
                owner_id=actor,
                brief=brief,
                events=[],
                elapsed_ms=0,
                failed_tasks=[],
            )
            await node(manager.project_intake_node)
            await node(manager.requirements_phase_node)
            return await gate(
                "requirements", manager.requirements_approval_gate_node, brief
            )
        if not state:
            raise RuntimeError("No delivery to resume")
        phase = state["phase"]
        if action == "rollback":
            active = read(stage)
            if phase != "completed" or not active.get("previous"):
                raise RuntimeError("No prior release")
            target = active["previous"]
            verify(root, target)
            save(stage, {"active": target})
            try:
                check(root, target)
            except Exception:
                save(stage, active)
                raise
            state["events"].append(
                {"node": "rollback", "actor": actor, "at": time.time()}
            )
            return checkpoint("rolled_back")
        if action in {"approve", "reject"}:
            if (
                actor == state["owner_id"]
                or not approval
                or approval != state.get("approval")
            ):
                raise PermissionError(
                    "Independent approval of the current digest required"
                )
            artifact_key = {
                "requirements": "brief",
                "architecture": "spec",
                "deployment": "revision",
            }[phase]
            if digest([state["run_id"], phase, state[artifact_key]]) != approval:
                raise PermissionError("Reviewed artifact changed")
            routes = {
                "requirements": manager.route_requirements_approval,
                "architecture": manager.route_architecture_approval,
                "deployment": manager.route_deployment_approval,
            }
            state["approval_status"] = "approved" if action == "approve" else "rejected"
            state["events"].append(
                {"node": action, "actor": actor, "digest": approval, "at": time.time()}
            )
            state.pop("approval")
            state["awaiting_approval"] = False
            if routes[phase](state) != "approved":
                return checkpoint("rejected")
            phase = {
                "requirements": "designing",
                "architecture": "building",
                "deployment": "promoting",
            }[phase]
            if phase == "promoting":
                state["before"] = read(stage)
            checkpoint(phase)
            started = time.monotonic()
        elif action != "resume":
            raise ValueError("Invalid action")
        if phase == "designing":
            await node(manager.architecture_phase_node)
            if provider is None and os.getenv("VISION_DESIGN_NATS"):
                from services.manager.design_worker import remote_design

                result = await remote_design(state["brief"])
            elif provider is None:
                settings = get_settings()
                client = OllamaProvider(settings.ollama_base_url, settings.ollama_model)
                try:
                    result = await design(state["brief"], client)
                finally:
                    await client.aclose()
            else:
                result = await design(state["brief"], provider)
            state["spec"], state["metrics"] = result
            return await gate(
                "architecture", manager.architecture_approval_gate_node, state["spec"]
            )
        if phase == "building":
            await node(manager.project_structure_node)
            await node(manager.implementation_phase_node)
            files = render(state)
            await node(manager.validation_phase_node)
            state["revision"] = build(root, files)
            if manager.route_validation(state) != "all_passed":
                raise RuntimeError("Validation failed")
            await node(manager.deployment_phase_node)
            return await gate(
                "deployment", manager.deployment_approval_gate_node, state["revision"]
            )
        if phase == "promoting":
            await node(manager.execute_deployment_phase_node)
            rev = state["revision"]
            try:
                verify(root, rev)
                save(stage, {"active": rev, "previous": state["before"].get("active")})
                await node(manager.monitoring_phase_node)
                check(root, rev)
            except Exception:
                save(stage, state["before"])
                state["phase_status"] = "failed"
                checkpoint("failed")
                raise
            await node(manager.project_complete_node)
            return checkpoint("completed")
        return state


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument(
        "action", choices=["start", "approve", "reject", "resume", "rollback", "serve"]
    )
    parser.add_argument("--brief", default="")
    parser.add_argument("--digest", default="")
    parser.add_argument("--port", type=int, default=8099)
    args = parser.parse_args()
    if args.action == "serve":
        with staging(args.root, args.port) as address:
            print(address, flush=True)
            asyncio.run(asyncio.Event().wait())
    else:
        result = asyncio.run(
            deliver(
                args.root,
                args.action,
                os.environ["VISION_ACCESS_TOKEN"],
                brief=args.brief,
                approval=args.digest,
            )
        )
        print(json.dumps(result, indent=2))
