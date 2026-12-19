"""Unit tests for AzureOpenAIProvider, OllamaProvider, and FakeProvider."""

from __future__ import annotations

import json

import httpx
import pytest

from whatsapp_receptionist.config import Settings
from whatsapp_receptionist.errors import ProviderError
from whatsapp_receptionist.providers import (
    AzureOpenAIProvider,
    FakeProvider,
    OllamaProvider,
    build_provider,
)


def test_azure_provider_requires_config() -> None:
    with pytest.raises(ProviderError):
        AzureOpenAIProvider(endpoint="", api_key="", deployment="gpt-4o-mini")


def test_azure_and_ollama_providers_parse_tool_calls() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(
            200,
            json={
                "model": "gpt-4o-mini",
                "choices": [
                    {
                        "message": {
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "function": {
                                        "name": "lookup_patient",
                                        "arguments": "{}",
                                    },
                                }
                            ],
                        }
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    az = AzureOpenAIProvider(
        "https://example.openai.azure.com", "key", "gpt-4o-mini", client=client
    )
    res_az = az.chat([{"role": "user", "content": "hi"}], [])
    assert res_az.tool_calls[0].name == "lookup_patient"
    assert res_az.prompt_tokens == 10

    ol = OllamaProvider("http://127.0.0.1:11434", "llama3.2", client=client)
    res_ol = ol.chat([{"role": "user", "content": "hi"}], [])
    assert res_ol.tool_calls[0].name == "lookup_patient"


def test_build_provider_selects_fake() -> None:
    prov = build_provider(Settings(provider="fake"))
    assert isinstance(prov, FakeProvider)


def _answering(responses: list[httpx.Response], seen: list[httpx.Request]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return responses[min(len(seen), len(responses)) - 1]

    return httpx.Client(transport=httpx.MockTransport(handler))


def _ok(message: dict[str, object]) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": message}]})


def test_azure_retries_throttling_then_succeeds() -> None:
    seen: list[httpx.Request] = []
    client = _answering([httpx.Response(429), _ok({"content": "Hello"})], seen)
    az = AzureOpenAIProvider("https://example.openai.azure.com", "key", "m", client=client)
    assert az.chat([{"role": "user", "content": "hi"}], []).content == "Hello"
    assert len(seen) == 2


def test_azure_does_not_retry_a_rejected_request() -> None:
    seen: list[httpx.Request] = []
    client = _answering([httpx.Response(400)], seen)
    az = AzureOpenAIProvider("https://example.openai.azure.com", "key", "m", client=client)
    with pytest.raises(ProviderError):
        az.chat([{"role": "user", "content": "hi"}], [])
    assert len(seen) == 1


def test_malformed_tool_arguments_become_a_provider_error() -> None:
    call = {"id": "c1", "function": {"name": "book_appointment", "arguments": '{"date": "2026'}}
    client = _answering([_ok({"content": "", "tool_calls": [call]})], [])
    az = AzureOpenAIProvider("https://example.openai.azure.com", "key", "m", client=client)
    with pytest.raises(ProviderError):
        az.chat([{"role": "user", "content": "hi"}], [])


def test_azure_sends_reasoning_effort_only_when_set() -> None:
    for effort in ("", "none"):
        seen: list[httpx.Request] = []
        az = AzureOpenAIProvider(
            "https://example.openai.azure.com",
            "key",
            "m",
            reasoning_effort=effort,
            client=_answering([_ok({"content": "ok"})], seen),
        )
        az.chat([{"role": "user", "content": "hi"}], [])
        body = json.loads(seen[0].content)
        assert body.get("reasoning_effort", "") == effort
        assert "max_tokens" not in body


def test_retry_waits_as_long_as_the_service_asks(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []
    monkeypatch.setattr("tenacity.nap.time.sleep", waits.append)
    throttled = httpx.Response(429, headers={"retry-after": "7"})
    endless = httpx.Response(429, headers={"retry-after": "3600"})
    client = _answering([throttled, endless, _ok({"content": "Hello"})], [])
    az = AzureOpenAIProvider("https://example.openai.azure.com", "key", "m", client=client)
    assert az.chat([{"role": "user", "content": "hi"}], []).content == "Hello"
    assert waits == [7.0, 10.0]
