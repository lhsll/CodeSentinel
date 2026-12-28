"""REST API (FastAPI) exposing the shared application services."""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from codesentinel.api.app import create_app

__all__ = ["create_app"]


def __getattr__(name: str) -> Any:
    if name == "create_app":
        from codesentinel.api.app import create_app

        return create_app
    raise AttributeError(name)
