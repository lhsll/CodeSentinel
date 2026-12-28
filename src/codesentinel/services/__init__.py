"""Application services shared by the CLI and the REST API."""

from codesentinel.services.container import AppContainer, build_container

__all__ = ["AppContainer", "build_container"]
