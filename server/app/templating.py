"""
templating.py — renders pages.

Every signed-in page goes through render(), so the layout always knows who is
signed in, which apps to show in the top bar, and which tab is current. The tab
list only includes apps the user is allowed to open.
"""
from __future__ import annotations

from typing import Optional

from fastapi import Request
from fastapi.templating import Jinja2Templates

from . import config, models
from .plugin import LoadedPlugin

templates = Jinja2Templates(directory=str(config.TEMPLATES_DIR))

# Populated once at startup by main.create_app().
_PLUGINS: list[LoadedPlugin] = []


def set_plugins(plugins: list[LoadedPlugin]) -> None:
    global _PLUGINS
    _PLUGINS = list(plugins)


def nav_apps_for(user) -> list[dict]:
    """Top-bar tabs the given user is allowed to see."""
    out = []
    for p in _PLUGINS:
        if models.user_can_access(user, p.meta.slug):
            out.append({
                "name": p.meta.name,
                "icon": p.meta.icon,
                "url_prefix": p.meta.url_prefix,
                "slug": p.meta.slug,
            })
    return out


def render(request: Request, name: str, user=None, active_slug: Optional[str] = None, **ctx):
    nav = nav_apps_for(user) if user is not None else []
    for tab in nav:
        tab["active"] = (tab["slug"] == active_slug)
    context = {
        "current_user": user,
        "nav_apps": nav,
        "active_slug": active_slug,
        **ctx,
    }
    return templates.TemplateResponse(request, name, context)
