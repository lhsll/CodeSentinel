"""Provider factory, routing, retry, fallback and circuit breaker."""

from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass
from typing import Any

import httpx

from codesentinel.core.config import ModelProviderConfig, ModelsSettings
from codesentinel.core.errors import (
    ProviderError,
    ProviderTimeout,
    ProviderUnavailable,
)
from codesentinel.core.logging import get_logger
from codesentinel.core.redaction import redact
from codesentinel.providers.anthropic import AnthropicProvider
from codesentinel.providers.base import (
    ChatMessage,
    CompletionRequest,
    CompletionResponse,
    ModelProvider,
    ProviderHealth,
)
from codesentinel.providers.ollama import OllamaProvider
from codesentinel.providers.openai_compat import OpenAICompatibleProvider

log = get_logger(__name__)


def build_provider(
    cfg: ModelProviderConfig, transport: httpx.AsyncBaseTransport | None = None
) -> ModelProvider:
    api_key = cfg.api_key.get_secret_value() if cfg.api_key else None
    common: dict[str, Any] = {
        "provider_id": cfg.id,
        "base_url": cfg.base_url,
        "api_key": api_key,
        "model": cfg.model,
        "temperature": cfg.temperature,
        "timeout_s": cfg.timeout_s,
        "max_retries": cfg.max_retries,
        "max_tokens": cfg.max_tokens,
        "headers": cfg.headers,
        "transport": transport,
    }
    if cfg.type == "anthropic":
        return AnthropicProvider(**common)
    if cfg.type == "ollama":
        return OllamaProvider(**common)
    return OpenAICompatibleProvider(provider_type=cfg.type, **common)


@dataclass
class RoutedResponse:
    response: CompletionResponse
    attempts: int = 1
    fallback_used: bool = False


@dataclass
class _CircuitState:
    failures: int = 0
    opened_at: float | None = None


class ProviderRouter:
    """Chooses providers per agent role and applies retry/fallback/circuit breaking."""

    def __init__(
        self, settings: ModelsSettings, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.settings = settings
        self.transport = transport
        self._providers: dict[str, ModelProvider] = {}
        self._configs: dict[str, ModelProviderConfig] = {}
        self._circuits: dict[str, _CircuitState] = {}
        self._skipped: dict[str, str] = {}
        self._build()

    def _build(self) -> None:
        for cfg in self.settings.providers:
            if not cfg.enabled:
                self._skipped[cfg.id] = "disabled in configuration"
                continue
            if cfg.type not in ("ollama", "openai_compatible") and not cfg.api_key:
                self._skipped[cfg.id] = "api_key not configured"
                continue
            self._providers[cfg.id] = build_provider(cfg, self.transport)
            self._configs[cfg.id] = cfg

    @property
    def available_ids(self) -> list[str]:
        return list(self._providers)

    def has_providers(self) -> bool:
        return bool(self._providers)

    def candidates(self, role: str) -> list[ModelProvider]:
        routes = self.settings.routing
        ids = routes.get(role, routes.get("default"))
        if ids is None:
            return list(self._providers.values())
        # A configured destination list is a boundary, not a preference.
        return [self._providers[i] for i in dict.fromkeys(ids) if i in self._providers]

    def _circuit_open(self, provider_id: str) -> bool:
        state = self._circuits.get(provider_id)
        if state is None or state.opened_at is None:
            return False
        if time.monotonic() - state.opened_at >= self.settings.circuit_breaker_cooldown_s:
            # Cooldown elapsed: allow a half-open trial.
            state.opened_at = None
            state.failures = 0
            return False
        return True

    def _record_failure(self, provider_id: str) -> None:
        state = self._circuits.setdefault(provider_id, _CircuitState())
        state.failures += 1
        if state.failures >= self.settings.circuit_breaker_threshold:
            state.opened_at = time.monotonic()
            log.warning("circuit opened for provider %s", provider_id)

    def _record_success(self, provider_id: str) -> None:
        self._circuits[provider_id] = _CircuitState()

    async def complete(
        self,
        role: str,
        *,
        messages: list[ChatMessage],
        system: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = True,
        metadata: dict[str, str] | None = None,
    ) -> RoutedResponse:
        candidates = self.candidates(role)
        if not candidates:
            raise ProviderUnavailable(
                "no model provider is configured or available",
                details={"skipped": self._skipped},
            )
        errors: list[str] = []
        total_attempts = 0
        for index, provider in enumerate(candidates):
            if self._circuit_open(provider.id):
                errors.append(f"{provider.id}: cooling down")
                continue
            cfg = self._configs[provider.id]
            attempts_allowed = 1 + max(0, cfg.max_retries)
            for attempt in range(attempts_allowed):
                total_attempts += 1
                request = CompletionRequest(
                    model=cfg.model,
                    messages=messages,
                    system=system,
                    temperature=cfg.temperature if temperature is None else temperature,
                    max_tokens=cfg.max_tokens
                    if max_tokens is None
                    else min(max_tokens, cfg.max_tokens),
                    timeout_s=cfg.timeout_s,
                    json_mode=json_mode,
                    metadata=metadata or {},
                )
                try:
                    response = await provider.complete(request)
                    self._record_success(provider.id)
                    return RoutedResponse(
                        response=response, attempts=total_attempts, fallback_used=index > 0
                    )
                except ProviderError as exc:
                    errors.append(f"{provider.id}: {exc.message}")
                    if isinstance(exc, ProviderTimeout):
                        log.warning("provider %s timeout (attempt %d)", provider.id, attempt + 1)
                    elif isinstance(exc, ProviderUnavailable):
                        log.warning("provider %s unavailable: %s", provider.id, exc.message)
                    else:
                        # Auth / protocol errors will not improve by retrying the same provider.
                        self._record_failure(provider.id)
                        break
                    self._record_failure(provider.id)
                    if attempt + 1 < attempts_allowed and not self._circuit_open(provider.id):
                        await asyncio.sleep(min(0.2 * (2**attempt) + random.uniform(0, 0.1), 2.0))  # noqa: S311 - jitter only
                        if not self._circuit_open(provider.id):
                            continue
                    break
                except Exception as exc:  # unexpected bug in a provider implementation
                    errors.append(f"{provider.id}: {type(exc).__name__}")
                    log.error("provider %s failed with %s", provider.id, type(exc).__name__)
                    self._record_failure(provider.id)
                    break
        raise ProviderUnavailable(
            "all model providers failed",
            details={"errors": [redact(e) for e in errors], "attempts": total_attempts},
        )

    async def health(self) -> list[ProviderHealth]:
        results: list[ProviderHealth] = []
        for provider in self._providers.values():
            results.append(await provider.health())
        for pid, reason in self._skipped.items():
            results.append(
                ProviderHealth(provider_id=pid, model="", reachable=False, detail=reason)
            )
        return results

    def status(self) -> dict[str, object]:
        return {
            "available": self.available_ids,
            "skipped": dict(self._skipped),
            "routing": self.settings.routing,
            "circuits": {
                pid: {"failures": st.failures, "open": st.opened_at is not None}
                for pid, st in self._circuits.items()
            },
        }
