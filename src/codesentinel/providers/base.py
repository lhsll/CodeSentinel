"""Unified model provider interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ChatMessage:
    role: str  # "user" | "assistant"
    content: str


@dataclass
class CompletionRequest:
    model: str
    messages: list[ChatMessage]
    system: str | None = None
    temperature: float = 0.1
    max_tokens: int = 2048
    timeout_s: float = 60.0
    json_mode: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass
class CompletionResponse:
    text: str
    model: str
    provider_id: str
    usage: TokenUsage = field(default_factory=TokenUsage)
    latency_ms: int = 0
    finish_reason: str | None = None
    degraded: bool = False


@dataclass
class ProviderHealth:
    provider_id: str
    model: str
    reachable: bool
    detail: str = ""
    latency_ms: int = 0


class ModelProvider(ABC):
    """Every provider implementation converts to/from this interface."""

    id: str
    type: str
    model: str
    temperature: float = 0.1
    timeout_s: float = 60.0
    max_retries: int = 2
    max_tokens: int = 2048

    @abstractmethod
    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        """Send one completion request. Must raise ProviderError subclasses on failure."""

    async def health(self) -> ProviderHealth:
        import time

        started = time.perf_counter()
        try:
            resp = await self.complete(
                CompletionRequest(
                    model=self.model,
                    messages=[ChatMessage(role="user", content="Reply with the single word: pong")],
                    temperature=0.0,
                    max_tokens=8,
                    timeout_s=min(self.timeout_s, 20.0),
                    json_mode=False,
                )
            )
            return ProviderHealth(
                provider_id=self.id,
                model=resp.model,
                reachable=True,
                detail=(resp.text or "").strip()[:40],
                latency_ms=int((time.perf_counter() - started) * 1000),
            )
        except Exception as exc:
            return ProviderHealth(
                provider_id=self.id,
                model=self.model,
                reachable=False,
                detail=f"{type(exc).__name__}: {exc}"[:200],
                latency_ms=int((time.perf_counter() - started) * 1000),
            )
