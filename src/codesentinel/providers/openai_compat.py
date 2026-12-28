"""OpenAI-compatible chat completions provider (OpenAI, DeepSeek, local gateways)."""

from __future__ import annotations

import time
from typing import Any

import httpx

from codesentinel.core.errors import ProviderError, ProviderTimeout, ProviderUnavailable
from codesentinel.core.logging import get_logger
from codesentinel.core.redaction import redact
from codesentinel.providers.base import (
    CompletionRequest,
    CompletionResponse,
    ModelProvider,
    ProviderHealth,
    TokenUsage,
)

log = get_logger(__name__)

DEFAULT_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "openai_compatible": "http://127.0.0.1:8000/v1",
}


class OpenAICompatibleProvider(ModelProvider):
    def __init__(
        self,
        provider_id: str,
        *,
        base_url: str | None,
        api_key: str | None,
        model: str,
        provider_type: str = "openai",
        temperature: float = 0.1,
        timeout_s: float = 60.0,
        max_retries: int = 2,
        max_tokens: int = 2048,
        headers: dict[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.id = provider_id
        self.type = provider_type
        self.model = model
        self.temperature = temperature
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.max_tokens = max_tokens
        self.base_url = (
            base_url or DEFAULT_BASE_URLS.get(provider_type, DEFAULT_BASE_URLS["openai_compatible"])
        ).rstrip("/")
        self._api_key = api_key
        self._extra_headers = dict(headers or {})
        self._transport = transport

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        headers.update(self._extra_headers)
        return headers

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        messages: list[dict[str, str]] = []
        if request.system:
            messages.append({"role": "system", "content": request.system})
        messages.extend({"role": m.role, "content": m.content} for m in request.messages)
        payload: dict[str, Any] = {
            "model": request.model or self.model,
            "messages": messages,
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
        }
        if request.json_mode:
            payload["response_format"] = {"type": "json_object"}
        started = time.perf_counter()
        client_kwargs: dict[str, Any] = {"timeout": request.timeout_s}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        async with httpx.AsyncClient(**client_kwargs) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/chat/completions", json=payload, headers=self._headers()
                )
                if resp.status_code == 400 and request.json_mode:
                    payload.pop("response_format", None)
                    resp = await client.post(
                        f"{self.base_url}/chat/completions", json=payload, headers=self._headers()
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
            choice = data["choices"][0]
            text = choice["message"].get("content") or ""
            usage = data.get("usage") or {}
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"provider {self.id} returned an unexpected payload") from exc
        return CompletionResponse(
            text=text,
            model=str(data.get("model") or payload["model"]),
            provider_id=self.id,
            usage=TokenUsage(
                input_tokens=int(usage.get("prompt_tokens") or 0),
                output_tokens=int(usage.get("completion_tokens") or 0),
            ),
            latency_ms=latency,
            finish_reason=choice.get("finish_reason"),
        )

    async def health(self) -> ProviderHealth:
        # A cheap authenticated GET avoids spending tokens on a completion.
        started = time.perf_counter()
        client_kwargs: dict[str, Any] = {"timeout": min(self.timeout_s, 15.0)}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                resp = await client.get(f"{self.base_url}/models", headers=self._headers())
            latency = int((time.perf_counter() - started) * 1000)
            if resp.status_code == 200:
                return ProviderHealth(
                    self.id, self.model, True, "models endpoint reachable", latency
                )
            if resp.status_code in (401, 403):
                return ProviderHealth(
                    self.id, self.model, False, f"auth failed (HTTP {resp.status_code})", latency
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
