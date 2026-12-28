"""Model routing contracts. MockTransport only; no external connections."""

from __future__ import annotations

import httpx
import pytest
from pydantic import ValidationError

from codesentinel.core.config import ModelProviderConfig, ModelsSettings
from codesentinel.core.errors import ProviderUnavailable
from codesentinel.providers import ChatMessage, ProviderRouter


def config(name, kind="openai_compatible", *, enabled=True):
    return ModelProviderConfig(
        id=name,
        model="fixture",
        type=kind,
        base_url=f"https://{name}.invalid",
        api_key="example",
        enabled=enabled,
        max_retries=0,
    )


def request(router):
    return router.complete("review", messages=[ChatMessage("user", "synthetic")])


@pytest.mark.parametrize(
    "routes",
    [
        {"default": ["missing"]},
        {"review": []},
        {"default": ["other"], "review": ["off"]},
        {"default": []},
    ],
)
async def test_explicit_allowlist_never_broadens(routes):
    contacts = []

    def handle(r):
        contacts.append(r.url.host)
        return httpx.Response(503)

    router = ProviderRouter(
        ModelsSettings(providers=[config("off", enabled=False), config("other")], routing=routes),
        transport=httpx.MockTransport(handle),
    )
    with pytest.raises(ProviderUnavailable):
        await request(router)
    assert contacts == []


def test_ambiguous_provider_config_rejected():
    with pytest.raises(ValidationError):
        ModelsSettings(providers=[config("one"), config("one", "ollama")])


async def test_explicit_order_is_unique_and_cooldown_prevents_dispatch(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(
        "codesentinel.providers.router.time",
        type("Clock", (), {"monotonic": staticmethod(lambda: clock[0])}),
    )
    calls = []

    def handle(r):
        calls.append(r.url.host)
        if len(calls) == 1:
            return httpx.Response(429)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    router = ProviderRouter(
        ModelsSettings(
            providers=[config("primary"), config("other")],
            routing={"review": ["primary", "primary"]},
            circuit_breaker_threshold=1,
            circuit_breaker_cooldown_s=60,
        ),
        transport=httpx.MockTransport(handle),
    )
    with pytest.raises(ProviderUnavailable):
        await request(router)
    assert router.status()["circuits"]["primary"]["open"]
    clock[0] += 59
    with pytest.raises(ProviderUnavailable):
        await request(router)
    assert calls == ["primary.invalid"]
    clock[0] += 1
    assert (await request(router)).response.text == "ok"
    assert calls == ["primary.invalid", "primary.invalid"]
    assert not router.status()["circuits"]["primary"]["open"]


@pytest.mark.parametrize("kind", ["openai", "deepseek", "anthropic", "ollama"])
@pytest.mark.parametrize(
    "bad",
    [
        [],
        {"content": [None], "message": [{}], "choices": [None]},
        {
            "content": [{"type": "text", "text": "v"}],
            "message": {"content": "v"},
            "choices": [{"message": {"content": "v"}}],
            "usage": {"input_tokens": "xx", "prompt_tokens": "xx"},
            "prompt_eval_count": "xx",
        },
        {"message": {"content": ["not text"]}, "choices": [{"message": {"content": ["not text"]}}]},
    ],
)
async def test_bad_wire_format_falls_back_within_role(kind, bad):
    def handle(r):
        if r.url.host == "one.invalid":
            return httpx.Response(200, json=bad)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    router = ProviderRouter(
        ModelsSettings(
            providers=[config("one", kind), config("two")], routing={"review": ["one", "two"]}
        ),
        transport=httpx.MockTransport(handle),
    )
    result = await request(router)
    assert result.response.provider_id == "two"
    assert result.fallback_used
    assert result.attempts == 2


@pytest.mark.parametrize("kind", ["openai", "deepseek", "anthropic", "ollama"])
async def test_remote_diagnostic_not_propagated(kind):
    router = ProviderRouter(
        ModelsSettings(providers=[config("one", kind)]),
        transport=httpx.MockTransport(lambda _: httpx.Response(422, text="PRIVATE_FIXTURE")),
    )
    with pytest.raises(ProviderUnavailable) as exc:
        await request(router)
    assert "PRIVATE_FIXTURE" not in str(exc.value.to_dict())
    assert "422" in str(exc.value.to_dict())


@pytest.mark.parametrize("kind", ["openai", "deepseek", "anthropic", "ollama"])
async def test_block_retries_and_skip_open_circuit(kind, caplog):
    calls = []

    def handle(r):
        calls.append(r.url.host)
        if r.url.host == "one.invalid":
            raise httpx.ConnectError("PRIVATE_FIXTURE", request=r)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    first = config("one", kind).model_copy(update={"max_retries": 4})
    router = ProviderRouter(
        ModelsSettings(
            providers=[first, config("two")],
            routing={"review": ["one", "two"]},
            circuit_breaker_threshold=1,
        ),
        transport=httpx.MockTransport(handle),
    )
    assert (await request(router)).fallback_used
    assert (await request(router)).fallback_used
    assert calls == ["one.invalid", "two.invalid", "two.invalid"]
    status = await router.health()
    assert not status[0].reachable
    assert "PRIVATE_FIXTURE" not in status[0].detail
    assert "PRIVATE_FIXTURE" not in caplog.text


async def test_ollama_malformed_tags_degrade_doctor():
    router = ProviderRouter(
        ModelsSettings(providers=[config("one", "ollama")]),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"models": [None]})),
    )
    assert not (await router.health())[0].reachable
