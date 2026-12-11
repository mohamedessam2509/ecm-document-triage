"""The provider configuration is honoured, and structured output degrades safely."""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request

import pytest

from ecm_triage.config import effective_mode, load_settings
from ecm_triage.errors import ProviderError
from ecm_triage.provider import ProviderClient
from ecm_triage.schema import build_result_schema, coerce_payload, validate_result
from ecm_triage.service import triage_path

SAMPLE = "samples/invoice_northwind_2026_0417.pdf"


def _result_for(settings) -> dict:
    return {
        "document_class": settings.class_ids[0],
        "confidence": 0.91,
        "title": "Northwind invoice INV-2026-0417",
        "author": "Northwind Industrial Supply",
        "document_date": "2026-04-17",
        "department": "Finance",
        "retention_hint": "unknown",
        "summary": "Invoice for industrial supplies, payable within 30 days.",
        "keywords": ["invoice", "northwind"],
        "rationale": "Billing document with an invoice number and a total.",
    }


class _FakeResponse:
    def __init__(self, body: dict):
        self._body = json.dumps(body).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _install(monkeypatch, handler):
    """Replace the transport and record every request that would have gone out."""
    calls = []

    def fake_urlopen(request, timeout=None):
        calls.append(request)
        return handler(request, len(calls))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return calls


def _responses_body(payload: dict) -> dict:
    return {
        "output": [{"content": [{"type": "output_text", "text": json.dumps(payload)}]}],
        "usage": {"total_tokens": 7},
    }


def _use_example_provider(monkeypatch, **env):
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.delenv("ECM_TRIAGE_MODE", raising=False)
    monkeypatch.setenv("ECM_TRIAGE_BASE_URL", "https://llm.example.test/v1")
    monkeypatch.setenv("ECM_TRIAGE_MODEL", "example-model-1")
    monkeypatch.setenv("ECM_TRIAGE_API_KEY_ENV", "EXAMPLE_LLM_KEY")
    monkeypatch.setenv("EXAMPLE_LLM_KEY", "sk-example")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return load_settings()


def test_provider_config_from_the_environment_is_used(monkeypatch):
    settings = _use_example_provider(monkeypatch)
    assert settings.base_url == "https://llm.example.test/v1"
    assert settings.model == "example-model-1"
    assert settings.api_key_env == "EXAMPLE_LLM_KEY"

    expected = _result_for(settings)
    calls = _install(monkeypatch, lambda request, n: _FakeResponse(_responses_body(expected)))

    client = ProviderClient.from_settings(settings)
    payload, usage = client.classify(
        system_prompt="system",
        user_prompt="user",
        schema=build_result_schema(settings.class_ids),
        schema_name="document_triage",
    )

    assert calls[0].full_url == "https://llm.example.test/v1/responses"
    body = json.loads(calls[0].data)
    assert body["model"] == "example-model-1"
    assert calls[0].headers["Authorization"] == "Bearer sk-example"
    assert body["text"]["format"]["type"] == "json_schema"
    assert payload["document_class"] == expected["document_class"]
    assert usage == {"total_tokens": 7}
    assert client.degraded is False
    assert validate_result(payload, settings.class_ids)["confidence"] == 0.91


def test_chat_completions_style_is_used_when_configured(monkeypatch):
    settings = _use_example_provider(monkeypatch, ECM_TRIAGE_API_STYLE="chat_completions")
    expected = _result_for(settings)
    fenced = "```json\n" + json.dumps(expected) + "\n```"
    calls = _install(
        monkeypatch,
        lambda request, n: _FakeResponse({"choices": [{"message": {"content": fenced}}]}),
    )

    client = ProviderClient.from_settings(settings)
    payload, usage = client.classify(
        system_prompt="system",
        user_prompt="user",
        schema=build_result_schema(settings.class_ids),
        schema_name="document_triage",
    )

    assert calls[0].full_url == "https://llm.example.test/v1/chat/completions"
    body = json.loads(calls[0].data)
    assert body["response_format"]["type"] == "json_schema"
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    assert payload["document_class"] == expected["document_class"]
    assert usage == {}


def test_a_rejected_schema_falls_back_and_the_json_is_validated(monkeypatch):
    settings = _use_example_provider(monkeypatch, ECM_TRIAGE_API_STYLE="chat_completions")
    loose = _result_for(settings)
    loose["extra_field"] = "not in the contract"
    del loose["department"]

    def handler(request, n):
        if n == 1:
            raise urllib.error.HTTPError(
                request.full_url,
                400,
                "Bad Request",
                {},
                io.BytesIO(b'{"error": {"message": "response_format json_schema is not supported"}}'),
            )
        return _FakeResponse({"choices": [{"message": {"content": json.dumps(loose)}}]})

    calls = _install(monkeypatch, handler)
    client = ProviderClient.from_settings(settings)
    payload, _ = client.classify(
        system_prompt="system",
        user_prompt="user",
        schema=build_result_schema(settings.class_ids),
        schema_name="document_triage",
    )

    assert len(calls) == 2
    first, second = (json.loads(call.data) for call in calls)
    assert first["response_format"]["type"] == "json_schema"
    assert second["response_format"] == {"type": "json_object"}
    assert client.degraded is True
    assert client.structured_output == "json_object"
    assert client.warnings

    cleaned = coerce_payload(payload)
    assert "extra_field" not in cleaned
    assert cleaned["department"] is None
    assert validate_result(cleaned, settings.class_ids)["document_class"] == loose["document_class"]


def test_service_keeps_the_result_when_the_provider_degraded(monkeypatch):
    settings = _use_example_provider(monkeypatch)
    loose = _result_for(settings)
    loose["extra_field"] = "dropped"
    del loose["department"]

    class StubClient:
        model = "stub-model"
        degraded = True
        warnings = ["the provider rejected JSON-schema output; validated locally"]

        def classify(self, **kwargs):
            return loose, {}

    outcome = triage_path(settings, SAMPLE, mode="live", client=StubClient())

    assert outcome.mode == "live"
    assert outcome.model == "stub-model"
    assert outcome.result["document_class"] == loose["document_class"]
    assert "extra_field" not in outcome.result
    assert any("validated locally" in warning for warning in outcome.warnings)


def test_a_missing_key_names_the_configured_variable(monkeypatch):
    monkeypatch.delenv("ECM_TRIAGE_MODE", raising=False)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.delenv("EXAMPLE_LLM_KEY", raising=False)
    monkeypatch.setenv("ECM_TRIAGE_API_KEY_ENV", "EXAMPLE_LLM_KEY")
    settings = load_settings()

    with pytest.raises(ProviderError) as excinfo:
        ProviderClient.from_settings(settings)

    assert "EXAMPLE_LLM_KEY" in str(excinfo.value)


def test_auto_mode_follows_the_configured_key(monkeypatch):
    monkeypatch.delenv("ECM_TRIAGE_MODE", raising=False)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.setenv("ECM_TRIAGE_API_KEY_ENV", "EXAMPLE_LLM_KEY")
    monkeypatch.setenv("EXAMPLE_LLM_KEY", "sk-example")

    assert effective_mode(load_settings()) == "live"

    monkeypatch.delenv("EXAMPLE_LLM_KEY")
    assert effective_mode(load_settings()) == "demo"
