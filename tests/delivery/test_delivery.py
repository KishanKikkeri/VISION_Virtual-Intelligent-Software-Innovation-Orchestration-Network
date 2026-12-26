import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch
from urllib.request import urlopen

import pytest

from core.config.settings import get_settings
from infrastructure.auth.jwt_auth import create_access_token, create_refresh_token
from services.manager.delivery import deliver, read, staging


class Provider:
    default_model = "fixture"

    async def health_check(self):
        return {"healthy": True, "model_available": True}

    async def complete(self, *args, **kwargs):
        return SimpleNamespace(
            content=json.dumps(
                dict(title="Bugs <script>", item="Issue", categories=["UI", "API"])
            ),
            total_tokens=21,
        )


@pytest.fixture
def run(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite:///test.db")
    monkeypatch.setenv("JWT_SECRET", "random-test-secret" * 3)
    get_settings.cache_clear()

    def step(action="approve", role="admin", user="ops", **kw):
        if action == "start":
            role, user = "developer", "author"
        kw.setdefault("approval", read(tmp_path / "run.json").get("approval"))
        return asyncio.run(
            deliver(
                tmp_path,
                action,
                create_access_token(user, role),
                provider=Provider(),
                **kw,
            )
        )

    yield step
    get_settings.cache_clear()


def deploy(run, brief="Bugs"):
    assert run("start", brief=brief)["phase"] == "requirements"
    assert run()["phase"] == "architecture"
    assert run()["phase"] == "deployment"
    return run()["revision"]


def test_gate(run, tmp_path):
    run("start", brief="Issues")
    for bad in [dict(role="observer"), dict(user="author"), dict(approval="old")]:
        with pytest.raises(PermissionError):
            run(**bad)
    with pytest.raises(PermissionError):
        asyncio.run(deliver(tmp_path, "resume", create_refresh_token("ops", "admin")))
    assert run("reject")["phase"] == "rejected"
    assert run("resume")["phase"] == "rejected"
    assert not (tmp_path / "stage.json").exists()


def test_rollback(run, tmp_path):
    first = deploy(run)
    second = deploy(run, "Issues")
    assert first != second
    run("rollback")
    assert read(tmp_path / "stage.json")["active"] == first
    with staging(tmp_path) as url:
        assert b"Bugs &lt;script&gt;" in urlopen(url).read()


def test_failed_probe(run, tmp_path):
    first = deploy(run)
    run("start", brief="Second")
    run()
    run()
    with pytest.raises(RuntimeError):
        run(check=lambda *_: (_ for _ in ()).throw(RuntimeError("failed")))
    assert read(tmp_path / "stage.json")["active"] == first
    assert run("resume")["phase"] == "failed"


def test_interruption_and_tamper(run, tmp_path):
    run("start", brief="Bugs")
    run()
    with patch("services.manager.delivery.build", side_effect=KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            run()
    state = run("resume")
    assert state["phase"] == "deployment"
    (tmp_path / state["revision"] / "index.html").write_text("changed")
    with pytest.raises(ValueError):
        run()
    assert not read(tmp_path / "stage.json").get("active")


def test_restart_during_publish(run, tmp_path):
    run("start", brief="Bugs")
    run()
    run()
    with pytest.raises(KeyboardInterrupt):
        run(check=lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    assert run("resume")["phase"] == "completed"
    assert not read(tmp_path / "stage.json")["previous"]


def test_altered_blueprint_cannot_be_approved(run, tmp_path):
    run("start", brief="Review")
    state = run()
    state["spec"]["item"] = "Changed"
    (tmp_path / "run.json").write_text(json.dumps(state))
    with pytest.raises(PermissionError):
        run()


def test_dynamic_fields():
    from services.manager.delivery import Blueprint, render

    spec = Blueprint(
        title="Inventory",
        item="Part",
        categories=["Tools", "Cables"],
        fields=[
            {"kind": "number", "label": "Quantity <kg>"},
            {"kind": "date", "label": "Restock"},
        ],
    )
    page = render(dict(spec=spec.model_dump(), project_id="abc"))["index.html"]
    assert 'data-extra type="number"' in page and "Quantity &lt;kg&gt;" in page
    assert 'data-extra type="date"' in page and "__FIELDS__" not in page
    with pytest.raises(ValueError):
        Blueprint.model_validate(
            {**spec.model_dump(), "fields": [{"kind": "script", "label": "Untrusted"}]}
        )
