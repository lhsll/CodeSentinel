"""REST API (FastAPI) exposing the shared application services."""

from codesentinel.api.app import create_app

__all__ = ["create_app"]
