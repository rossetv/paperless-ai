"""Credential check for the login endpoint."""

from __future__ import annotations

import sqlite3

import structlog

from appdb import users as user_store
from appdb.passwords import hash_password, needs_rehash, verify_password
from appdb.users import User

log = structlog.get_logger(__name__)

# Verified against when the username is unknown, so that path costs the same
# as a real check and timing does not reveal which usernames exist.
_DUMMY_HASH = hash_password("timing-equaliser-not-a-real-password")


def authenticate(conn: sqlite3.Connection, username: str, password: str) -> User | None:
    """Return the :class:`User` for valid credentials, else ``None``.

    Account status is not checked here: the login handler does that so it can
    return a distinct 403 for a suspended account instead of the generic 401.
    A correct password whose stored hash uses outdated argon2 parameters is
    re-hashed and saved before returning.
    """
    user = user_store.get_by_username(conn, username)
    if user is None:
        verify_password(password, _DUMMY_HASH)
        return None
    if not verify_password(password, user.password_hash):
        return None
    if needs_rehash(user.password_hash):
        _upgrade_hash(conn, user, password)
    return user


def _upgrade_hash(conn: sqlite3.Connection, user: User, password: str) -> None:
    """Store a hash of *password* under the current argon2 parameters.

    Only reached after a successful verify, so the failure and unknown-user
    paths keep their equal cost. Best effort: the old hash still verifies, so
    any failure is logged (never with the hash or password) and the login goes
    ahead; the upgrade is retried at the next login.
    """
    try:
        replaced = user_store.replace_password_hash(
            conn,
            user.id,
            old_hash=user.password_hash,
            new_hash=hash_password(password),
        )
    except Exception as exc:
        # Broad on purpose: an optional upgrade must never turn a valid login
        # into a 500.
        log.warning(
            "search.password_rehash_failed",
            user_id=user.id,
            error_type=type(exc).__name__,
        )
        return
    if replaced:
        log.info("search.password_rehashed", user_id=user.id)
