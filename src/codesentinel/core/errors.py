"""Exception hierarchy. Every failure surfaced to users maps to one of these."""

from __future__ import annotations

from typing import Any


class CodeSentinelError(Exception):
    """Base error. ``code`` is stable and machine-readable."""

    code = "internal_error"
    http_status = 500

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


class ConfigError(CodeSentinelError):
    code = "config_error"
    http_status = 400


class NotFoundError(CodeSentinelError):
    code = "not_found"
    http_status = 404


class ConflictError(CodeSentinelError):
    code = "conflict"
    http_status = 409


class ValidationError(CodeSentinelError):
    code = "validation_error"
    http_status = 422


class PolicyError(CodeSentinelError):
    """An operation was refused by an explicit security policy."""

    code = "policy_denied"
    http_status = 403


class ProviderError(CodeSentinelError):
    code = "provider_error"
    http_status = 502


class ProviderUnavailable(ProviderError):
    code = "provider_unavailable"
    http_status = 503


class ProviderTimeout(ProviderError):
    code = "provider_timeout"
    http_status = 504


class StructuredOutputError(ProviderError):
    code = "structured_output_invalid"
    http_status = 502


class AgentError(CodeSentinelError):
    code = "agent_error"
    http_status = 500


class SandboxError(CodeSentinelError):
    code = "sandbox_error"
    http_status = 500


class SandboxTimeout(SandboxError):
    code = "sandbox_timeout"
    http_status = 504


class PatchError(CodeSentinelError):
    code = "patch_error"
    http_status = 422


class PatchConflict(PatchError):
    code = "patch_conflict"
    http_status = 409


class GitError(CodeSentinelError):
    code = "git_error"
    http_status = 500


class TestRunnerError(CodeSentinelError):
    code = "test_runner_error"
    http_status = 500


class WorkflowError(CodeSentinelError):
    code = "workflow_error"
    http_status = 500


class StageFailure(CodeSentinelError):
    """A workflow stage failed. ``recoverable`` marks transient failures."""

    code = "stage_failed"
    http_status = 500

    def __init__(
        self,
        message: str,
        *,
        stage: str = "",
        recoverable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, details=details)
        self.stage = stage
        self.recoverable = recoverable


class StorageError(CodeSentinelError):
    code = "storage_error"
    http_status = 500


class StorageUnavailable(StorageError):
    code = "storage_unavailable"
    http_status = 503
