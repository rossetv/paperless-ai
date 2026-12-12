"""Tests for search.accounts: account guards and the atomic guarded mutators."""

from __future__ import annotations

import sqlite3
import threading

import pytest

from appdb.api_keys import create as create_api_key
from appdb.api_keys import list_for_user as list_api_keys
from appdb.connection import connect
from appdb.schema import ensure_schema
from appdb.sessions import create as create_session
from appdb.sessions import get_by_token_hash
from appdb.users import count_admins
from appdb.users import create as create_user
from appdb.users import get_by_id
from appdb.users import update as update_user
from search import accounts
from search.accounts import (
    GuardError,
    apply_guarded_delete,
    apply_guarded_update,
    guard_delete,
    guard_update,
)


@pytest.fixture()
def conn(tmp_path):
    """A migrated app.db connection."""
    c = connect(str(tmp_path / "app.db"))
    ensure_schema(c)
    yield c
    c.close()


def test_guard_delete_blocks_deleting_yourself(conn) -> None:
    admin = create_user(conn, username="a", password_hash="h", role="admin")
    create_user(conn, username="b", password_hash="h", role="admin")
    with pytest.raises(GuardError, match="yourself"):
        guard_delete(conn, target_id=admin.id, actor_id=admin.id)


def test_guard_delete_blocks_deleting_the_last_admin(conn) -> None:
    only_admin = create_user(conn, username="a", password_hash="h", role="admin")
    member = create_user(conn, username="b", password_hash="h", role="member")
    with pytest.raises(GuardError, match="last"):
        guard_delete(conn, target_id=only_admin.id, actor_id=member.id)


def test_guard_delete_allows_deleting_a_non_last_admin(conn) -> None:
    actor = create_user(conn, username="a", password_hash="h", role="admin")
    victim = create_user(conn, username="b", password_hash="h", role="admin")
    guard_delete(conn, target_id=victim.id, actor_id=actor.id)  # no raise


def test_guard_delete_allows_deleting_a_member(conn) -> None:
    actor = create_user(conn, username="a", password_hash="h", role="admin")
    member = create_user(conn, username="b", password_hash="h", role="member")
    guard_delete(conn, target_id=member.id, actor_id=actor.id)  # no raise


def test_guard_update_blocks_suspending_yourself(conn) -> None:
    admin = create_user(conn, username="a", password_hash="h", role="admin")
    create_user(conn, username="b", password_hash="h", role="admin")
    with pytest.raises(GuardError, match="yourself"):
        guard_update(
            conn,
            target_id=admin.id,
            actor_id=admin.id,
            new_role=None,
            new_status="suspended",
        )


def test_guard_update_blocks_demoting_yourself(conn) -> None:
    admin = create_user(conn, username="a", password_hash="h", role="admin")
    create_user(conn, username="b", password_hash="h", role="admin")
    with pytest.raises(GuardError, match="yourself"):
        guard_update(
            conn,
            target_id=admin.id,
            actor_id=admin.id,
            new_role="member",
            new_status=None,
        )


def test_guard_update_allows_editing_your_own_display_name(conn) -> None:
    """A self-edit that changes neither role nor status is fine."""
    admin = create_user(conn, username="a", password_hash="h", role="admin")
    guard_update(
        conn,
        target_id=admin.id,
        actor_id=admin.id,
        new_role=None,
        new_status=None,
    )  # no raise


def test_guard_update_blocks_suspending_the_last_admin(conn) -> None:
    only_admin = create_user(conn, username="a", password_hash="h", role="admin")
    member = create_user(conn, username="b", password_hash="h", role="member")
    with pytest.raises(GuardError, match="last"):
        guard_update(
            conn,
            target_id=only_admin.id,
            actor_id=member.id,
            new_role=None,
            new_status="suspended",
        )


def test_guard_update_blocks_demoting_the_last_admin(conn) -> None:
    only_admin = create_user(conn, username="a", password_hash="h", role="admin")
    member = create_user(conn, username="b", password_hash="h", role="member")
    with pytest.raises(GuardError, match="last"):
        guard_update(
            conn,
            target_id=only_admin.id,
            actor_id=member.id,
            new_role="member",
            new_status=None,
        )


def test_guard_update_allows_demoting_a_non_last_admin(conn) -> None:
    actor = create_user(conn, username="a", password_hash="h", role="admin")
    other_admin = create_user(conn, username="b", password_hash="h", role="admin")
    guard_update(
        conn,
        target_id=other_admin.id,
        actor_id=actor.id,
        new_role="member",
        new_status=None,
    )  # no raise — two admins exist


def test_guard_update_allows_promoting_a_member(conn) -> None:
    actor = create_user(conn, username="a", password_hash="h", role="admin")
    member = create_user(conn, username="b", password_hash="h", role="member")
    guard_update(
        conn,
        target_id=member.id,
        actor_id=actor.id,
        new_role="admin",
        new_status=None,
    )  # no raise


def test_guard_update_treats_a_suspended_admin_as_not_counting(conn) -> None:
    """One active admin plus one suspended admin: the active one is 'last'."""
    active_admin = create_user(conn, username="a", password_hash="h", role="admin")
    suspended = create_user(conn, username="b", password_hash="h", role="admin")
    update_user(conn, suspended.id, status="suspended")
    member = create_user(conn, username="c", password_hash="h", role="member")
    with pytest.raises(GuardError, match="last"):
        guard_update(
            conn,
            target_id=active_admin.id,
            actor_id=member.id,
            new_role=None,
            new_status="suspended",
        )


def test_apply_guarded_update_demotes_a_non_last_admin(conn) -> None:
    """apply_guarded_update applies a permitted demotion and returns the row."""
    actor = create_user(conn, username="a", password_hash="h", role="admin")
    other = create_user(conn, username="b", password_hash="h", role="admin")
    updated = apply_guarded_update(
        conn, target_id=other.id, actor_id=actor.id, role="member"
    )
    assert updated.role == "member"
    assert count_admins(conn) == 1


def test_apply_guarded_update_rejects_demoting_the_sequential_last_admin(
    conn,
) -> None:
    """A sequential last-admin demote is rejected and writes nothing."""
    only_admin = create_user(conn, username="a", password_hash="h", role="admin")
    member = create_user(conn, username="b", password_hash="h", role="member")
    with pytest.raises(GuardError, match="last"):
        apply_guarded_update(
            conn, target_id=only_admin.id, actor_id=member.id, role="member"
        )
    # Nothing was written — the admin is still an admin.
    still = get_by_id(conn, only_admin.id)
    assert still is not None and still.role == "admin"
    assert count_admins(conn) == 1


def test_apply_guarded_delete_rejects_deleting_the_last_admin(conn) -> None:
    """apply_guarded_delete rejects the last-admin delete and writes nothing."""
    only_admin = create_user(conn, username="a", password_hash="h", role="admin")
    member = create_user(conn, username="b", password_hash="h", role="member")
    with pytest.raises(GuardError, match="last"):
        apply_guarded_delete(conn, target_id=only_admin.id, actor_id=member.id)
    assert get_by_id(conn, only_admin.id) is not None
    assert count_admins(conn) == 1


def _refuse_session_deletion(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(accounts.session_store, "delete_for_user", refuse)


@pytest.mark.parametrize(
    "change",
    [{"password_hash": "new-hash"}, {"status": "suspended"}],
    ids=["password", "suspension"],
)
def test_a_change_that_ends_sessions_is_not_saved_without_ending_them(
    conn, monkeypatch: pytest.MonkeyPatch, change: dict[str, str]
) -> None:
    """The change and the session deletion commit together, or neither does."""
    actor = create_user(conn, username="a", password_hash="h", role="admin")
    target = create_user(conn, username="b", password_hash="old-hash", role="member")
    session = create_session(
        conn, token_hash="t", user_id=target.id, expires_at="2999-01-01T00:00:00+00:00"
    )
    _refuse_session_deletion(monkeypatch)
    with pytest.raises(sqlite3.OperationalError):
        apply_guarded_update(conn, target_id=target.id, actor_id=actor.id, **change)
    assert get_by_id(conn, target.id) == target
    assert get_by_token_hash(conn, session.token_hash) is not None


def _seed_member_with_key(conn):
    actor = create_user(conn, username="a", password_hash="h", role="admin")
    target = create_user(conn, username="b", password_hash="old-hash", role="member")
    create_api_key(
        conn,
        key_hash="k",
        key_prefix="sk-pls-abcd",
        name="ci",
        owner_user_id=target.id,
        scopes="api",
    )
    return actor, target


def test_a_reset_revokes_the_users_api_keys_only_when_asked(conn) -> None:
    actor, target = _seed_member_with_key(conn)
    apply_guarded_update(
        conn, target_id=target.id, actor_id=actor.id, password_hash="n1"
    )
    assert list_api_keys(conn, target.id)[0].revoked_at is None

    apply_guarded_update(
        conn,
        target_id=target.id,
        actor_id=actor.id,
        password_hash="n2",
        revoke_api_keys=True,
    )
    assert list_api_keys(conn, target.id)[0].revoked_at is not None


def test_suspending_with_a_new_password_still_revokes_the_keys_when_asked(conn) -> None:
    actor, target = _seed_member_with_key(conn)
    apply_guarded_update(
        conn,
        target_id=target.id,
        actor_id=actor.id,
        status="suspended",
        password_hash="n1",
        revoke_api_keys=True,
    )
    assert list_api_keys(conn, target.id)[0].revoked_at is not None


def test_revoking_keys_without_a_new_password_leaves_them_alone(conn) -> None:
    actor, target = _seed_member_with_key(conn)
    apply_guarded_update(
        conn,
        target_id=target.id,
        actor_id=actor.id,
        role="readonly",
        revoke_api_keys=True,
    )
    assert list_api_keys(conn, target.id)[0].revoked_at is None


def test_a_reset_is_not_saved_without_revoking_the_keys(
    conn, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The password change and the key revocation commit together, or neither does."""
    actor, target = _seed_member_with_key(conn)
    session = create_session(
        conn, token_hash="t", user_id=target.id, expires_at="2999-01-01T00:00:00+00:00"
    )

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(accounts.api_key_store, "revoke_all_for_user", refuse)
    with pytest.raises(sqlite3.OperationalError):
        apply_guarded_update(
            conn,
            target_id=target.id,
            actor_id=actor.id,
            password_hash="new-hash",
            revoke_api_keys=True,
        )
    assert get_by_id(conn, target.id) == target
    assert get_by_token_hash(conn, session.token_hash) is not None


def test_concurrent_guarded_demotes_cannot_reach_zero_admins(tmp_path) -> None:
    """Two concurrent guarded demotes of the two remaining admins keep one.

    The guard read and the UPDATE share one ``BEGIN IMMEDIATE`` transaction, so the
    second writer blocks on SQLite's write lock until the first commits, then sees
    one admin left and is rejected. Each thread uses its own connection, as a
    request would.
    """
    db_path = str(tmp_path / "app.db")
    setup_conn = connect(db_path)
    ensure_schema(setup_conn)
    admin_a = create_user(
        setup_conn, username="admin-a", password_hash="h", role="admin"
    )
    admin_b = create_user(
        setup_conn, username="admin-b", password_hash="h", role="admin"
    )
    # A non-admin actor, so the guard hit is "last admin", not "yourself".
    actor = create_user(setup_conn, username="actor", password_hash="h", role="member")
    setup_conn.close()

    outcomes: list[str] = []
    outcomes_lock = threading.Lock()
    start = threading.Barrier(2)

    def demote(target_id: int) -> None:
        conn = connect(db_path)
        try:
            start.wait()
            apply_guarded_update(
                conn, target_id=target_id, actor_id=actor.id, role="member"
            )
            with outcomes_lock:
                outcomes.append("demoted")
        except GuardError:
            with outcomes_lock:
                outcomes.append("rejected")
        finally:
            conn.close()

    threads = [
        threading.Thread(target=demote, args=(admin_a.id,)),
        threading.Thread(target=demote, args=(admin_b.id,)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(outcomes) == ["demoted", "rejected"], outcomes
    # At least one active admin always remains.
    verifier = connect(db_path)
    try:
        assert count_admins(verifier) == 1
    finally:
        verifier.close()
