"""Application settings: defaults < config file < environment < explicit overrides."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from codesentinel.core.errors import ConfigError
from codesentinel.core.redaction import register_secret

_ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
DEFAULT_CONFIG_NAMES = ("codesentinel.yaml", "codesentinel.yml")


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):

        def repl(m: re.Match[str]) -> str:
            name, default = m.group(1), m.group(2)
            return os.environ.get(name, default if default is not None else "")

        return _ENV_REF.sub(repl, value)
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], val)
        else:
            out[key] = val
    return out


class ModelProviderConfig(BaseModel):
    id: str
    type: Literal["openai", "anthropic", "deepseek", "ollama", "openai_compatible"] = "openai"
    base_url: str | None = None
    api_key: SecretStr | None = None
    model: str
    temperature: float = Field(default=0.1, ge=0.0, le=2.0)
    timeout_s: float = Field(default=60.0, gt=0, le=600)
    max_retries: int = Field(default=2, ge=0, le=5)
    max_tokens: int = Field(default=2048, ge=16, le=200_000)
    enabled: bool = True
    headers: dict[str, str] = Field(default_factory=dict)

    @field_validator("base_url")
    @classmethod
    def clean_url(cls, url: str | None) -> str | None:
        from urllib.parse import urlsplit

        if url:
            v = urlsplit(url)
            if (
                not v.hostname
                or v.username is not None
                or v.password is not None
                or v.query
                or v.fragment
                or (
                    v.scheme != "https"
                    and not (v.scheme == "http" and v.hostname in {"localhost", "127.0.0.1", "::1"})
                )
            ):
                raise ValueError(
                    "expected HTTPS endpoint or loopback HTTP; no credentials/query/fragment"
                )
        return url

    def public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "base_url": self.base_url,
            "model": self.model,
            "temperature": self.temperature,
            "timeout_s": self.timeout_s,
            "max_retries": self.max_retries,
            "max_tokens": self.max_tokens,
            "enabled": self.enabled,
            "api_key_set": bool(self.api_key and self.api_key.get_secret_value()),
        }


class ModelsSettings(BaseModel):
    providers: list[ModelProviderConfig] = Field(default_factory=list)
    routing: dict[str, list[str]] = Field(default_factory=dict)
    circuit_breaker_threshold: int = Field(default=3, ge=1, le=20)
    circuit_breaker_cooldown_s: float = Field(default=60.0, ge=0)

    @field_validator("providers")
    @classmethod
    def unique_providers(cls, providers: list[ModelProviderConfig]) -> list[ModelProviderConfig]:
        if len({p.id for p in providers}) != len(providers) or any(
            not p.id.strip() for p in providers
        ):
            raise ValueError("provider IDs must be nonempty and unique")
        return providers


class AuditSettings(BaseModel):
    max_files: int = Field(default=5000, ge=1)
    max_file_bytes: int = Field(default=1_000_000, ge=1024)
    max_ai_files: int = Field(default=12, ge=0, le=200)
    max_ai_findings: int = Field(default=60, ge=0)
    severity_threshold: str = "P4"
    ignore_patterns: list[str] = Field(default_factory=list)
    enabled_analyzers: list[str] = Field(default_factory=list)
    disabled_rules: list[str] = Field(default_factory=list)
    test_file_patterns: list[str] = Field(
        default_factory=lambda: [
            "tests/**",
            "test_*.py",
            "*_test.py",
            "*.test.ts",
            "*.test.tsx",
            "*.spec.ts",
            "*.spec.tsx",
            "*.test.js",
            "*.spec.js",
            "**/__tests__/**",
        ]
    )


class RepairSettings(BaseModel):
    enabled: bool = True
    max_attempts_per_finding: int = Field(default=3, ge=1, le=10)
    max_findings_per_run: int = Field(default=5, ge=0, le=100)
    min_severity: str = "P3"
    run_tests: bool = True
    require_review: bool = True
    allow_ai_patches: bool = True
    max_patch_lines: int = Field(default=200, ge=1)
    keep_worktrees: bool = False


class SandboxSettings(BaseModel):
    cpu_seconds: int = Field(default=180, ge=1)
    memory_mb: int = Field(default=1024, ge=64)
    file_size_mb: int = Field(default=128, ge=1)
    timeout_s: float = Field(default=300.0, gt=0)
    allow_network: bool = False
    max_output_bytes: int = Field(default=200_000, ge=1024)
    require_network_isolation: bool = False
    allowed_env: list[str] = Field(
        default_factory=lambda: ["PATH", "LANG", "LC_ALL", "TERM", "HOME", "TMPDIR"]
    )


class WorkflowSettings(BaseModel):
    stage_timeout_s: float = Field(default=600.0, gt=0)
    max_stage_retries: int = Field(default=1, ge=0, le=5)


class PluginSettings(BaseModel):
    dirs: list[str] = Field(default_factory=list)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CODESENTINEL_", env_nested_delimiter="__", extra="ignore"
    )

    data_dir: Path = Field(
        default_factory=lambda: Path.home() / ".local" / "share" / "codesentinel"
    )
    database_url: str | None = None
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8765, ge=1, le=65535)
    log_level: str = "INFO"
    log_json: bool = False
    config_file: str | None = None
    models: ModelsSettings = Field(default_factory=ModelsSettings)
    audit: AuditSettings = Field(default_factory=AuditSettings)
    repair: RepairSettings = Field(default_factory=RepairSettings)
    sandbox: SandboxSettings = Field(default_factory=SandboxSettings)
    workflow: WorkflowSettings = Field(default_factory=WorkflowSettings)
    plugins: PluginSettings = Field(default_factory=PluginSettings)

    @field_validator("data_dir")
    @classmethod
    def _expand_data_dir(cls, v: Path) -> Path:
        return Path(os.path.expanduser(str(v)))

    # ---- derived values -------------------------------------------------
    def resolved_data_dir(self) -> Path:
        return Path(os.path.expanduser(str(self.data_dir))).resolve()

    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        db_path = self.resolved_data_dir() / "codesentinel.db"
        return f"sqlite:///{db_path}"

    def database_label(self) -> str:
        return _mask_db_url(self.resolved_database_url())

    def ensure_dirs(self) -> Path:
        data_dir = self.resolved_data_dir()
        for sub in ("", "workspaces", "reports", "logs", "plugins", "exports"):
            (data_dir / sub).mkdir(parents=True, exist_ok=True)
        return data_dir

    def secret_values(self) -> list[str]:
        values = []
        for p in self.models.providers:
            if p.api_key:
                values.append(p.api_key.get_secret_value())
            values.extend(p.headers.values())
        return [v for v in values if v]

    def register_secrets(self) -> None:
        for value in self.secret_values():
            register_secret(value)

    def provider_by_id(self, provider_id: str) -> ModelProviderConfig | None:
        for p in self.models.providers:
            if p.id == provider_id:
                return p
        return None

    # ---- loading --------------------------------------------------------
    @classmethod
    def load(
        cls,
        config_path: str | Path | None = None,
        overrides: dict[str, Any] | None = None,
    ) -> Settings:
        path = cls.discover_config_file(config_path)
        data: dict[str, Any] = {}
        if path is not None:
            data = cls._read_yaml(path)
        if overrides:
            data = _deep_merge(data, overrides)
        env_overrides = cls._env_overrides()
        data = _deep_merge(data, env_overrides)
        try:
            settings = cls(**data)
        except Exception:  # pydantic ValidationError -> ConfigError
            raise ConfigError("invalid configuration; check field types and bounds") from None
        if path is not None:
            settings.config_file = str(path)
        settings.register_secrets()
        return settings

    @staticmethod
    def discover_config_file(config_path: str | Path | None) -> Path | None:
        if config_path:
            p = Path(os.path.expanduser(str(config_path)))
            if not p.exists():
                raise ConfigError(f"config file not found: {p}")
            return p
        env_path = os.environ.get("CODESENTINEL_CONFIG")
        if env_path:
            p = Path(os.path.expanduser(env_path))
            if not p.exists():
                raise ConfigError(f"config file not found: {p}")
            return p
        # Repository contents are data, never control-plane configuration.
        user_cfg = Path.home() / ".config" / "codesentinel" / "config.yaml"
        if user_cfg.exists():
            return user_cfg
        return None

    @staticmethod
    def _read_yaml(path: Path) -> dict[str, Any]:
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except (OSError, UnicodeError, yaml.YAMLError):
            raise ConfigError(f"cannot parse config file {path}") from None
        if not isinstance(raw, dict):
            raise ConfigError(f"config file {path} must contain a mapping at top level")
        return _expand_env(raw)

    @staticmethod
    def _env_overrides() -> dict[str, Any]:
        overrides: dict[str, Any] = {}
        for key in ("DATA_DIR", "DATABASE_URL", "API_HOST", "API_PORT", "LOG_LEVEL", "LOG_JSON"):
            val = os.environ.get(f"CODESENTINEL_{key}")
            if val is not None:
                overrides[key.lower()] = val
        return overrides

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "data_dir": str(self.resolved_data_dir()),
            "database_url": self.database_label(),
            "api_host": self.api_host,
            "api_port": self.api_port,
            "log_level": self.log_level,
            "config_file": self.config_file,
            "models": {
                "providers": [p.public_dict() for p in self.models.providers],
                "routing": self.models.routing,
                "circuit_breaker_threshold": self.models.circuit_breaker_threshold,
                "circuit_breaker_cooldown_s": self.models.circuit_breaker_cooldown_s,
            },
            "audit": self.audit.model_dump(),
            "repair": self.repair.model_dump(),
            "sandbox": self.sandbox.model_dump(),
            "workflow": self.workflow.model_dump(),
            "plugins": self.plugins.model_dump(),
        }


def _mask_db_url(url: str) -> str:
    # Preserve SQLite's leading slashes, but never echo optional connection properties.
    label = url.partition("?")[0].partition("#")[0]
    scheme, sep, rest = label.partition("://")
    if not sep or not re.fullmatch(r"[A-Za-z][A-Za-z0-9.+-]*", scheme):
        return "***"
    if "@" in rest:
        return f"{scheme}://***@{rest.rsplit('@', 1)[1]}"
    return label
