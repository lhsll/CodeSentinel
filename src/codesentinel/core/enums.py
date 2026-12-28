"""Shared enums used across the domain, storage, API and CLI layers."""

from __future__ import annotations

from enum import StrEnum


class Severity(StrEnum):
    P0 = "P0"  # Critical
    P1 = "P1"  # High
    P2 = "P2"  # Medium
    P3 = "P3"  # Low
    P4 = "P4"  # Info

    @property
    def rank(self) -> int:
        return _SEVERITY_ORDER[self]

    @property
    def label(self) -> str:
        return _SEVERITY_LABEL[self]

    @classmethod
    def from_label(cls, value: str) -> Severity:
        v = value.strip().upper()
        if v in cls.__members__:
            return cls[v]
        for sev, label in _SEVERITY_LABEL.items():
            if label.upper() == v:
                return sev
        raise ValueError(f"unknown severity: {value!r}")


_SEVERITY_ORDER = {
    Severity.P0: 0,
    Severity.P1: 1,
    Severity.P2: 2,
    Severity.P3: 3,
    Severity.P4: 4,
}
_SEVERITY_LABEL = {
    Severity.P0: "Critical",
    Severity.P1: "High",
    Severity.P2: "Medium",
    Severity.P3: "Low",
    Severity.P4: "Info",
}


class FindingStatus(StrEnum):
    DETECTED = "detected"
    CONFIRMED = "confirmed"
    FIX_PLANNED = "fix_planned"
    FIXED = "fixed"
    VERIFIED = "verified"
    FAILED = "failed"
    UNRESOLVED = "unresolved"
    SUPPRESSED = "suppressed"


# Allowed forward transitions for Finding status. History is always recorded.
FINDING_TRANSITIONS: dict[FindingStatus, frozenset[FindingStatus]] = {
    FindingStatus.DETECTED: frozenset(
        {FindingStatus.CONFIRMED, FindingStatus.UNRESOLVED, FindingStatus.SUPPRESSED}
    ),
    FindingStatus.CONFIRMED: frozenset(
        {FindingStatus.FIX_PLANNED, FindingStatus.UNRESOLVED, FindingStatus.SUPPRESSED}
    ),
    FindingStatus.FIX_PLANNED: frozenset(
        {FindingStatus.FIXED, FindingStatus.FAILED, FindingStatus.UNRESOLVED}
    ),
    FindingStatus.FIXED: frozenset({FindingStatus.VERIFIED, FindingStatus.FAILED}),
    FindingStatus.VERIFIED: frozenset({FindingStatus.FIXED, FindingStatus.UNRESOLVED}),
    FindingStatus.FAILED: frozenset(
        {FindingStatus.CONFIRMED, FindingStatus.UNRESOLVED, FindingStatus.SUPPRESSED}
    ),
    FindingStatus.UNRESOLVED: frozenset({FindingStatus.CONFIRMED, FindingStatus.SUPPRESSED}),
    FindingStatus.SUPPRESSED: frozenset({FindingStatus.DETECTED, FindingStatus.CONFIRMED}),
}


class FindingCategory(StrEnum):
    BUG = "bug"
    SECURITY = "security"
    PERFORMANCE = "performance"
    QUALITY = "quality"
    ARCHITECTURE = "architecture"
    DEPENDENCY = "dependency"
    TYPE = "type"


class ValidationMethod(StrEnum):
    STATIC_AST = "static_ast"
    STATIC_TOOL = "static_tool"
    STATIC_PATTERN = "static_pattern"
    DYNAMIC_TEST = "dynamic_test"
    MODEL_REVIEW = "model_review"
    UNVERIFIED = "unverified"


class Stage(StrEnum):
    INITIALIZE = "initialize"
    PROJECT_DISCOVERY = "project_discovery"
    PROJECT_UNDERSTANDING = "project_understanding"
    STATIC_ANALYSIS = "static_analysis"
    AI_AUDIT = "ai_audit"
    FINDING_VALIDATION = "finding_validation"
    FINDING_DEDUPLICATION = "finding_deduplication"
    SEVERITY_ASSESSMENT = "severity_assessment"
    REPAIR_PLANNING = "repair_planning"
    PATCH_GENERATION = "patch_generation"
    PATCH_VALIDATION = "patch_validation"
    ISOLATED_EXECUTION = "isolated_execution"
    REGRESSION_TESTING = "regression_testing"
    INDEPENDENT_REVIEW = "independent_review"
    FINAL_REPORTING = "final_reporting"


STAGE_ORDER: tuple[Stage, ...] = tuple(Stage)


class StageStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMEOUT = "timeout"
    RECOVERABLE = "recoverable"
    SKIPPED = "skipped"


TERMINAL_STAGE_STATUSES = frozenset(
    {StageStatus.SUCCEEDED, StageStatus.SKIPPED, StageStatus.FAILED, StageStatus.TIMEOUT}
)


class TaskStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class RepairStatus(StrEnum):
    PLANNED = "planned"
    PATCH_GENERATED = "patch_generated"
    PATCH_VALIDATED = "patch_validated"
    APPLIED = "applied"
    EXECUTED = "executed"
    TESTS_PASSED = "tests_passed"
    TESTS_SKIPPED = "tests_skipped"
    REVIEWED = "reviewed"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    REJECTED = "rejected"
    ROLLED_BACK = "rolled_back"


class AgentStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMEOUT = "timeout"
    DEGRADED = "degraded"
    SKIPPED = "skipped"


class EventType(StrEnum):
    PROJECT_REGISTERED = "project.registered"
    TASK_CREATED = "task.created"
    TASK_STATUS = "task.status"
    STAGE_STARTED = "stage.started"
    STAGE_FINISHED = "stage.finished"
    AGENT_STARTED = "agent.started"
    AGENT_FINISHED = "agent.finished"
    FINDING_CREATED = "finding.created"
    FINDING_STATUS = "finding.status"
    REPAIR_STARTED = "repair.started"
    REPAIR_FINISHED = "repair.finished"
    REPORT_GENERATED = "report.generated"
    SANDBOX_COMMAND = "sandbox.command"
    PROVIDER_CALL = "provider.call"
    WARNING = "warning"
    ERROR = "error"


class Language(StrEnum):
    PYTHON = "python"
    JAVASCRIPT = "javascript"
    TYPESCRIPT = "typescript"
    GO = "go"
    JAVA = "java"
    RUST = "rust"
    C = "c"
    CPP = "cpp"
    CSHARP = "csharp"
    RUBY = "ruby"
    PHP = "php"
    SHELL = "shell"
    HTML = "html"
    CSS = "css"
    SQL = "sql"
    YAML = "yaml"
    JSON = "json"
    MARKDOWN = "markdown"
    DOCKERFILE = "dockerfile"
    OTHER = "other"


class PluginKind(StrEnum):
    ANALYZER = "analyzer"
    RULE_PACK = "rule_pack"
    PROVIDER = "provider"
    REPORTER = "reporter"
    TEST_RUNNER = "test_runner"
