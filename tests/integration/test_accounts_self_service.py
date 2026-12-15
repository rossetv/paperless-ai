"""Integration tests for a signed-in user managing their own account."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from appdb.passwords import verify_password
from appdb.users import get_by_id
from appdb.users import update as update_user
from store.reader import StoreReader

from tests.integration.accounts_helpers import (
    build_account_client,
    login,
    make_settings,
    open_app_db,
    seed_admin,
    seed_store,
    seed_user,
)

_PASSWORD = "reader-password"
_NEW_PASSWORD = "a-brand-new-password"


@dataclass
class _World:
    settings: object
    app_db: object
    store_reader: StoreReader

    def client(self) -> TestClient:
        return build_account_client(self.settings, self.app_db, self.store_reader)


@pytest.fixture()
def world(tmp_path: Path) -> Iterator[_World]:
    settings = make_settings(tmp_path)
    seed_store(settings)
    app_db = open_app_db(tmp_path)
    store_reader = StoreReader(settings)
    try:
        yield _World(settings, app_db, store_reader)
    finally:
        store_reader.close()
        app_db.close()


def _signed_in(world: _World, username: str, password: str = _PASSWORD) -> TestClient:
    client = world.client()
    response = login(client, username=username, password=password)
    assert response.status_code == 200, response.text
    return client


def _change_password(client: TestClient, current: str, new: str = _NEW_PASSWORD):
    return client.post(
        "/api/auth/me/password",
        json={"current_password": current, "new_password": new},
    )


@pytest.mark.parametrize("role", ["readonly", "member", "admin"])
def test_any_role_changes_its_own_password_with_the_current_one(
    world: _World, role: str
) -> None:
    seed_user(world.app_db, username="reader", password=_PASSWORD, role=role)
    client = _signed_in(world, "reader")

    response = _change_password(client, _PASSWORD)

    assert response.status_code == 204, response.text
    fresh = world.client()
    assert login(fresh, username="reader", password=_PASSWORD).status_code == 401
    assert login(fresh, username="reader", password=_NEW_PASSWORD).status_code == 200


def test_a_password_change_ends_the_other_sessions_but_keeps_this_one(
    world: _World,
) -> None:
    seed_user(world.app_db, username="reader", password=_PASSWORD, role="readonly")
    here = _signed_in(world, "reader")
    elsewhere = _signed_in(world, "reader")

    assert _change_password(here, _PASSWORD).status_code == 204

    assert here.get("/api/auth/me").status_code == 200
    assert elsewhere.get("/api/auth/me").status_code == 401


def test_a_wrong_current_password_changes_nothing(world: _World) -> None:
    seed_user(world.app_db, username="reader", password=_PASSWORD, role="member")
    here = _signed_in(world, "reader")
    elsewhere = _signed_in(world, "reader")

    response = _change_password(here, "not-the-password")

    # Not 401: the caller is still signed in and must not be sent to the login page.
    assert response.status_code == 400
    assert here.get("/api/auth/me").status_code == 200
    assert elsewhere.get("/api/auth/me").status_code == 200
    assert (
        login(world.client(), username="reader", password=_PASSWORD).status_code == 200
    )


def test_guessing_the_current_password_is_throttled_like_a_login(
    world: _World,
) -> None:
    from search.login_throttle import _MAX_FAILURES_BEFORE_LOCKOUT

    user = seed_user(world.app_db, username="reader", password=_PASSWORD, role="member")
    client = _signed_in(world, "reader")
    for _ in range(_MAX_FAILURES_BEFORE_LOCKOUT):
        assert _change_password(client, "not-the-password").status_code == 400

    blocked = _change_password(client, _PASSWORD)

    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers
    stored = get_by_id(world.app_db, user.id)
    assert verify_password(_PASSWORD, stored.password_hash)


def test_a_new_password_must_meet_the_minimum_length(world: _World) -> None:
    seed_user(world.app_db, username="reader", password=_PASSWORD, role="member")
    client = _signed_in(world, "reader")

    assert _change_password(client, _PASSWORD, new="short").status_code == 422


def test_a_password_change_loses_to_a_reset_that_landed_first(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from search import account_routes

    user = seed_user(world.app_db, username="reader", password=_PASSWORD, role="member")
    client = _signed_in(world, "reader")
    real_hash = account_routes.hash_password

    def hash_while_an_admin_resets(password: str) -> str:
        update_user(world.app_db, user.id, password_hash=real_hash("admin-chosen-pass"))
        return real_hash(password)

    monkeypatch.setattr(account_routes, "hash_password", hash_while_an_admin_resets)

    response = _change_password(client, _PASSWORD)

    assert response.status_code == 409
    assert (
        login(world.client(), username="reader", password=_NEW_PASSWORD).status_code
        == 401
    )


def test_an_api_key_cannot_change_its_owners_password(world: _World) -> None:
    from appdb.api_keys import create as create_key
    from search.api_keys import generate_raw_key, hash_key, key_display_prefix

    owner = seed_admin(world.app_db, username="owner", password=_PASSWORD)
    raw = generate_raw_key()
    create_key(
        world.app_db,
        key_hash=hash_key(raw),
        key_prefix=key_display_prefix(raw),
        name="k",
        owner_user_id=owner.id,
        scopes="api,admin",
    )
    client = world.client()
    bearer = {"Authorization": f"Bearer {raw}"}

    changed = client.post(
        "/api/auth/me/password",
        json={"current_password": _PASSWORD, "new_password": _NEW_PASSWORD},
        headers=bearer,
    )
    renamed = client.patch(
        "/api/auth/me", json={"display_name": "Mallory"}, headers=bearer
    )

    assert changed.status_code == 403
    assert renamed.status_code == 403
    assert get_by_id(world.app_db, owner.id).display_name is None


def test_signed_out_callers_cannot_use_the_account_routes(world: _World) -> None:
    client = world.client()

    assert _change_password(client, _PASSWORD).status_code == 401
    assert client.patch("/api/auth/me", json={"display_name": "X"}).status_code == 401


def test_a_readonly_user_renames_themselves_and_clears_their_email(
    world: _World,
) -> None:
    user = seed_user(
        world.app_db, username="reader", password=_PASSWORD, role="readonly"
    )
    update_user(world.app_db, user.id, email="reader@example.com")
    client = _signed_in(world, "reader")

    response = client.patch(
        "/api/auth/me", json={"display_name": "Rea Der", "email": ""}
    )

    assert response.status_code == 200, response.text
    assert response.json()["user"]["display_name"] == "Rea Der"
    assert response.json()["user"]["email"] is None
    stored = get_by_id(world.app_db, user.id)
    assert (stored.display_name, stored.email) == ("Rea Der", None)


def test_a_null_email_on_the_own_account_leaves_it_unchanged(world: _World) -> None:
    user = seed_user(world.app_db, username="reader", password=_PASSWORD, role="member")
    update_user(world.app_db, user.id, email="reader@example.com")
    client = _signed_in(world, "reader")

    response = client.patch("/api/auth/me", json={"display_name": "R", "email": None})

    assert response.status_code == 200, response.text
    assert get_by_id(world.app_db, user.id).email == "reader@example.com"


def test_the_own_account_route_cannot_change_role_status_or_password(
    world: _World,
) -> None:
    user = seed_user(
        world.app_db, username="reader", password=_PASSWORD, role="readonly"
    )
    client = _signed_in(world, "reader")

    response = client.patch(
        "/api/auth/me",
        json={
            "display_name": "R",
            "role": "admin",
            "status": "suspended",
            "password": _NEW_PASSWORD,
        },
    )

    assert response.status_code == 200, response.text
    stored = get_by_id(world.app_db, user.id)
    assert (stored.role, stored.status) == ("readonly", "active")
    assert (
        login(world.client(), username="reader", password=_PASSWORD).status_code == 200
    )


def test_an_admin_clears_a_users_email_with_an_empty_string(world: _World) -> None:
    seed_admin(world.app_db, username="boss", password=_PASSWORD)
    user = seed_user(world.app_db, username="reader", password=_PASSWORD)
    update_user(world.app_db, user.id, email="reader@example.com")
    client = _signed_in(world, "boss")

    kept = client.patch(f"/api/users/{user.id}", json={"email": None})
    assert kept.status_code == 200, kept.text
    assert kept.json()["user"]["email"] == "reader@example.com"

    cleared = client.patch(f"/api/users/{user.id}", json={"email": ""})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["user"]["email"] is None
    assert get_by_id(world.app_db, user.id).email is None


@pytest.mark.parametrize("path", ["/api/users/{id}", "/api/auth/me"])
def test_a_whitespace_email_clears_it_like_an_empty_one(
    world: _World, path: str
) -> None:
    seed_admin(world.app_db, username="boss", password=_PASSWORD)
    user = seed_user(world.app_db, username="reader", password=_PASSWORD)
    update_user(world.app_db, user.id, email="reader@example.com")
    client = _signed_in(world, "boss" if "{id}" in path else "reader")

    response = client.patch(path.format(id=user.id), json={"email": "   "})

    assert response.status_code == 200, response.text
    assert get_by_id(world.app_db, user.id).email is None


@pytest.mark.parametrize("blank", ["", "   "])
def test_creating_a_user_with_a_blank_email_stores_none(
    world: _World, blank: str
) -> None:
    seed_admin(world.app_db, username="boss", password=_PASSWORD)
    client = _signed_in(world, "boss")

    response = client.post(
        "/api/users",
        json={
            "username": "newbie",
            "password": _PASSWORD,
            "role": "member",
            "email": blank,
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["user"]["email"] is None


def test_an_email_that_is_not_empty_must_still_look_like_one(world: _World) -> None:
    seed_admin(world.app_db, username="boss", password=_PASSWORD)
    user = seed_user(world.app_db, username="reader", password=_PASSWORD)
    client = _signed_in(world, "boss")

    assert (
        client.patch(f"/api/users/{user.id}", json={"email": "nope"}).status_code == 422
    )
    assert client.patch("/api/auth/me", json={"email": "nope"}).status_code == 422
