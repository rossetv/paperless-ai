"""Tests for search.passwords_login, credential authentication.

authenticate returns suspended users too, so the login handler can issue a
distinct 403.
"""

from __future__ import annotations

import sqlite3

import pytest
import structlog.testing
from argon2 import PasswordHasher

from appdb import users as user_store
from appdb.connection import connect
from appdb.passwords import hash_password, needs_rehash
from appdb.schema import ensure_schema
from appdb.users import create as create_user
from appdb.users import get_by_username
from appdb.users import update as update_user
from search.passwords_login import authenticate

# Far below the library defaults, standing in for a hash made before they rose.
_WEAK_HASHER = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)


@pytest.fixture()
def conn(tmp_path):
    """A migrated app.db connection with one member user 'alice'."""
    c = connect(str(tmp_path / "app.db"))
    ensure_schema(c)
    create_user(
        c,
        username="alice",
        password_hash=hash_password("correct-password"),
        role="member",
    )
    yield c
    c.close()


def test_authenticate_returns_the_user_for_correct_credentials(conn) -> None:
    user = authenticate(conn, "alice", "correct-password")
    assert user is not None
    assert user.username == "alice"


def test_authenticate_returns_none_for_a_wrong_password(conn) -> None:
    assert authenticate(conn, "alice", "wrong-password") is None


def test_authenticate_returns_none_for_an_unknown_username(conn) -> None:
    assert authenticate(conn, "nobody", "any-password") is None


def test_authenticate_returns_a_suspended_user(conn) -> None:
    """Status is the handler's concern — authenticate still returns the row."""
    alice = authenticate(conn, "alice", "correct-password")
    assert alice is not None
    update_user(conn, alice.id, status="suspended")
    result = authenticate(conn, "alice", "correct-password")
    assert result is not None
    assert result.status == "suspended"


@pytest.fixture()
def weak_alice(conn):
    """Give 'alice' a hash made with outdated parameters; return that hash."""
    weak_hash = _WEAK_HASHER.hash("correct-password")
    with conn:
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE username = 'alice'",
            (weak_hash,),
        )
    assert needs_rehash(weak_hash)
    return weak_hash


def _stored_hash(conn) -> str:
    user = get_by_username(conn, "alice")
    assert user is not None
    return user.password_hash


def test_a_successful_login_upgrades_an_outdated_hash(conn, weak_alice) -> None:
    with structlog.testing.capture_logs() as captured:
        assert authenticate(conn, "alice", "correct-password") is not None
    upgraded = _stored_hash(conn)
    assert upgraded != weak_alice
    assert needs_rehash(upgraded) is False
    # The upgraded hash still verifies the same password.
    assert authenticate(conn, "alice", "correct-password") is not None
    assert [e["event"] for e in captured] == ["search.password_rehashed"]


def test_a_successful_login_leaves_a_current_hash_alone(conn) -> None:
    before = _stored_hash(conn)
    assert authenticate(conn, "alice", "correct-password") is not None
    assert _stored_hash(conn) == before


def test_a_failed_login_does_not_upgrade_an_outdated_hash(conn, weak_alice) -> None:
    assert authenticate(conn, "alice", "wrong-password") is None
    assert _stored_hash(conn) == weak_alice


def test_a_failed_upgrade_still_logs_in_and_warns_without_secrets(
    conn, weak_alice, monkeypatch
) -> None:
    def failing_replace(*_args: object, **_kwargs: object) -> bool:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(user_store, "replace_password_hash", failing_replace)
    with structlog.testing.capture_logs() as captured:
        user = authenticate(conn, "alice", "correct-password")
    assert user is not None
    assert user.username == "alice"
    assert _stored_hash(conn) == weak_alice
    warnings = [e for e in captured if e["log_level"] == "warning"]
    assert len(warnings) == 1
    assert warnings[0]["event"] == "search.password_rehash_failed"
    assert warnings[0]["error_type"] == "OperationalError"
    logged = repr(captured)
    assert "correct-password" not in logged
    assert weak_alice not in logged
    assert "$argon2" not in logged


def test_authenticate_accepts_the_username_in_another_case(conn) -> None:
    user = authenticate(conn, "Alice", "correct-password")
    assert user is not None
    assert user.username == "alice"


def _insert_case_twin(conn, username: str, password: str) -> None:
    """Add an account differing from 'alice' only by case, as an older release could."""
    with conn:
        conn.execute(
            "INSERT INTO users (username, password_hash, role, status, "
            "created_at, updated_at) VALUES (?, ?, 'member', 'active', 'now', 'now')",
            (username, hash_password(password)),
        )


def test_case_twins_each_sign_in_with_their_exact_spelling(conn) -> None:
    _insert_case_twin(conn, "Alice", "other-password")
    lower = authenticate(conn, "alice", "correct-password")
    upper = authenticate(conn, "Alice", "other-password")
    assert lower is not None
    assert lower.username == "alice"
    assert upper is not None
    assert upper.username == "Alice"


def test_an_ambiguous_case_folded_name_is_refused_with_either_password(conn) -> None:
    _insert_case_twin(conn, "Alice", "other-password")
    assert authenticate(conn, "ALICE", "correct-password") is None
    assert authenticate(conn, "ALICE", "other-password") is None
