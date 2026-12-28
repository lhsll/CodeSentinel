"""Ollama local model provider (``/api/chat``)."""

from __future__ import annotations

import time
from typing import Any

import httpx

from codesentinel.core.errors import ProviderTimeout, ProviderUnavailable
from codesentinel.providers.base import (
    CompletionRequest,
    CompletionResponse,
    ModelProvider,
    ProviderHealth,
)
from codesentinel.providers.wire import parse_completion

DEFAULT_BASE_URL = "http://127.0.0.1:11434"


class OllamaProvider(ModelProvider):
    def __init__(
        self,
        provider_id: str,
        *,
        base_url: str | None,
        api_key: str | None = None,
        model: str,
        temperature: float = 0.1,
        timeout_s: float = 120.0,
        max_retries: int = 1,
        max_tokens: int = 2048,
        headers: dict[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.id = provider_id
        self.type = "ollama"
        self.model = model
        self.temperature = temperature
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.max_tokens = max_tokens
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self._extra_headers = dict(headers or {})
        self._transport = transport

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        messages: list[dict[str, str]] = []
        if request.system:
            messages.append({"role": "system", "content": request.system})
        messages.extend({"role": m.role, "content": m.content} for m in request.messages)
        payload: dict[str, Any] = {
            "model": request.model or self.model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": request.temperature, "num_predict": request.max_tokens},
        }
        if request.json_mode:
            payload["format"] = "json"
        started = time.perf_counter()
        client_kwargs: dict[str, Any] = {"timeout": request.timeout_s}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        async with httpx.AsyncClient(**client_kwargs) as client:
            try:
                resp = await client.post(
                    f"{self.base_url}/api/chat", json=payload, headers=self._extra_headers
                )
            except httpx.TimeoutException:
                raise ProviderTimeout(
                    f"provider {self.id} timed out after {request.timeout_s}s"
                ) from None
            except httpx.HTTPError as exc:
                raise ProviderUnavailable(
                    f"provider {self.id} network error ({type(exc).__name__})"
                ) from None
        latency = int((time.perf_counter() - started) * 1000)
        return parse_completion(resp, self.id, payload["model"], latency, self._read)

    @staticmethod
    def _read(data: dict[str, Any]) -> tuple[object, object, object, object]:
        return (
            data["message"]["content"],
            data.get("prompt_eval_count"),
            data.get("eval_count"),
            data.get("done_reason"),
        )

    async def health(self) -> ProviderHealth:
        started = time.perf_counter()
        client_kwargs: dict[str, Any] = {"timeout": min(self.timeout_s, 10.0)}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                resp = await client.get(f"{self.base_url}/api/tags", headers=self._extra_headers)
            latency = int((time.perf_counter() - started) * 1000)
            if resp.status_code == 200:
                models = [m.get("name") for m in resp.json().get("models", [])]
                present = self.model in models or f"{self.model}:latest" in models
                detail = (
                    "model available" if present else f"reachable, model '{self.model}' not pulled"
                )
                return ProviderHealth(self.id, self.model, present, detail, latency)
            return ProviderHealth(self.id, self.model, False, f"HTTP {resp.status_code}", latency)
        except (httpx.HTTPError, ValueError, TypeError, AttributeError, RecursionError) as exc:
            return ProviderHealth(
                self.id,
                self.model,
                False,
                f"provider health check failed ({type(exc).__name__})",
                int((time.perf_counter() - started) * 1000),
            )
