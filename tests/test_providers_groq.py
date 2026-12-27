"""Tests for providers/groq.py — SDK mapping and Groq-specific settings.

The optional ``openai`` SDK is injected via sys.modules so these tests run
without the real package installed.
"""

from __future__ import annotations

import sys
from types import ModuleType
from unittest.mock import MagicMock, patch

import pytest

from repoheart.providers.base import (
    CompletionRequest,
    Message,
    ProviderRateLimitError,
    ToolDefinition,
)


def _make_fake_openai(response: MagicMock | None = None) -> ModuleType:
    fake = MagicMock()

    class RateLimitError(Exception):
        pass

    class AuthenticationError(Exception):
        pass

    class APITimeoutError(Exception):
        pass

    class APIStatusError(Exception):
        def __init__(self, msg: str, *, status_code: int = 500):
            super().__init__(msg)
            self.status_code = status_code

    fake.RateLimitError = RateLimitError
    fake.AuthenticationError = AuthenticationError
    fake.APITimeoutError = APITimeoutError
    fake.APIStatusError = APIStatusError

    if response is not None:
        fake.OpenAI.return_value.chat.completions.create.return_value = response
    return fake


def _make_response(content: str = "groq says hi") -> MagicMock:
    resp = MagicMock()
    choice = MagicMock()
    choice.message.content = content
    choice.message.tool_calls = []
    choice.finish_reason = "stop"
    resp.choices = [choice]
    resp.model = "llama-3.3-70b-versatile"
    resp.usage.prompt_tokens = 8
    resp.usage.completion_tokens = 4
    return resp


def _import_provider(fake: MagicMock):
    if "repoheart.providers.groq" in sys.modules:
        del sys.modules["repoheart.providers.groq"]
    from repoheart.providers.groq import GroqProvider

    return GroqProvider


def _req() -> CompletionRequest:
    return CompletionRequest(
        messages=[Message(role="user", content="hi")],
        model="llama-3.3-70b-versatile",
    )


def test_complete_returns_mapped_response_and_groq_base_url() -> None:
    fake = _make_fake_openai(_make_response())
    with patch.dict(sys.modules, {"openai": fake}):
        GroqProvider = _import_provider(fake)
        provider = GroqProvider("llama-3.3-70b-versatile", api_key="test-key")
        resp = provider.complete(_req())

    assert resp.content == "groq says hi"
    assert resp.model == "llama-3.3-70b-versatile"
    assert resp.input_tokens == 8
    assert resp.output_tokens == 4
    assert resp.finish_reason == "stop"
    assert provider.provider_name() == "groq"
    fake.OpenAI.assert_called_once_with(
        api_key="test-key",
        base_url="https://api.groq.com/openai/v1",
        timeout=30.0,
        max_retries=0,
    )


def test_tool_capability_depends_on_model() -> None:
    fake = _make_fake_openai(_make_response())
    with patch.dict(sys.modules, {"openai": fake}):
        GroqProvider = _import_provider(fake)
        assert GroqProvider("llama-3.3-70b-versatile", api_key="k").supports_tools() is True
        assert GroqProvider("llama3-8b-8192", api_key="k").supports_tools() is False


def test_tool_calls_are_mapped() -> None:
    fake = _make_fake_openai(_make_response())
    resp = fake.OpenAI.return_value.chat.completions.create.return_value
    tc = MagicMock()
    tc.id = "call_1"
    tc.function.name = "lookup"
    tc.function.arguments = '{"query": "auth"}'
    resp.choices[0].message.tool_calls = [tc]
    resp.choices[0].finish_reason = "tool_calls"

    with patch.dict(sys.modules, {"openai": fake}):
        GroqProvider = _import_provider(fake)
        provider = GroqProvider("llama-3.3-70b-versatile", api_key="k")
        req = CompletionRequest(
            messages=[Message("user", "hi")],
            model="llama-3.3-70b-versatile",
            tools=[
                ToolDefinition(
                    name="lookup",
                    description="Look up a value",
                    parameters={"type": "object"},
                )
            ],
        )
        result = provider.complete(req)

    assert result.finish_reason == "tool_calls"
    assert [(c.id, c.name, c.arguments) for c in result.tool_calls] == [
        ("call_1", "lookup", {"query": "auth"})
    ]


def test_rate_limit_is_mapped() -> None:
    fake = _make_fake_openai(_make_response())
    fake.OpenAI.return_value.chat.completions.create.side_effect = (
        fake.RateLimitError("slow down")
    )
    with patch.dict(sys.modules, {"openai": fake}):
        GroqProvider = _import_provider(fake)
        provider = GroqProvider("m", api_key="k", max_retries=0)
        with pytest.raises(ProviderRateLimitError):
            provider.complete(_req())


def test_loader_accepts_groq(tmp_path) -> None:
    from repoheart.config.loader import load_config

    cfg = tmp_path / "repoheart.yml"
    cfg.write_text(
        "repoheart:\n"
        "  provider:\n"
        "    name: groq\n"
        "    model: llama-3.3-70b-versatile\n"
        "  agents:\n"
        "    issue_triage: true\n",
        encoding="utf-8",
    )
    assert load_config(cfg).provider.name == "groq"
