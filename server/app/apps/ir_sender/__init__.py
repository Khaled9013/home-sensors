"""
__init__.py — entry point for the Home Sensors sub-app.

Provides what the app loader looks for: APP_META, router, and the start/stop
hooks that run the network listener alongside the website.

The folder is still called ir_sender because the last part of the URL prefix is
what per-user access is recorded against. Renaming it would take away everyone's
existing access.
"""
from __future__ import annotations

from app.plugin import PluginMeta

from . import service
from .router import router

APP_META = PluginMeta(name="Home Sensors", icon="\U0001F321", url_prefix="/apps/ir_sender")

__all__ = ["APP_META", "router", "on_startup", "on_shutdown"]


async def on_startup(app) -> None:
    await service.start(app)


async def on_shutdown(app) -> None:
    await service.stop(app)
