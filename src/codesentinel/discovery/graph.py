"""Module dependency graph extraction (imports, cycles, fan-in/fan-out, layers)."""

from __future__ import annotations

import ast
import re
import sys
from collections import defaultdict
from pathlib import PurePosixPath

from codesentinel.core.enums import Language
from codesentinel.core.models import (
    ArchitectureMap,
    CycleInfo,
    DependencyEdge,
    ModuleNode,
)
from codesentinel.scanner.walker import FileInventory, SourceFile

_JS_IMPORT = re.compile(
    r"""(?:import\s+(?:[\w*{}\s,$]+\s+from\s+)?|export\s+[\w*{}\s,$]+\s+from\s+|require\s*\(\s*|import\s*\(\s*)['"]([^'"]+)['"]""",
    re.M,
)
_GO_IMPORT_BLOCK = re.compile(r"import\s*\((.*?)\)", re.S)
_GO_IMPORT_SINGLE = re.compile(r'^\s*import\s+(?:[\w.]+\s+)?"([^"]+)"', re.M)
_GO_IMPORT_LINE = re.compile(r'"([^"]+)"')
_JAVA_IMPORT = re.compile(r"^\s*import\s+(?:static\s+)?([\w.]+(?:\.\*)?)\s*;", re.M)
_RUST_USE = re.compile(r"^\s*(?:pub\s+)?use\s+(?:crate::)?([\w:]+)", re.M)
_RUST_MOD = re.compile(r"^\s*(?:pub\s+)?mod\s+(\w+)\s*;", re.M)

_LAYER_HINTS = (
    ("api", ("api", "routes", "routers", "controllers", "handlers", "endpoints", "views")),
    ("cli", ("cli", "cmd", "commands")),
    ("core", ("core", "domain", "entities", "kernel")),
    ("models", ("models", "schemas", "dto", "types")),
    ("services", ("services", "service", "usecases", "application")),
    ("storage", ("storage", "db", "database", "repositories", "repo", "migrations")),
    ("ui", ("components", "pages", "ui", "frontend", "web", "hooks", "layouts")),
    ("infra", ("infra", "infrastructure", "adapters", "providers", "integrations", "plugins")),
    ("tests", ("tests", "test", "__tests__", "spec")),
    ("utils", ("utils", "util", "helpers", "common", "shared", "lib")),
)

_JS_EXTS = (
    "",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    "/index.ts",
    "/index.tsx",
    "/index.js",
)


def _python_module_id(rel_path: str) -> str:
    p = PurePosixPath(rel_path)
    parts = list(p.with_suffix("").parts)
    if parts and parts[0] in ("src", "lib"):
        parts = parts[1:]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _python_imports(sf: SourceFile, module_id: str) -> tuple[list[str], list[tuple[str, int]]]:
    """Return (all_import_targets, (target, lineno) pairs) for a Python file."""
    text = sf.read_text()
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return [], []
    targets: list[str] = []
    located: list[tuple[str, int]] = []
    package = module_id.rsplit(".", 1)[0] if "." in module_id else ""
    if PurePosixPath(sf.rel_path).name == "__init__.py":
        package = module_id
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                targets.append(alias.name)
                located.append((alias.name, node.lineno))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base_parts = package.split(".") if package else []
                up = node.level - 1
                if up:
                    base_parts = base_parts[:-up] if up <= len(base_parts) else []
                base = ".".join(p for p in base_parts if p)
                if node.module:
                    base = f"{base}.{node.module}" if base else node.module
            else:
                base = node.module or ""
            if base:
                targets.append(base)
                located.append((base, node.lineno))
            for alias in node.names:
                if alias.name != "*" and base:
                    targets.append(f"{base}.{alias.name}")
                    located.append((f"{base}.{alias.name}", node.lineno))
    return targets, located


def _js_imports(sf: SourceFile) -> list[tuple[str, int]]:
    text = sf.read_text()
    out: list[tuple[str, int]] = []
    for m in _JS_IMPORT.finditer(text):
        line = text.count("\n", 0, m.start()) + 1
        out.append((m.group(1), line))
    return out


def _go_imports(sf: SourceFile) -> list[tuple[str, int]]:
    text = sf.read_text()
    out: list[tuple[str, int]] = []
    for block in _GO_IMPORT_BLOCK.finditer(text):
        base_line = text.count("\n", 0, block.start()) + 1
        for i, line in enumerate(block.group(1).splitlines()):
            m = _GO_IMPORT_LINE.search(line)
            if m:
                out.append((m.group(1), base_line + i))
    for m in _GO_IMPORT_SINGLE.finditer(text):
        out.append((m.group(1), text.count("\n", 0, m.start()) + 1))
    return out


def _java_imports(sf: SourceFile) -> list[tuple[str, int]]:
    text = sf.read_text()
    return [(m.group(1), text.count("\n", 0, m.start()) + 1) for m in _JAVA_IMPORT.finditer(text)]


def _rust_imports(sf: SourceFile) -> list[tuple[str, int]]:
    text = sf.read_text()
    out: list[tuple[str, int]] = []
    for m in _RUST_USE.finditer(text):
        out.append((m.group(1), text.count("\n", 0, m.start()) + 1))
    for m in _RUST_MOD.finditer(text):
        out.append((f"crate::{m.group(1)}", text.count("\n", 0, m.start()) + 1))
    return out


def _layer_for(rel_path: str) -> str:
    parts = [p.lower() for p in PurePosixPath(rel_path).parts[:-1]]
    for part in parts:
        for layer, hints in _LAYER_HINTS:
            if part in hints:
                return layer
    return "other"


def build_architecture_map(
    inventory: FileInventory, entry_points: list[str] | None = None
) -> ArchitectureMap:
    """Build module nodes, dependency edges and detect import cycles."""
    arch = ArchitectureMap(entry_points=list(entry_points or []))
    nodes: dict[str, ModuleNode] = {}
    python_ids: dict[str, ModuleNode] = {}
    js_files: dict[str, ModuleNode] = {}

    for sf in inventory.files:
        if sf.language is Language.PYTHON:
            mid = _python_module_id(sf.rel_path) or PurePosixPath(sf.rel_path).stem
            node = ModuleNode(id=mid, path=sf.rel_path, language=sf.language, loc=sf.lines)
            nodes[mid] = node
            python_ids[mid] = node
        elif sf.language in (Language.JAVASCRIPT, Language.TYPESCRIPT):
            node = ModuleNode(id=sf.rel_path, path=sf.rel_path, language=sf.language, loc=sf.lines)
            nodes[node.id] = node
            js_files[sf.rel_path] = node
        elif sf.language in (Language.GO, Language.JAVA, Language.RUST):
            node = ModuleNode(id=sf.rel_path, path=sf.rel_path, language=sf.language, loc=sf.lines)
            nodes[node.id] = node

    external: dict[str, int] = defaultdict(int)
    edge_set: set[tuple[str, str, str]] = set()
    raw_targets: dict[str, list[str]] = defaultdict(list)

    def add_edge(source: str, target: str, kind: str, line: int | None = None) -> None:
        key = (source, target, kind)
        if key in edge_set or source == target:
            return
        edge_set.add(key)
        arch.edges.append(DependencyEdge(source=source, target=target, kind=kind, line=line))  # type: ignore[arg-type]
        if kind == "external":
            external[target] += 1

    def resolve_python(target: str) -> str | None:
        if target in python_ids:
            return target
        parts = target.split(".")
        for i in range(len(parts), 0, -1):
            cand = ".".join(parts[:i])
            if cand in python_ids:
                return cand
        return None

    def resolve_js(source_rel: str, target: str) -> str | None:
        if not target.startswith("."):
            return None
        base = PurePosixPath(source_rel).parent
        joined = (base / target).as_posix()
        parts: list[str] = []
        for part in joined.split("/"):
            if part in ("", "."):
                continue
            if part == "..":
                if parts:
                    parts.pop()
                continue
            parts.append(part)
        norm = "/".join(parts)
        for ext in _JS_EXTS:
            cand = norm + ext
            if cand in js_files:
                return cand
        return None

    for sf in inventory.files:
        if sf.language is Language.PYTHON:
            node_id = _python_module_id(sf.rel_path) or PurePosixPath(sf.rel_path).stem
            _, located = _python_imports(sf, node_id)
            for target, line in located:
                raw_targets[node_id].append(target)
                resolved = resolve_python(target)
                if resolved and resolved != node_id:
                    add_edge(node_id, resolved, "local", line)
                elif not resolved:
                    top = target.split(".")[0]
                    if top and not _looks_local(top, python_ids) and not _is_stdlib(top):
                        add_edge(node_id, top, "external", line)
        elif sf.language in (Language.JAVASCRIPT, Language.TYPESCRIPT):
            node_id = sf.rel_path
            for target, line in _js_imports(sf):
                raw_targets[node_id].append(target)
                resolved = resolve_js(sf.rel_path, target)
                if resolved and resolved != node_id:
                    add_edge(node_id, resolved, "local", line)
                elif not target.startswith("."):
                    pkg = _npm_package(target)
                    if pkg:
                        add_edge(node_id, pkg, "external", line)
        elif sf.language is Language.GO:
            node_id = sf.rel_path
            for target, line in _go_imports(sf):
                raw_targets[node_id].append(target)
                first = target.split("/")[0]
                if "." in first:
                    add_edge(node_id, target, "external", line)
        elif sf.language is Language.JAVA:
            node_id = sf.rel_path
            for target, line in _java_imports(sf):
                raw_targets[node_id].append(target)
                add_edge(node_id, target.rsplit(".", 1)[0], "external", line)
        elif sf.language is Language.RUST:
            node_id = sf.rel_path
            for target, line in _rust_imports(sf):
                raw_targets[node_id].append(target)
                if target.startswith("crate::"):
                    local = target.split("::")[1] if "::" in target else ""
                    cand = [
                        n
                        for n in nodes
                        if n.endswith(f"/{local}.rs") or n.endswith(f"{local}/mod.rs")
                    ]
                    if cand:
                        add_edge(node_id, cand[0], "local", line)
                else:
                    add_edge(node_id, target.split("::")[0], "external", line)

    for nid, node in nodes.items():
        node.imports = raw_targets.get(nid, [])[:200]

    for edge in arch.edges:
        if edge.source in nodes:
            nodes[edge.source].fan_out += 1
        if edge.target in nodes:
            nodes[edge.target].fan_in += 1

    arch.nodes = sorted(nodes.values(), key=lambda n: n.id)
    arch.external_packages = dict(sorted(external.items(), key=lambda kv: (-kv[1], kv[0])))
    arch.total_modules = len(arch.nodes)
    arch.total_edges = len(arch.edges)
    arch.cycles = find_cycles(nodes, arch.edges)
    layers: dict[str, list[str]] = defaultdict(list)
    for node in arch.nodes:
        layers[_layer_for(node.path)].append(node.id)
    arch.layers = {k: sorted(v)[:100] for k, v in sorted(layers.items())}
    return arch


def _is_stdlib(top: str) -> bool:
    return top in sys.stdlib_module_names or top in ("__future__", "typing_extensions")


def _looks_local(top: str, python_ids: dict[str, ModuleNode]) -> bool:
    return any(mid == top or mid.startswith(top + ".") for mid in python_ids)


def _npm_package(target: str) -> str | None:
    if not target or target.startswith(("node:", "http:", "https:")):
        return None
    if target.startswith("@"):
        parts = target.split("/")
        return "/".join(parts[:2]) if len(parts) >= 2 else target
    return target.split("/")[0]


def find_cycles(nodes: dict[str, ModuleNode], edges: list[DependencyEdge]) -> list[CycleInfo]:
    """Iterative Tarjan SCC; components with more than one node are cycles."""
    adjacency: dict[str, list[str]] = defaultdict(list)
    for edge in edges:
        if edge.kind == "local" and edge.source in nodes and edge.target in nodes:
            adjacency[edge.source].append(edge.target)

    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    cycles: list[CycleInfo] = []

    def strongconnect(start: str) -> None:
        nonlocal index_counter
        work: list[tuple[str, int]] = [(start, 0)]
        while work:
            node, child_i = work[-1]
            if child_i == 0:
                indices[node] = lowlink[node] = index_counter
                index_counter += 1
                stack.append(node)
                on_stack.add(node)
            recurse = False
            neighbors = adjacency.get(node, [])
            while child_i < len(neighbors):
                w = neighbors[child_i]
                child_i += 1
                if w not in indices:
                    work[-1] = (node, child_i)
                    work.append((w, 0))
                    recurse = True
                    break
                if w in on_stack:
                    lowlink[node] = min(lowlink[node], indices[w])
            if recurse:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                lowlink[parent] = min(lowlink[parent], lowlink[node])
            if lowlink[node] == indices[node]:
                comp: list[str] = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    comp.append(w)
                    if w == node:
                        break
                if len(comp) > 1:
                    cycles.append(CycleInfo(modules=sorted(comp)))

    for n in sorted(nodes):
        if n not in indices:
            strongconnect(n)
    cycles.sort(key=lambda c: (-len(c.modules), c.modules[0]))
    return cycles
