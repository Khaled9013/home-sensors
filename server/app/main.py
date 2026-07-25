"""
main.py — builds the application.

Sets up the database, the first admin account, the sub-apps and their pages.
Sub-apps are found once at startup and the same list is used both to mount
their routes and to start and stop their background services.
"""
from __future__ import annotations

from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from . import auth, config, db, models, shell_routes, templating
from .plugin import discover_plugins


def create_app() -> FastAPI:
    plugins = discover_plugins()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db.init_db()
        models.ensure_seed_admin()
        templating.set_plugins(plugins)
        for plugin in plugins:
            on_startup = getattr(plugin.module, "on_startup", None)
            if callable(on_startup):
                await on_startup(app)
        try:
            yield
        finally:
            for plugin in plugins:
                on_shutdown = getattr(plugin.module, "on_shutdown", None)
                if callable(on_shutdown):
                    await on_shutdown(app)

    app = FastAPI(title="Home Sensors Hub", lifespan=lifespan)
    app.state.plugins = plugins

    auth.install(app)

    app.mount("/static", StaticFiles(directory=str(config.STATIC_DIR)), name="static")

    app.include_router(shell_routes.router)

    for plugin in plugins:
        app.include_router(plugin.router, prefix=plugin.meta.url_prefix)

    return app


app = create_app()


def run() -> None:
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000)


if __name__ == "__main__":
    run()
