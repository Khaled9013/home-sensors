"""
plugin.py — how sub-apps are found and loaded.

A sub-app is a folder under app/apps/ that provides:
    APP_META   its name, icon and URL prefix
    router     its pages and API routes
and optionally on_startup / on_shutdown for background work.

Adding a new one means dropping a folder in and restarting. Nothing else in
the app needs to change.
"""
from __future__ import annotations

import importlib
import pkgutil
from dataclasses import dataclass
from types import ModuleType

from fastapi import APIRouter


@dataclass(frozen=True)
class PluginMeta:
    name: str            # human label shown on the top-bar tab
    icon: str            # emoji or short glyph for the tab
    url_prefix: str      # mount prefix, e.g. "/apps/ir_sender"

    @property
    def slug(self) -> str:
        """Stable identifier used for per-app access grants (last path segment)."""
        return self.url_prefix.rstrip("/").rsplit("/", 1)[-1]


@dataclass
class LoadedPlugin:
    meta: PluginMeta
    module: ModuleType
    router: APIRouter


def discover_plugins() -> list[LoadedPlugin]:
    """Import every package under app.apps that exposes APP_META + router."""
    import app.apps as apps_pkg

    found: list[LoadedPlugin] = []
    for info in pkgutil.iter_modules(apps_pkg.__path__):
        if not info.ispkg:
            continue
        module = importlib.import_module(f"app.apps.{info.name}")
        meta = getattr(module, "APP_META", None)
        router = getattr(module, "router", None)
        if isinstance(meta, PluginMeta) and isinstance(router, APIRouter):
            found.append(LoadedPlugin(meta=meta, module=module, router=router))
    found.sort(key=lambda p: p.meta.name.lower())
    return found
