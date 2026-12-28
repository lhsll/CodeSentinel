"""CLI context: lazily builds settings and the application container."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from codesentinel.core.config import Settings
from codesentinel.services.container import AppContainer, build_container


@dataclass
class CliContext:
    config_path: str | None = None
    data_dir: str | None = None
    json_output: bool = False
    verbose: bool = False
    _settings: Settings | None = field(default=None, repr=False)
    _container: AppContainer | None = field(default=None, repr=False)

    def settings(self) -> Settings:
        if self._settings is None:
            overrides: dict[str, Any] = {}
            if self.data_dir:
                overrides["data_dir"] = self.data_dir
            self._settings = Settings.load(self.config_path, overrides or None)
        return self._settings

    def container(self) -> AppContainer:
        if self._container is None:
            self._container = build_container(self.settings())
        return self._container

    def close(self) -> None:
        if self._container is not None:
            self._container.close()
            self._container = None
