"""Unit tests for AzureOpenAIProvider, OllamaProvider, and FakeProvider."""

from __future__ import annotations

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
