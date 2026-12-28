"""Structured (JSON) output extraction and Pydantic validation for model responses."""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, ValidationError

from codesentinel.core.errors import StructuredOutputError

_FENCE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.S)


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
            return json.loads(candidate)
        except json.JSONDecodeError:
            pass
        # Scan for the first decodable JSON value.
        for idx, ch in enumerate(candidate):
            if ch in "{[":
                try:
                    obj, _ = decoder.raw_decode(candidate[idx:])
                    return obj
                except json.JSONDecodeError:
                    continue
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
