"""Check explicit eager Python imports, release versions, local links and CI inputs.

No project modules, external resources or plugins are loaded. This is a contract
for this source tree, not a proof about lazy imports or third-party plugins.
"""

from __future__ import annotations

import ast
import json
import re
import tomllib
from graphlib import TopologicalSorter
from pathlib import Path
from urllib.parse import unquote, urlsplit

import yaml

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


def mod(p: Path) -> str:
    return ".".join(p.relative_to(SRC).with_suffix("").parts).removesuffix(".__init__")


def imports() -> None:
    files = {mod(p): p for p in SRC.rglob("*.py")}
    graph: dict[str, set[str]] = {name: set() for name in files}
    for name, path in files.items():
        part = name.split(".")[1:2]
        for node in ast.parse(path.read_text()).body:
            if isinstance(node, ast.Import):
                dependencies = [n.name for n in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                dependencies = [node.module]
                for n in node.names:
                    sub = f"{node.module}.{n.name}"
                    if sub in files:
                        dependencies.append(sub)
            else:
                continue
            for dep in dependencies:
                if not dep.startswith("codesentinel."):
                    continue
                assert dep in files, (name, dep)
                group = dep.split(".")[1]
                if part in (["core"], ["scanner"], ["providers"], ["sandbox"]):
                    assert group in {*part, "core"}, (name, dep)
                if part in (["api"], ["cli"]):
                    assert group in {*part, "core", "services"}, (name, dep)
                if part in (["workflow"], ["services"], ["repair"], ["agents"]):
                    assert group not in {"cli", "api"}, (name, dep)
                graph[name].add(dep)
    ordered = tuple(TopologicalSorter(graph).static_order())
    print(
        f"Eager module imports: {len(ordered)} modules, {sum(map(len, graph.values()))} edges, acyclic"
    )


def docs() -> None:
    links = 0
    for directory in (ROOT / "docs", ROOT, ROOT / "frontend/e2e"):
        files = directory.rglob("*.md") if directory.name == "docs" else directory.glob("*.md")
        for file in files:
            text = re.sub(r"```.*?```", "", file.read_text(), flags=re.S)
            for url in re.findall(r"\[[^\]\n]*\]\(([^)\s]+)\)", text):
                parsed = urlsplit(url)
                if parsed.scheme or not parsed.path:
                    continue
                target = (file.parent / unquote(parsed.path)).resolve()
                assert target.is_relative_to(ROOT), (file, url)
                assert target.exists(), (file, url)
                links += 1
    print(f"Local links and images: {links} resolved")


def manifests() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    front = ROOT / "frontend"
    for name in ("package.json", "package-lock.json"):
        assert json.loads((front / name).read_text())["version"] == version
    assert version in (SRC / "codesentinel/__init__.py").read_text()
    configs = list((ROOT / ".github").rglob("*.yml"))
    for path in configs:
        data = yaml.safe_load(path.read_text())
        if path.name == "ci.yml":
            assert set(data["jobs"]) == {"backend", "web-and-wheel", "postgres", "images"}
            assert data["permissions"] == {"contents": "read"}
            assert "pull_request_target" not in data["on"]
            for job in data["jobs"].values():
                for step in job["steps"]:
                    for script in re.findall(
                        r"\b(?:frontend/)?scripts/[\w.-]+", step.get("run", "")
                    ):
                        assert (ROOT / script).is_file(), script
    assert (ROOT / ".github/workflows/ci.yml") in configs
    print(f"Version {version}, {len(configs)} GitHub YAML files")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    imports()
    manifests()
    docs()
