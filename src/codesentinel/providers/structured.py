"""Structured (JSON) output extraction and Pydantic validation for model responses."""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, ValidationError

from codesentinel.core.errors import StructuredOutputError

_FENCE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.S)
_MAX_JSON_DEPTH = 64
_HARD_DECODE_ERROR = "model output JSON is too deeply nested or too large to decode"


def _too_deep(value: object) -> bool:
    """Iterative depth bound so hostile nesting never reaches pydantic or report code."""
    stack: list[tuple[object, int]] = [(value, 1)]
    while stack:
        item, depth = stack.pop()
        if depth > _MAX_JSON_DEPTH:
            return True
        if isinstance(item, dict):
            stack.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            stack.extend((child, depth + 1) for child in item)
    return False


def extract_json(text: str) -> Any:
    """Extract the first JSON object/array from model text (fences tolerated)."""
    if text is None:
        raise StructuredOutputError("empty model output")
    candidates: list[str] = [text.strip()]
    candidates.extend(m.group(1).strip() for m in _FENCE.finditer(text))
    decoder = json.JSONDecoder()
    for candidate in candidates:
        if not candidate:
            continue
        try:
            value = json.loads(candidate)
        except json.JSONDecodeError:
            pass
        except (RecursionError, ValueError):
            # Recursion or an oversized numeric literal is not recoverable text noise.
            raise StructuredOutputError(_HARD_DECODE_ERROR) from None
        else:
            if _too_deep(value):
                raise StructuredOutputError(_HARD_DECODE_ERROR)
            return value
        # Scan for the first decodable JSON value. Syntax noise stays recoverable,
        # but a hard decode failure is fatal: never rescan thousands of open brackets.
        for idx, ch in enumerate(candidate):
            if ch in "{[":
                try:
                    value, _ = decoder.raw_decode(candidate[idx:])
                except json.JSONDecodeError:
                    continue
                except (RecursionError, ValueError):
                    raise StructuredOutputError(_HARD_DECODE_ERROR) from None
                if _too_deep(value):
                    raise StructuredOutputError(_HARD_DECODE_ERROR)
                return value
    raise StructuredOutputError("model output did not contain valid JSON")


def validate_structured[T: BaseModel](text: str, schema: type[T]) -> T:
    data = extract_json(text)
    if not isinstance(data, dict):
        raise StructuredOutputError(
            f"expected a JSON object for {schema.__name__}, got {type(data).__name__}"
        )
    try:
        return schema.model_validate(data)
    except ValidationError as exc:
        raise StructuredOutputError(
            f"model output failed {schema.__name__} validation: {exc.error_count()} error(s)"
        ) from exc
