"""Common completion envelope. Never surface remote error bodies as diagnostics."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx

from codesentinel.core.errors import ProviderError, ProviderUnavailable
from codesentinel.providers.base import CompletionResponse, TokenUsage


def _tokens(value: object) -> int:
    if value is None:
        return 0
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        value = int(value)
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 2**31 - 1:
        raise ValueError("unexpected token count")
    return value


def parse_completion(
    response: httpx.Response,
    provider_id: str,
    model: str,
    latency_ms: int,
    read: Callable[[dict[str, Any]], tuple[object, object, object, object]],
) -> CompletionResponse:
    status = response.status_code
    if status == 429 or status >= 500:
        raise ProviderUnavailable(f"provider {provider_id} unavailable (HTTP {status})")
    if not response.is_success:
        raise ProviderError(f"provider {provider_id} returned HTTP {status}")
    try:
        data = response.json()
        if not isinstance(data, dict):
            raise TypeError
        text, incoming, outgoing, reason = read(data)
        name = data.get("model") or model
        if not isinstance(name, str) or not isinstance(text, str) or not text.strip():
            raise TypeError
        if reason is not None and not isinstance(reason, str):
            raise TypeError
        usage = TokenUsage(input_tokens=_tokens(incoming), output_tokens=_tokens(outgoing))
    except (AttributeError, ValueError, KeyError, IndexError, TypeError, RecursionError):
        raise ProviderError(f"provider {provider_id} returned an unexpected payload") from None
    return CompletionResponse(
        text=text,
        model=name,
        provider_id=provider_id,
        usage=usage,
        latency_ms=latency_ms,
        finish_reason=reason,
    )
