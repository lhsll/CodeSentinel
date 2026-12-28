"""Command line interface."""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from codesentinel.cli.main import app

__all__ = ["app"]


def __getattr__(name: str) -> Any:
    if name == "app":
        from codesentinel.cli.main import app

        return app
    raise AttributeError(name)
