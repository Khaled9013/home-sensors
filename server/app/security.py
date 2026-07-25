"""
security.py — password hashing and token helpers.

Passwords are hashed with Argon2id and never stored as text. Session and
remember-me tokens are long random strings; only a hash of them is kept, so
someone reading the database still cannot use them.
"""
from __future__ import annotations

import hashlib
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from . import config

_ph = PasswordHasher()


# ── passwords ─────────────────────────────────────────────────────────────────

def hash_password(password: str) -> str:
    """Return an Argon2id encoded hash string (includes params + salt)."""
    return _ph.hash(password)


def verify_password(stored_hash: str, password: str) -> bool:
    """Constant-time-ish verify; returns False on any mismatch/format error."""
    try:
        return _ph.verify(stored_hash, password)
    except (VerifyMismatchError, InvalidHashError, Exception):
        return False


def needs_rehash(stored_hash: str) -> bool:
    """True if the hash was made with outdated parameters and should be upgraded."""
    try:
        return _ph.check_needs_rehash(stored_hash)
    except Exception:
        return False


# ── opaque tokens ─────────────────────────────────────────────────────────────

def new_token() -> str:
    """256-bit URL-safe opaque token (the raw value handed to the client)."""
    return secrets.token_urlsafe(config.TOKEN_BYTES)


def hash_token(token: str) -> str:
    """SHA-256 hex digest — what we store/look up in the DB."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
