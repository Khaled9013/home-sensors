"""
auth.py — session/remember-me plumbing and FastAPI auth dependencies.

Cookie model:
  - Session cookie (ac_session): opaque 256-bit token, httpOnly, server-side in
    SQLite with a sliding 15-minute idle expiry (see models.resolve_session).
  - Remember cookie (ac_remember): optional 30-day token, httpOnly, hashed in DB,
    rotated on every use. When the short session is gone but a valid remember
    token is present, a new session is silently minted.

Dependencies exported for routes:
  require_user                 -> authenticated user Row (redirects to /signin)
  require_admin                -> user Row, admin only (403 otherwise)
  require_app_access(slug)     -> dependency factory gating a sub-app
  authenticate_ws(websocket)   -> user Row | None  (session-only, for WebSockets)

install(app) registers the redirect exception handler.
"""
from __future__ import annotations

from typing import Optional

from fastapi import Depends, HTTPException, Request, Response, WebSocket
from starlette.responses import RedirectResponse

from . import config, models


# ── redirect-as-exception (lets dependencies bounce unauthenticated users) ─────
class RedirectException(Exception):
    def __init__(self, location: str, status_code: int = 303):
        self.location = location
        self.status_code = status_code


def install(app) -> None:
    async def _handler(_request: Request, exc: RedirectException):
        return RedirectResponse(exc.location, status_code=exc.status_code)

    app.add_exception_handler(RedirectException, _handler)


# ── cookie helpers ─────────────────────────────────────────────────────────────
def _set_cookie(response: Response, name: str, value: str, max_age: Optional[int]):
    response.set_cookie(
        key=name,
        value=value,
        max_age=max_age,
        httponly=True,
        secure=config.COOKIE_SECURE,
        samesite="lax",
        path="/",
    )


def _clear_cookie(response: Response, name: str):
    response.delete_cookie(key=name, path="/")


def establish_login(response: Response, user_id: int, remember: bool) -> None:
    """Create a session (and optional remember token) and set the cookies."""
    token = models.create_session(user_id)
    _set_cookie(response, config.SESSION_COOKIE, token, None)  # browser-session cookie
    if remember:
        rtok = models.create_remember(user_id)
        _set_cookie(response, config.REMEMBER_COOKIE, rtok, config.REMEMBER_TTL_SECONDS)


def logout(request: Request, response: Response) -> None:
    models.delete_session(request.cookies.get(config.SESSION_COOKIE))
    models.delete_remember(request.cookies.get(config.REMEMBER_COOKIE))
    _clear_cookie(response, config.SESSION_COOKIE)
    _clear_cookie(response, config.REMEMBER_COOKIE)


# ── core resolution ────────────────────────────────────────────────────────────
def _resolve_user(request: Request, response: Optional[Response]):
    """Return the current user Row or None. On a valid remember-token fallback,
    mints a fresh session and rotates the remember token onto `response`."""
    token = request.cookies.get(config.SESSION_COOKIE)
    user_id = models.resolve_session(token) if token else None

    if user_id is None:
        rtok = request.cookies.get(config.REMEMBER_COOKIE)
        rotated = models.rotate_remember(rtok) if rtok else None
        if rotated is None:
            if rtok and response is not None:
                _clear_cookie(response, config.REMEMBER_COOKIE)  # stale/expired
            return None
        new_remember, user_id = rotated
        new_session = models.create_session(user_id)
        if response is not None:
            _set_cookie(response, config.SESSION_COOKIE, new_session, None)
            _set_cookie(response, config.REMEMBER_COOKIE, new_remember,
                        config.REMEMBER_TTL_SECONDS)

    return models.get_user_by_id(user_id)


def get_optional_user(request: Request, response: Response):
    """Non-raising variant for pages like /signin that adapt to auth state."""
    return _resolve_user(request, response)


# ── dependencies ───────────────────────────────────────────────────────────────
def require_user(request: Request, response: Response):
    user = _resolve_user(request, response)
    if user is None:
        raise RedirectException("/signin")
    # Force first-run credential change before anything else is reachable.
    if user["must_change"] and request.url.path not in ("/force-credentials", "/signout"):
        raise RedirectException("/force-credentials")
    return user


def require_admin(user=Depends(require_user)):
    if not user["is_admin"]:
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


def require_app_access(slug: str):
    """Dependency factory: ensures the current user can access sub-app `slug`."""
    def _dep(user=Depends(require_user)):
        if not models.user_can_access(user, slug):
            raise HTTPException(status_code=403, detail="You do not have access to this app")
        return user
    return _dep


async def authenticate_ws(websocket: WebSocket):
    """Session-only auth for WebSocket handshakes (no remember rotation, since a
    WS handshake cannot set cookies). Returns the user Row or None."""
    token = websocket.cookies.get(config.SESSION_COOKIE)
    user_id = models.resolve_session(token) if token else None
    if user_id is None:
        return None
    return models.get_user_by_id(user_id)
