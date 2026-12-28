"""Check weighted coverage.py statements + branches, no rounded passes."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def evaluate(path: Path) -> int:
    data = json.loads(path.read_text())
    assert data["meta"]["branch_coverage"], "branch data required"
    failed = False
    for label, threshold in [("overall", 80), ("core", 90), ("repair", 95)]:
        rows = [
            v["summary"]
            for name, v in data["files"].items()
            if label == "overall" or f"/codesentinel/{label}/" in "/" + name
        ]
        total = sum(v["num_statements"] + v["num_branches"] for v in rows)
        hit = sum(v["covered_lines"] + v["covered_branches"] for v in rows)
        if not total:
            raise ValueError("missing coverage group: " + label)
        print(f"{label}: {hit}/{total} ({hit / total:.3%}) target >= {threshold}%")
        failed |= hit * 100 < total * threshold
    return int(failed)


if __name__ == "__main__":
    sys.exit(evaluate(Path(sys.argv[1] if len(sys.argv) > 1 else "coverage.json")))
