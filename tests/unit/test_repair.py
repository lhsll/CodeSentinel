"""Repair tests: deterministic strategies, patch handling, worktrees and the repair engine loop."""

from __future__ import annotations

import json

from codesentinel.core.config import (
    AuditSettings,
    ModelProviderConfig,
    ModelsSettings,
    RepairSettings,
)
from codesentinel.core.enums import FindingCategory, Severity, ValidationMethod
from codesentinel.core.models import CodeLocation, Evidence, FindingDraft
from codesentinel.providers.router import ProviderRouter
from codesentinel.repair.engine import RepairEngine
from codesentinel.repair.patch import (
    apply_patch,
    check_patch,
    diff_files,
    diff_line_counts,
    make_unified_diff,
    normalize_diff,
    patch_stats,
)
from codesentinel.repair.strategies import (
    STRATEGIES,
    apply_strategy,
    get_strategy,
    supports_autofix,
)
from codesentinel.repair.worktree import WorktreeManager, worktree_changed_files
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


# ---- strategies -------------------------------------------------------------
def test_strategy_catalog():
    assert set(STRATEGIES) == {"CS-B001", "CS-B002", "CS-B003", "CS-Q001", "CS-Q007"}
    assert supports_autofix("CS-B001")
    assert not supports_autofix("CS-S001")
    assert get_strategy("CS-S001") is None
    assert apply_strategy("CS-S001", "x = 1\n", draft("CS-S001", 1)) is None


def test_fix_mutable_default_argument():
    src = "def add(item, items=[]):\n    items.append(item)\n    return items\n"
    res = apply_strategy("CS-B001", src, draft("CS-B001", 1))
    assert (
        res.new_text
        == "def add(item, items=None):\n    if items is None:\n        items = []\n    items.append(item)\n    return items\n"
    )


def test_fix_mutable_default_after_docstring_and_kwonly():
    src = 'def f(items=dict(), *, cache={}):\n    """Doc."""\n    return items, cache\n'
    res = apply_strategy("CS-B001", src, draft("CS-B001", 1))
    assert "items=None" in res.new_text
    assert "cache=None" in res.new_text
    assert res.new_text.index('"""Doc."""') < res.new_text.index("if items is None:")
    assert "if cache is None:\n        cache = {}" in res.new_text


def test_fix_mutable_default_noop_cases():
    assert (
        apply_strategy("CS-B001", "def f(x=None):\n    return x\n", draft("CS-B001", 1)).new_text
        is None
    )
    assert apply_strategy("CS-B001", "x = 1\n", draft("CS-B001", 1)).new_text is None
    multiline = "def f(x={\n    'a': 1,\n}):\n    return x\n"
    assert apply_strategy("CS-B001", multiline, draft("CS-B001", 1)).new_text is None


def test_fix_bare_except_and_comments():
    res = apply_strategy("CS-B002", "try:\n    run()\nexcept:\n    handle()\n", draft("CS-B002", 3))
    assert "except Exception:" in res.new_text
    assert (
        apply_strategy(
            "CS-B002", "try:\n    run()\nexcept ValueError:\n    pass\n", draft("CS-B002", 3)
        ).new_text
        is None
    )
    res_comment = apply_strategy(
        "CS-B002", "try:\n    run()\nexcept:  # noqa\n    pass\n", draft("CS-B002", 3)
    )
    assert "except Exception:  # noqa" in res_comment.new_text


def test_fix_none_comparisons():
    src = "def f(x, y):\n    if x == None:\n        return 1\n    if y != None:\n        return 2\n    if None == x:\n        return 3\n"
    assert "if x is None:" in apply_strategy("CS-B003", src, draft("CS-B003", 2)).new_text
    assert "if y is not None:" in apply_strategy("CS-B003", src, draft("CS-B003", 4)).new_text
    assert "if None is x:" in apply_strategy("CS-B003", src, draft("CS-B003", 6)).new_text
    assert apply_strategy("CS-B003", "x = 1\n", draft("CS-B003", 1)).new_text is None


def test_fix_unused_import_variants():
    src = "import os\nimport json\n\nprint(json.dumps({}))\n"
    ev = [Evidence(kind="ast", description="rule evidence", data={"name": "os"})]
    res = apply_strategy("CS-Q001", src, draft("CS-Q001", 1, evidence=ev))
    assert res.new_text == "import json\n\nprint(json.dumps({}))\n"

    multi = "import os, sys\nprint(sys.argv)\n"
    res2 = apply_strategy(
        "CS-Q001",
        multi,
        draft("CS-Q001", 1, evidence=[Evidence(kind="ast", description="e", data={"name": "os"})]),
    )
    assert res2.new_text == "import sys\nprint(sys.argv)\n"

    from_src = "from pathlib import Path, PurePath\nprint(Path('.'))\n"
    res3 = apply_strategy(
        "CS-Q001",
        from_src,
        draft(
            "CS-Q001",
            1,
            evidence=[Evidence(kind="ast", description="e", data={"name": "PurePath"})],
        ),
    )
    assert res3.new_text == "from pathlib import Path\nprint(Path('.'))\n"

    alias_src = "from os import path as p\nprint(1)\n"
    res4 = apply_strategy(
        "CS-Q001",
        alias_src,
        draft("CS-Q001", 1, evidence=[Evidence(kind="ast", description="e", data={"name": "p"})]),
    )
    assert res4.new_text == "print(1)\n"

    complex_src = "from x import (\n    a,\n    b,\n)\nprint(a)\n"
    assert (
        apply_strategy(
            "CS-Q001",
            complex_src,
            draft(
                "CS-Q001", 1, evidence=[Evidence(kind="ast", description="e", data={"name": "b"})]
            ),
        ).new_text
        is None
    )
    assert apply_strategy("CS-Q001", "x = 1\n", draft("CS-Q001", 1)).new_text is None


def test_fix_open_encoding_variants():
    assert (
        apply_strategy("CS-Q007", "f = open(p)\n", draft("CS-Q007", 1)).new_text
        == "f = open(p, encoding='utf-8')\n"
    )
    assert apply_strategy("CS-Q007", "f = open(p, 'rb')\n", draft("CS-Q007", 1)).new_text is None
    assert (
        apply_strategy("CS-Q007", "f = open(p, encoding='utf-8')\n", draft("CS-Q007", 1)).new_text
        is None
    )
    assert apply_strategy("CS-Q007", "f = open(\n    p,\n)\n", draft("CS-Q007", 1)).new_text is None
    assert apply_strategy("CS-Q007", "x = 1\n", draft("CS-Q007", 1)).new_text is None


# ---- patch utilities ----------------------------------------------------------
def test_make_and_apply_patch(tmp_path):
    (tmp_path / "app.py").write_text(
        "def f(x):\n    if x == None:\n        return 1\n", encoding="utf-8"
    )
    new = "def f(x):\n    if x is None:\n        return 1\n"
    diff = make_unified_diff("app.py", (tmp_path / "app.py").read_text(), new)
    assert diff_files(diff) == ["app.py"]
    assert diff_line_counts(diff) == (1, 1)
    assert patch_stats(diff)["lines_added"] == 1
    ok, msg = check_patch(tmp_path, diff)
    assert ok, msg
    ok, msg = apply_patch(tmp_path, diff)
    assert ok
    assert (tmp_path / "app.py").read_text() == new
    bad_ok, bad_msg = apply_patch(tmp_path, diff)
    assert not bad_ok
    assert bad_msg
    assert check_patch(tmp_path, "") == (False, "empty patch")


def test_normalize_diff_strips_fences_and_prefixes():
    raw = "```diff\n--- app.py\n+++ app.py\n@@ -1 +1 @@\n-a\n+b\n```\n"
    norm = normalize_diff(raw, "app.py")
    assert norm.startswith("--- a/app.py\n+++ b/app.py\n")
    assert norm.endswith("\n")
    assert normalize_diff("not a diff", "app.py") == "not a diff"
    git_style = "diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-a\n+b\n"
    assert normalize_diff(git_style, "app.py").startswith("diff --git")


# ---- worktree ------------------------------------------------------------------
def test_git_worktree_copies_dirty_state_and_cleans_up(git_project, tmp_path):
    root = git_project()
    manager = WorktreeManager(tmp_path / "wt")
    wt = manager.create(root, "tsk_1", "fnd_1")
    assert wt.is_git_worktree is True
    assert wt.path.is_dir()
    assert wt.path != root
    assert set(wt.dirty_files_copied) == {"app.py", "test_app.py"}
    assert "hi" in (wt.path / "app.py").read_text()  # uncommitted user edit preserved
    assert wt.baseline_commit
    assert len(wt.baseline_commit) == 40
    (wt.path / "app.py").write_text("# modified in worktree\n", encoding="utf-8")
    assert worktree_changed_files(wt) == ["app.py"]
    manager.reset(wt)
    assert "hi" in (wt.path / "app.py").read_text()
    manager.remove(wt)
    assert not wt.path.exists()
    # The original repository is untouched.
    assert "hi" in (root / "app.py").read_text()


def test_shadow_worktree_for_non_git_project(tmp_path):
    src = tmp_path / "plain"
    src.mkdir()
    (src / "a.txt").write_text("one", encoding="utf-8")
    (src / "node_modules").mkdir()
    (src / "node_modules" / "x.js").write_text("junk", encoding="utf-8")
    manager = WorktreeManager(tmp_path / "wt")
    wt = manager.create(src, "tsk_2", "fnd_2")
    assert wt.is_git_worktree is False
    assert (wt.path / "a.txt").read_text() == "one"
    assert not (wt.path / "node_modules").exists()
    assert wt.notes
    assert "shadow copy" in wt.notes[0]
    (wt.path / "a.txt").write_text("two", encoding="utf-8")
    assert worktree_changed_files(wt) == ["a.txt"]
    manager.reset(wt)
    assert (wt.path / "a.txt").read_text() == "one"
    manager.remove(wt)
    assert not wt.path.exists()


def test_keep_worktrees_option(tmp_path):
    src = tmp_path / "plain2"
    src.mkdir()
    (src / "a.txt").write_text("one", encoding="utf-8")
    manager = WorktreeManager(tmp_path / "wt", keep_worktrees=True)
    wt = manager.create(src, "t", "f")
    manager.remove(wt)
    assert wt.path.exists()


# ---- engine ----------------------------------------------------------------------
def make_engine(tmp_path, router: ProviderRouter | None = None, **repair_kw) -> RepairEngine:
    settings = RepairSettings(**{"max_attempts_per_finding": 2, "run_tests": True, **repair_kw})
    sandbox = SandboxRunner(allow_unshare_probe=False)
    policy = SandboxPolicy(timeout_s=120)
    return RepairEngine(
        settings=settings,
        audit_settings=AuditSettings(),
        sandbox=sandbox,
        test_runner=TestRunner(sandbox, policy),
        router=router or ProviderRouter(ModelsSettings(providers=[])),
        worktrees=WorktreeManager(tmp_path / "wt"),
        sandbox_policy=policy,
    )


async def test_engine_fixes_finding_and_verifies_with_tests(git_project, tmp_path):
    root = git_project()
    engine = make_engine(tmp_path)
    finding = draft("CS-B003", 2)
    collected = []
    outcome = await engine.repair(
        finding,
        project_root=root,
        task_id="tsk_e1",
        has_tests=True,
        test_command=["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        on_attempt=collected.append,
    )
    assert outcome.status == "succeeded"
    assert outcome.verified is True
    assert len(outcome.attempts) == 1
    assert len(collected) == 1
    att = outcome.attempts[0]
    assert att.generator == "deterministic"
    assert att.applied
    assert not att.rolled_back
    assert att.review["verdict"] == "approve"
    assert [t["kind"] for t in att.tests] == ["regression"]
    assert att.baseline is not None
    assert att.baseline["status"] == "passed"
    assert att.regression == {"ok": True, "status": "passed"}
    assert "== None" in (root / "app.py").read_text()  # original workspace untouched


async def test_new_invocation_retries_rule_without_spending_empty_attempts(git_project, tmp_path):
    root = git_project()
    original = (root / "app.py").read_bytes()
    engine = make_engine(tmp_path, max_attempts_per_finding=2)
    kwargs = {
        "project_root": root,
        "task_id": "tsk_retry",
        "has_tests": True,
        "test_command": ["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider"],
    }
    # Simulate a temporarily unavailable runner, then restore the real fixture tests.
    blocked = {**kwargs, "test_command": ["codesentinel-missing-runner"]}
    first = await engine.repair(draft("CS-B003", 2), **blocked)
    assert [(a.attempt_no, a.status) for a in first.attempts] == [(1, "rolled_back")]
    assert first.verified is False
    second = await engine.repair(draft("CS-B003", 2), previous_count=1, **kwargs)
    assert second.verified is True
    assert [(a.attempt_no, a.strategy) for a in second.attempts] == [(2, "rule:CS-B003")]
    assert (root / "app.py").read_bytes() == original


async def test_engine_rolls_back_when_tests_fail(tmp_path):
    root = tmp_path / "buggy-default"
    root.mkdir()
    (root / "app.py").write_text(
        "def add(x, items=[]):\n    items.append(x)\n    return items\n", encoding="utf-8"
    )
    (root / "test_app.py").write_text(
        "from app import add\n\n\ndef test_reuses_list():\n    assert add(1) == [1]\n    assert add(2) == [1, 2]\n",
        encoding="utf-8",
    )
    engine = make_engine(tmp_path, max_attempts_per_finding=1)
    outcome = await engine.repair(
        draft("CS-B001", 1),
        project_root=root,
        task_id="tsk_e2",
        has_tests=True,
        test_command=["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider"],
    )
    assert outcome.status == "failed"
    assert outcome.verified is False
    att = outcome.attempts[0]
    assert att.status == "rolled_back"
    assert att.rolled_back is True
    assert "regression tests failed" in (att.error or "")
    assert "items=[]" in (root / "app.py").read_text()


async def test_engine_rejects_patch_when_reviewer_vetoes(git_project, tmp_path):
    root = git_project()
    engine = make_engine(tmp_path, max_attempts_per_finding=1)

    class VetoReviewer:
        async def run(self, inp, ctx):
            from codesentinel.agents.base import AgentResult
            from codesentinel.agents.schemas import ReviewOutput
            from codesentinel.core.enums import AgentStatus

            return AgentResult(
                agent="review",
                status=AgentStatus.SUCCEEDED,
                output=ReviewOutput(verdict="reject", reasons=["too risky"], checks={}),
            )

    engine.review_agent = VetoReviewer()  # type: ignore[assignment]
    outcome = await engine.repair(
        draft("CS-B003", 2), project_root=root, task_id="tsk_e3", has_tests=False, test_command=None
    )
    assert outcome.status == "failed"
    assert outcome.verified is False
    assert outcome.attempts[0].status == "rejected"
    assert outcome.attempts[0].rolled_back is True
    assert "too risky" in (outcome.attempts[0].error or "")


async def test_engine_uses_model_patch_for_rules_without_strategy(fake_llm, tmp_path):
    root = tmp_path / "model-proj"
    root.mkdir()
    (root / "app.py").write_text(
        "import os\n\n\ndef f(p):\n    handle = open(p)\n    data = handle.read()\n    return data\n",
        encoding="utf-8",
    )
    (root / "test_app.py").write_text(
        "from app import f\n\n\ndef test_f(tmp_path):\n    p = tmp_path / 'x.txt'\n    p.write_text('ok')\n    assert f(str(p)) == 'ok'\n",
        encoding="utf-8",
    )
    fixed = "import os\n\n\ndef f(p):\n    with open(p, encoding='utf-8') as handle:\n        return handle.read()\n"
    diff = make_unified_diff("app.py", (root / "app.py").read_text(), fixed)

    def responder(body, path):
        prompt = body["messages"][-1]["content"]
        if "unified diff" in prompt:
            return json.dumps(
                {
                    "analysis": "use context manager",
                    "unified_diff": diff,
                    "summary": "with open",
                    "confidence": 0.8,
                }
            )
        return json.dumps({"verdict": "approve", "reasons": [], "risk_notes": []})

    fake_llm.content_fn = responder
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
    engine = make_engine(tmp_path, router=router, max_attempts_per_finding=1)
    outcome = await engine.repair(
        draft("CS-B005", 5, title="Unclosed resource"),
        project_root=root,
        task_id="tsk_e4",
        has_tests=True,
        test_command=["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider"],
    )
    assert outcome.status == "succeeded"
    assert outcome.verified is True
    att = outcome.attempts[0]
    assert att.generator == "model"
    assert att.applied
    assert "== None" not in (root / "app.py").read_text()
    assert (
        "with open(p, encoding='utf-8')" not in (root / "app.py").read_text()
    )  # original file untouched
    assert "handle = open(p)" in (root / "app.py").read_text()
    assert att.review["model_used"] is True


async def test_engine_skips_without_strategy_or_model(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    engine = make_engine(tmp_path)
    outcome = await engine.repair(
        draft("CS-S001", 1), project_root=root, task_id="tsk_e5", has_tests=False, test_command=None
    )
    assert outcome.status == "skipped"
    assert "no deterministic strategy" in outcome.message


async def test_engine_reports_missing_target_file(tmp_path):
    root = tmp_path / "p2"
    root.mkdir()
    engine = make_engine(tmp_path)
    outcome = await engine.repair(
        draft("CS-B003", 1, path="missing.py"),
        project_root=root,
        task_id="tsk_e6",
        has_tests=False,
        test_command=None,
    )
    assert outcome.status == "failed"
    assert "not found" in outcome.message


async def test_engine_retries_model_after_rejected_patch(fake_llm, tmp_path):
    root = tmp_path / "retry-proj"
    root.mkdir()
    (root / "app.py").write_text(
        "import os\n\n\ndef f(p):\n    handle = open(p)\n    data = handle.read()\n    return data\n",
        encoding="utf-8",
    )
    fixed = "import os\n\n\ndef f(p):\n    with open(p, encoding='utf-8') as handle:\n        return handle.read()\n"
    good_diff = make_unified_diff("app.py", (root / "app.py").read_text(), fixed)
    calls = {"n": 0}

    def responder(body, path):
        prompt = body["messages"][-1]["content"]
        if "unified diff" in prompt:
            calls["n"] += 1
            if calls["n"] == 1:
                bad_fixed = "import os\n\n\ndef f(p):\n    with open(p) as h:\n        return eval(h.read())\n"
                bad_diff = make_unified_diff("app.py", (root / "app.py").read_text(), bad_fixed)
                return json.dumps(
                    {
                        "analysis": "bad",
                        "unified_diff": bad_diff,
                        "summary": "bad",
                        "confidence": 0.4,
                    }
                )
            return json.dumps(
                {
                    "analysis": "good",
                    "unified_diff": good_diff,
                    "summary": "good",
                    "confidence": 0.9,
                }
            )
        return json.dumps({"verdict": "approve", "reasons": [], "risk_notes": []})

    fake_llm.content_fn = responder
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
    engine = make_engine(tmp_path, router=router, max_attempts_per_finding=3)
    outcome = await engine.repair(
        draft("CS-B005", 5), project_root=root, task_id="tsk_e7", has_tests=False, test_command=None
    )
    assert outcome.status == "succeeded"
    assert [a.status for a in outcome.attempts] == ["rejected", "succeeded"]
    assert outcome.attempts[0].rolled_back is True
    # The second model call receives feedback about the rejected attempt.
    prompts = [
        r["body"]["messages"][-1]["content"] for r in fake_llm.requests_to("/chat/completions")
    ]
    assert any("Previous failed attempts" in p for p in prompts)
