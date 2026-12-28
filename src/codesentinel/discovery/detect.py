"""Project detection: languages, ecosystems, manifests, git state, test commands."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from codesentinel.core.enums import Language
from codesentinel.core.models import GitInfo, ManifestInfo, ProjectProfile
from codesentinel.discovery.languages import is_code_language
from codesentinel.discovery.manifests import parse_manifest, python_frameworks
from codesentinel.discovery.structure import summarize_structure
from codesentinel.scanner.walker import FileInventory, walk_project

_ENTRY_CANDIDATES = (
    "main.py",
    "app.py",
    "__main__.py",
    "manage.py",
    "wsgi.py",
    "asgi.py",
    "cli.py",
    "src/main.py",
    "src/__main__.py",
    "src/app.py",
    "index.js",
    "index.ts",
    "index.mjs",
    "src/index.js",
    "src/index.ts",
    "src/main.ts",
    "main.go",
    "cmd/main.go",
    "src/main.rs",
    "main.rs",
    "Main.java",
    "src/main/java/Main.java",
    "bin/cli.js",
)
_ECOSYSTEM_BY_LANGUAGE: dict[Language, str] = {
    Language.PYTHON: "python",
    Language.JAVASCRIPT: "javascript",
    Language.TYPESCRIPT: "javascript",
    Language.GO: "go",
    Language.RUST: "rust",
    Language.JAVA: "java",
    Language.RUBY: "ruby",
    Language.PHP: "php",
}
_TEST_COMMANDS_BY_LANG: dict[Language, list[str]] = {
    Language.PYTHON: ["python3", "-m", "pytest", "-q"],
    Language.JAVASCRIPT: ["npm", "test", "--silent"],
    Language.TYPESCRIPT: ["npm", "test", "--silent"],
    Language.GO: ["go", "test", "./..."],
    Language.RUST: ["cargo", "test", "--quiet"],
    Language.JAVA: ["mvn", "-q", "test"],
    Language.RUBY: ["bundle", "exec", "rspec"],
    Language.PHP: ["vendor/bin/phpunit"],
}


def read_git_info(root: Path, timeout: float = 10.0) -> GitInfo:
    def git(*args: str) -> subprocess.CompletedProcess[str] | None:
        try:
            return subprocess.run(
                ["git", "-C", str(root), *args],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None

    inside = git("rev-parse", "--is-inside-work-tree")
    if inside is None or inside.returncode != 0 or inside.stdout.strip() != "true":
        return GitInfo(is_repo=False)
    branch = git("branch", "--show-current")
    head = git("rev-parse", "HEAD")
    status = git("status", "--porcelain")
    modified: list[str] = []
    untracked: list[str] = []
    if status is not None and status.returncode == 0:
        for line in status.stdout.splitlines():
            if len(line) < 4:
                continue
            code, path = line[:2], line[3:].strip()
            if " -> " in path:
                path = path.split(" -> ", 1)[1]
            path = path.strip('"')
            if code == "??":
                untracked.append(path)
            else:
                modified.append(path)
    return GitInfo(
        is_repo=True,
        branch=(branch.stdout.strip() or None) if branch is not None else None,
        head_sha=(head.stdout.strip() or None)
        if head is not None and head.returncode == 0
        else None,
        dirty=bool(modified or untracked),
        modified_files=sorted(modified),
        untracked_files=sorted(untracked),
    )


class ProjectDetector:
    """Identify what a directory contains without executing any project code."""

    def __init__(
        self,
        *,
        max_files: int = 5000,
        max_file_bytes: int = 1_000_000,
        extra_ignores: list[str] | None = None,
    ) -> None:
        self.max_files = max_files
        self.max_file_bytes = max_file_bytes
        self.extra_ignores = extra_ignores

    def inventory(self, root: Path) -> FileInventory:
        return walk_project(
            root,
            max_files=self.max_files,
            max_file_bytes=self.max_file_bytes,
            extra_ignores=self.extra_ignores,
        )

    def detect(self, root: Path) -> ProjectProfile:
        root = Path(root).resolve()
        inventory = self.inventory(root)
        summary = summarize_structure(inventory)
        manifests: list[ManifestInfo] = []
        for sf in inventory.files:
            parsed = parse_manifest(sf.path, sf.rel_path)
            if parsed is not None:
                manifests.append(parsed)

        ecosystems = sorted({m.ecosystem for m in manifests})
        frameworks = set(python_frameworks(manifests))
        for m in manifests:
            frameworks.update(m.extra.get("frameworks", []) or [])
            if m.extra.get("pytest"):
                frameworks.add("pytest")
        if any(sf.rel_path.endswith(("conftest.py", "pytest.ini")) for sf in inventory.files):
            frameworks.add("pytest")
        if summary.primary_language is Language.GO:
            frameworks.add("go-test")
        if summary.primary_language is Language.RUST:
            frameworks.add("cargo-test")
        if any(sf.rel_path.endswith(("test_java.py", "Test.java")) for sf in inventory.files):
            frameworks.add("junit")
        if any(f.rel_path.endswith("_spec.rb") for f in inventory.files):
            frameworks.add("rspec")
        if any(
            f.rel_path.endswith("phpunit.xml") or f.rel_path.endswith("phpunit.xml.dist")
            for f in inventory.files
        ):
            frameworks.add("phpunit")

        test_command = self._resolve_test_command(summary.primary_language, manifests)
        has_tests = summary.test_file_count > 0 or any(
            sf.rel_path.split("/")[0] in ("tests", "test", "spec", "__tests__")
            for sf in inventory.files
        )
        entry_points = self._entry_points(root, inventory, manifests)
        build_scripts = self._build_scripts(manifests, inventory)
        git = read_git_info(root)

        name = self._project_name(root, manifests)
        return ProjectProfile(
            name=name,
            root=str(root),
            languages=summary.languages,
            primary_language=summary.primary_language,
            ecosystems=ecosystems,
            manifests=manifests,
            test_frameworks=sorted(frameworks),
            test_command=test_command if has_tests else None,
            entry_points=entry_points,
            git=git,
            total_files=summary.total_files,
            source_files=summary.source_files,
            total_lines=summary.total_lines,
            has_tests=has_tests,
            build_scripts=build_scripts,
            warnings=list(inventory.warnings),
        )

    @staticmethod
    def _project_name(root: Path, manifests: list[ManifestInfo]) -> str:
        for m in manifests:
            if m.name and m.ecosystem in ("python", "javascript", "rust", "go", "php"):
                return m.name
        return root.name

    @staticmethod
    def _resolve_test_command(
        language: Language, manifests: list[ManifestInfo]
    ) -> list[str] | None:
        ecosystem = _ECOSYSTEM_BY_LANGUAGE.get(language)
        if ecosystem:
            for m in manifests:
                if m.ecosystem == ecosystem and m.test_command:
                    return list(m.test_command)
        for m in manifests:
            if m.test_command:
                return list(m.test_command)
        return _TEST_COMMANDS_BY_LANG.get(language)

    @staticmethod
    def _entry_points(
        root: Path, inventory: FileInventory, manifests: list[ManifestInfo]
    ) -> list[str]:
        entries: list[str] = []
        present = {sf.rel_path for sf in inventory.files}
        for cand in _ENTRY_CANDIDATES:
            if cand in present:
                entries.append(cand)
        for m in manifests:
            for script in m.extra.get("console_scripts", []) or []:
                entries.append(f"console:{script}")
            if m.ecosystem == "javascript":
                for key in ("main",):
                    if m.extra.get(key):
                        entries.append(f"js:{m.extra[key]}")
        # Java/Go main entry discovery (bounded)
        for sf in inventory.files:
            if (
                sf.language is Language.GO
                and sf.rel_path.endswith("main.go")
                and sf.rel_path not in entries
            ) or (sf.language is Language.JAVA and sf.rel_path.endswith("Application.java")):
                entries.append(sf.rel_path)
        return sorted(dict.fromkeys(entries))[:20]

    @staticmethod
    def _build_scripts(manifests: list[ManifestInfo], inventory: FileInventory) -> list[str]:
        scripts: list[str] = []
        for m in manifests:
            for name in m.scripts:
                scripts.append(f"{m.path}:scripts.{name}")
        names = {sf.rel_path for sf in inventory.files}
        for f in ("Makefile", "Dockerfile", "docker-compose.yml", "compose.yaml", "setup.py"):
            if f in names:
                scripts.append(f)
        return sorted(scripts)[:50]


def quick_scan(root: Path) -> dict[str, object]:
    """Lightweight summary used by ``codesentinel scan``."""
    profile = ProjectDetector().detect(root)
    return {
        "name": profile.name,
        "root": profile.root,
        "primary_language": profile.primary_language.value,
        "languages": [s.model_dump(mode="json") for s in profile.languages],
        "ecosystems": profile.ecosystems,
        "manifests": [m.path for m in profile.manifests],
        "test_frameworks": profile.test_frameworks,
        "test_command": profile.test_command,
        "entry_points": profile.entry_points,
        "git": profile.git.model_dump(mode="json"),
        "total_files": profile.total_files,
        "source_files": profile.source_files,
        "total_lines": profile.total_lines,
        "has_tests": profile.has_tests,
        "build_scripts": profile.build_scripts,
        "warnings": profile.warnings,
    }


__all__ = ["ProjectDetector", "is_code_language", "quick_scan", "re", "read_git_info"]
