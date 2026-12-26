"""Private NATS design workers. Only bounded text briefs cross the queue."""

import asyncio
import json
import os

import nats
from pydantic import BaseModel, ConfigDict, Field

from core.llm.providers.ollama import OllamaProvider
from services.manager.delivery import Blueprint, design, digest

SUBJECT = "vision.delivery.design.v1"


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")
    brief: str = Field(min_length=1, max_length=4000)


class Response(BaseModel):
    request_id: str
    spec: Blueprint
    model: str
    tokens: int = Field(ge=0)
    attempts: int = Field(ge=1, le=2)
    inference_ms: int = Field(ge=0)


async def connect():
    return await nats.connect(
        os.environ["VISION_DESIGN_NATS"], connect_timeout=5, max_reconnect_attempts=3
    )


async def remote_design(brief):
    client = await connect()
    try:
        request = Request(brief=brief)
        reply = await client.request(
            SUBJECT, request.model_dump_json().encode(), timeout=650
        )
        result = Response.model_validate_json(reply.data)
        if result.request_id != digest(brief):
            raise RuntimeError("Mismatched design response")
        return result.spec.model_dump(), result.model_dump(
            exclude={"spec", "request_id"}
        )
    finally:
        await client.close()


async def serve():
    client = await connect()
    provider = OllamaProvider(
        os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434"),
        os.environ["OLLAMA_MODEL"],
    )

    async def handle(message):
        try:
            request = Request.model_validate_json(message.data)
            spec, metrics = await design(request.brief, provider)
            data = Response(
                request_id=digest(request.brief), spec=spec, **metrics
            ).model_dump_json()
        except Exception as exc:
            print("Design failed", type(exc).__name__, flush=True)
            data = json.dumps({"error": "Design unavailable"})
        await message.respond(data.encode())

    try:
        await client.subscribe(
            SUBJECT, queue="designers", cb=handle, pending_msgs_limit=8
        )
        await client.flush()
        print("Worker ready", flush=True)
        await asyncio.Event().wait()
    finally:
        await client.close()
        await provider.aclose()


if __name__ == "__main__":
    asyncio.run(serve())
