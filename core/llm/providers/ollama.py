"""Ollama local adapter (with Qwen3-Coder-30B-A3B default, health check, and tool calling)."""
from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List, Optional

import httpx

from core.contracts import FinishReason, LLMMessage, LLMProvider, LLMResponse

QWEN3_CODER_MODEL = "qwen3-coder:30b-a3b"


class OllamaProvider:
    provider_name = "ollama"

    def __init__(
        self,
        base_url: str = "http://localhost:11434",
        default_model: str = QWEN3_CODER_MODEL,
        timeout: float = 300.0,
    ) -> None:
        self.base_url = base_url
        self.default_model = default_model
        self._http = httpx.AsyncClient(base_url=base_url, timeout=timeout)

    def get_models(self) -> List[str]:
        models = [QWEN3_CODER_MODEL, "llama3.3", "mistral", "codellama", "deepseek-r1"]
        if self.default_model and self.default_model not in models:
            models.insert(0, self.default_model)
        return models

    async def health_check(self, model: Optional[str] = None) -> Dict[str, Any]:
        """Verify Ollama runtime reachability and whether ``model`` is pulled."""
        target = model or self.default_model
        try:
            r = await self._http.get("/api/tags")
            r.raise_for_status()
            data = r.json()
            tags = [m.get("name", "") for m in data.get("models", []) if isinstance(m, dict)]
            model_available = any(t == target or t.startswith(f"{target}:") for t in tags)
            return {
                "healthy": True,
                "provider": self.provider_name,
                "base_url": self.base_url,
                "target_model": target,
                "model_available": model_available,
                "available_models": tags,
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "healthy": False,
                "provider": self.provider_name,
                "base_url": self.base_url,
                "target_model": target,
                "model_available": False,
                "error": str(exc),
            }

    async def complete(
        self,
        messages: List[LLMMessage],
        model: Optional[str] = None,
        max_tokens: int = 4096,
        temperature: float = 0.2,
        **kw: Any,
    ) -> LLMResponse:
        target_model = model or self.default_model
        t0 = time.monotonic()
        payload: Dict[str, Any] = {
            "model": target_model,
            "messages": [m.to_dict() for m in messages],
            "stream": False,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        if kw.get("tools"):
            payload["tools"] = kw["tools"]
        if kw.get("format"):
            payload["format"] = kw["format"]

        r = await self._http.post("/api/chat", json=payload)
        r.raise_for_status()
        d = r.json()
        ms = int((time.monotonic() - t0) * 1000)
        inp = d.get("prompt_eval_count", 0)
        out = d.get("eval_count", 0)
        msg = d.get("message", {})
        return LLMResponse(
            content=msg.get("content", ""),
            input_tokens=inp,
            output_tokens=out,
            total_tokens=inp + out,
            model=target_model,
            provider=LLMProvider.OLLAMA,
            finish_reason=FinishReason.STOP,
            latency_ms=ms,
            cost_usd=0.0,
        )

    async def complete_with_retry(
        self,
        messages: List[LLMMessage],
        model: Optional[str] = None,
        max_tokens: int = 4096,
        temperature: float = 0.2,
        max_retries: int = 3,
        **kw: Any,
    ) -> LLMResponse:
        for i in range(max_retries):
            try:
                return await self.complete(messages, model, max_tokens, temperature, **kw)
            except Exception:
                if i == max_retries - 1:
                    raise
                await asyncio.sleep(5 * (2**i))

    async def aclose(self) -> None:
        await self._http.aclose()
