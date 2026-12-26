"""Validate the official quantized Ollama model with a CPU memory-mapped server."""

import asyncio
import json
import os
import secrets
import sys
import time
from pathlib import Path

import httpx

from core.contracts import FinishReason, LLMProvider, LLMResponse
from infrastructure.auth.jwt_auth import create_access_token
from services.manager.delivery import deliver


class MappedQwen:
    default_model = "qwen3-coder:30b"

    async def health_check(self):
        async with httpx.AsyncClient(trust_env=False) as client:
            resp = await client.get("http://127.0.0.1:8090/v1/models")
            resp.raise_for_status()
            return {
                "healthy": True,
                "model_available": any(
                    m["id"] == self.default_model for m in resp.json()["data"]
                ),
                "available_models": [],
            }

    async def complete(self, messages, *, model, format, max_tokens, temperature):
        started = time.monotonic()
        async with httpx.AsyncClient(timeout=720, trust_env=False) as client:
            res = await client.post(
                "http://127.0.0.1:8090/v1/chat/completions",
                json={
                    "model": model,
                    "messages": [m.to_dict() for m in messages],
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                    "response_format": {
                        "type": "json_schema",
                        "json_schema": {"name": "application", "schema": format},
                    },
                },
            )
        res.raise_for_status()
        raw = res.json()
        usage = raw["usage"]
        choice = raw["choices"][0]
        return LLMResponse(
            content=choice["message"]["content"],
            model=model,
            provider=LLMProvider.OPENAI,
            finish_reason=FinishReason(choice["finish_reason"]),
            latency_ms=round(1000 * (time.monotonic() - started)),
            cost_usd=0,
            input_tokens=usage["prompt_tokens"],
            output_tokens=usage["completion_tokens"],
            total_tokens=usage["total_tokens"],
        )


async def exercise(root):
    os.environ["JWT_SECRET"] = secrets.token_hex(32)
    os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///:memory:"
    author = create_access_token("proof", "developer")
    reviewer = create_access_token("ops", "admin")
    state = await deliver(
        root,
        "start",
        author,
        brief="Build an inventory app for a workshop with numeric Quantity and a Restock date. Use Tools and Supplies as categories.",
    )
    for gate in ("requirements", "architecture", "deployment"):
        assert state["phase"] == gate
        state = await deliver(
            root, "approve", reviewer, approval=state["approval"], provider=MappedQwen()
        )
    assert state["phase"] == "completed" and state["metrics"]["tokens"] > 0
    print(
        json.dumps({"engine": "llama.cpp", **state["metrics"], "spec": state["spec"]})
    )


if __name__ == "__main__":
    asyncio.run(exercise(Path(sys.argv[1])))
