"""Repair inputs are pinned to byte-level source evidence."""

import hashlib

import pytest

from codesentinel.core.errors import PatchConflict
from codesentinel.repair.policy import checked_source


def test_snapshot_validation(tmp_path):
    src = tmp_path / "demo.py"
    src.write_text("sample()")
    ok = {"source_bytes": 8, "source_sha256": hashlib.sha256(src.read_bytes()).hexdigest()}
    assert checked_source(src, ok) == "sample()"
    for bad in [
        {},
        dict(ok, source_bytes=True),
        dict(ok, source_bytes=-1),
        dict(ok, source_sha256="xyz"),
    ]:
        with pytest.raises(PatchConflict, match="snapshot unavailable"):
            checked_source(src, bad)
    link = tmp_path / "link.py"
    link.symlink_to(src)
    with pytest.raises(PatchConflict, match="path changed"):
        checked_source(link, ok)
    src.write_text("other!()")
    with pytest.raises(PatchConflict, match="source changed"):
        checked_source(src, ok)
