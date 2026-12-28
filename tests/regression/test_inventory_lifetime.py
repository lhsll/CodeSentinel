"""Synthetic file lifecycle and default data minimisation contracts."""

import os

import pytest

from codesentinel.analyzers.rulekit import RuleContext
from codesentinel.scanner import walk_project


def test_recreated_file_at_same_timestamp_does_not_share_evidence(tmp_path):
    path = tmp_path / "maths.py"
    path.write_text("x = 1\n")
    stamp = path.stat().st_mtime_ns
    old = walk_project(tmp_path).files[0]
    assert old.read_text() == "x = 1\n"
    path.write_text("x = 2\n")
    os.utime(path, ns=(stamp, stamp))
    current = walk_project(tmp_path).files[0]
    assert old.sha256 != current.sha256
    assert current.read_text() == "x = 2\n"
    with pytest.raises(OSError, match="changed"):
        old.read_text()


def test_per_file_ast_cache_with_multiple_inventories(tmp_path):
    path = tmp_path / "module.py"
    path.write_text("answer = 1")
    context = RuleContext()
    old = walk_project(tmp_path).files[0]
    tree = context.tree(old)
    assert context.tree(old) is tree
    path.write_text("answer = 42")
    new = walk_project(tmp_path).files[0]
    assert context.tree(new) is not tree


def test_ignore_non_source_local_metadata_by_default(tmp_path):
    for name in (
        ".env",
        ".env.dev",
        ".netrc",
        ".npmrc",
        "placeholder.key",
        "LOCAL.P12",
        "fixture.py",
    ):
        (tmp_path / name).write_text("placeholder\n")
    assert [entry.rel_path for entry in walk_project(tmp_path).files] == ["fixture.py"]
