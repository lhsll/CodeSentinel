"""Edge cases for the repair engine, strategies, patch utilities and workflow repair rounds."""

from __future__ import annotations

import pytest

from codesentinel.agents.base import AgentResult
from codesentinel.agents.schemas import RepairOutput, ReviewOutput
from codesentinel.core.config import (
    AuditSettings,
    ModelProviderConfig,
    ModelsSettings,
    RepairSettings,
)
from codesentinel.core.enums import AgentStatus, FindingCategory, Severity, ValidationMethod
from codesentinel.core.errors import GitError
from codesentinel.core.models import CodeLocation, Evidence, FindingDraft
from codesentinel.providers.router import ProviderRouter
from codesentinel.repair.engine import RepairEngine
from codesentinel.repair.patch import apply_patch, check_patch, make_unified_diff, normalize_diff
from codesentinel.repair.strategies import apply_strategy
from codesentinel.repair.worktree import WorktreeManager
from codesentinel.sandbox.runner import SandboxPolicy, SandboxRunner
from codesentinel.testing.runner import TestRunner


def draft(rule_id: str, line: int, path: str = "app.py", **kw) -> FindingDraft:
    base = {
        "rule_id": rule_id,
        "title": "t",
        "category": FindingCategory.BUG,
        "severity": Severity.P2,
        "confidence": 0.9,
        "location": CodeLocation(path=path, line=line),
        "message": "m",
        "source": "rules",
        "validation_method": ValidationMethod.STATIC_AST,
    }
    base.update(kw)
    return FindingDraft(**base)


def make_engine(tmp_path, router=None, **repair_kw) -> RepairEngine:
    settings = RepairSettings(**{"max_attempts_per_finding": 1, "run_tests": False, **repair_kw})
    sandbox = SandboxRunner(allow_unshare_probe=False)
    policy = SandboxPolicy(timeout_s=60)
    return RepairEngine(
        settings=settings,
        audit_settings=AuditSettings(),
        sandbox=sandbox,
        test_runner=TestRunner(sandbox, policy),
        router=router or ProviderRouter(ModelsSettings(providers=[])),
        worktrees=WorktreeManager(tmp_path / "wt"),
        sandbox_policy=policy,
    )


async def test_engine_skips_when_disabled(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "app.py").write_text("x = 1\n", encoding="utf-8")
    engine = make_engine(tmp_path, enabled=False)
    outcome = await engine.repair(
        draft("CS-B003", 1), project_root=root, task_id="t", has_tests=False, test_command=None
    )
    assert outcome.status == "skipped"
    assert "disabled" in outcome.message


async def test_engine_reports_worktree_creation_failure(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "app.py").write_text("if x == None:\n    pass\n", encoding="utf-8")
    engine = make_engine(tmp_path)

    def boom(*args, **kwargs):
        raise GitError("git worktree add failed")

    engine.worktrees.create = boom  # type: ignore[method-assign]
    outcome = await engine.repair(
        draft("CS-B003", 1), project_root=root, task_id="t", has_tests=False, test_command=None
    )
    assert outcome.status == "failed"
    assert "cannot create worktree" in outcome.message


async def test_engine_deterministic_strategy_mismatch_without_model(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "app.py").write_text("x = 1\n", encoding="utf-8")  # no None comparison on line 1
    engine = make_engine(tmp_path)
    outcome = await engine.repair(
        draft("CS-B003", 1), project_root=root, task_id="t", has_tests=False, test_command=None
    )
    assert outcome.status == "failed"
    att = outcome.attempts[0]
    assert att.strategy == "no_patch"
    assert att.status == "failed"
    assert "no None comparison" in (att.error or "")


async def test_engine_model_returns_no_patch(tmp_path, fake_llm):
    root = tmp_path / "p"
    root.mkdir()
    (root / "app.py").write_text(
        "def f(p):\n    fh = open(p)\n    return fh.read()\n", encoding="utf-8"
    )
    fake_llm.set_json(
        {"analysis": "I cannot fix this", "unified_diff": "", "summary": "", "confidence": 0.1}
    )
    router = ProviderRouter(
        ModelsSettings(
            providers=[
                ModelProviderConfig(
                    id="fake",
                    type="openai",
                    base_url=fake_llm.base_url,
                    api_key="k",
                    model="m",
                    max_retries=0,
                    timeout_s=10,
                )
            ]
        )
    )
    engine = make_engine(tmp_path, router=router)
    outcome = await engine.repair(
        draft("CS-B005", 2), project_root=root, task_id="t", has_tests=False, test_command=None
    )
    assert outcome.status == "failed"
    assert outcome.attempts[0].status == "failed"
    assert "cannot fix" in (outcome.attempts[0].error or "").lower()


async def test_engine_treats_failed_review_agent_as_rejection(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "app.py").write_text("if x == None:\n    pass\n", encoding="utf-8")
    engine = make_engine(tmp_path)

    class FailingReviewer:
        async def run(self, inp, ctx):
            return AgentResult(
                agent="review",
                status=AgentStatus.FAILED,
                output=ReviewOutput(verdict="approve", reasons=[], checks={}),
                error="reviewer crashed",
            )

    engine.review_agent = FailingReviewer()  # type: ignore[assignment]
    outcome = await engine.repair(
        draft("CS-B003", 1), project_root=root, task_id="t", has_tests=False, test_command=None
    )
    assert outcome.status == "failed"
    assert outcome.attempts[0].status == "rejected"
    assert "reviewer crashed" in (outcome.attempts[0].error or "")


async def test_engine_treats_failed_repair_agent_as_error(tmp_path, fake_llm):
    root = tmp_path / "p"
    root.mkdir()
    (root / "app.py").write_text(
        "def f(p):\n    fh = open(p)\n    return fh.read()\n", encoding="utf-8"
    )
    router = ProviderRouter(
        ModelsSettings(
            providers=[
                ModelProviderConfig(
                    id="fake",
                    type="openai",
                    base_url=fake_llm.base_url,
                    api_key="k",
                    model="m",
                    max_retries=0,
                    timeout_s=10,
                )
            ]
        )
    )
    engine = make_engine(tmp_path, router=router)

    class FailingRepairAgent:
        async def run(self, inp, ctx):
            return AgentResult(
                agent="repair",
                status=AgentStatus.FAILED,
                output=RepairOutput(),
                error="model crashed",
            )

    engine.repair_agent = FailingRepairAgent()  # type: ignore[assignment]
    outcome = await engine.repair(
        draft("CS-B005", 2), project_root=root, task_id="t", has_tests=False, test_command=None
    )
    assert outcome.status == "failed"
    assert "model crashed" in (outcome.attempts[0].error or "")


@pytest.mark.parametrize(
    ("baseline", "after", "expected"),
    [
        (None, {"status": "timeout"}, (False, "failed")),
        (None, {"status": "error"}, (False, "failed")),
        (None, {"status": "passed"}, (False, "failed")),
        ({"status": "passed", "passed": 1}, {"status": "passed", "passed": 1}, (True, "passed")),
        ({"status": "passed", "passed": 2}, {"status": "passed", "passed": 1}, (False, "failed")),
        (None, {"status": "no_tests"}, (True, "no_tests")),
        (None, {"status": "failed"}, (False, "failed")),
        (
            {"status": "failed", "failed": 2, "errors": 0, "passed": 3},
            {"status": "failed", "failed": 1, "errors": 0, "passed": 4},
            (False, "failed"),
        ),
        (
            {"status": "failed", "failed": 1, "errors": 0, "passed": 3},
            {"status": "failed", "failed": 2, "errors": 0, "passed": 2},
            (False, "failed"),
        ),
        ({"status": "passed"}, {"status": "weird"}, (False, "failed")),
    ],
)
def test_compare_tests_branches(baseline, after, expected):
    assert RepairEngine._compare_tests(baseline, after) == expected


def test_strategy_edge_cases():
    assert (
        apply_strategy("CS-B003", "x = 1\n", draft("CS-B003", 99)).new_text is None
    )  # line out of range
    assert apply_strategy("CS-B002", "x = 1\n", draft("CS-B002", 99)).new_text is None
    assert apply_strategy("CS-Q007", "x = 1\n", draft("CS-Q007", 99)).new_text is None
    assert apply_strategy("CS-Q001", "x = 1\n", draft("CS-Q001", 99)).new_text is None
    # Mutable default given as list() call is normalised to a list literal.
    res = apply_strategy("CS-B001", "def f(a=list()):\n    return a\n", draft("CS-B001", 1))
    assert "a=None" in res.new_text
    assert "a = []" in res.new_text
    # Unused import removal falls back to parsing the message when no ast evidence exists.
    res2 = apply_strategy(
        "CS-Q001", "import os\nx = 1\n", draft("CS-Q001", 1, message="Import 'os' is never used.")
    )
    assert res2.new_text == "x = 1\n"
    assert (
        apply_strategy(
            "CS-Q001", "import os\nx = 1\n", draft("CS-Q001", 1, message="no name here")
        ).new_text
        is None
    )
    # Multi-line mutable default is refused rather than producing a broken patch.
    assert (
        apply_strategy(
            "CS-B001", "def f(a={\n    'x': 1,\n}):\n    return a\n", draft("CS-B001", 1)
        ).new_text
        is None
    )
    # Non-import line for the unused-import rule.
    assert (
        apply_strategy(
            "CS-Q001",
            "x = 1\n",
            draft(
                "CS-Q001", 1, evidence=[Evidence(kind="ast", description="e", data={"name": "os"})]
            ),
        ).new_text
        is None
    )


def test_patch_edge_cases(tmp_path):
    # Files without trailing newlines still produce an applicable patch.
    (tmp_path / "a.py").write_text("x = 1", encoding="utf-8")
    diff = make_unified_diff("a.py", "x = 1", "x = 2")
    assert diff.startswith("--- a/a.py\n+++ b/a.py\n")
    ok, msg = apply_patch(tmp_path, diff)
    assert ok, msg
    assert (tmp_path / "a.py").read_text() == "x = 2"
    # CRLF input and leading chatter are normalised.
    raw = "Sure, here is the diff:\r\n--- app.py\r\n+++ app.py\r\n@@ -1 +1 @@\r\n-a\r\n+b\r\n"
    norm = normalize_diff(raw, "app.py")
    assert "\r" not in norm
    assert norm.startswith("--- a/app.py")
    assert check_patch(tmp_path, "not a diff")[0] is False
