"""Local diagnostics: explicit networking, one observation, consistent safe display."""

from __future__ import annotations

import json

import pytest

from codesentinel.core.config import Settings
from codesentinel.services.container import build_container


@pytest.mark.parametrize(
    ("source", "display"),
    [
        ("sqlite:////tmp/project.db", "sqlite:////tmp/project.db"),
        ("sqlite:////tmp/project.db?mode=ro", "sqlite:////tmp/project.db"),
        (
            "postgresql+psycopg://reader:demo@db.local/name?application_name=fixture#more",
            "postgresql+psycopg://***@db.local/name",
        ),
    ],
)
async def test_diagnostics_and_config_share_database_label(container, source, display):
    # No connection is made to these labels. The service already has its test DB.
    container.settings.database_url = source
    assert container.config.get_public()["database_url"] == display
    result = await container.system.doctor()
    assert next(c["detail"] for c in result["checks"] if c["name"] == "database") == display


async def test_one_health_observation_is_shared(tmp_path, fake_llm):
    settings = Settings(
        data_dir=tmp_path / "control",
        models={
            "providers": [
                {
                    "id": "unit",
                    "api_key": "fixture",
                    "model": "local",
                    "base_url": fake_llm.base_url,
                }
            ]
        },
    )
    app = build_container(settings, load_plugins=False)
    try:
        assert (await app.system.doctor())["providers"] == []
        assert not fake_llm.requests
        for status in (200, 503):
            fake_llm.status_override = [status]
            count = len(fake_llm.requests)
            response = await app.system.doctor(check_providers=True)
            assert len(fake_llm.requests) == count + 1
            assert fake_llm.requests[-1]["path"] == "/v1/models"
            data = json.loads(json.dumps(response))
            [provider] = data["providers"]
            assert provider["reachable"] is (status == 200)
            check = next(c for c in data["checks"] if c["name"] == "provider:unit")
            assert check["status"] == ("ok" if provider["reachable"] else "warn")
            assert f"({provider['latency_ms']} ms)" in check["detail"]
    finally:
        app.close()
