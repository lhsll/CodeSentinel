"""Check explicit eager Python imports, release versions, local links and CI inputs.

No project modules, external resources or plugins are loaded. This is a contract
for this source tree, not a proof about lazy imports or third-party plugins.
"""

from __future__ import annotations

import ast
import hashlib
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


# Review the actual flattened pixels and metadata before changing these digests.
# This is a drift check, not OCR, secret detection or an automated approval.
APPROVED_IMAGES = {
    "dashboard.png": "496d8e6a1bfce0dcaba0621d3cd262b2afae168fb32b497aa87f4026cabafc5e",
    "mobile.png": "acaf30ee1314bdfe7f8b1f39484dd932e39c4ae7ed92e257dba0d61fb88cfa4d",
    "repair.png": "e9f695339d1ccb49e8e18f5b3708ab0e2a8355254d86636b0288a22169fab637",
    "workflow.png": "94eb491e954765d2ad1f403f7a1b1aaddbc61e93afded81da2393f77d8c19b27",
}
LOCAL_TRACE = re.compile(
    r"(?:/(?:home|users|root|tmp|private/var/folders|var/tmp|var/folders)/[^/\s`]+"
    r"|[a-z]:[/\\]Users[/\\]|file://|[a-z]{3}_\d{10}_[a-f0-9]{8}"
    r"|\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01])|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))"
    r"\.\d{1,3}\.\d{1,3}\b)",
    re.IGNORECASE,
)


def public_materials(root: Path) -> None:
    docs_dir = root / "docs"
    images = docs_dir / "images"
    if docs_dir.is_symlink() or images.is_symlink() or not images.is_dir():
        raise ValueError("Expected a local directory of reviewed screenshots")
    if {p.name for p in images.iterdir()} != set(APPROVED_IMAGES):
        raise ValueError("Unexpected or missing screenshot; review the published set")
    for name, digest in APPROVED_IMAGES.items():
        image = images / name
        if image.is_symlink() or not image.is_file() or image.stat().st_size > 2_000_000:
            raise ValueError(f"Expected a regular screenshot under 2 MB: {name}")
        if hashlib.sha256(image.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Review pixels and metadata before updating {name}")
    for entry in docs_dir.rglob("*"):
        if entry.is_symlink() or (
            not entry.is_dir() and entry.parent != images and entry.suffix != ".md"
        ):
            raise ValueError("Unexpected documentation artifact; do not include raw receipts")
    paths = [*root.glob("*.md"), *docs_dir.rglob("*.md"), *(root / "frontend/e2e").glob("*.md")]
    paths.extend((root / "examples").rglob("*.md"))
    paths.extend(p for p in (root / ".github").rglob("*") if p.suffix in {".md", ".yml", ".yaml"})
    for path in paths:
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root):
            raise ValueError("Expected checkout-local documentation")
        if LOCAL_TRACE.search(unquote(path.relative_to(root).as_posix())):
            raise ValueError("Review local trace in a documentation filename")
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if LOCAL_TRACE.search(unquote(line)):
                raise ValueError(f"Review local trace at {path.relative_to(root)}:{number}")
    print(f"Publication checks: {len(paths)} text files, {len(APPROVED_IMAGES)} reviewed images")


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
    lock = json.loads((front / "package-lock.json").read_text())
    assert lock["packages"][""]["version"] == version
    packages = tomllib.loads((ROOT / "uv.lock").read_text())["package"]
    assert [pkg["version"] for pkg in packages if pkg["name"] == "codesentinel"] == [version]
    assert f'__version__ = "{version}"' in (SRC / "codesentinel/__init__.py").read_text()
    assert f"codesentinel:{version}" in (ROOT / "compose.yaml").read_text()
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
    public_materials(ROOT)
    imports()
    manifests()
    docs()
