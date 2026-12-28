"""Build a portable wheel in a clean temporary tree, optionally including Vite output."""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    options = parser.parse_args()
    output = options.output.resolve()
    ui = ROOT / "frontend/dist"
    assets = [
        ui / "index.html",
        *sorted((ui / "assets").glob("*.js")),
        *sorted((ui / "assets").glob("*.css")),
    ]
    if not assets[0].is_file() or {p.suffix for p in assets} != {".js", ".css", ".html"}:
        raise SystemExit("Missing assets: first run npm ci && npm run build in frontend/")
    html = assets[0].read_text(encoding="utf-8")
    uv = shutil.which("uv")
    if not uv:
        raise SystemExit("uv is required to build a distribution")
    with tempfile.TemporaryDirectory(prefix="cs-release-") as temp:
        stage = Path(temp)
        for name in ("pyproject.toml", "README.md", "LICENSE"):
            shutil.copy2(ROOT / name, stage / name)
        shutil.copytree(
            ROOT / "src/codesentinel",
            stage / "src/codesentinel",
            ignore=shutil.ignore_patterns(
                "__pycache__", "*.pyc", "*.pyo", "web", "*.sqlite*", "*.db", "*.log"
            ),
        )
        for file in assets:
            rel = file.relative_to(ui)
            if not file.resolve().is_relative_to(ui.resolve()) or (
                file != assets[0] and ("/" + rel.as_posix()) not in html
            ):
                raise ValueError(f"Unexpected UI artifact: {rel}")
            target = stage / "src/codesentinel/web" / rel
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copy2(file, target)
        subprocess.run([uv, "build", "--wheel", "--no-create-gitignore"], check=True, cwd=stage)  # noqa: S603
        (wheel,) = (stage / "dist").glob("*.whl")
        with zipfile.ZipFile(wheel) as zf:
            names = zf.namelist()
            notice = "codesentinel/THIRD_PARTY_NOTICES.txt"
            if not zf.read(notice) or zf.read(notice) != (ROOT / "src" / notice).read_bytes():
                raise ValueError("Web license notices must be included without changes")
            assert zf.testzip() is None
            assert all("codesentinel/web/" + f.relative_to(ui).as_posix() in names for f in assets)
            assert any(
                n.startswith("codesentinel/migrations/versions/") and "0001" in n for n in names
            )
            assert not any("node_modules" in n or "__pycache__" in n for n in names)
        output.mkdir(exist_ok=True, parents=True)
        dest = output / wheel.name
        shutil.copyfile(wheel, dest)
        print(hashlib.sha256(dest.read_bytes()).hexdigest(), dest.name)


if __name__ == "__main__":
    main()
