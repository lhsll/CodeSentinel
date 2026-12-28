"""Provider tests against a real local HTTP server: OpenAI-compatible, Anthropic, Ollama, routing, retries."""

from __future__ import annotations

import json

import pytest

from codesentinel.agents.schemas import ModelAnalysisResponse
from codesentinel.core.config import ModelProviderConfig, ModelsSettings
from codesentinel.core.errors import (
    ProviderError,
    ProviderTimeout,
    ProviderUnavailable,
    StructuredOutputError,
)
from codesentinel.providers.base import ChatMessage, CompletionRequest
from codesentinel.providers.router import ProviderRouter, build_provider
from codesentinel.providers.structured import extract_json, validate_structured


def make_cfg(
    pid: str,
    provider_type: str,
    base_url: str,
    *,
    api_key: str | None = "test-key-value",
    model: str = "fake-model",
    **kw,
) -> ModelProviderConfig:
    return ModelProviderConfig(
        id=pid, type=provider_type, base_url=base_url, api_key=api_key, model=model, **kw
    )


def test_extract_json_handles_fences_and_noise():
    assert extract_json('{"a": 1}') == {"a": 1}
    assert extract_json('Here you go:\n```json\n{"a": 2}\n```\nThanks') == {"a": 2}
    assert extract_json('prefix {"b": [1, 2]} suffix') == {"b": [1, 2]}
    with pytest.raises(StructuredOutputError):
        extract_json("no json here")
    with pytest.raises(StructuredOutputError):
        extract_json(None)  # type: ignore[arg-type]


def test_validate_structured_enforces_schema():
    ok = validate_structured('{"summary": "s", "findings": []}', ModelAnalysisResponse)
    assert ok.summary == "s"
    with pytest.raises(StructuredOutputError):
        validate_structured('{"summary": 123, "findings": "nope"}', ModelAnalysisResponse)
    with pytest.raises(StructuredOutputError):
        validate_structured("[1, 2, 3]", ModelAnalysisResponse)


@pytest.mark.parametrize("provider_type", ["openai", "deepseek", "openai_compatible"])
async def test_openai_compatible_provider_roundtrip(fake_llm, provider_type):
    fake_llm.set_json({"summary": "hello", "findings": []})
    provider = build_provider(make_cfg("p1", provider_type, fake_llm.base_url))
    resp = await provider.complete(
        CompletionRequest(
            model="fake-model", messages=[ChatMessage("user", "hi")], system="sys", max_tokens=128
        )
    )
    assert json.loads(resp.text)["summary"] == "hello"
    assert resp.provider_id == "p1"
    assert resp.usage.input_tokens == 12
    assert resp.usage.output_tokens == 8
    assert resp.usage.total == 20
    assert resp.finish_reason == "stop"
    assert resp.latency_ms >= 0
    body = fake_llm.requests_to("/chat/completions")[-1]["body"]
    assert body["messages"][0] == {"role": "system", "content": "sys"}
    assert body["response_format"] == {"type": "json_object"}
    health = await provider.health()
    assert health.reachable is True


async def test_openai_provider_retries_without_response_format_on_400(fake_llm):
    def responder(body, path):
        if "response_format" in body:
            # Simulate a provider that rejects response_format: the fake server cannot return 400 via content, so
            # the test overrides the status queue instead (see below).
            return json.dumps({"error": "unsupported"})
        return json.dumps({"ok": True})

    fake_llm.content_fn = responder
    fake_llm.status_override = [400]
    provider = build_provider(make_cfg("p1", "openai", fake_llm.base_url))
    resp = await provider.complete(
        CompletionRequest(model="m", messages=[ChatMessage("user", "x")], json_mode=True)
    )
    assert json.loads(resp.text) == {"ok": True}
    calls = fake_llm.requests_to("/chat/completions")
    assert len(calls) == 2
    assert "response_format" not in calls[-1]["body"]


async def test_anthropic_provider_roundtrip(fake_llm):
    fake_llm.set_json({"summary": "anthropic", "findings": []})
    provider = build_provider(make_cfg("ant", "anthropic", fake_llm.root_url))
    resp = await provider.complete(
        CompletionRequest(model="claude-fake", messages=[ChatMessage("user", "hi")], system="sys")
    )
    assert json.loads(resp.text)["summary"] == "anthropic"
    assert resp.usage.input_tokens == 12
    assert resp.finish_reason == "end_turn"
    body = fake_llm.requests_to("/messages")[-1]["body"]
    assert body["system"] == "sys"
    assert body["messages"] == [{"role": "user", "content": "hi"}]
    assert (await provider.health()).reachable is True


async def test_ollama_provider_roundtrip(fake_llm):
    fake_llm.set_json({"summary": "ollama", "findings": []})
    provider = build_provider(make_cfg("oll", "ollama", fake_llm.root_url, api_key=None))
    resp = await provider.complete(
        CompletionRequest(model="llama-fake", messages=[ChatMessage("user", "hi")], system="s")
    )
    assert json.loads(resp.text)["summary"] == "ollama"
    body = fake_llm.requests_to("/api/chat")[-1]["body"]
    assert body["stream"] is False
    assert body["format"] == "json"
    assert (await provider.health()).reachable is True


async def test_provider_error_mapping(fake_llm):
    provider = build_provider(make_cfg("p1", "openai", fake_llm.base_url))
    fake_llm.status_override = [401]
    with pytest.raises(ProviderError) as exc:
        await provider.complete(CompletionRequest(model="m", messages=[ChatMessage("user", "x")]))
    assert not isinstance(exc.value, ProviderUnavailable)

    fake_llm.status_override = [429]
    with pytest.raises(ProviderUnavailable):
        await provider.complete(CompletionRequest(model="m", messages=[ChatMessage("user", "x")]))

    fake_llm.status_override = [500]
    with pytest.raises(ProviderUnavailable):
        await provider.complete(CompletionRequest(model="m", messages=[ChatMessage("user", "x")]))

    fake_llm.status_override = [400]
    with pytest.raises(ProviderError):
        await provider.complete(
            CompletionRequest(model="m", messages=[ChatMessage("user", "x")], json_mode=False)
        )


async def test_provider_timeout_maps_to_provider_timeout():
    import asyncio

    async def slow(reader, writer):
        try:
            await asyncio.sleep(2)
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(slow, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    provider = build_provider(
        make_cfg("slow", "openai", f"http://127.0.0.1:{port}/v1", timeout_s=0.3)
    )
    try:
        with pytest.raises(ProviderTimeout):
            await provider.complete(
                CompletionRequest(model="m", messages=[ChatMessage("user", "x")], timeout_s=0.3)
            )
    finally:
        server.close()
        await server.wait_closed()


async def test_router_retries_transient_failures(fake_llm):
    fake_llm.set_json({"summary": "recovered", "findings": []})
    fake_llm.fail_times = 1
    settings = ModelsSettings(
        providers=[make_cfg("p1", "openai", fake_llm.base_url, max_retries=2, timeout_s=5)]
    )
    router = ProviderRouter(settings)
    routed = await router.complete("default", messages=[ChatMessage("user", "hi")])
    assert json.loads(routed.response.text)["summary"] == "recovered"
    assert routed.attempts == 2
    assert routed.fallback_used is False


async def test_router_falls_back_to_second_provider(fake_llm):
    fake_llm.set_json({"summary": "from-backup", "findings": []})
    fake_llm.status_override = [503]  # primary fails once, backup succeeds
    settings = ModelsSettings(
        providers=[
            make_cfg("primary", "openai", fake_llm.base_url, max_retries=0, timeout_s=5),
            make_cfg("backup", "openai", fake_llm.base_url, max_retries=0, timeout_s=5),
        ],
        routing={"default": ["primary", "backup"]},
    )
    router = ProviderRouter(settings)
    routed = await router.complete("default", messages=[ChatMessage("user", "hi")])
    assert routed.fallback_used is True
    assert routed.response.provider_id == "backup"
    status = router.status()
    assert status["circuits"]["primary"]["failures"] >= 1


async def test_router_reports_all_failures_and_opens_circuit(fake_llm):
    fake_llm.status_override = [503] * 20
    settings = ModelsSettings(
        providers=[make_cfg("p1", "openai", fake_llm.base_url, max_retries=1, timeout_s=5)],
        circuit_breaker_threshold=2,
        circuit_breaker_cooldown_s=60,
    )
    router = ProviderRouter(settings)
    with pytest.raises(ProviderUnavailable) as exc:
        await router.complete("default", messages=[ChatMessage("user", "hi")])
    assert exc.value.details["attempts"] == 2
    assert router.status()["circuits"]["p1"]["open"] is True
    assert router.candidates("default")


def test_router_skips_unconfigured_and_disabled_providers():
    settings = ModelsSettings(
        providers=[
            ModelProviderConfig(id="nokey", type="openai", model="m", api_key=None),
            ModelProviderConfig(
                id="disabled", type="openai", model="m", api_key="k", enabled=False
            ),
            ModelProviderConfig(
                id="local", type="openai_compatible", base_url="http://127.0.0.1:9/v1", model="m"
            ),
        ]
    )
    router = ProviderRouter(settings)
    assert router.available_ids == ["local"]
    assert router.status()["skipped"] == {
        "nokey": "api_key not configured",
        "disabled": "disabled in configuration",
    }
    assert router.has_providers() is True
    empty = ProviderRouter(ModelsSettings(providers=[]))
    assert empty.has_providers() is False
    assert empty.candidates("default") == []


async def test_router_without_providers_raises():
    router = ProviderRouter(ModelsSettings(providers=[]))
    with pytest.raises(ProviderUnavailable):
        await router.complete("default", messages=[ChatMessage("user", "x")])


async def test_router_role_routing_order(fake_llm):
    fake_llm.set_json({"summary": "s", "findings": []})
    settings = ModelsSettings(
        providers=[
            make_cfg("a", "openai", fake_llm.base_url, max_retries=0),
            make_cfg("b", "openai", fake_llm.base_url, max_retries=0),
        ],
        routing={"default": ["a"], "security": ["b", "a"]},
    )
    router = ProviderRouter(settings)
    assert [p.id for p in router.candidates("default")] == ["a"]
    assert [p.id for p in router.candidates("security")] == ["b", "a"]
    assert [p.id for p in router.candidates("unknown-role")] == ["a"]
