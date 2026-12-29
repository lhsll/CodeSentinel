"""Manifest parsers: extract project metadata, dependencies, scripts and test commands.

Parsers never raise on manifest content: structurally invalid but parseable files
(TOML/JSON with wrong value types) report a message in ``extra["parse_error"]``
and keep whatever valid fields could still be read.
"""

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

_GO_DIRECTIVE_RE = re.compile(r"^(require|exclude|replace|retract)(?:\s+|(?=\())(.*)$")
_GO_MODULE_RE = re.compile(r"^[\w.\-]+(?:/[\w.\-]+)+$")
_GO_VERSION_RE = re.compile(r"^v\d")


def _dep_names(items: object) -> list[str]:
    out: list[str] = []
    if isinstance(items, dict):
        for k, v in items.items():
            out.append(f"{k}{v}" if isinstance(v, str) else str(k))
    elif isinstance(items, list):
        out = [str(i) for i in items]
    return out


def _mark_parse_error(info: ManifestInfo, message: str) -> None:
    existing = info.extra.get("parse_error")
    info.extra["parse_error"] = (
        f"{existing}; {message}" if isinstance(existing, str) and existing else message
    )


def _mapping(value: object, name: str, info: ManifestInfo) -> dict:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    _mark_parse_error(info, f"{name} must be a table/object, got {type(value).__name__}")
    return {}


def _optional_str(value: object, name: str, info: ManifestInfo) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    _mark_parse_error(info, f"{name} must be a string, got {type(value).__name__}")
    return None


def _string_list(value: object, name: str, info: ManifestInfo) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        _mark_parse_error(info, f"{name} must be a list, got {type(value).__name__}")
        return []
    items: list[str] = []
    for item in value:
        if isinstance(item, str):
            items.append(item)
        else:
            _mark_parse_error(info, f"{name} entries must be strings, got {type(item).__name__}")
    return items


def parse_pyproject(path: Path, rel: str) -> ManifestInfo:
    info = ManifestInfo(path=rel, ecosystem="python")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (tomllib.TOMLDecodeError, OSError, UnicodeDecodeError) as exc:
        info.extra["parse_error"] = str(exc)
        return info
    project = _mapping(data.get("project"), "project", info)
    tool = _mapping(data.get("tool"), "tool", info)
    poetry = _mapping(tool.get("poetry"), "tool.poetry", info)
    name = _optional_str(project.get("name"), "project.name", info)
    if not name:
        name = _optional_str(poetry.get("name"), "tool.poetry.name", info)
    info.name = name or None
    info.version = _optional_str(project.get("version"), "project.version", info)
    deps = _string_list(project.get("dependencies"), "project.dependencies", info)
    dev: list[str] = []
    optional = _mapping(project.get("optional-dependencies"), "project.optional-dependencies", info)
    for _group, items in optional.items():
        dev.extend(_dep_names(items))
    deps.extend(_dep_names(_mapping(poetry.get("dependencies"), "tool.poetry.dependencies", info)))
    dev.extend(
        _dep_names(_mapping(poetry.get("dev-dependencies"), "tool.poetry.dev-dependencies", info))
    )
    info.dependencies = deps
    info.dev_dependencies = dev
    scripts = _mapping(project.get("scripts"), "project.scripts", info)
    info.extra["console_scripts"] = list(scripts.keys())
    has_pytest_config = "pytest" in tool or (path.parent / "pytest.ini").is_file()
    if has_pytest_config:
        info.extra["pytest"] = True
    if has_pytest_config or (path.parent / "tests").is_dir() or (path.parent / "test").is_dir():
        info.test_command = ["python3", "-m", "pytest", "-q"]
    return info


def parse_requirements(path: Path, rel: str) -> ManifestInfo:
    info = ManifestInfo(path=rel, ecosystem="python")
    deps: list[str] = []
    try:
        for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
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


def _typed_scripts(info: ManifestInfo, raw: object, name: str) -> dict[str, str]:
    scripts = _mapping(raw, name, info)
    typed: dict[str, str] = {}
    for key, value in scripts.items():
        typed[str(key)] = str(value)
        if not isinstance(value, str):
            _mark_parse_error(info, f"{name}.{key} must be a string, got {type(value).__name__}")
    return typed


def parse_package_json(path: Path, rel: str) -> ManifestInfo:
    info = ManifestInfo(path=rel, ecosystem="javascript")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
        info.extra["parse_error"] = str(exc)
        return info
    if not isinstance(data, dict):
        _mark_parse_error(info, f"root must be an object, got {type(data).__name__}")
        return info
    info.name = _optional_str(data.get("name"), "name", info)
    info.version = _optional_str(data.get("version"), "version", info)
    deps = _mapping(data.get("dependencies"), "dependencies", info)
    dev = _mapping(data.get("devDependencies"), "devDependencies", info)
    info.dependencies = _dep_names(deps)
    info.dev_dependencies = _dep_names(dev)
    raw_scripts = data.get("scripts")
    info.scripts = _typed_scripts(info, raw_scripts, "scripts")
    raw_test = raw_scripts.get("test") if isinstance(raw_scripts, dict) else None
    if isinstance(raw_test, str) and raw_test.strip() and not raw_test.strip().startswith("echo"):
        info.test_command = ["npm", "test", "--silent"]
    info.extra["frameworks"] = sorted(
        {name for pkg, name in _JS_FRAMEWORKS.items() if pkg in deps or pkg in dev}
    )
    if "main" in data:
        info.extra["main"] = data["main"]
    if "bin" in data:
        info.extra["bin"] = data["bin"]
    return info


def _go_require_entries(text: str) -> list[str]:
    """Module paths required by ``go.mod`` ``require`` directives and blocks.

    Lines inside ``exclude``/``replace``/``retract`` blocks and single-line
    versions of those directives are ignored, as are ``//`` comments.
    """
    deps: list[str] = []
    block: str | None = None

    def _add(entry: str, directive: str) -> None:
        if directive != "require":
            return
        tokens = entry.split()
        if len(tokens) < 2:
            return
        path, version = tokens[0], tokens[1]
        if _GO_MODULE_RE.match(path) and _GO_VERSION_RE.match(version):
            deps.append(path)

    for raw in text.splitlines():
        line = raw.split("//", 1)[0].strip()
        if not line:
            continue
        closes = line.endswith(")")
        body = line[:-1].strip() if closes else line
        if block is not None:
            if body:
                _add(body, block)
            if closes:
                block = None
            continue
        match = _GO_DIRECTIVE_RE.match(body)
        if match is None:
            continue
        directive, rest = match.group(1), match.group(2).strip()
        if rest.startswith("("):
            rest = rest[1:].strip()
            if rest:
                _add(rest, directive)
            if not closes:
                block = directive
        else:
            _add(rest, directive)
    return deps


def parse_go_mod(path: Path, rel: str) -> ManifestInfo:
    info = ManifestInfo(path=rel, ecosystem="go")
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        info.extra["parse_error"] = str(exc)
        return info
    m = re.search(r"^module\s+(\S+)", text, re.M)
    if m:
        info.name = m.group(1)
    info.dependencies = _go_require_entries(text)
    info.test_command = ["go", "test", "./..."]
    return info


def parse_cargo_toml(path: Path, rel: str) -> ManifestInfo:
    info = ManifestInfo(path=rel, ecosystem="rust")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (tomllib.TOMLDecodeError, OSError, UnicodeDecodeError) as exc:
        info.extra["parse_error"] = str(exc)
        return info
    pkg = _mapping(data.get("package"), "package", info)
    info.name = _optional_str(pkg.get("name"), "package.name", info)
    info.version = _optional_str(pkg.get("version"), "package.version", info)
    info.dependencies = _dep_names(_mapping(data.get("dependencies"), "dependencies", info))
    info.dev_dependencies = _dep_names(
        _mapping(data.get("dev-dependencies"), "dev-dependencies", info)
    )
    info.test_command = ["cargo", "test", "--quiet"]
    return info


def parse_pom_xml(path: Path, rel: str) -> ManifestInfo:
    info = ManifestInfo(path=rel, ecosystem="java")
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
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
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
        info.extra["parse_error"] = str(exc)
        return info
    if not isinstance(data, dict):
        _mark_parse_error(info, f"root must be an object, got {type(data).__name__}")
        return info
    info.name = _optional_str(data.get("name"), "name", info)
    info.dependencies = _dep_names(_mapping(data.get("require"), "require", info))
    info.dev_dependencies = _dep_names(_mapping(data.get("require-dev"), "require-dev", info))
    info.scripts = _typed_scripts(info, data.get("scripts"), "scripts")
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
            if not isinstance(dep, str):
                continue
            base = re.split(r"[<>=!~^\[; *]", dep.strip(), maxsplit=1)[0].lower().replace("_", "-")
            for key, label in _PY_FRAMEWORKS.items():
                if base == key.replace("_", "-"):
                    found.add(label)
    return sorted(found)
