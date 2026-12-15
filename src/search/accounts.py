"""Guards that stop an admin locking the deployment out of administration.

Two rules: a user cannot delete, suspend, or demote themselves, and the last
active admin cannot be deleted, suspended, or demoted. Also the atomic write
behind users changing their own password.

The ``apply_guarded_*`` functions run the guard read and the write in one
``BEGIN IMMEDIATE`` transaction. Otherwise two concurrent requests demoting the
two remaining admins could both pass ``count_admins() > 1`` and leave zero.
"""

from __future__ import annotations

import sqlite3

from appdb import api_keys as api_key_store
from appdb import sessions as session_store
from appdb import users as user_store
from appdb.connection import transaction, utc_now_iso
from appdb.users import Role, User, UserStatus
from search.errors import RowVanishedError
from search.sessions import hash_token


class GuardError(Exception):
    """An account change would breach a safety rule; the message says which."""


def _is_demotion_from_admin(
    conn: sqlite3.Connection, target_id: int, new_role: str | None
) -> bool:
    """Return whether *new_role* demotes *target_id* out of the admin role."""
    if new_role is None or new_role == "admin":
        return False
    target = user_store.get_by_id(conn, target_id)
    return target is not None and target.role == "admin"


def _would_remove_last_admin(
    conn: sqlite3.Connection,
    target_id: int,
    *,
    removes_admin: bool,
) -> bool:
    """Return whether the operation would leave no active admin.

    *removes_admin* is ``True`` when the operation deletes, suspends, or
    demotes the target.
    """
    if not removes_admin:
        return False
    target = user_store.get_by_id(conn, target_id)
    if target is None or target.role != "admin" or target.status != "active":
        return False
    return user_store.count_admins(conn) <= 1


def guard_delete(conn: sqlite3.Connection, *, target_id: int, actor_id: int) -> None:
    """Raise :class:`GuardError` if the actor deletes themselves or the last admin."""
    if target_id == actor_id:
        raise GuardError("You cannot delete yourself.")
    if _would_remove_last_admin(conn, target_id, removes_admin=True):
        raise GuardError("You cannot delete the last remaining admin.")


def guard_update(
    conn: sqlite3.Connection,
    *,
    target_id: int,
    actor_id: int,
    new_role: str | None,
    new_status: str | None,
) -> None:
    """Raise :class:`GuardError` if a role/status change on *target_id* is unsafe.

    Unsafe when the actor suspends or demotes themselves, or when the change
    suspends or demotes the last active admin. A change that touches neither
    role nor status is always allowed, including on oneself.
    """
    suspending = new_status == "suspended"
    demoting = _is_demotion_from_admin(conn, target_id, new_role)
    removes_admin = suspending or demoting

    if target_id == actor_id and removes_admin:
        if suspending:
            raise GuardError("You cannot suspend yourself.")
        raise GuardError("You cannot remove the admin role from yourself.")

    if _would_remove_last_admin(conn, target_id, removes_admin=removes_admin):
        if suspending:
            raise GuardError("You cannot suspend the last remaining admin.")
        raise GuardError("You cannot demote the last remaining admin.")


def apply_guarded_delete(
    conn: sqlite3.Connection, *, target_id: int, actor_id: int
) -> None:
    """Delete *target_id* with the guard applied in the same transaction.

    Raises:
        GuardError: The deletion would breach a safety rule; nothing is written.
    """
    with transaction(conn):
        guard_delete(conn, target_id=target_id, actor_id=actor_id)
        user_store.delete(conn, target_id)


def apply_guarded_update(
    conn: sqlite3.Connection,
    *,
    target_id: int,
    actor_id: int,
    display_name: str | None = None,
    email: str | None = None,
    role: Role | None = None,
    status: UserStatus | None = None,
    password_hash: str | None = None,
    actor_session_token: str | None = None,
    revoke_api_keys: bool = False,
    clear_email: bool = False,
) -> User:
    """Apply a partial update to *target_id* with the guard in the same transaction.

    ``None`` fields are left unchanged; *clear_email* empties the email.
    Suspending a user deletes their
    sessions. A new password also deletes the target's sessions, except the one
    with *actor_session_token* (the acting request's cookie) when actors change
    their own password, so they stay signed in where they made the change. The
    deletion commits with the change, so no session can be added between them.
    With *revoke_api_keys*, a new password also revokes all the target's API
    keys in that same transaction.
    The caller must have confirmed *target_id* exists.

    Raises:
        GuardError: The update would breach a safety rule; nothing is written.
    """
    with transaction(conn):
        guard_update(
            conn,
            target_id=target_id,
            actor_id=actor_id,
            new_role=role,
            new_status=status,
        )
        updated = user_store.update(
            conn,
            target_id,
            display_name=display_name,
            email=email,
            role=role,
            status=status,
            password_hash=password_hash,
            clear_email=clear_email,
        )
        # A raise rather than an assert, which `python -O` strips.
        if updated is None:
            raise RowVanishedError(f"user {target_id} vanished during a guarded update")
        if status == "suspended":
            session_store.delete_for_user(conn, target_id)
        elif password_hash is not None:
            keep = actor_session_token if target_id == actor_id else None
            session_store.delete_for_user(
                conn,
                target_id,
                keep_token_hash=hash_token(keep) if keep is not None else None,
            )
        if revoke_api_keys and password_hash is not None:
            api_key_store.revoke_all_for_user(conn, target_id, revoked_at=utc_now_iso())
    return updated


def change_own_password(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    checked_password_changed_at: str | None,
    password_hash: str,
    session_token: str | None,
) -> User | None:
    """Store a user's new password and end their other sessions, atomically.

    *checked_password_changed_at* is the user's ``password_changed_at`` when
    their current password was checked. If the password has changed since (a
    reset, or another change), nothing is written and ``None`` comes back, so a
    password the caller no longer knows is never replaced on its say-so. Every
    session of the user but *session_token*'s (the caller's) is deleted.
    """
    with transaction(conn):
        current = user_store.get_by_id(conn, user_id)
        if (
            current is None
            or current.password_changed_at != checked_password_changed_at
        ):
            return None
        updated = user_store.update(conn, user_id, password_hash=password_hash)
        if updated is None:
            raise RowVanishedError(f"user {user_id} vanished during a password change")
        keep = hash_token(session_token) if session_token is not None else None
        session_store.delete_for_user(conn, user_id, keep_token_hash=keep)
    return updated
