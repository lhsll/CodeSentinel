"""Shared pytest fixtures for the CodeSentinel test suite."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from codesentinel.core.config import Settings
from codesentinel.services.container import AppContainer, build_container

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


@pytest.fixture(autouse=True)
def trusted_synthetic_projects(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """This suite builds its own trusted fixtures. Production never opts in implicitly."""
    monkeypatch.setenv("CODESENTINEL_TRUSTED_FIXTURES", "1")
    monkeypatch.setenv("CODESENTINEL_PROJECTS_ROOT", str(tmp_path))


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    s = Settings.load(overrides={"data_dir": str(tmp_path / "data")})
    s.ensure_dirs()
    return s


@pytest.fixture
def container(settings: Settings):
    c = build_container(settings, load_plugins=False)
    try:
        yield c
    finally:
        c.close()


@pytest.fixture
def client(container: AppContainer):
    from fastapi.testclient import TestClient

    from codesentinel.api.app import create_app

    app = create_app(container=container)
    with TestClient(app) as tc:
        yield tc


@pytest.fixture
def example_project(tmp_path: Path):
    """Copy one of the bundled example projects into a temporary directory."""

    def _copy(name: str) -> Path:
        dest = tmp_path / f"proj-{name}"
        shutil.copytree(
            EXAMPLES / name, dest, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache")
        )
        return dest

    return _copy


@pytest.fixture
def git_project(tmp_path: Path):
    """Create a small git repository with a committed buggy file and an uncommitted edit."""

    def _make() -> Path:
        root = tmp_path / "gitproj"
        root.mkdir()
        (root / "app.py").write_text(
            "def greet(name):\n    if name == None:\n        return 'hello'\n    return 'hello ' + name\n",
            encoding="utf-8",
        )
        (root / "test_app.py").write_text(
            "from app import greet\n\n\ndef test_greet():\n    assert greet(None) == 'hello'\n    assert greet('x') == 'hello x'\n",
            encoding="utf-8",
        )
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "GIT_AUTHOR_NAME": "T",
            "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "T",
            "GIT_COMMITTER_EMAIL": "t@t",
        }
        subprocess.run(["git", "init", "-q"], cwd=root, check=True, env=env)
        subprocess.run(["git", "add", "-A"], cwd=root, check=True, env=env)
        subprocess.run(["git", "commit", "-qm", "initial"], cwd=root, check=True, env=env)
        # Uncommitted user modification that must be preserved in the isolated worktree.
        (root / "app.py").write_text(
            "def greet(name):\n    if name == None:\n        return 'hi'\n    return 'hi ' + name\n",
            encoding="utf-8",
        )
        (root / "test_app.py").write_text(
            "from app import greet\n\n\ndef test_greet():\n    assert greet(None) == 'hi'\n    assert greet('x') == 'hi x'\n",
            encoding="utf-8",
        )
        return root

    return _make


@pytest.fixture
def fake_llm():
    """Start a real local HTTP server speaking OpenAI-compatible / Anthropic / Ollama protocols."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from fake_llm import FakeLLMServer

    server = FakeLLMServer()
    server.start()
    try:
        yield server
    finally:
        server.stop()


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    d = tmp_path / "cli-data"
    d.mkdir()
    return d
