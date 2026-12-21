"""User accounts, the ``users`` table.

:class:`User` carries ``password_hash`` for the login path; callers serialising
a user for an HTTP response must omit it.
"""

from __future__ import annotations

import sqlite3
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from typing import Literal

import structlog

from appdb.connection import RowVanishedError, utc_now_iso

log = structlog.get_logger(__name__)

# A Literal makes a typo a type error rather than a row that fails the CHECK.
Role = Literal["admin", "member", "readonly"]

UserStatus = Literal["active", "suspended"]


class UsernameTakenError(Exception):
    """Raised by :func:`create` when the username is already in use in any case.

    Lets the HTTP layer return a clean 409 without string-matching the
    ``sqlite3.IntegrityError`` message.
    """


@dataclass(frozen=True, slots=True)
class User:
    """One row of the ``users`` table, a human account.

    Attributes:
        password_hash: The argon2id encoded hash; never serialise it into an
            HTTP response.
        status: ``active`` or ``suspended``; a suspended user cannot log in.
    """

    id: int
    username: str
    password_hash: str
    display_name: str | None
    email: str | None
    role: Role
    status: UserStatus
    created_at: str
    updated_at: str
    last_login_at: str | None
    password_changed_at: str | None


def _row_to_user(row: sqlite3.Row) -> User:
    """Build a :class:`User` from a ``users`` table row."""
    return User(
        id=row["id"],
        username=row["username"],
        password_hash=row["password_hash"],
        display_name=row["display_name"],
        email=row["email"],
        role=row["role"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        last_login_at=row["last_login_at"],
        password_changed_at=row["password_changed_at"],
    )


_USER_COLUMNS = (
    "id, username, password_hash, display_name, email, role, status, "
    "created_at, updated_at, last_login_at, password_changed_at"
)


def create(
    conn: sqlite3.Connection,
    *,
    username: str,
    password_hash: str,
    role: Role,
    display_name: str | None = None,
    email: str | None = None,
) -> User:
    """Insert a new user and return it fully populated.

    The user starts ``active``. Validating *username* is the caller's job;
    *password_hash* comes from :func:`appdb.passwords.hash_password`. The
    check against other names ignoring case and the insert are one statement,
    so two concurrent creates of "Alice" and "alice" cannot both succeed.

    Raises:
        UsernameTakenError: *username* is already in use, in any case.
    """
    now = utc_now_iso()
    try:
        with conn:
            cursor = conn.execute(
                "INSERT INTO users "
                "(username, password_hash, display_name, email, role, status, "
                " created_at, updated_at, last_login_at, password_changed_at) "
                "SELECT ?, ?, ?, ?, ?, 'active', ?, ?, NULL, ? "
                "WHERE NOT EXISTS "
                "(SELECT 1 FROM users WHERE username = ? COLLATE NOCASE)",
                (
                    username,
                    password_hash,
                    display_name,
                    email,
                    role,
                    now,
                    now,
                    now,
                    username,
                ),
            )
    except sqlite3.IntegrityError as exc:
        # The only UNIQUE constraint on users is username.
        raise UsernameTakenError(f"username {username!r} is already in use") from exc
    if cursor.rowcount != 1:
        raise UsernameTakenError(f"username {username!r} is already in use")
    # The sqlite3 stub declares int | None; a committed INSERT always has an id.
    new_user_id = cursor.lastrowid
    if new_user_id is None:
        raise RowVanishedError(
            "INSERT INTO users succeeded but cursor.lastrowid is None"
        )
    log.info("appdb.user_created", user_id=new_user_id, role=role)
    # Built from the inserted values; no re-SELECT needed.
    return User(
        id=new_user_id,
        username=username,
        password_hash=password_hash,
        display_name=display_name,
        email=email,
        role=role,
        status="active",
        created_at=now,
        updated_at=now,
        last_login_at=None,
        password_changed_at=now,
    )


def get_by_username(conn: sqlite3.Connection, username: str) -> User | None:
    """Return the user named *username*, ignoring case, or ``None``.

    An exact match wins, so accounts made before names were unique ignoring
    case, differing only by case, each still sign in with their own spelling.
    A case-insensitive match to more than one of them, and to none exactly,
    is ambiguous and gives ``None``. ``NOCASE`` folds ASCII letters only,
    which is all a username may hold (``search.validation``).
    """
    rows = conn.execute(
        f"SELECT {_USER_COLUMNS} FROM users WHERE username = ? COLLATE NOCASE "  # nosec B608 - _USER_COLUMNS is a module constant; username bound via ?
        "ORDER BY username = ? DESC LIMIT 2",
        (username, username),
    ).fetchall()
    if not rows:
        return None
    if rows[0]["username"] == username or len(rows) == 1:
        return _row_to_user(rows[0])
    return None


def get_active_by_email(conn: sqlite3.Connection, email: str) -> User | None:
    """Return the one active user whose email is *email*, ignoring case.

    ``None`` when none matches or several do: the email is not unique in the
    table, and a sign-in must never guess between accounts.
    """
    rows = conn.execute(
        f"SELECT {_USER_COLUMNS} FROM users "  # nosec B608 - _USER_COLUMNS is a module constant; email bound via ?
        "WHERE lower(email) = lower(?) AND status = 'active' LIMIT 2",
        (email.strip(),),
    ).fetchall()
    return _row_to_user(rows[0]) if len(rows) == 1 else None


def get_by_id(conn: sqlite3.Connection, user_id: int) -> User | None:
    """Return the user with *user_id*, or ``None`` when no such user exists."""
    row = conn.execute(
        f"SELECT {_USER_COLUMNS} FROM users WHERE id = ?",  # nosec B608 - _USER_COLUMNS is a module constant; user_id bound via ?
        (user_id,),
    ).fetchone()
    return _row_to_user(row) if row is not None else None


def email_in_use(
    conn: sqlite3.Connection, email: str, *, excluding_id: int | None = None
) -> bool:
    """Whether another user already has *email*, ignoring case and outer spaces."""
    row = conn.execute(
        "SELECT 1 FROM users WHERE lower(email) = lower(?) AND id IS NOT ? LIMIT 1",
        (email.strip(), excluding_id),
    ).fetchone()
    return row is not None


def create_initial_admin(
    conn: sqlite3.Connection,
    *,
    username: str,
    password_hash: str,
    display_name: str | None = None,
    email: str | None = None,
) -> User | None:
    """Insert the first-ever admin account, atomically — or do nothing.

    A single ``INSERT … SELECT … WHERE NOT EXISTS`` statement is atomic under
    SQLite's write lock, so two concurrent callers cannot both succeed and no
    explicit transaction is needed. Returns ``None`` when a user already exists.
    """
    now = utc_now_iso()
    with conn:
        cursor = conn.execute(
            "INSERT INTO users "
            "(username, password_hash, display_name, email, role, status, "
            " created_at, updated_at, last_login_at, password_changed_at) "
            "SELECT ?, ?, ?, ?, 'admin', 'active', ?, ?, NULL, ? "
            "WHERE NOT EXISTS (SELECT 1 FROM users)",
            (username, password_hash, display_name, email, now, now, now),
        )
    if cursor.rowcount != 1:
        return None
    # The sqlite3 stub declares int | None; a committed INSERT always has an id.
    new_user_id = cursor.lastrowid
    if new_user_id is None:
        raise RowVanishedError(
            "INSERT INTO users (initial admin) succeeded but cursor.lastrowid is None"
        )
    log.info("appdb.initial_admin_created", user_id=new_user_id)
    return User(
        id=new_user_id,
        username=username,
        password_hash=password_hash,
        display_name=display_name,
        email=email,
        role="admin",
        status="active",
        created_at=now,
        updated_at=now,
        last_login_at=None,
        password_changed_at=now,
    )


def list_all(conn: sqlite3.Connection) -> list[User]:
    """Return every user, ordered by id."""
    rows = conn.execute(
        f"SELECT {_USER_COLUMNS} FROM users ORDER BY id"  # nosec B608 - _USER_COLUMNS is a module constant; no caller input in SQL
    ).fetchall()
    return [_row_to_user(row) for row in rows]


def update(
    conn: sqlite3.Connection,
    user_id: int,
    *,
    display_name: str | None = None,
    email: str | None = None,
    role: Role | None = None,
    status: UserStatus | None = None,
    password_hash: str | None = None,
    clear_email: bool = False,
) -> User | None:
    """Apply a partial update to a user and return the updated row.

    ``None`` means "leave unchanged"; *clear_email* sets ``email`` back to NULL
    and wins over *email*. ``updated_at`` always advances, and
    ``password_changed_at`` advances with a new *password_hash*. Returns
    ``None`` when *user_id* does not exist. Inside the caller's
    :func:`~appdb.connection.transaction` it does not commit, so the caller can
    pair it with other writes.
    """
    now = utc_now_iso()
    assignments: list[str] = ["updated_at = ?"]
    values: list[object] = [now]
    if display_name is not None:
        assignments.append("display_name = ?")
        values.append(display_name)
    if clear_email:
        assignments.append("email = NULL")
    elif email is not None:
        assignments.append("email = ?")
        values.append(email)
    if role is not None:
        assignments.append("role = ?")
        values.append(role)
    if status is not None:
        assignments.append("status = ?")
        values.append(status)
    if password_hash is not None:
        assignments.append("password_hash = ?")
        values.append(password_hash)
        assignments.append("password_changed_at = ?")
        values.append(now)

    values.append(user_id)
    scope: AbstractContextManager[object] = (
        nullcontext() if conn.in_transaction else conn
    )
    with scope:
        cursor = conn.execute(
            f"UPDATE users SET {', '.join(assignments)} WHERE id = ?",  # nosec B608 - assignments are literal "col = ?" fragments built above; values bound via ?
            values,
        )
    if cursor.rowcount == 0:
        return None
    log.info("appdb.user_updated", user_id=user_id)
    return get_by_id(conn, user_id)


def delete(conn: sqlite3.Connection, user_id: int) -> None:
    """Delete the user with *user_id*; a no-op when no such user exists.

    The ``sessions`` foreign key cascades, so their access is revoked at once.
    """
    with conn:
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    log.info("appdb.user_deleted", user_id=user_id)


def count_all(conn: sqlite3.Connection) -> int:
    """Return the total number of users; 0 puts the server into setup mode."""
    row = conn.execute("SELECT COUNT(*) FROM users").fetchone()
    return int(row[0])


def count_admins(conn: sqlite3.Connection) -> int:
    """Return the number of *active* admin users.

    A suspended admin cannot act, so the last-admin guard must not count it.
    """
    row = conn.execute(
        "SELECT COUNT(*) FROM users WHERE role = 'admin' AND status = 'active'"
    ).fetchone()
    return int(row[0])


def record_login(conn: sqlite3.Connection, user_id: int) -> None:
    """Stamp ``last_login_at`` with the current UTC time after a login."""
    with conn:
        conn.execute(
            "UPDATE users SET last_login_at = ? WHERE id = ?",
            (utc_now_iso(), user_id),
        )


def replace_password_hash(
    conn: sqlite3.Connection, user_id: int, *, old_hash: str, new_hash: str
) -> bool:
    """Swap *old_hash* for *new_hash* without recording a password change.

    For upgrading a hash's cost parameters at login: the password itself is
    unchanged, so ``password_changed_at`` and ``updated_at`` are left alone.
    The ``WHERE`` on *old_hash* makes it a compare-and-swap, so a password
    change that lands between verification and this write is never undone.
    Returns whether a row was updated.
    """
    with conn:
        cursor = conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ? AND password_hash = ?",
            (new_hash, user_id, old_hash),
        )
    return cursor.rowcount == 1
