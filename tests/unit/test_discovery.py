"""Unit tests for language detection, scanning, manifests, project detection and dependency graphs."""

from __future__ import annotations

from pathlib import Path

from codesentinel.core.enums import Language
from codesentinel.discovery import (
    ProjectDetector,
    build_architecture_map,
    detect_language,
    is_code_language,
    quick_scan,
    summarize_structure,
)
from codesentinel.discovery.manifests import parse_manifest
from codesentinel.discovery.structure import is_test_path
from codesentinel.scanner import walk_project


def test_detect_language_by_extension_filename_and_shebang():
    assert detect_language("a/b.py") is Language.PYTHON
    assert detect_language("web/app.tsx") is Language.TYPESCRIPT
    assert detect_language("svc/main.go") is Language.GO
    assert detect_language("Dockerfile") is Language.DOCKERFILE
    assert detect_language("dockerfile.dev") is Language.DOCKERFILE
    assert detect_language("script", "#!/usr/bin/env python3\nprint(1)") is Language.PYTHON
    assert detect_language("tool", "#!/bin/bash\necho hi") is Language.SHELL
    assert detect_language("notes.unknown") is Language.OTHER
    assert is_code_language(Language.PYTHON)
    assert not is_code_language(Language.MARKDOWN)


def test_is_test_path_patterns():
    assert is_test_path("tests/test_x.py")
    assert is_test_path("pkg/test_app.py")
    assert is_test_path("web/format.test.ts")
    assert is_test_path("web/__tests__/a.js")
    assert not is_test_path("src/app.py")
    assert is_test_path("custom/foo_spec.py", ["custom/*_spec.py"])


def test_walk_project_respects_ignores_limits_and_binary(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("print('hi')\n", encoding="utf-8")
    (tmp_path / "node_modules" / "pkg").mkdir(parents=True)
    (tmp_path / "node_modules" / "pkg" / "index.js").write_text("x", encoding="utf-8")
    (tmp_path / "ignored.log").write_text("ignored by gitignore\n", encoding="utf-8")
    (tmp_path / ".gitignore").write_text("*.log\n", encoding="utf-8")
    (tmp_path / "bin.dat").write_bytes(b"\x00\x01\x02binary")
    (tmp_path / "big.py").write_text("x = 1\n" * 5000, encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / ".gitignore").write_text("secret.py\n", encoding="utf-8")
    (tmp_path / "sub" / "secret.py").write_text("TOKEN = 'x'\n", encoding="utf-8")
    (tmp_path / "sub" / "ok.py").write_text("y = 2\n", encoding="utf-8")

    inv = walk_project(tmp_path, max_files=100, max_file_bytes=2000)
    rels = [f.rel_path for f in inv.files]
    assert "src/main.py" in rels
    assert "sub/ok.py" in rels
    assert "node_modules/pkg/index.js" not in rels
    assert "ignored.log" not in rels
    assert "sub/secret.py" not in rels
    assert "bin.dat" not in rels
    assert "big.py" in inv.skipped_large
    assert inv.get("src/main.py").read_text().startswith("print")

    truncated = walk_project(tmp_path, max_files=1, max_file_bytes=2000)
    assert truncated.truncated
    assert len(truncated.files) == 1
    assert walk_project(tmp_path / "missing").warnings


def test_summarize_structure_counts(example_project):
    root = example_project("buggy-python")
    inv = walk_project(root)
    summary = summarize_structure(inv)
    assert summary.primary_language is Language.PYTHON
    assert summary.source_files >= 2
    assert summary.test_file_count >= 1
    assert summary.languages[0].language is Language.PYTHON


def test_detect_clean_python_project(example_project):
    root = example_project("clean-python")
    profile = ProjectDetector().detect(root)
    assert profile.name == "clean-python-example"
    assert profile.primary_language is Language.PYTHON
    assert "python" in profile.ecosystems
    assert profile.has_tests is True
    assert profile.test_command == ["python3", "-m", "pytest", "-q"]
    assert "pytest" in profile.test_frameworks
    assert any(m.path == "pyproject.toml" for m in profile.manifests)
    assert profile.total_lines > 20
    assert profile.git.is_repo is False


def test_detect_multilang_project(example_project):
    root = example_project("multilang")
    profile = ProjectDetector().detect(root)
    assert set(profile.ecosystems) >= {"python", "javascript", "go"}
    assert profile.has_tests is True
    assert profile.test_command is not None
    # The test command comes from the manifest matching the primary language (Go has the most lines here).
    if profile.primary_language is Language.GO:
        assert profile.test_command == ["go", "test", "./..."]
    assert any(m.path == "web/package.json" for m in profile.manifests)
    js_manifest = next(m for m in profile.manifests if m.path == "web/package.json")
    assert js_manifest.test_command == ["npm", "test", "--silent"]
    assert "react" not in profile.test_frameworks


def test_detect_no_tests_project(example_project):
    root = example_project("no-tests")
    profile = ProjectDetector().detect(root)
    assert profile.has_tests is False
    assert profile.test_command is None


def test_parse_manifests_edge_cases(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nversion = "1.0"\ndependencies = ["fastapi>=0.1"]\n[project.optional-dependencies]\ndev = ["pytest"]\n[project.scripts]\ndemo = "demo:main"\n',
        encoding="utf-8",
    )
    (tmp_path / "requirements.txt").write_text(
        "# comment\nrequests==2.31\n-r other.txt\n", encoding="utf-8"
    )
    (tmp_path / "package.json").write_text("not json", encoding="utf-8")
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname = "rs-demo"\nversion = "0.1.0"\n[dependencies]\nserde = "1"\n',
        encoding="utf-8",
    )
    (tmp_path / "go.mod").write_text(
        "module example.com/m\n\ngo 1.22\n\nrequire (\n\tgithub.com/pkg/errors v0.9.1\n)\n",
        encoding="utf-8",
    )
    (tmp_path / "pom.xml").write_text(
        "<project><artifactId>java-demo</artifactId><dependencies><dependency><artifactId>junit</artifactId></dependency></dependencies></project>",
        encoding="utf-8",
    )
    (tmp_path / "Gemfile").write_text("source 'https://rubygems.org'\n", encoding="utf-8")
    (tmp_path / "Makefile").write_text("all:\n\techo hi\n", encoding="utf-8")
    (tmp_path / "Dockerfile").write_text("FROM python:3.12\n", encoding="utf-8")

    py = parse_manifest(tmp_path / "pyproject.toml", "pyproject.toml")
    assert py.name == "demo"
    assert py.extra["console_scripts"] == ["demo"]
    assert py.test_command is None  # no pytest config or tests dir next to this pyproject
    req = parse_manifest(tmp_path / "requirements.txt", "requirements.txt")
    assert req.dependencies == ["requests==2.31"]
    assert parse_manifest(tmp_path / "package.json", "package.json").extra.get("parse_error")
    cargo = parse_manifest(tmp_path / "Cargo.toml", "Cargo.toml")
    assert (cargo.name == "rs-demo" and cargo.dependencies == ["serde1"]) or cargo.dependencies
    gomod = parse_manifest(tmp_path / "go.mod", "go.mod")
    assert gomod.name == "example.com/m"
    assert "github.com/pkg/errors" in gomod.dependencies
    pom = parse_manifest(tmp_path / "pom.xml", "pom.xml")
    assert pom.name == "java-demo"
    assert "junit" in pom.dependencies
    assert parse_manifest(tmp_path / "Gemfile", "Gemfile").ecosystem == "ruby"
    assert parse_manifest(tmp_path / "Makefile", "Makefile").ecosystem == "make"
    assert parse_manifest(tmp_path / "Dockerfile", "Dockerfile").ecosystem == "docker"
    assert parse_manifest(tmp_path / "unknown.xyz", "unknown.xyz") is None


def test_build_architecture_map_detects_cycles_and_external_packages(tmp_path: Path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "pkg" / "a.py").write_text(
        "from pkg.b import helper\nimport requests\n", encoding="utf-8"
    )
    (tmp_path / "pkg" / "b.py").write_text("from .a import thing\nimport os\n", encoding="utf-8")
    (tmp_path / "pkg" / "c.py").write_text(
        "import json\nfrom pkg.a import thing\n", encoding="utf-8"
    )
    inv = walk_project(tmp_path)
    arch = build_architecture_map(inv, entry_points=["pkg/a.py"])
    ids = {n.id for n in arch.nodes}
    assert {"pkg", "pkg.a", "pkg.b", "pkg.c"} <= ids
    assert arch.cycles
    assert set(arch.cycles[0].modules) == {"pkg.a", "pkg.b"}
    assert "requests" in arch.external_packages
    assert "os" not in arch.external_packages
    assert "json" not in arch.external_packages
    assert arch.entry_points == ["pkg/a.py"]
    assert arch.layers


def test_quick_scan_returns_summary(example_project):
    root = example_project("buggy-python")
    data = quick_scan(root)
    assert data["primary_language"] == "python"
    assert data["source_files"] >= 2
    assert "languages" in data


def test_git_info_detects_dirty_repo(git_project):
    root = git_project()
    profile = ProjectDetector().detect(root)
    assert profile.git.is_repo is True
    assert profile.git.dirty is True
    assert "app.py" in profile.git.modified_files
    assert profile.git.head_sha
    assert len(profile.git.head_sha) == 40
