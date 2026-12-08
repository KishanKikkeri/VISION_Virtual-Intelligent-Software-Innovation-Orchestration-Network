"""
tests/foundation/test_qwen_integration.py
=========================================
Tests for Qwen3-Coder-30B-A3B default configuration, OllamaProvider health &
inference (including tool calling and token accounting), pricing, and routing.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from core.config.settings import Settings, get_settings
from core.contracts import FinishReason, LLMMessage
from core.llm._pricing import cost
from core.llm.providers.ollama import OllamaProvider, QWEN3_CODER_MODEL
from core.llm.router import select_provider_and_model


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


class TestQwenDefaultsAndRouting:
    def test_settings_default_to_ollama_and_qwen3_coder(self, monkeypatch):
        monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite:///tmp/test.db")
        monkeypatch.setenv("JWT_SECRET", "a" * 32)
        s = Settings(_env_file=None)
        assert s.default_llm_provider == "ollama"
        assert s.default_llm_model == QWEN3_CODER_MODEL
        assert s.ollama_model == QWEN3_CODER_MODEL
        assert s.has_any_llm_provider is True

    def test_ollama_provider_lists_qwen_and_zero_cost(self):
        provider = OllamaProvider()
        assert QWEN3_CODER_MODEL in provider.get_models()
        assert cost(QWEN3_CODER_MODEL, 100_000, 50_000) == 0.0

    def test_router_selects_qwen_for_ollama(self, monkeypatch):
        monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite:///tmp/test.db")
        monkeypatch.setenv("JWT_SECRET", "a" * 32)
        prov, model = select_provider_and_model(
            preferred_provider="ollama",
            agent_role="worker",
            task_type="generate_code",
            available_providers=["ollama"],
        )
        assert prov == "ollama"
        assert model == QWEN3_CODER_MODEL


class TestOllamaQwenAdapter:
    async def test_health_check_detects_qwen_model(self):
        provider = OllamaProvider(base_url="http://localhost:11434")
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.return_value = {"models": [{"name": "qwen3-coder:30b-a3b"}]}
        provider._http.get = AsyncMock(return_value=mock_resp)

        hc = await provider.health_check()
        assert hc["healthy"] is True
        assert hc["model_available"] is True
        assert hc["target_model"] == QWEN3_CODER_MODEL

    async def test_complete_with_tool_calls_and_token_accounting(self):
        provider = OllamaProvider(base_url="http://localhost:11434")
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.return_value = {
            "message": {
                "content": "",
                "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": "main.py"}}}],
            },
            "prompt_eval_count": 120,
            "eval_count": 45,
        }
        provider._http.post = AsyncMock(return_value=mock_resp)

        resp = await provider.complete(
            messages=[LLMMessage(role="user", content="Read main.py")],
            tools=[{"type": "function", "function": {"name": "read_file"}}],
        )
        assert resp.model == QWEN3_CODER_MODEL
        assert resp.input_tokens == 120
        assert resp.output_tokens == 45
        assert resp.total_tokens == 165
        assert resp.cost_usd == 0.0
        assert resp.finish_reason == FinishReason.STOP
        assert provider._http.post.call_args.kwargs["json"]["tools"][0]["function"]["name"] == "read_file"
