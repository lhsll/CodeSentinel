"""Model provider abstraction: OpenAI-compatible, Anthropic, DeepSeek, Ollama."""

from codesentinel.providers.base import (
    ChatMessage,
    CompletionRequest,
    CompletionResponse,
    ModelProvider,
    ProviderHealth,
    TokenUsage,
)
from codesentinel.providers.router import ProviderRouter, RoutedResponse, build_provider
from codesentinel.providers.structured import extract_json, validate_structured

__all__ = [
    "ChatMessage",
    "CompletionRequest",
    "CompletionResponse",
    "ModelProvider",
    "ProviderHealth",
    "ProviderRouter",
    "RoutedResponse",
    "TokenUsage",
    "build_provider",
    "extract_json",
    "validate_structured",
]
