"""Pydantic input/output schemas for every agent."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from codesentinel.core.enums import Severity
from codesentinel.core.models import FindingDraft


class ArchitectureRisk(BaseModel):
    title: str
    detail: str
    severity: Severity = Severity.P3
    modules: list[str] = Field(default_factory=list)


class ArchitectureInput(BaseModel):
    project_name: str
    primary_language: str
    languages: dict[str, int] = Field(default_factory=dict)
    ecosystems: list[str] = Field(default_factory=list)
    total_modules: int = 0
    total_edges: int = 0
    cycles: list[list[str]] = Field(default_factory=list)
    layers: dict[str, list[str]] = Field(default_factory=dict)
    hubs: list[dict[str, object]] = Field(default_factory=list)
    external_packages: dict[str, int] = Field(default_factory=dict)
    entry_points: list[str] = Field(default_factory=list)
    has_tests: bool = False
    test_frameworks: list[str] = Field(default_factory=list)
    build_scripts: list[str] = Field(default_factory=list)


class ModelArchitectureRisk(BaseModel):
    title: str = Field(max_length=200)
    detail: str = Field(max_length=1000)
    severity: Severity = Severity.P3
    modules: list[str] = Field(default_factory=list, max_length=20)


class ModelArchitectureResponse(BaseModel):
    summary: str = Field(default="", max_length=2000)
    risks: list[ModelArchitectureRisk] = Field(default_factory=list, max_length=10)
    recommendations: list[str] = Field(default_factory=list, max_length=10)


class ArchitectureOutput(BaseModel):
    summary: str = ""
    risks: list[ArchitectureRisk] = Field(default_factory=list)
    strengths: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    degraded: bool = False


class FileContext(BaseModel):
    path: str
    language: str
    content: str
    truncated: bool = False


class FindingBrief(BaseModel):
    rule_id: str
    title: str
    category: str
    severity: Severity
    file_path: str
    line: int = 1
    message: str
    snippet: str | None = None
    root_cause: str | None = None
    trigger_condition: str | None = None
    impact: str | None = None
    remediation: str | None = None


class AnalysisInput(BaseModel):
    files: list[FileContext] = Field(default_factory=list)
    existing_findings: list[FindingBrief] = Field(default_factory=list)
    focus: str = ""


class ModelFinding(BaseModel):
    title: str = Field(max_length=200)
    file_path: str
    line: int = Field(default=1, ge=1)
    severity: Severity = Severity.P2
    confidence: float = Field(default=0.6, ge=0.0, le=1.0)
    message: str = Field(max_length=1500)
    root_cause: str = Field(default="", max_length=1000)
    trigger_condition: str = Field(default="", max_length=800)
    impact: str = Field(default="", max_length=800)
    remediation: str = Field(default="", max_length=1000)
    snippet: str = Field(default="", max_length=400)
    cwe: str | None = None


class ModelAnalysisResponse(BaseModel):
    summary: str = Field(default="", max_length=1500)
    findings: list[ModelFinding] = Field(default_factory=list, max_length=25)


class AnalysisOutput(BaseModel):
    findings: list[FindingDraft] = Field(default_factory=list)
    rejected: list[dict[str, object]] = Field(default_factory=list)
    summary: str = ""
    notes: list[str] = Field(default_factory=list)
    degraded: bool = False
    provider_id: str | None = None
    model_name: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0


class RepairInput(BaseModel):
    finding: FindingBrief
    file_path: str
    file_content: str
    related_files: list[FileContext] = Field(default_factory=list)
    previous_attempts: list[dict[str, object]] = Field(default_factory=list)
    max_patch_lines: int = 200


class ModelRepairResponse(BaseModel):
    analysis: str = Field(default="", max_length=2000)
    unified_diff: str = Field(default="", max_length=20000)
    summary: str = Field(default="", max_length=500)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)


class RepairOutput(BaseModel):
    analysis: str = ""
    patch: str | None = None
    summary: str = ""
    confidence: float = 0.0
    degraded: bool = False
    provider_id: str | None = None
    model_name: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0


class TestInput(BaseModel):
    __test__ = False
    workdir: str
    command: list[str]
    timeout_s: float = 300.0
    kind: str = "regression"


class TestOutput(BaseModel):
    status: str = "error"  # passed | failed | no_tests | error | timeout
    exit_code: int | None = None
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    duration_ms: int = 0
    excerpt: str = ""
    command: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class ReviewInput(BaseModel):
    finding: FindingBrief
    diff: str
    file_path: str
    before: str
    after: str | None = None
    test_status: str = "not_run"
    max_patch_lines: int = 200
    extra_changed_files: list[str] = Field(default_factory=list)


class ModelReviewResponse(BaseModel):
    verdict: Literal["approve", "reject"]
    reasons: list[str] = Field(default_factory=list, max_length=10)
    risk_notes: list[str] = Field(default_factory=list, max_length=10)


class ReviewOutput(BaseModel):
    verdict: Literal["approve", "reject"] = "reject"
    reasons: list[str] = Field(default_factory=list)
    checks: dict[str, bool] = Field(default_factory=dict)
    risk_notes: list[str] = Field(default_factory=list)
    model_used: bool = False
    degraded: bool = False


class PlanInput(BaseModel):
    project_name: str
    has_tests: bool
    test_command: list[str] | None = None
    source_files: int = 0
    has_git: bool = False
    ai_requested: bool = True
    repair_requested: bool = False
    provider_available: bool = False
    max_ai_files: int = 12


class PlanOutput(BaseModel):
    stages: list[str] = Field(default_factory=list)
    ai_enabled: bool = False
    repair_enabled: bool = False
    degraded: bool = False
    notes: list[str] = Field(default_factory=list)
    ai_target_files: list[str] = Field(default_factory=list)
