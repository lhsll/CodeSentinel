"""Model output budgets apply even when an agent requests a larger answer."""

from __future__ import annotations

import pytest

from codesentinel.core.config import ModelProviderConfig, ModelsSettings
from codesentinel.providers import ChatMessage, ProviderRouter


@pytest.mark.parametrize(("requested", "expected"), [(2400, 800), (200, 200), (None, 800)])
async def test_role_output_limit(fake_llm, requested, expected):
    fake_llm.set_json({"summary": "fixture", "findings": []})
    config = ModelProviderConfig(
        id="test",
        type="openai_compatible",
        model="sample",
        base_url=fake_llm.base_url,
        max_tokens=800,
        max_retries=0,
    )
    router = ProviderRouter(ModelsSettings(providers=[config]))
    await router.complete("quality", messages=[ChatMessage("user", "test")], max_tokens=requested)
    assert fake_llm.requests_to("/chat/completions")[-1]["body"]["max_tokens"] == expected
