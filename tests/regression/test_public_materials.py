"""Release materials must be reviewed independently from raw test data."""

from __future__ import annotations

import runpy
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PUBLIC_MATERIALS = runpy.run_path(str(ROOT / "scripts/check_layout.py"))["public_materials"]


@pytest.fixture
def sample(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / "docs/images", tmp_path / "docs/images")
    (tmp_path / "README.md").write_text("Use 127.0.0.1 with version 10.2.3 and ${DEMO_URL}.\n")
    PUBLIC_MATERIALS(tmp_path)
    return tmp_path


@pytest.mark.parametrize(
    "trace",
    [
        "/home/fictional/demo",
        "%2FUsers%2Fexample%2Fcheckout",
        "file:///example/path",
        r"C:\Users\sample\workspace",
        "tsk_" + "0" * 10 + "_" + "a" * 8,
        "192.168." + "2.3",
        "172.16." + "0.1",
        "10.0." + "1.2",
        "100.64." + "1.1",
    ],
)
def test_public_text_rejected_without_repeating_trace(sample: Path, trace: str) -> None:
    path = sample / "docs/test.md"
    path.write_text(f"```text\n{trace}\n```\n")
    with pytest.raises(ValueError, match=r"docs/test.md:2") as error:
        PUBLIC_MATERIALS(sample)
    assert trace not in str(error.value)


@pytest.mark.parametrize("name", ["images/extra.png", "images/repair.png", "receipt.json"])
def test_raw_materials_not_approved(sample: Path, name: str) -> None:
    with (sample / "docs" / name).open("ab") as f:
        f.write(b"unreviewed")
    with pytest.raises(ValueError, match=r"Unexpected|Review pixels"):
        PUBLIC_MATERIALS(sample)


def test_private_filename_stays_out_of_diagnostics(sample: Path) -> None:
    name = "rpt_" + "0" * 10 + "_" + "b" * 8 + ".md"
    (sample / "docs" / name).write_text("example")
    with pytest.raises(ValueError, match="documentation filename") as error:
        PUBLIC_MATERIALS(sample)
    assert name not in str(error.value)


def test_issue_template_is_checked(sample: Path) -> None:
    folder = sample / ".github/ISSUE_TEMPLATE"
    folder.mkdir(parents=True)
    (folder / "example.yml").write_text("description: file:///private/example\n")
    with pytest.raises(ValueError, match="local trace"):
        PUBLIC_MATERIALS(sample)
