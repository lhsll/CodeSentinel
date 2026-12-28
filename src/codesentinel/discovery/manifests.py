"""Manifest parsers: extract project metadata, dependencies, scripts and test commands."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

from codesentinel.core.models import ManifestInfo

_PY_FRAMEWORKS = {
    "pytest": "pytest",
    "unittest": "unittest",
    "django": "django",
    "flask": "flask",
    "fastapi": "fastapi",
    "celery": "celery",
    "sqlalchemy": "sqlalchemy",
    "pydantic": "pydantic",
}
_JS_FRAMEWORKS = {
    "react": "react",
    "vue": "vue",
    "next": "next",
    "nuxt": "nuxt",
    "svelte": "svelte",
    "express": "express",
    "fastify": "fastify",
    "koa": "koa",
    "vite": "vite",
    "jest": "jest",
    "vitest": "vitest",
    "mocha": "mocha",
    "@playwright/test": "playwright",
    "cypress": "cypress",
    "typescript": "typescript",
    "tailwindcss": "tailwindcss",
}


def _dep_names(items: object) -> list[str]:
    out: list[str] = []
    if isinstance(items, dict):
        for k, v in items.items():
            out.append(f"{k}{v}" if isinstance(v, str) else str(k))
    elif isinstance(items, list):
        out = [str(i) for i in items]
    return out


def parse_pyproject(path: Path, rel: str) -> ManifestInfo:
    info = ManifestInfo(path=rel, ecosystem="python")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, OSError, UnicodeDecodeError) as exc:
        info.extra["parse_error"] = str(exc)
        return info
    project = data.get("project", {}) if isinstance(data.get("project"), dict) else {}
    info.name = project.get("name") or data.get("tool", {}).get("poetry", {}).get("name")
    info.version = project.get("version")
    deps = list(project.get("dependencies", []) or [])
    dev: list[str] = []
    optional = project.get("optional-dependencies", {}) or {}
    if isinstance(optional, dict):
        for _group, items in optional.items():
            dev.extend(_dep_names(items))
    poetry = data.get("tool", {}).get("poetry", {}) if isinstance(data.get("tool"), dict) else {}
    if isinstance(poetry, dict):
        deps.extend(_dep_names(poetry.get("dependencies", {})))
        dev.extend(_dep_names(poetry.get("dev-dependencies", {})))
    info.dependencies = deps
    info.dev_dependencies = dev
    scripts = project.get("scripts", {}) or {}
    if isinstance(scripts, dict):
        info.extra["console_scripts"] = list(scripts.keys())
    tool_section = data.get("tool", {}) if isinstance(data.get("tool"), dict) else {}
    has_pytest_config = "pytest" in tool_section or (path.parent / "pytest.ini").is_file()
    if has_pytest_config:
        info.extra["pytest"] = True
    if has_pytest_config or (path.parent / "tests").is_dir() or (path.parent / "test").is_dir():
        info.test_command = ["python3", "-m", "pytest", "-q"]
    return info


def parse_requirements(path: Path, rel: str) -> ManifestInfo:
    info = ManifestInfo(path=rel, ecosystem="python")
    deps: list[str] = []
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.split("#", 1)[0].strip()
            if line and not line.startswith("-"):
                deps.append(line)
    except OSError as exc:
        info.extra["parse_error"] = str(exc)
    info.dependencies = deps
    if "test" in path.name or "dev" in path.name:
        info.dev_dependencies = deps
        info.dependencies = []
    return info


def parse_package_json(path: Path, rel: str) -> ManifestInfo:
    info = ManifestInfo(path=rel, ecosystem="javascript")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
        info.extra["parse_error"] = str(exc)
        return info
    if not isinstance(data, dict):
        return info
    info.name = data.get("name")
    info.version = data.get("version")
    deps = data.get("dependencies", {}) or {}
    dev = data.get("devDependencies", {}) or {}
    info.dependencies = _dep_names(deps)
    info.dev_dependencies = _dep_names(dev)
    scripts = data.get("scripts", {}) or {}
    if isinstance(scripts, dict):
        info.scripts = {str(k): str(v) for k, v in scripts.items()}
        test_script = info.scripts.get("test", "")
        if test_script and not test_script.strip().startswith("echo"):
            info.test_command = ["npm", "test", "--silent"]
    info.extra["frameworks"] = sorted(
        {name for pkg, name in _JS_FRAMEWORKS.items() if pkg in deps or pkg in dev}
    )
    if "main" in data:
        info.extra["main"] = data["main"]
    if "bin" in data:
        info.extra["bin"] = data["bin"]
    return info


def parse_go_mod(path: Path, rel: str) -> ManifestInfo:
    info = ManifestInfo(path=rel, ecosystem="go")
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        info.extra["parse_error"] = str(exc)
        return info
    m = re.search(r"^module\s+(\S+)", text, re.M)
    if m:
        info.name = m.group(1)
    deps = re.findall(r"^\s*([\w.\-]+(?:/[\w.\-]+)+)\s+v[\d.]+", text, re.M)
    info.dependencies = deps
    info.test_command = ["go", "test", "./..."]
    return info


def parse_cargo_toml(path: Path, rel: str) -> ManifestInfo:
    info = ManifestInfo(path=rel, ecosystem="rust")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, OSError, UnicodeDecodeError) as exc:
        info.extra["parse_error"] = str(exc)
        return info
    pkg = data.get("package", {}) if isinstance(data.get("package"), dict) else {}
    info.name = pkg.get("name")
    info.version = pkg.get("version")
    info.dependencies = _dep_names(data.get("dependencies", {}))
    info.dev_dependencies = _dep_names(data.get("dev-dependencies", {}))
    info.test_command = ["cargo", "test", "--quiet"]
    return info


def parse_pom_xml(path: Path, rel: str) -> ManifestInfo:
    info = ManifestInfo(path=rel, ecosystem="java")
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        info.extra["parse_error"] = str(exc)
        return info
    m = re.search(r"<artifactId>([^<]+)</artifactId>", text)
    if m:
        info.name = m.group(1)
    info.dependencies = re.findall(r"<dependency>.*?<artifactId>([^<]+)</artifactId>", text, re.S)
    info.test_command = ["mvn", "-q", "test"]
    return info


def parse_composer_json(path: Path, rel: str) -> ManifestInfo:
    info = ManifestInfo(path=rel, ecosystem="php")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
        info.extra["parse_error"] = str(exc)
        return info
    if isinstance(data, dict):
        info.name = data.get("name")
        info.dependencies = _dep_names(data.get("require", {}))
        info.dev_dependencies = _dep_names(data.get("require-dev", {}))
        scripts = data.get("scripts", {})
        if isinstance(scripts, dict):
            info.scripts = {str(k): str(v) for k, v in scripts.items()}
    return info


MANIFEST_PARSERS = {
    "pyproject.toml": parse_pyproject,
    "package.json": parse_package_json,
    "go.mod": parse_go_mod,
    "Cargo.toml": parse_cargo_toml,
    "pom.xml": parse_pom_xml,
    "composer.json": parse_composer_json,
}


def parse_manifest(path: Path, rel: str) -> ManifestInfo | None:
    name = path.name
    if name in MANIFEST_PARSERS:
        return MANIFEST_PARSERS[name](path, rel)
    if re.fullmatch(r"requirements[\w.\-]*\.txt", name):
        return parse_requirements(path, rel)
    if name == "setup.cfg":
        return ManifestInfo(path=rel, ecosystem="python")
    if name == "Gemfile":
        return ManifestInfo(path=rel, ecosystem="ruby")
    if name in ("build.gradle", "build.gradle.kts"):
        return ManifestInfo(path=rel, ecosystem="java")
    if name == "Makefile":
        return ManifestInfo(path=rel, ecosystem="make")
    if name in ("Dockerfile", "docker-compose.yml", "docker-compose.yaml", "compose.yaml"):
        return ManifestInfo(path=rel, ecosystem="docker")
    return None


def python_frameworks(manifests: list[ManifestInfo]) -> list[str]:
    found: set[str] = set()
    for m in manifests:
        for dep in m.dependencies + m.dev_dependencies:
            base = re.split(r"[<>=!~\[; ]", dep.strip(), maxsplit=1)[0].lower().replace("_", "-")
            for key, label in _PY_FRAMEWORKS.items():
                if base == key.replace("_", "-"):
                    found.add(label)
    return sorted(found)
