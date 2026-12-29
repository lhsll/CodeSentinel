"""Regression tests for 0.2.5 scanner/discovery compatibility fixes.

These tests only build synthetic text trees under ``tmp_path``.  No sample
project code is executed, no database or network is used.
"""

from __future__ import annotations

import json
from pathlib import Path

from codesentinel.core.enums import Language
from codesentinel.discovery import ProjectDetector
from codesentinel.discovery.manifests import parse_manifest, python_frameworks
from codesentinel.discovery.structure import is_test_path, summarize_structure
from codesentinel.scanner import walk_project

_BOM = b"\xef\xbb\xbf"


def _write_bom(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_BOM + text.encode("utf-8"))


# ---------------------------------------------------------------------------
# UTF-8 BOM (Windows editors) must not disable ignore rules or manifest parsers
# ---------------------------------------------------------------------------


def test_gitignore_with_utf8_bom_still_ignores_listed_files(tmp_path: Path):
    _write_bom(tmp_path / ".gitignore", "*.log\nsecret_notes.txt\n")
    (tmp_path / "debug.log").write_text("noise\n", encoding="utf-8")
    (tmp_path / "secret_notes.txt").write_text("noise\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    sub = tmp_path / "sub"
    sub.mkdir()
    _write_bom(sub / ".gitignore", "*.tmp\n")
    (sub / "scratch.tmp").write_text("noise\n", encoding="utf-8")
    (sub / "ok.py").write_text("y = 2\n", encoding="utf-8")

    inventory = walk_project(tmp_path)
    assert [f.rel_path for f in inventory.files] == [
        ".gitignore",
        "app.py",
        "sub/.gitignore",
        "sub/ok.py",
    ]


def test_bom_prefixed_shebang_script_is_detected_as_python(tmp_path: Path):
    (tmp_path / "run").write_bytes(_BOM + b"#!/usr/bin/env python3\nprint('hi')\n")
    inventory = walk_project(tmp_path)
    script = inventory.get("run")
    assert script is not None
    assert script.language is Language.PYTHON
    assert script.read_text().startswith("#!")
    summary = summarize_structure(inventory)
    assert summary.source_files == 1
    assert summary.primary_language is Language.PYTHON


def test_manifests_saved_with_utf8_bom_are_parsed(tmp_path: Path):
    _write_bom(
        tmp_path / "package.json",
        '{"name":"web","scripts":{"test":"node --test"},"dependencies":{"react":"^18"}}',
    )
    _write_bom(
        tmp_path / "pyproject.toml",
        '[project]\nname = "svc"\nversion = "0.1.0"\ndependencies = ["flask>=3"]\n',
    )
    _write_bom(tmp_path / "requirements.txt", "requests==2.31\n")
    _write_bom(
        tmp_path / "go.mod",
        "module example.com/svc\n\ngo 1.22\n\nrequire github.com/pkg/errors v0.9.1\n"
        "\nrequire (\n\tgolang.org/x/sys v0.18.0 // indirect\n)\n",
    )

    pkg = parse_manifest(tmp_path / "package.json", "package.json")
    assert "parse_error" not in pkg.extra
    assert pkg.name == "web"
    assert pkg.test_command == ["npm", "test", "--silent"]
    assert pkg.dependencies == ["react^18"]
    assert pkg.extra["frameworks"] == ["react"]

    py = parse_manifest(tmp_path / "pyproject.toml", "pyproject.toml")
    assert "parse_error" not in py.extra
    assert py.name == "svc"
    assert py.version == "0.1.0"
    assert py.dependencies == ["flask>=3"]

    req = parse_manifest(tmp_path / "requirements.txt", "requirements.txt")
    assert req.dependencies == ["requests==2.31"]

    gomod = parse_manifest(tmp_path / "go.mod", "go.mod")
    assert gomod.name == "example.com/svc"
    assert "github.com/pkg/errors" in gomod.dependencies


def test_go_mod_single_line_require_is_parsed(tmp_path: Path):
    (tmp_path / "go.mod").write_text(
        "module example.com/calc\n\ngo 1.22\n\nrequire github.com/pkg/errors v0.9.1\n",
        encoding="utf-8",
    )
    info = parse_manifest(tmp_path / "go.mod", "go.mod")
    assert info.name == "example.com/calc"
    assert info.dependencies == ["github.com/pkg/errors"]


def test_detection_reads_bom_package_json(tmp_path: Path):
    payload = json.dumps(
        {
            "name": "bom-web",
            "scripts": {"test": "node --test"},
            "devDependencies": {"jest": "^29"},
        }
    )
    _write_bom(tmp_path / "package.json", payload)
    (tmp_path / "index.js").write_text("module.exports = 1;\n", encoding="utf-8")
    (tmp_path / "index.test.js").write_text("test('x', () => {});\n", encoding="utf-8")

    profile = ProjectDetector().detect(tmp_path)
    assert profile.name == "bom-web"
    assert "javascript" in profile.ecosystems
    assert "jest" in profile.test_frameworks
    assert profile.test_command == ["npm", "test", "--silent"]


# ---------------------------------------------------------------------------
# Test-file classification must use directory segments and real conventions
# ---------------------------------------------------------------------------


def test_test_path_detection_uses_directory_segments(tmp_path: Path):
    # Directories whose names merely end with "test"/"spec" are ordinary source trees.
    assert not is_test_path("src/latest/app.py")
    assert not is_test_path("src/contest/solver.py")
    assert not is_test_path("services/mytest/handler.py")
    assert not is_test_path("web/webspec/format.js")
    assert not is_test_path("src/attest/verify.py")
    assert not is_test_path("src/app.py")
    assert not is_test_path("custom/foo_spec.py")
    # Real test locations keep working.
    assert is_test_path("tests/test_app.py")
    assert is_test_path("pkg/test_app.py")
    assert is_test_path("web/format.test.ts")
    assert is_test_path("web/__tests__/a.js")
    assert is_test_path("src/test/java/com/acme/App.java")
    assert is_test_path("custom/foo_spec.py", ["custom/*_spec.py"])


def test_test_conventions_for_other_languages(tmp_path: Path):
    assert is_test_path("calc_test.go")
    assert is_test_path("gosvc/main_test.go")
    assert is_test_path("src/main/java/com/acme/CartTest.java")
    assert is_test_path("lib/cart_spec.rb")
    assert is_test_path("app/CartTest.php")


def test_source_under_test_like_directory_is_not_counted_as_tests(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "latest-svc"\nversion = "0.1.0"\ndependencies = ["fastapi>=0.1"]\n',
        encoding="utf-8",
    )
    _write = tmp_path / "src" / "latest" / "app.py"
    _write.parent.mkdir(parents=True)
    _write.write_text("def handler():\n    return 1\n", encoding="utf-8")

    inventory = walk_project(tmp_path)
    summary = summarize_structure(inventory)
    assert summary.test_file_count == 0

    profile = ProjectDetector().detect(tmp_path)
    assert profile.has_tests is False
    assert profile.test_command is None


def test_go_test_files_make_project_detect_tests(tmp_path: Path):
    (tmp_path / "go.mod").write_text("module example.com/calc\n\ngo 1.22\n", encoding="utf-8")
    (tmp_path / "calc.go").write_text(
        "package calc\n\nfunc Add(a, b int) int {\n\treturn a + b\n}\n", encoding="utf-8"
    )
    (tmp_path / "calc_test.go").write_text(
        'package calc\n\nimport "testing"\n\nfunc TestAdd(t *testing.T) {\n\tif Add(1, 2) != 3 {\n\t\tt.Fatal("bad")\n\t}\n}\n',
        encoding="utf-8",
    )

    inventory = walk_project(tmp_path)
    summary = summarize_structure(inventory)
    assert summary.test_file_count == 1
    assert summary.source_files == 2

    profile = ProjectDetector().detect(tmp_path)
    assert profile.primary_language is Language.GO
    assert profile.has_tests is True
    assert profile.test_command == ["go", "test", "./..."]


# ---------------------------------------------------------------------------
# Malformed but parseable manifests must report parse_error instead of aborting
# ---------------------------------------------------------------------------


def _parse_error(info) -> str:
    error = info.extra.get("parse_error")
    assert isinstance(error, str)
    assert error
    return error


def test_pyproject_wrong_types_are_reported_not_crashing(tmp_path: Path):
    bad_tool = tmp_path / "tool_str"
    bad_tool.mkdir()
    (bad_tool / "pyproject.toml").write_text(
        'tool = "x"\n\n[project]\nname = "svc"\ndependencies = ["flask>=3"]\n',
        encoding="utf-8",
    )
    info = parse_manifest(bad_tool / "pyproject.toml", "pyproject.toml")
    assert "tool" in _parse_error(info)
    assert info.name == "svc"
    assert info.dependencies == ["flask>=3"]

    no_name = tmp_path / "tool_no_name"
    no_name.mkdir()
    (no_name / "pyproject.toml").write_text(
        'tool = "x"\n\n[project]\nversion = "0.1.0"\n', encoding="utf-8"
    )
    info = parse_manifest(no_name / "pyproject.toml", "pyproject.toml")
    assert "tool" in _parse_error(info)
    assert info.name is None
    assert info.version == "0.1.0"

    bad_nested = tmp_path / "poetry_scalar"
    bad_nested.mkdir()
    (bad_nested / "pyproject.toml").write_text(
        'project = "broken"\n\n[tool]\npoetry = "also-not-a-table"\n', encoding="utf-8"
    )
    info = parse_manifest(bad_nested / "pyproject.toml", "pyproject.toml")
    error = _parse_error(info)
    assert "project" in error
    assert "tool.poetry" in error
    assert info.name is None
    assert info.dependencies == []

    bad_fields = tmp_path / "field_types"
    bad_fields.mkdir()
    (bad_fields / "pyproject.toml").write_text(
        '[project]\nname = 7\nversion = 1.0\ndependencies = "fastapi"\n'
        'optional-dependencies = ["pytest"]\nscripts = ["demo"]\n',
        encoding="utf-8",
    )
    info = parse_manifest(bad_fields / "pyproject.toml", "pyproject.toml")
    error = _parse_error(info)
    assert "project.name" in error
    assert "project.dependencies" in error
    assert info.name is None
    assert info.version is None
    assert info.dependencies == []
    assert info.dev_dependencies == []
    assert info.extra.get("console_scripts", []) == []


def test_pyproject_malformed_does_not_abort_project_scan(tmp_path: Path):
    root = tmp_path / "proj-malformed-tool"
    root.mkdir()
    (root / "pyproject.toml").write_text(
        'tool = "x"\n\n[project]\nname = "still-parsed"\ndependencies = ["pydantic>=2"]\n',
        encoding="utf-8",
    )
    (root / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    profile = ProjectDetector().detect(root)
    manifest = next(m for m in profile.manifests if m.path == "pyproject.toml")
    _parse_error(manifest)
    assert manifest.name == "still-parsed"
    assert manifest.dependencies == ["pydantic>=2"]
    assert profile.name == "still-parsed"
    assert "python" in profile.ecosystems
    assert profile.primary_language is Language.PYTHON

    other = tmp_path / "proj-broken-project"
    other.mkdir()
    (other / "pyproject.toml").write_text(
        'project = "broken"\n\n[tool]\npoetry = "flat"\n', encoding="utf-8"
    )
    (other / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    profile = ProjectDetector().detect(other)
    manifest = next(m for m in profile.manifests if m.path == "pyproject.toml")
    _parse_error(manifest)
    assert profile.name == other.name
    assert profile.primary_language is Language.PYTHON


def test_malformed_package_json_types_are_reported_not_crashing(tmp_path: Path):
    bad_dir = tmp_path / "bad_pkg"
    bad_dir.mkdir()
    bad = bad_dir / "package.json"
    bad.write_text(
        json.dumps(
            {
                "name": 42,
                "version": ["1"],
                "dependencies": 5,
                "devDependencies": "react",
                "scripts": {"test": 7, "build": "tsc"},
            }
        ),
        encoding="utf-8",
    )
    info = parse_manifest(bad, "package.json")
    error = _parse_error(info)
    assert "dependencies" in error
    assert "devDependencies" in error
    assert "scripts.test" in error
    assert info.name is None
    assert info.version is None
    assert info.dependencies == []
    assert info.dev_dependencies == []
    assert info.scripts.get("build") == "tsc"
    assert info.test_command is None
    assert info.extra["frameworks"] == []

    root = tmp_path / "frontend-weird"
    root.mkdir()
    (root / "package.json").write_text(
        json.dumps({"name": ["web"], "dependencies": ["react"], "scripts": ["test"]}),
        encoding="utf-8",
    )
    (root / "index.js").write_text("module.exports = 1;\n", encoding="utf-8")
    profile = ProjectDetector().detect(root)
    manifest = next(m for m in profile.manifests if m.path == "package.json")
    _parse_error(manifest)
    assert manifest.name is None
    assert manifest.dependencies == []
    assert manifest.scripts == {}
    assert manifest.test_command is None
    assert profile.name == root.name


def test_other_manifests_report_bad_types(tmp_path: Path):
    (tmp_path / "Cargo.toml").write_text(
        'package = "not-a-table"\n\n[dependencies]\nserde = "1"\n', encoding="utf-8"
    )
    cargo = parse_manifest(tmp_path / "Cargo.toml", "Cargo.toml")
    assert "package" in _parse_error(cargo)
    assert cargo.name is None
    assert cargo.dependencies == ["serde1"]

    nested = tmp_path / "cargo_nested"
    nested.mkdir()
    (nested / "Cargo.toml").write_text(
        '[package]\nname = 5\nversion = 2\n\n[dependencies]\nserde = "1"\n', encoding="utf-8"
    )
    cargo = parse_manifest(nested / "Cargo.toml", "Cargo.toml")
    assert "package.name" in _parse_error(cargo)
    assert cargo.name is None
    assert cargo.dependencies == ["serde1"]

    (tmp_path / "composer.json").write_text(
        json.dumps({"name": ["php"], "require": ["monolog/monolog"], "scripts": {"test": 1}}),
        encoding="utf-8",
    )
    composer = parse_manifest(tmp_path / "composer.json", "composer.json")
    error = _parse_error(composer)
    assert "require" in error
    assert composer.name is None
    assert composer.dependencies == []
    assert composer.scripts == {"test": "1"}


# ---------------------------------------------------------------------------
# go.mod directives: require only; exclude/replace/retract and comments ignored
# ---------------------------------------------------------------------------


def test_go_mod_requires_ignore_exclude_replace_and_comments(tmp_path: Path):
    (tmp_path / "go.mod").write_text(
        "// leading comment: require example.com/comment/only v1.0.0\n"
        "module example.com/svc\n\n"
        "go 1.22\n\n"
        "require github.com/pkg/errors v0.9.1 // direct\n"
        "require (\n"
        "\tgolang.org/x/sys v0.18.0 // indirect\n"
        "\texample.com/direct/dep v1.2.3\n"
        ")\n\n"
        "exclude (\n\texample.com/bad/excluded v1.0.0\n)\n\n"
        "replace (\n"
        "\texample.com/old/mod => example.com/new/mod v2.0.0\n"
        "\texample.com/local/only v1.0.0 => ../local\n"
        ")\n\n"
        "exclude example.com/single/excluded v1.0.0\n"
        "replace example.com/single/old => example.com/single/new v1.0.0\n\n"
        "retract (\n\tv1.0.0\n)\n",
        encoding="utf-8",
    )
    info = parse_manifest(tmp_path / "go.mod", "go.mod")
    assert info.name == "example.com/svc"
    assert info.dependencies == [
        "github.com/pkg/errors",
        "golang.org/x/sys",
        "example.com/direct/dep",
    ]


# ---------------------------------------------------------------------------
# Poetry caret/wildcard constraints still identify frameworks
# ---------------------------------------------------------------------------


def test_poetry_caret_and_wildcard_framework_detection(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text(
        '[tool.poetry]\nname = "poetry-svc"\nversion = "0.1.0"\n\n'
        "[tool.poetry.dependencies]\n"
        'python = "^3.12"\n'
        'fastapi = "^0.110"\n'
        'django = "*"\n'
        'uvicorn = { version = "^0.29", extras = ["standard"] }\n\n'
        "[tool.poetry.dev-dependencies]\n"
        'pytest = "^8.2"\n',
        encoding="utf-8",
    )
    info = parse_manifest(tmp_path / "pyproject.toml", "pyproject.toml")
    assert "parse_error" not in info.extra
    assert info.name == "poetry-svc"
    # Public serialization of dependencies stays unchanged.
    assert info.dependencies == ["python^3.12", "fastapi^0.110", "django*", "uvicorn"]
    assert info.dev_dependencies == ["pytest^8.2"]
    assert python_frameworks([info]) == ["django", "fastapi", "pytest"]


def test_go_mod_inline_block_entries_keep_directive_boundaries(tmp_path: Path):
    path = tmp_path / "go.mod"
    path.write_text(
        "module example.com/svc\n"
        "require ( example.com/first v1.0.0\n"
        "  example.com/last v1.0.0 )\n"
        "exclude (\n  example.com/excluded v1.0.0\n)\n"
        "replace ( example.com/old => ../old )\n"
        "require ( example.com/inline v1.0.0 )\n",
        encoding="utf-8",
    )
    info = parse_manifest(path, "go.mod")
    assert info.dependencies == ["example.com/first", "example.com/last", "example.com/inline"]
