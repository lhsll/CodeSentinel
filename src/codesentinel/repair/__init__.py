"""Automatic repair: strategies, patch utilities, isolated worktrees and the repair engine."""

from codesentinel.repair.engine import AttemptOutcome, RepairEngine, RepairOutcome
from codesentinel.repair.patch import (
    apply_patch,
    check_patch,
    make_unified_diff,
    normalize_diff,
    patch_stats,
)
from codesentinel.repair.strategies import (
    STRATEGIES,
    apply_strategy,
    get_strategy,
    supports_autofix,
)
from codesentinel.repair.worktree import Worktree, WorktreeManager

__all__ = [
    "STRATEGIES",
    "AttemptOutcome",
    "RepairEngine",
    "RepairOutcome",
    "Worktree",
    "WorktreeManager",
    "apply_patch",
    "apply_strategy",
    "check_patch",
    "get_strategy",
    "make_unified_diff",
    "normalize_diff",
    "patch_stats",
    "supports_autofix",
]
