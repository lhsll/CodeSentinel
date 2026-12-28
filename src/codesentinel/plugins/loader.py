"""Plugin system: load analyzers and rule packs from configured directories or entry points."""

from __future__ import annotations

import importlib.metadata
import importlib.util
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from codesentinel.analyzers.base import AnalyzerAdapter
from codesentinel.analyzers.rulekit import Rule
from codesentinel.core.logging import get_logger
from codesentinel.core.redaction import redact

if TYPE_CHECKING:
    from codesentinel.services.container import AppContainer

log = get_logger(__name__)
ENTRY_POINT_GROUP = "codesentinel.plugins"


@dataclass
class PluginInfo:
    name: str
    kind: str = "plugin"
    version: str = "0.0.0"
    path: str = ""
    description: str = ""
    status: str = "loaded"
    error: str | None = None
    registered: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "version": self.version,
            "path": self.path,
            "description": self.description,
            "status": self.status,
            "error": self.error,
            "registered": self.registered,
        }


class PluginRegistry:
    """The narrow API plugins may use. Plugins cannot touch storage or workflow internals."""

    def __init__(self, container: AppContainer, plugin_name: str) -> None:
        self.container = container
        self.plugin_name = plugin_name
        self.registered: list[str] = []

    def register_analyzer(self, adapter: AnalyzerAdapter) -> None:
        self.container.analyzers.register(adapter)
        self.registered.append(f"analyzer:{adapter.name}")

    def register_rule(self, rule: Rule, *, pack: str = "plugin") -> None:
        pack_name = (
            f"plugin:{self.plugin_name}"
            if pack == "plugin"
            else f"plugin:{self.plugin_name}:{pack}"
        )
        rule_adapter = self._rule_adapter()
        rule_adapter.packs.setdefault(pack_name, []).append(rule)
        self.registered.append(f"rule:{rule.meta.id}")

    def _rule_adapter(self) -> Any:
        for adapter in self.container.analyzers.adapters:
            if adapter.name == "rules":
                return adapter
        raise RuntimeError("rule pack adapter is not registered")


class PluginManager:
    def __init__(self, container: AppContainer) -> None:
        self.container = container
        self._plugins: list[PluginInfo] = []
        self._loaded = False

    def search_dirs(self) -> list[Path]:
        dirs = [Path(p).expanduser() for p in self.container.settings.plugins.dirs]
        dirs.append(self.container.settings.resolved_data_dir() / "plugins")
        return dirs

    def load(self) -> list[PluginInfo]:
        if self._loaded:
            return self._plugins
        self._loaded = True
        for base in self.search_dirs():
            if not base.is_dir():
                continue
            for entry in sorted(base.iterdir()):
                plugin_file = entry / "plugin.py" if entry.is_dir() else None
                if plugin_file is None or not plugin_file.is_file():
                    continue
                self._load_file(entry.name, plugin_file)
        self._load_entry_points()
        return self._plugins

    def _load_file(self, name: str, path: Path) -> None:
        info = PluginInfo(name=name, path=str(path))
        try:
            spec = importlib.util.spec_from_file_location(f"codesentinel_plugin_{name}", path)
            if spec is None or spec.loader is None:
                raise ImportError("cannot create module spec")
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            register = getattr(module, "register", None)
            if not callable(register):
                raise AttributeError("plugin.py must define register(registry)")
            info.version = str(getattr(module, "PLUGIN_VERSION", "0.0.0"))
            info.description = str(getattr(module, "PLUGIN_DESCRIPTION", ""))
            registry = PluginRegistry(self.container, name)
            register(registry)
            info.registered = registry.registered
        except Exception as exc:
            info.status = "error"
            info.error = redact(f"{type(exc).__name__}: {exc}")
            log.warning("plugin %s failed to load: %s", name, info.error)
        self._plugins.append(info)

    def _load_entry_points(self) -> None:
        try:
            eps = importlib.metadata.entry_points(group=ENTRY_POINT_GROUP)
        except Exception:  # pragma: no cover - metadata backends differ
            return
        for ep in eps:
            info = PluginInfo(name=ep.name, kind="entry_point", path=f"{ep.value}")
            try:
                target = ep.load()
                registry = PluginRegistry(self.container, ep.name)
                if callable(target):
                    target(registry)
                info.registered = registry.registered
            except Exception as exc:
                info.status = "error"
                info.error = redact(f"{type(exc).__name__}: {exc}")
                log.warning("entry point plugin %s failed: %s", ep.name, info.error)
            self._plugins.append(info)

    def list(self) -> list[PluginInfo]:
        if not self._loaded:
            self.load()
        return list(self._plugins)
