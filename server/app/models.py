"""
models.py — every database read and write.

Pages and sub-apps call these functions instead of writing SQL themselves.
Grouped into users, sessions, remember-me tokens, app access, and devices.
"""
from __future__ import annotations

import json
import time
from typing import Optional

from . import config, security
from .db import connection

# ══════════════════════════════════════════════════════════════════════════════
#  Users
# ══════════════════════════════════════════════════════════════════════════════

def ensure_seed_admin() -> None:
    """Create the admin/admin123 account if there are no users at all. It is
    flagged so the first sign-in forces a new username and password."""
    with connection() as conn:
        n = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
        if n == 0:
            conn.execute(
                "INSERT INTO users (username, password_hash, is_admin, must_change, created_at)"
                " VALUES (?,?,1,1,?)",
                (config.FIRST_RUN_USERNAME,
                 security.hash_password(config.FIRST_RUN_PASSWORD),
                 time.time()),
            )


def get_user_by_username(username: str):
    with connection() as conn:
        return conn.execute(
            "SELECT * FROM users WHERE username = ?", (username,)
        ).fetchone()


def get_user_by_id(user_id: int):
    with connection() as conn:
        return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def list_users():
    with connection() as conn:
        return conn.execute("SELECT * FROM users ORDER BY username").fetchall()


def count_admins() -> int:
    with connection() as conn:
        return conn.execute(
            "SELECT COUNT(*) AS c FROM users WHERE is_admin = 1"
        ).fetchone()["c"]


def create_user(username: str, password: str, is_admin: bool = False):
    """Create a user. Fails if the username is taken."""
    with connection() as conn:
        cur = conn.execute(
            "INSERT INTO users (username, password_hash, is_admin, must_change, created_at)"
            " VALUES (?,?,?,0,?)",
            (username, security.hash_password(password), 1 if is_admin else 0, time.time()),
        )
        return cur.lastrowid


def set_password(user_id: int, password: str) -> None:
    with connection() as conn:
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (security.hash_password(password), user_id),
        )


def update_credentials(user_id: int, new_username: str, new_password: str) -> None:
    """Set a new username and password and clear the must-change flag."""
    with connection() as conn:
        conn.execute(
            "UPDATE users SET username = ?, password_hash = ?, must_change = 0 WHERE id = ?",
            (new_username, security.hash_password(new_password), user_id),
        )


def delete_user(user_id: int) -> None:
    with connection() as conn:
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))


def authenticate(username: str, password: str):
    """Return the user row if the password is right, else None. Also re-hashes
    the password if the hashing settings have changed since it was stored."""
    user = get_user_by_username(username)
    if user is None:
        return None
    if not security.verify_password(user["password_hash"], password):
        return None
    if security.needs_rehash(user["password_hash"]):
        set_password(user["id"], password)
    return user


# ══════════════════════════════════════════════════════════════════════════════
#  Sessions. Expire after 15 minutes of no activity.
# ══════════════════════════════════════════════════════════════════════════════

def create_session(user_id: int) -> str:
    """Start a session and return its token. Only a hash of it is stored."""
    token = security.new_token()
    now = time.time()
    with connection() as conn:
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, created_at, last_seen) VALUES (?,?,?,?)",
            (security.hash_token(token), user_id, now, now),
        )
    return token


def resolve_session(token: str) -> Optional[int]:
    """Check a session token. If it is still good, extend it and return the
    user id; otherwise delete it and return None."""
    if not token:
        return None
    th = security.hash_token(token)
    now = time.time()
    with connection() as conn:
        row = conn.execute(
            "SELECT user_id, last_seen FROM sessions WHERE token_hash = ?", (th,)
        ).fetchone()
        if row is None:
            return None
        if now - row["last_seen"] > config.SESSION_IDLE_SECONDS:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (th,))
            return None
        conn.execute("UPDATE sessions SET last_seen = ? WHERE token_hash = ?", (now, th))
        return row["user_id"]


def delete_session(token: str) -> None:
    if not token:
        return
    with connection() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (security.hash_token(token),))


def purge_expired_sessions() -> None:
    cutoff = time.time() - config.SESSION_IDLE_SECONDS
    with connection() as conn:
        conn.execute("DELETE FROM sessions WHERE last_seen < ?", (cutoff,))


# ══════════════════════════════════════════════════════════════════════════════
#  Remember-me tokens. Last 30 days, replaced with a new one on every use.
# ══════════════════════════════════════════════════════════════════════════════

def create_remember(user_id: int) -> str:
    token = security.new_token()
    now = time.time()
    with connection() as conn:
        conn.execute(
            "INSERT INTO remember_tokens (token_hash, user_id, created_at, expires_at)"
            " VALUES (?,?,?,?)",
            (security.hash_token(token), user_id, now, now + config.REMEMBER_TTL_SECONDS),
        )
    return token


def rotate_remember(token: str):
    """If the token is valid, replace it with a new one and return that plus
    the user id. Returns None if it was missing or expired."""
    if not token:
        return None
    th = security.hash_token(token)
    now = time.time()
    with connection() as conn:
        row = conn.execute(
            "SELECT user_id, expires_at FROM remember_tokens WHERE token_hash = ?", (th,)
        ).fetchone()
        if row is None:
            return None
        # The token is used up either way, so it cannot be replayed.
        conn.execute("DELETE FROM remember_tokens WHERE token_hash = ?", (th,))
        if now > row["expires_at"]:
            return None
        user_id = row["user_id"]
        new_token = security.new_token()
        conn.execute(
            "INSERT INTO remember_tokens (token_hash, user_id, created_at, expires_at)"
            " VALUES (?,?,?,?)",
            (security.hash_token(new_token), user_id, now, now + config.REMEMBER_TTL_SECONDS),
        )
        return new_token, user_id


def delete_remember(token: str) -> None:
    if not token:
        return
    with connection() as conn:
        conn.execute(
            "DELETE FROM remember_tokens WHERE token_hash = ?", (security.hash_token(token),)
        )


# ══════════════════════════════════════════════════════════════════════════════
#  Per-app access. Admins can reach everything without a grant.
# ══════════════════════════════════════════════════════════════════════════════

def grant_access(user_id: int, app_name: str) -> None:
    with connection() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO app_access (user_id, app_name) VALUES (?,?)",
            (user_id, app_name),
        )


def revoke_access(user_id: int, app_name: str) -> None:
    with connection() as conn:
        conn.execute(
            "DELETE FROM app_access WHERE user_id = ? AND app_name = ?", (user_id, app_name)
        )


def get_user_apps(user_id: int) -> set[str]:
    """Apps this user was given access to. Does not account for admins having
    access to everything; that is handled by the caller."""
    with connection() as conn:
        rows = conn.execute(
            "SELECT app_name FROM app_access WHERE user_id = ?", (user_id,)
        ).fetchall()
    return {r["app_name"] for r in rows}


def user_can_access(user, app_name: str) -> bool:
    if user is None:
        return False
    if user["is_admin"]:
        return True
    return app_name in get_user_apps(user["id"])


# ══════════════════════════════════════════════════════════════════════════════
#  Devices. Only discovery adds one; messages from unknown devices are ignored.
# ══════════════════════════════════════════════════════════════════════════════

def get_device(esp_id: int):
    with connection() as conn:
        return conn.execute("SELECT * FROM devices WHERE esp_id = ?", (esp_id,)).fetchone()


def list_devices():
    with connection() as conn:
        return conn.execute("SELECT * FROM devices ORDER BY esp_id").fetchall()


def register_device(esp_id: int, ip: str, device_type: int = config.DEVICE_TYPE_UNKNOWN):
    """Handle a discovery reply: add the device, or refresh what we know about
    it. Returns the device row and whether it was newly added.

    A device that comes back with a different type replaces the old one, since
    a board can be reflashed. An unknown type never overwrites a known one.
    """
    now = time.time()
    with connection() as conn:
        row = conn.execute("SELECT esp_id FROM devices WHERE esp_id = ?", (esp_id,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO devices (esp_id, name, ip, first_seen, last_seen, device_type)"
                " VALUES (?,?,?,?,?,?)",
                (esp_id, f"ESP-{esp_id:04X}", ip, now, now, device_type),
            )
            created = True
        elif device_type != config.DEVICE_TYPE_UNKNOWN:
            conn.execute(
                "UPDATE devices SET ip = ?, last_seen = ?, device_type = ? WHERE esp_id = ?",
                (ip, now, device_type, esp_id),
            )
            created = False
        else:
            conn.execute(
                "UPDATE devices SET ip = ?, last_seen = ? WHERE esp_id = ?", (ip, now, esp_id)
            )
            created = False
        dev = conn.execute("SELECT * FROM devices WHERE esp_id = ?", (esp_id,)).fetchone()
    return dev, created


def record_keepalive(esp_id: int, uptime_s: int, ip: Optional[str] = None):
    """Handle a keep-alive. Returns the updated device row, or None if we do not
    know this device.

    Total runtime: if the reported uptime went up, add the difference; if it
    went down the board restarted, so add the whole reported value.
    """
    now = time.time()
    with connection() as conn:
        dev = conn.execute("SELECT * FROM devices WHERE esp_id = ?", (esp_id,)).fetchone()
        if dev is None:
            return None
        last = dev["last_uptime_s"]
        cumulative = dev["cumulative_runtime_s"]
        if last is None:
            cumulative += uptime_s
        elif uptime_s >= last:
            cumulative += uptime_s - last
        else:  # reboot
            cumulative += uptime_s
        conn.execute(
            "UPDATE devices SET last_seen = ?, last_uptime_s = ?, cumulative_runtime_s = ?"
            + (", ip = ?" if ip else "")
            + " WHERE esp_id = ?",
            ((now, uptime_s, cumulative, ip, esp_id) if ip else (now, uptime_s, cumulative, esp_id)),
        )
        return conn.execute("SELECT * FROM devices WHERE esp_id = ?", (esp_id,)).fetchone()


def record_climate(
    esp_id: int,
    status: int,
    temperature_c: float,
    humidity_pct: float,
    device_type: Optional[int] = None,
    ip: Optional[str] = None,
):
    """Handle a sensor reading. Returns the updated device row, or None if we do
    not know this device.

    Any report proves the device is alive, so it always updates last_seen and
    the sensor status. The readings themselves are only replaced when the read
    succeeded, which keeps the last good values on screen with their age
    showing instead of emptying the card.
    """
    now = time.time()
    with connection() as conn:
        dev = conn.execute("SELECT esp_id FROM devices WHERE esp_id = ?", (esp_id,)).fetchone()
        if dev is None:
            return None

        sets = ["last_seen = ?", "climate_status = ?"]
        params: list = [now, status]
        if status == 0x00:  # ClimateStatus.CLIMATE_OK
            sets += ["temperature_c = ?", "humidity_pct = ?", "climate_updated_at = ?"]
            params += [temperature_c, humidity_pct, now]
        if device_type is not None and device_type != config.DEVICE_TYPE_UNKNOWN:
            sets.append("device_type = ?")
            params.append(device_type)
        if ip:
            sets.append("ip = ?")
            params.append(ip)
        params.append(esp_id)

        conn.execute(f"UPDATE devices SET {', '.join(sets)} WHERE esp_id = ?", params)
        return conn.execute("SELECT * FROM devices WHERE esp_id = ?", (esp_id,)).fetchone()


def rename_device(esp_id: int, name: str) -> None:
    with connection() as conn:
        conn.execute("UPDATE devices SET name = ? WHERE esp_id = ?", (name, esp_id))


def set_definition(esp_id: int, definition_json: str) -> None:
    with connection() as conn:
        conn.execute(
            "UPDATE devices SET definition_json = ? WHERE esp_id = ?", (definition_json, esp_id)
        )


def get_definition(esp_id: int) -> Optional[dict]:
    dev = get_device(esp_id)
    if dev is None or not dev["definition_json"]:
        return None
    return json.loads(dev["definition_json"])


def set_last_sent(esp_id: int, frequency: int, raw: list[int]) -> None:
    with connection() as conn:
        conn.execute(
            "UPDATE devices SET last_sent_freq = ?, last_sent_raw = ? WHERE esp_id = ?",
            (frequency, json.dumps(raw), esp_id),
        )


def get_last_sent(esp_id: int):
    dev = get_device(esp_id)
    if dev is None or dev["last_sent_raw"] is None:
        return None
    return {"frequency": dev["last_sent_freq"], "raw": json.loads(dev["last_sent_raw"])}


def device_is_online(dev, now: Optional[float] = None) -> bool:
    """True while something has been heard from the device recently."""
    now = now if now is not None else time.time()
    return (now - dev["last_seen"]) <= config.DEVICE_OFFLINE_SECONDS


def device_has_climate(dev) -> bool:
    """True if this kind of device has a sensor at all."""
    return dev["device_type"] in config.CLIMATE_CAPABLE_TYPES


def climate_is_stale(dev, now: Optional[float] = None) -> bool:
    """True if the newest reading is too old to show as current."""
    updated = dev["climate_updated_at"]
    if updated is None:
        return True
    now = now if now is not None else time.time()
    return (now - updated) > config.CLIMATE_STALE_SECONDS


def format_runtime(seconds: int) -> str:
    """Turn seconds into "2d 4h 9m 3s"."""
    seconds = int(seconds)
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    return f"{d}d {h}h {m}m {s}s"
