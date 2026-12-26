"""End-to-end proof for a disposable runner. Never uses production identities."""

import asyncio
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path
from time import perf_counter


async def exercise(root):
    from playwright.async_api import async_playwright

    from infrastructure.auth.jwt_auth import create_access_token
    from services.manager.delivery import deliver, staging

    author = create_access_token("ci-author", "developer")
    reviewer = create_access_token("ci-reviewer", "admin")
    state = await deliver(
        root,
        "start",
        author,
        brief="Build a bug tracker with UI, API and database categories",
    )
    gates = ["requirements", "architecture", "deployment"]
    worker = None
    if os.getenv("VISION_DESIGN_NATS"):
        from nats.errors import NoRespondersError

        try:
            await deliver(root, "approve", reviewer, approval=state["approval"])
        except NoRespondersError:
            assert json.loads((root / "run.json").read_text())["phase"] == "designing"
        else:
            raise RuntimeError("Expected offline worker in isolated proof broker")
        worker = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "services.manager.design_worker",
            stdout=asyncio.subprocess.PIPE,
            env={
                key: value
                for key, value in os.environ.items()
                if key
                in {
                    "VISION_DESIGN_NATS",
                    "OLLAMA_MODEL",
                    "OLLAMA_BASE_URL",
                    "PATH",
                    "PYTHONPATH",
                    "HOME",
                }
            },
        )
        try:
            assert b"Worker ready" in await asyncio.wait_for(
                worker.stdout.readline(), 30
            )
            state = await deliver(root, "resume", reviewer)
            print("Recovered approved design after worker outage")
        finally:
            if worker.returncode is None:
                worker.terminate()
            await worker.wait()
        gates.pop(0)
    for gate in gates:
        assert state["phase"] == gate
        state = await deliver(root, "approve", reviewer, approval=state["approval"])
    assert state["phase"] == "completed" and state["metrics"]["tokens"] > 0
    repo = root / state["revision"]
    subprocess.run(["git", "-C", str(repo), "fsck"], check=True)
    with staging(root) as url:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(channel="chrome")
            page = await browser.new_page()
            start = perf_counter()
            await page.goto(url)
            await page.get_by_label("New item", exact=True).first.fill("Fix navigation")
            await page.get_by_text("Add", exact=True).click()
            await page.reload()
            await page.get_by_text("Fix navigation", exact=False).first.wait_for()
            await page.get_by_role("searchbox").fill("nonexistent-xyz")
            assert await page.locator("li").count() == 0
            await page.get_by_role("searchbox").fill("")
            await page.get_by_role("checkbox").check()
            await page.get_by_text("0 open", exact=True).wait_for()
            await page.get_by_text("Remove", exact=True).click()
            assert await page.locator("li").count() == 0
            state["metrics"]["browser_ms"] = round((perf_counter() - start) * 1000)
            await browser.close()
    print(json.dumps(state["metrics"]))
    (root / "proof.json").write_text(json.dumps(state, indent=2))


if __name__ == "__main__":
    os.environ["JWT_SECRET"] = secrets.token_hex(32)
    os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
    root = Path(sys.argv[1])
    root.mkdir(mode=0o700)
    asyncio.run(exercise(root))
