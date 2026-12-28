"""Anthropic Messages API provider."""

from __future__ import annotations

import time
from typing import Any

import httpx

from codesentinel.core.errors import ProviderError, ProviderTimeout, ProviderUnavailable
from codesentinel.core.redaction import redact
from codesentinel.providers.base import (
    CompletionRequest,
    CompletionResponse,
    ModelProvider,
    ProviderHealth,
    TokenUsage,
)

DEFAULT_BASE_URL = "https://api.anthropic.com"
API_VERSION = "2023-06-01"


class AnthropicProvider(ModelProvider):
    def __init__(
        self,
        provider_id: str,
        *,
        base_url: str | None,
        api_key: str | None,
        model: str,
        temperature: float = 0.1,
        timeout_s: float = 60.0,
        max_retries: int = 2,
        max_tokens: int = 2048,
        headers: dict[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.id = provider_id
        self.type = "anthropic"
        self.model = model
        self.temperature = temperature
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.max_tokens = max_tokens
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self._api_key = api_key
        self._extra_headers = dict(headers or {})
        self._transport = transport

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "x-api-key": self._api_key or "",
            "anthropic-version": API_VERSION,
        }
        headers.update(self._extra_headers)
        return headers

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        payload: dict[str, Any] = {
            "model": request.model or self.model,
            "max_tokens": request.max_tokens,
            "temperature": request.temperature,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
        }
        if request.system:
            payload["system"] = request.system
        started = time.perf_counter()
        client_kwargs: dict[str, Any] = {"timeout": request.timeout_s}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        async with httpx.AsyncClient(**client_kwargs) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/v1/messages", json=payload, headers=self._headers()
                )
            except httpx.TimeoutException as exc:
                raise ProviderTimeout(
                    f"provider {self.id} timed out after {request.timeout_s}s"
                ) from exc
            except httpx.HTTPError as exc:
                raise ProviderUnavailable(
                    f"provider {self.id} network error: {redact(str(exc))}"
                ) from exc
        latency = int((time.perf_counter() - started) * 1000)
        if resp.status_code in (401, 403):
            raise ProviderError(
                f"provider {self.id} rejected credentials (HTTP {resp.status_code})"
            )
        if resp.status_code == 429 or resp.status_code >= 500:
            raise ProviderUnavailable(f"provider {self.id} unavailable (HTTP {resp.status_code})")
        if resp.status_code >= 400:
            raise ProviderError(
                f"provider {self.id} returned HTTP {resp.status_code}: {redact(resp.text[:200])}"
            )
        try:
            data = resp.json()
            text = "".join(
                block.get("text", "")
                for block in data.get("content", [])
                if block.get("type") == "text"
            )
            usage = data.get("usage") or {}
        except (ValueError, KeyError, TypeError) as exc:
            raise ProviderError(f"provider {self.id} returned an unexpected payload") from exc
        return CompletionResponse(
            text=text,
            model=str(data.get("model") or payload["model"]),
            provider_id=self.id,
            usage=TokenUsage(
                input_tokens=int(usage.get("input_tokens") or 0),
                output_tokens=int(usage.get("output_tokens") or 0),
            ),
            latency_ms=latency,
            finish_reason=data.get("stop_reason"),
        )

    async def health(self) -> ProviderHealth:
        started = time.perf_counter()
        client_kwargs: dict[str, Any] = {"timeout": min(self.timeout_s, 15.0)}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                resp = await client.get(f"{self.base_url}/v1/models", headers=self._headers())
            latency = int((time.perf_counter() - started) * 1000)
            if resp.status_code == 200:
                return ProviderHealth(
                    self.id, self.model, True, "models endpoint reachable", latency
                )
            return ProviderHealth(self.id, self.model, False, f"HTTP {resp.status_code}", latency)
        except httpx.HTTPError as exc:
            return ProviderHealth(
                self.id,
                self.model,
                False,
                redact(str(exc))[:160],
                int((time.perf_counter() - started) * 1000),
            )
