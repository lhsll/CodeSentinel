"""0.2.5: hostile model JSON must fail as a sanitized StructuredOutputError, never recurse or hang."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest

from codesentinel.agents.analysts import BugHunterAgent
from codesentinel.agents.base import AgentContext
from codesentinel.agents.schemas import ModelAnalysisResponse
from codesentinel.core.errors import StructuredOutputError
from codesentinel.providers.base import CompletionResponse, TokenUsage
from codesentinel.providers.structured import extract_json, validate_structured

DEEP_ARRAY = "[" * 20000 + "]" * 20000
DEEP_OBJECT = '{"a":' * 5000 + "1" + "}" * 5000
HUGE_INT = '{"summary": ' + "9" * 5000 + ', "findings": []}'
HOSTILE = {
    "deep-array-plain": DEEP_ARRAY,
    "deep-array-fenced": f"```json\n{DEEP_ARRAY}\n```",
    "deep-array-prefixed": "Here is the JSON:\n" + DEEP_ARRAY,
    "deep-object-plain": DEEP_OBJECT,
    "deep-object-fenced": f"```json\n{DEEP_OBJECT}\n```",
    "deep-object-prefixed": "Result follows: " + DEEP_OBJECT,
    "huge-int-plain": HUGE_INT,
    "huge-int-fenced": f"```json\n{HUGE_INT}\n```",
    "huge-int-prefixed": "Result: " + HUGE_INT,
    "huge-int-array": "[" + "9" * 5000 + "]",
}


@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_hostile_json_is_a_sanitized_structured_error_without_scan_blowup(name: str) -> None:
    text = HOSTILE[name]
    started = time.monotonic()
    with pytest.raises(StructuredOutputError) as caught:
        validate_structured(text, ModelAnalysisResponse)
    assert time.monotonic() - started < 2.0
    message = str(caught.value)
    assert "[" * 8 not in message
    assert "9" * 8 not in message
    with pytest.raises(StructuredOutputError) as raw:
        extract_json(text)
    assert type(raw.value) is StructuredOutputError


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"a": 1}', {"a": 1}),
        ('Answer:\n```json\n{"a": [1, {"b": 2}]}\n```\nThanks', {"a": [1, {"b": 2}]}),
        ('```JSON\n{"a": "x"}\n```', {"a": "x"}),
        ('```\n{"a": "x"}\n```', {"a": "x"}),
        ('```python\n{"a": "x"}\n```', {"a": "x"}),
        ('Note {not json at all} then {"ok": true} done', {"ok": True}),
        ('decoy {broken} then:\n```json\n{"ok": 1}\n```', {"ok": 1}),
        ('noise [1, 2] and then {"late": 3}', [1, 2]),
    ],
)
def test_ordinary_extraction_and_fence_fallback_still_work(text: str, expected: object) -> None:
    assert extract_json(text) == expected


def test_plain_unparseable_text_is_unchanged_error() -> None:
    with pytest.raises(StructuredOutputError, match="did not contain valid JSON"):
        extract_json("sorry, I could not review that")
    with pytest.raises(StructuredOutputError, match="empty"):
        extract_json(None)  # type: ignore[arg-type]


class _Routed:
    def __init__(self, text: str) -> None:
        self.attempts = 1
        self.response = CompletionResponse(
            text=text,
            model="fake-model",
            provider_id="fake",
            usage=TokenUsage(input_tokens=3, output_tokens=2),
            latency_ms=1,
            finish_reason="stop",
        )


class _FakeRouter:
    """Duck-typed router: no sockets, no providers, no network and no inference."""

    def __init__(self, replies: list[str]) -> None:
        self.replies = replies
        self.calls = 0

    def has_providers(self) -> bool:
        return True

    async def complete(self, role: str, **_: object) -> _Routed:
        text = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        return _Routed(text)


def _ctx(router: _FakeRouter) -> AgentContext:
    return AgentContext(task_id="tsk_structured", project_root=Path("/nonexistent"), router=router)  # type: ignore[arg-type]


def test_agent_retries_once_then_degrades_on_hostile_reply() -> None:
    router = _FakeRouter([DEEP_ARRAY, HUGE_INT])
    parsed, info = asyncio.run(
        BugHunterAgent().call_model(_ctx(router), prompt="p", schema=ModelAnalysisResponse)
    )
    assert router.calls == 2
    assert parsed is None
    assert info.ok is False
    assert info.error == "model output JSON is too deeply nested or too large to decode"
    assert "9" * 20 not in (info.error or "")
    assert "[" * 20 not in (info.error or "")


def test_agent_recovers_when_repair_reply_is_valid_json() -> None:
    router = _FakeRouter([DEEP_OBJECT, '{"summary": "ok", "findings": []}'])
    parsed, info = asyncio.run(
        BugHunterAgent().call_model(_ctx(router), prompt="p", schema=ModelAnalysisResponse)
    )
    assert router.calls == 2
    assert parsed is not None
    assert parsed.summary == "ok"
    assert info.ok is True
    assert info.tokens_in == 6
    assert info.tokens_out == 4
