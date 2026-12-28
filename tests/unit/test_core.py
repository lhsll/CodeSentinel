"""Unit tests for core utilities: ids, errors, redaction, config, enums."""

from __future__ import annotations

from pathlib import Path

import pytest

from codesentinel.core.config import Settings
from codesentinel.core.enums import FINDING_TRANSITIONS, FindingStatus, Severity, Stage, StageStatus
from codesentinel.core.errors import ConfigError, NotFoundError, ProviderUnavailable, StageFailure
from codesentinel.core.ids import is_valid_id, new_id
from codesentinel.core.logging import RedactingFormatter, configure_logging, get_logger
from codesentinel.core.redaction import (
    SecretRegistry,
    redact,
    redact_obj,
    register_secret,
    secret_registry,
)


def test_ids_are_prefixed_sortable_and_validated():
    pid = new_id("project")
    assert pid.startswith("prj_")
    assert is_valid_id(pid)
    assert is_valid_id(pid, "project")
    assert not is_valid_id(pid, "task")
    assert not is_valid_id("nonsense")
    assert new_id("finding") != new_id("finding")


def test_error_hierarchy_and_serialization():
    err = NotFoundError("missing", details={"id": "x"})
    assert err.code == "not_found"
    assert err.http_status == 404
    assert err.to_dict() == {"code": "not_found", "message": "missing", "details": {"id": "x"}}
    sf = StageFailure("boom", stage="static_analysis", recoverable=True)
    assert sf.recoverable
    assert sf.stage == "static_analysis"
    assert ProviderUnavailable("down").http_status == 503


def test_severity_ordering_and_labels():
    assert Severity.P0.rank < Severity.P4.rank
    assert Severity.P1.label == "High"
    assert Severity.from_label("p0") is Severity.P0
    assert Severity.from_label("Critical") is Severity.P0
    with pytest.raises(ValueError):
        Severity.from_label("nope")


def test_finding_transition_table_is_consistent():
    for status in FindingStatus:
        assert status in FINDING_TRANSITIONS
    assert FindingStatus.VERIFIED in FINDING_TRANSITIONS[FindingStatus.FIXED]
    assert FindingStatus.DETECTED not in FINDING_TRANSITIONS[FindingStatus.VERIFIED]
    assert Stage.FINAL_REPORTING.value == "final_reporting"
    assert StageStatus.RECOVERABLE.value == "recoverable"


def test_redaction_patterns_and_registry():
    registry = SecretRegistry()
    registry.register("my-super-secret-value")
    registry.register("abc")  # too short to register
    text = "key=my-super-secret-value token sk-abcdefghijklmnop12345678 Authorization: Bearer abcdefghijklmnop"
    red = registry.redact(text)
    assert "my-super-secret-value" not in red
    assert "sk-abcdefghijklmnop12345678" not in red
    assert "Bearer abcdefghijklmnop" not in red
    assert "abc" not in registry.values()
    assert redact_obj({"a": ["sk-abcdefghijklmnop12345678"]}) == {"a": ["[REDACTED_KEY]"]}
    assert redact("plain text") == "plain text"
    pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIE...\n-----END RSA PRIVATE KEY-----"
    assert "PRIVATE KEY" not in redact(pem)


def test_global_secret_registry_used_by_redact():
    register_secret("global-secret-123456")
    assert "global-secret-123456" not in redact("value global-secret-123456 here")
    secret_registry().clear()


def test_settings_defaults_and_public_dict(tmp_path):
    s = Settings.load(overrides={"data_dir": str(tmp_path / "d")})
    assert s.resolved_database_url().startswith("sqlite:///")
    public = s.to_public_dict()
    assert public["data_dir"] == str((tmp_path / "d").resolve())
    assert public["repair"]["max_attempts_per_finding"] == 3
    assert s.provider_by_id("missing") is None
    s.ensure_dirs()
    assert (tmp_path / "d" / "reports").is_dir()


def test_settings_loads_yaml_env_and_expansion(tmp_path, monkeypatch):
    cfg = tmp_path / "codesentinel.yaml"
    cfg.write_text(
        """
data_dir: ${TEST_CS_DIR:-/tmp/unused-cs}
audit:
  max_ai_files: 3
models:
  providers:
    - id: fake
      type: openai
      base_url: http://127.0.0.1:9/v1
      api_key: ${TEST_CS_KEY}
      model: test-model
  routing:
    default: [fake]
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("TEST_CS_KEY", "sk-test-0123456789abcdef")
    monkeypatch.setenv("CODESENTINEL_DATA_DIR", str(tmp_path / "override"))
    s = Settings.load(cfg)
    assert s.audit.max_ai_files == 3
    assert s.models.providers[0].model == "test-model"
    assert s.models.providers[0].api_key is not None
    assert "sk-test" not in str(s.to_public_dict())
    assert s.models.providers[0].public_dict()["api_key_set"] is True
    assert s.resolved_data_dir() == (tmp_path / "override").resolve()
    assert "sk-test-0123456789abcdef" in s.secret_values()


def test_settings_rejects_missing_or_invalid_config(tmp_path):
    with pytest.raises(ConfigError):
        Settings.load(tmp_path / "does-not-exist.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("- not\n- a mapping\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        Settings.load(bad)
    broken = tmp_path / "broken.yaml"
    broken.write_text("audit:\n  max_files: not-a-number\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        Settings.load(broken)


def test_logging_redacts_secrets():
    register_secret("log-secret-value-xyz")
    formatter = RedactingFormatter("%(message)s")
    import logging

    record = logging.LogRecord(
        "codesentinel.test", logging.INFO, __file__, 1, "token=log-secret-value-xyz", (), None
    )
    assert "log-secret-value-xyz" not in formatter.format(record)
    configure_logging("DEBUG", json_output=True)
    log = get_logger("unit")
    log.info("hello sk-abcdefghijklmnop12345678")
    secret_registry().clear()
    assert Path(__file__).exists()
