"""
shell_routes.py — sign in and out, the first-run password change, the landing
page and user management.

Routes that change the login state build their redirect first and hand it to
the auth helpers, so the cookies end up on the response that is actually sent
back.
"""
from __future__ import annotations

import sqlite3
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Request, Response
from fastapi.responses import RedirectResponse

from . import auth, models, templating
from .auth import require_admin, require_user

router = APIRouter()


# ══════════════════════════════════════════════════════════════════════════════
#  Sign in / out
# ══════════════════════════════════════════════════════════════════════════════

@router.get("/signin")
def signin_page(request: Request, response: Response, next: str = "/", err: str = ""):
    user = auth.get_optional_user(request, response)
    if user is not None:
        return RedirectResponse("/", status_code=303)
    return templating.render(
        request, "signin.html", user=None, next=next, err=err,
    )


@router.post("/signin")
def signin_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    remember: bool = Form(False),
    next: str = Form("/"),
):
    user = models.authenticate(username, password)
    if user is None:
        return templating.render(
            request, "signin.html", user=None, next=next,
            err="Invalid username or password.",
        )
    redirect_to = next if next and next.startswith("/") else "/"
    resp = RedirectResponse(redirect_to, status_code=303)
    auth.establish_login(resp, user["id"], remember=bool(remember))
    return resp


@router.post("/signout")
def signout(request: Request):
    resp = RedirectResponse("/signin", status_code=303)
    auth.logout(request, resp)
    return resp


# ══════════════════════════════════════════════════════════════════════════════
#  Forced first-run credential change
# ══════════════════════════════════════════════════════════════════════════════

@router.get("/force-credentials")
def force_credentials_page(request: Request, user=Depends(require_user), err: str = ""):
    return templating.render(
        request, "force_credentials.html", user=user, err=err,
        prefill_username=user["username"],
    )


@router.post("/force-credentials")
def force_credentials_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    confirm: str = Form(...),
    user=Depends(require_user),
):
    def _err(message: str):
        return templating.render(
            request, "force_credentials.html", user=user, err=message,
            prefill_username=username,
        )

    username = username.strip()
    if not username or not password:
        return _err("Username and password are required.")
    if password != confirm:
        return _err("Passwords do not match.")
    if len(password) < 6:
        return _err("Password must be at least 6 characters.")

    try:
        models.update_credentials(user["id"], username, password)
    except sqlite3.IntegrityError:
        return _err("That username is already taken.")

    return RedirectResponse("/", status_code=303)


# ══════════════════════════════════════════════════════════════════════════════
#  Landing page
# ══════════════════════════════════════════════════════════════════════════════

@router.get("/")
def landing(request: Request, user=Depends(require_user)):
    nav = templating.nav_apps_for(user)
    if nav:
        return RedirectResponse(nav[0]["url_prefix"], status_code=303)
    return templating.render(request, "dashboard.html", user=user, active_slug=None)


# ══════════════════════════════════════════════════════════════════════════════
#  Admin: user management
# ══════════════════════════════════════════════════════════════════════════════

def _plugin_slugs(request: Request) -> list[dict]:
    plugins = getattr(request.app.state, "plugins", [])
    return [{"slug": p.meta.slug, "name": p.meta.name} for p in plugins]


@router.get("/users")
def users_page(request: Request, user=Depends(require_admin), msg: str = "", err: str = ""):
    users = list_users_with_access(request)
    return templating.render(
        request, "users.html", user=user, active_slug="__users__",
        users=users, apps=_plugin_slugs(request), msg=msg, err=err,
        admin_count=models.count_admins(),
    )


def list_users_with_access(request: Request):
    apps = _plugin_slugs(request)
    out = []
    for u in models.list_users():
        if u["is_admin"]:
            granted = {a["slug"] for a in apps}
        else:
            granted = models.get_user_apps(u["id"])
        out.append({"row": u, "granted": granted})
    return out


@router.post("/users/add")
def users_add(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    is_admin: bool = Form(False),
    _admin=Depends(require_admin),
):
    username = username.strip()
    if not username or not password:
        return RedirectResponse(
            f"/users?err={quote('Username and password are required.')}", status_code=303
        )
    try:
        models.create_user(username, password, is_admin=bool(is_admin))
    except sqlite3.IntegrityError:
        return RedirectResponse(
            f"/users?err={quote('That username is already taken.')}", status_code=303
        )
    return RedirectResponse(f"/users?msg={quote('User created.')}", status_code=303)


@router.post("/users/delete")
def users_delete(
    request: Request,
    user_id: int = Form(...),
    admin=Depends(require_admin),
):
    if user_id == admin["id"]:
        return RedirectResponse(
            f"/users?err={quote('You cannot delete your own account.')}", status_code=303
        )
    target = models.get_user_by_id(user_id)
    if target is None:
        return RedirectResponse(f"/users?err={quote('User not found.')}", status_code=303)
    if target["is_admin"] and models.count_admins() <= 1:
        return RedirectResponse(
            f"/users?err={quote('Cannot delete the last remaining admin.')}", status_code=303
        )
    models.delete_user(user_id)
    return RedirectResponse(f"/users?msg={quote('User deleted.')}", status_code=303)


@router.post("/users/access")
def users_access(
    request: Request,
    user_id: int = Form(...),
    slug: str = Form(...),
    action: str = Form(...),
    _admin=Depends(require_admin),
):
    if action == "grant":
        models.grant_access(user_id, slug)
    elif action == "revoke":
        models.revoke_access(user_id, slug)
    return RedirectResponse("/users", status_code=303)
