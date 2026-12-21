"""Tests for appdb.users create, lookups and create_initial_admin."""

from __future__ import annotations

import sqlite3

import pytest

from appdb.connection import connect
from appdb.schema import ensure_schema
from appdb.users import (
    User,
    UsernameTakenError,
    create,
    create_initial_admin,
    get_active_by_email,
    get_by_id,
    email_in_use,
    get_by_username,
    update,
)


@pytest.fixture()
def conn(tmp_path):
    """A migrated app.db connection."""
    c = connect(str(tmp_path / "app.db"))
    ensure_schema(c)
    yield c
    c.close()


def test_create_returns_a_user_with_an_id(conn) -> None:
    user = create(
        conn,
        username="alice",
        password_hash="hash-1",
        display_name="Alice",
        email="alice@example.com",
        role="admin",
    )
    assert isinstance(user, User)
    assert user.id > 0
    assert user.username == "alice"
    assert user.display_name == "Alice"
    assert user.email == "alice@example.com"
    assert user.role == "admin"
    assert user.status == "active"


def test_create_populates_created_and_updated_timestamps(conn) -> None:
    user = create(conn, username="bob", password_hash="h", role="member")
    assert user.created_at != ""
    assert user.updated_at != ""
    assert user.last_login_at is None


def test_create_persists_the_row(conn) -> None:
    create(conn, username="carol", password_hash="h", role="readonly")
    fetched = get_by_username(conn, "carol")
    assert fetched is not None
    assert fetched.username == "carol"
    assert fetched.role == "readonly"


def test_create_with_optional_fields_omitted(conn) -> None:
    user = create(conn, username="dave", password_hash="h", role="member")
    assert user.display_name is None
    assert user.email is None


def test_create_rejects_a_duplicate_username(conn) -> None:
    create(conn, username="eve", password_hash="h", role="member")
    with pytest.raises(UsernameTakenError):
        create(conn, username="eve", password_hash="h2", role="admin")


def test_update_rolls_back_and_leaves_no_open_transaction_on_failure(conn) -> None:
    """A failed UPDATE must roll back and leave no open transaction.

    A dangling transaction would make the next writer on the connection fail
    with "cannot start a transaction within a transaction".
    """
    created = create(conn, username="trent", password_hash="h", role="member")

    # The users.role CHECK constraint rejects this role, so the UPDATE raises.
    with pytest.raises(sqlite3.IntegrityError):
        update(conn, created.id, role="superadmin")  # type: ignore[arg-type]

    assert conn.in_transaction is False

    # The next write succeeds, and the failed update left the row intact.
    refreshed = update(conn, created.id, display_name="Trent")
    assert refreshed is not None
    assert refreshed.role == "member"
    assert refreshed.display_name == "Trent"


def test_get_by_username_returns_none_when_absent(conn) -> None:
    assert get_by_username(conn, "nobody") is None


def test_get_by_id_returns_the_user(conn) -> None:
    created = create(conn, username="frank", password_hash="h", role="admin")
    fetched = get_by_id(conn, created.id)
    assert fetched is not None
    assert fetched.id == created.id
    assert fetched.username == "frank"


def test_get_by_id_returns_none_when_absent(conn) -> None:
    assert get_by_id(conn, 999999) is None


def test_user_carries_password_hash(conn) -> None:
    """The login path reads password_hash from the User."""
    create(conn, username="grace", password_hash="secret-hash", role="member")
    fetched = get_by_username(conn, "grace")
    assert fetched is not None
    assert fetched.password_hash == "secret-hash"


def test_create_initial_admin_inserts_on_empty_table(conn) -> None:
    user = create_initial_admin(
        conn,
        username="henry",
        password_hash="h-hash",
        display_name="Henry",
        email="henry@example.com",
    )
    assert isinstance(user, User)
    assert user.id > 0
    assert user.username == "henry"
    assert user.role == "admin"
    assert user.status == "active"


def test_create_initial_admin_returns_none_when_user_already_exists(conn) -> None:
    create(conn, username="first", password_hash="h", role="admin")
    result = create_initial_admin(
        conn,
        username="second",
        password_hash="h2",
    )
    assert result is None
    (count,) = conn.execute("SELECT COUNT(*) FROM users").fetchone()
    assert count == 1


def _insert_raw(conn, username: str) -> None:
    """Insert a user directly, as an older release could, bypassing the case check."""
    with conn:
        conn.execute(
            "INSERT INTO users (username, password_hash, role, status, "
            "created_at, updated_at) VALUES (?, 'h', 'member', 'active', 'now', 'now')",
            (username,),
        )


def test_create_refuses_a_username_taken_in_another_case(conn) -> None:
    create(conn, username="Alice", password_hash="h", role="member")
    with pytest.raises(UsernameTakenError):
        create(conn, username="aLICE", password_hash="h2", role="admin")
    (count,) = conn.execute("SELECT COUNT(*) FROM users").fetchone()
    assert count == 1


def test_get_by_username_matches_in_any_case_and_keeps_the_stored_spelling(
    conn,
) -> None:
    create(conn, username="Alice", password_hash="h", role="member")
    found = get_by_username(conn, "alice")
    assert found is not None
    assert found.username == "Alice"


def test_get_by_username_prefers_an_exact_match_over_a_case_variant(conn) -> None:
    _insert_raw(conn, "alice")
    _insert_raw(conn, "Alice")
    exact = get_by_username(conn, "Alice")
    assert exact is not None
    assert exact.username == "Alice"
    lower = get_by_username(conn, "alice")
    assert lower is not None
    assert lower.username == "alice"


def test_get_by_username_finds_nobody_when_only_case_variants_match(conn) -> None:
    _insert_raw(conn, "alice")
    _insert_raw(conn, "Alice")
    assert get_by_username(conn, "ALICE") is None


def _mk(conn, name, email, status="active"):
    u = create(conn, username=name, password_hash="h", role="member", email=email)
    if status != "active":
        update(conn, u.id, status=status)
    return u


def test_get_active_by_email_matches_ignoring_case(conn) -> None:
    alice = _mk(conn, "alice", "Alice@Example.com")
    found = get_active_by_email(conn, " alice@example.COM ")
    assert found is not None and found.id == alice.id


def test_get_active_by_email_does_not_fold_non_ascii_letters(conn) -> None:
    _mk(conn, "karen", "karen@example.com")
    assert get_active_by_email(conn, "\u212aaren@example.com") is None


def test_get_active_by_email_skips_suspended_users(conn) -> None:
    _mk(conn, "alice", "alice@example.com", status="suspended")
    assert get_active_by_email(conn, "alice@example.com") is None


def test_get_active_by_email_is_none_when_several_match(conn) -> None:
    _mk(conn, "alice", "shared@example.com")
    _mk(conn, "alice2", "SHARED@example.com")
    assert get_active_by_email(conn, "shared@example.com") is None


def test_get_active_by_email_is_none_when_unknown(conn) -> None:
    assert get_active_by_email(conn, "nobody@example.com") is None


def test_email_in_use_matches_ignoring_ascii_case_only(conn) -> None:
    karen = _mk(conn, "karen", "Karen@Example.com")
    assert email_in_use(conn, " karen@EXAMPLE.com ")
    assert not email_in_use(conn, "karen@example.com", excluding_id=karen.id)
    assert not email_in_use(conn, "\u212aaren@example.com")
