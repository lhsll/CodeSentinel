"""Compare bundled web notices to a clean `npm ci`. Print new text with --print."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "src/codesentinel/THIRD_PARTY_NOTICES.txt"
FRONT = ROOT / "frontend"
# Include runtime dependencies even if tree-shaken, and core notices for build
# helpers and generated CSS. The build tool distributions are not redistributed.
HELPERS = {"node_modules/" + name for name in ("tailwindcss", "vite", "rollup", "esbuild")}


def notices(front: Path) -> str:
    locked = json.loads((front / "package-lock.json").read_text(encoding="utf-8"))["packages"]
    keys = HELPERS | {path for path, meta in locked.items() if path and not meta.get("dev")}
    groups: dict[str, list[str]] = {}
    base = (front / "node_modules").resolve(strict=True)
    for key in sorted(keys):
        folder = (front / key).resolve(strict=True)
        if not folder.is_relative_to(base):
            raise ValueError("component outside node_modules")
        pkg = json.loads((folder / "package.json").read_text(encoding="utf-8"))
        name = pkg["name"]
        version = pkg["version"]
        if key.split("node_modules/")[-1] != name or version != locked[key]["version"]:
            raise ValueError(f"component mismatch: {key}")
        if pkg.get("license") != "MIT":
            raise ValueError(f"review license for {key}")
        (path,) = sorted(folder.glob("LICENSE*"))
        if not path.resolve(strict=True).is_relative_to(folder):
            raise ValueError("unexpected license path")
        text = path.read_text(encoding="utf-8").strip()
        if name in {"rollup", "vite"}:
            core, marker, _ = text.partition("\n# Licenses of bundled dependencies")
            if not marker:
                raise ValueError(f"review changed license format: {key}")
            text = core.rstrip()
        if "Permission is hereby granted" not in text:
            raise ValueError(f"review license for {key}")
        groups.setdefault(text, []).append(f"{name}@{version}")
    header = (
        "CodeSentinel | Third-party web notices\n\n"
        "The web console uses MIT-licensed components. The following notices cover the\n"
        "locked frontend runtime dependency set (including transitive packages, even\n"
        "if optimized away) and core notices for Vite, Rollup, esbuild and Tailwind\n"
        "helpers/styles. The build tools themselves are not shipped with the wheel.\n"
        "Third-party components retain their own licenses. Identical texts are grouped."
    )
    sections = [header, *("\n".join(names) + "\n\n" + text for text, names in groups.items())]
    return ("\n\n" + "-" * 72 + "\n\n").join(sections) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--print", action="store_true", dest="emit")
    options = parser.parse_args()
    text = notices(FRONT)
    if options.emit:
        print(text, end="")
    elif not TARGET.is_file() or TARGET.read_text(encoding="utf-8") != text:
        raise SystemExit("Web notices missing or stale. Review scripts/web_notices.py --print")
    else:
        print("Third-party web notices match the installed lockfile components")


if __name__ == "__main__":
    main()
