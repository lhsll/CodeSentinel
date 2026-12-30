"""Publish complete private bytes once in an existing, operator-controlled directory."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from codesentinel.core.errors import ConflictError, ValidationError


def write_new(path: Path, payload: bytes, *, project_root: Path) -> None:
    """No fallback to overwriting or copying across filesystems on link failure."""
    if path.name in ("", ".."):
        raise ValidationError("Choose a new file outside the source project.")
    try:
        parent = path.parent.resolve(strict=True)
        if parent.is_relative_to(project_root) or parent.is_relative_to(project_root.resolve()):
            raise ValidationError("Save outside the source project.")
        with tempfile.NamedTemporaryFile(dir=parent, prefix=".patch-", delete=False) as stage:
            staged = Path(stage.name)
            try:
                stage.write(payload)
                stage.flush()
                os.fsync(stage.fileno())
                stage.close()
                # Publish the completed inode, never following/replacing a destination symlink.
                os.link(staged, parent / path.name)
            finally:
                staged.unlink(missing_ok=True)
    except FileExistsError as exc:
        raise ConflictError("Output exists. Choose a new file.") from exc
    except (OSError, ValueError, RuntimeError) as exc:
        raise ValidationError(
            "Cannot save patch. Check the destination and hard-link support."
        ) from exc
