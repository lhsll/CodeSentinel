"""Offline verification of this source tree, mixed-language evidence and scan limits.

Requires the treesitter extra. No plugin, database, model or project command is used.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from codesentinel.analyzers.base import ScanContext
from codesentinel.analyzers.engine import StaticAnalysisEngine
from codesentinel.bughunter.pipeline import process_findings
from codesentinel.core.config import AuditSettings
from codesentinel.discovery import ProjectDetector, build_architecture_map
from codesentinel.discovery.calls import index_calls

ROOT = Path(__file__).resolve().parents[1]


def project() -> dict[str, object]:
    detector = ProjectDetector()
    profile = detector.detect(ROOT)
    files = detector.inventory(ROOT)
    graph = build_architecture_map(files, profile.entry_points)
    languages = sorted(lang.language.value for lang in profile.languages)
    assert {"python", "typescript"} <= set(languages)
    assert {"pyproject.toml", "frontend/package.json"} <= {m.path for m in profile.manifests}
    assert graph.total_modules > 100
    assert graph.total_edges > 0
    return {
        "project": "CodeSentinel",
        "languages": languages,
        "manifest_count": len(profile.manifests),
        "modules": graph.total_modules,
        "edges": graph.total_edges,
        "truncated": files.truncated,
    }


def mixed(root: Path) -> dict[str, object]:
    sources = {
        "basket.py": "def add(v, items=[]):\n    items.append(v)\n    return items\n",
        "a.ts": "function bad(n:number){ return n === NaN || check(n); }\n",
        "b.js": "function bad(n){ return n !== NaN && check(n); }\n",
        "main.go": 'package main\nfunc main(){ println("hello") }\n',
        "main.rs": "fn main() { show(1); }\n",
        "Main.java": "class Main { void run() { print(1); } }\n",
    }
    for name, contents in sources.items():
        (root / name).write_text(contents, encoding="utf-8")
    detector = ProjectDetector()
    profile = detector.detect(root)
    files = detector.inventory(root)
    index = index_calls(files)
    assert not index.missing
    assert not index.truncated
    assert not index.malformed
    assert {s.path for s in index.sites} == set(sources)
    policy = AuditSettings(enabled_analyzers=["rules"])
    result = StaticAnalysisEngine().run(ScanContext(root, files, profile, policy))
    assert [stat.name for stat in result.stats if stat.ran] == ["rules"]
    evidence = process_findings(result.findings, files)
    hits = {
        (f.draft.rule_id, f.draft.location.path, f.draft.location.line): f.verified
        for f in evidence.findings
    }
    expected = {
        ("CS-B001", "basket.py", 1): True,
        ("CS-B102", "a.ts", 1): False,
        ("CS-B102", "b.js", 1): False,
    }
    for key, confirmed in expected.items():
        assert hits[key] is confirmed, key
    assert {p.name: p.read_text(encoding="utf-8") for p in root.iterdir()} == sources
    return {
        "indexed": index.indexed,
        "sites": len(index.sites),
        "checks": [
            {"rule": r, "file": p, "line": n, "static_evidence_confirmed": hits[r, p, n]}
            for r, p, n in expected
        ],
        "inputs_unchanged": True,
    }


def large(root: Path) -> dict[str, object]:
    for i in range(5100):
        (root / f"module{i:04d}.py").write_text("value = 1\n", encoding="utf-8")
    files = ProjectDetector().inventory(root)
    assert files.truncated
    assert len(files.files) == 5000
    assert files.files[-1].rel_path == "module4999.py"
    assert any("file limit reached" in w for w in files.warnings)
    return {"generated": 5100, "retained": len(files.files), "truncated": files.truncated}


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions must be enabled")
    with tempfile.TemporaryDirectory() as m, tempfile.TemporaryDirectory() as big:
        checks = {"self": project(), "mixed": mixed(Path(m)), "bounded": large(Path(big))}
        print(json.dumps(checks, indent=2))
