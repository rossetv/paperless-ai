"""Integration tests for the API-key lifecycle: mint, use, edit, list and revoke.

The raw key must be returned exactly once and never re-exposed afterwards.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from appdb.key_usage import add_usage, utc_today

from store.reader import StoreReader
from tests.integration.accounts_helpers import (
    build_account_client,
    login,
    make_settings,
    open_app_db,
    seed_admin,
    seed_store,
)


@pytest.fixture()
def setup(tmp_path):
    """Return a client and app.db for an app with a seeded store and one admin."""
    settings = make_settings(tmp_path)
    seed_store(settings)
    app_db = open_app_db(tmp_path)
    seed_admin(app_db, username="admin", password="admin-password")
    store_reader = StoreReader(settings)
    client = build_account_client(settings, app_db, store_reader)
    try:
        yield client, app_db
    finally:
        store_reader.close()
        app_db.close()


def _as_admin(client):
    """Sign the client in as the seeded admin."""
    response = login(client, username="admin", password="admin-password")
    assert response.status_code == 200, response.text


def test_create_key_returns_the_full_key_once(setup) -> None:
    client, _ = setup
    _as_admin(client)
    response = client.post("/api/api-keys", json={"name": "CI", "scopes": ["api"]})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["secret"].startswith("sk-pls-")
    assert body["api_key"]["name"] == "CI"
    assert body["api_key"]["scopes"] == ["api"]
    assert body["api_key"]["revoked_at"] is None
    # The metadata must not echo the raw key or a hash.
    assert "key_hash" not in body["api_key"]


def test_list_never_re_exposes_the_raw_key(setup) -> None:
    client, _ = setup
    _as_admin(client)
    created = client.post(
        "/api/api-keys", json={"name": "CI", "scopes": ["api"]}
    ).json()
    raw_key = created["secret"]

    listing = client.get("/api/api-keys")
    assert listing.status_code == 200
    # The raw key appears nowhere in the list response.
    assert raw_key not in listing.text
    keys = listing.json()["keys"]
    assert len(keys) == 1
    assert keys[0]["key_prefix"] == raw_key[:12]


def test_a_minted_key_authenticates_an_api_request(setup) -> None:
    client, _ = setup
    _as_admin(client)
    raw_key = client.post(
        "/api/api-keys", json={"name": "CI", "scopes": ["api"]}
    ).json()["secret"]

    # Drop the session cookie so only the bearer key can authenticate.
    client.cookies.clear()
    assert client.get("/api/stats").status_code == 401  # no cookie, no key

    response = client.get("/api/stats", headers={"Authorization": f"Bearer {raw_key}"})
    assert response.status_code == 200, response.text


def test_every_call_with_a_key_is_counted(setup) -> None:
    client, _ = setup
    _as_admin(client)
    raw_key = client.post(
        "/api/api-keys", json={"name": "CI", "scopes": ["api"]}
    ).json()["secret"]
    client.cookies.clear()
    for _ in range(5):
        client.get("/api/stats", headers={"Authorization": f"Bearer {raw_key}"})

    _as_admin(client)
    keys = client.get("/api/api-keys").json()["keys"]
    assert keys[0]["request_count"] == 5


def test_listing_shows_the_daily_quota_and_todays_usage(setup, monkeypatch) -> None:
    client, app_db = setup
    _as_admin(client)
    key = client.post("/api/api-keys", json={"name": "CI", "scopes": ["api"]}).json()[
        "api_key"
    ]
    add_usage(app_db, key["id"], utc_today(), tokens=1234, calls=2)
    monkeypatch.setattr(
        "search.api_key_routes.current_settings",
        lambda _path: SimpleNamespace(SEARCH_KEY_DAILY_TOKEN_QUOTA=5000),
    )

    listed = client.get("/api/api-keys").json()["keys"][0]
    assert listed["tokens_used_today"] == 1234
    assert listed["daily_token_quota"] == 5000


def test_revoked_key_is_rejected(setup) -> None:
    client, _ = setup
    _as_admin(client)
    created = client.post(
        "/api/api-keys", json={"name": "CI", "scopes": ["api"]}
    ).json()
    raw_key = created["secret"]
    key_id = created["api_key"]["id"]

    # Drop the session cookie so it cannot mask the revoked bearer key.
    client.cookies.clear()

    # The key works before revocation.
    before = client.get("/api/stats", headers={"Authorization": f"Bearer {raw_key}"})
    assert before.status_code == 200

    # The key has only the api scope, so revoke through an admin session.
    login_resp = login(client, username="admin", password="admin-password")
    assert login_resp.status_code == 200
    deleted = client.delete(f"/api/api-keys/{key_id}")
    assert deleted.status_code == 204
    # Drop the session cookie again so only the bearer key is presented.
    client.cookies.clear()

    # The same key is now rejected.
    after = client.get("/api/stats", headers={"Authorization": f"Bearer {raw_key}"})
    assert after.status_code == 401


def test_revoke_marks_the_key_revoked_in_the_listing(setup) -> None:
    client, _ = setup
    _as_admin(client)
    created = client.post(
        "/api/api-keys", json={"name": "CI", "scopes": ["api"]}
    ).json()
    key_id = created["api_key"]["id"]
    client.delete(f"/api/api-keys/{key_id}")

    keys = client.get("/api/api-keys").json()["keys"]
    assert len(keys) == 1
    assert keys[0]["id"] == key_id
    assert keys[0]["revoked_at"] is not None


def test_create_and_edit_report_the_daily_quota_and_usage(setup, monkeypatch) -> None:
    client, app_db = setup
    _as_admin(client)
    monkeypatch.setattr(
        "search.api_key_routes.current_settings",
        lambda _path: SimpleNamespace(SEARCH_KEY_DAILY_TOKEN_QUOTA=5000),
    )
    created = client.post("/api/api-keys", json={"name": "CI", "scopes": ["api"]})
    assert created.json()["api_key"]["daily_token_quota"] == 5000
    key_id = created.json()["api_key"]["id"]
    add_usage(app_db, key_id, utc_today(), tokens=1234, calls=2)

    edited = client.patch(f"/api/api-keys/{key_id}", json={"name": "CI 2"}).json()
    assert edited["api_key"]["daily_token_quota"] == 5000
    assert edited["api_key"]["tokens_used_today"] == 1234


def test_edit_a_key_changes_name_and_scopes(setup) -> None:
    client, _ = setup
    _as_admin(client)
    created = client.post(
        "/api/api-keys", json={"name": "CI", "scopes": ["api"]}
    ).json()
    key_id = created["api_key"]["id"]

    response = client.patch(
        f"/api/api-keys/{key_id}",
        json={"name": "CI renamed", "scopes": ["api", "mcp"]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["api_key"]["name"] == "CI renamed"
    assert body["api_key"]["scopes"] == ["api", "mcp"]
    # The edit response must never carry a secret.
    assert "secret" not in body
    assert "key_hash" not in body["api_key"]


def test_edit_can_set_and_clear_the_expiry(setup) -> None:
    client, _ = setup
    _as_admin(client)
    key_id = client.post(
        "/api/api-keys", json={"name": "CI", "scopes": ["api"]}
    ).json()["api_key"]["id"]

    # Set an expiry.
    set_resp = client.patch(
        f"/api/api-keys/{key_id}",
        json={"expires_at": "2027-01-01T00:00:00+00:00"},
    )
    assert set_resp.status_code == 200
    assert set_resp.json()["api_key"]["expires_at"] == "2027-01-01T00:00:00+00:00"

    # Clear it again — an explicit null means "never expires".
    clear_resp = client.patch(f"/api/api-keys/{key_id}", json={"expires_at": None})
    assert clear_resp.status_code == 200
    assert clear_resp.json()["api_key"]["expires_at"] is None


def test_edit_is_reflected_in_the_listing(setup) -> None:
    client, _ = setup
    _as_admin(client)
    key_id = client.post(
        "/api/api-keys", json={"name": "CI", "scopes": ["api"]}
    ).json()["api_key"]["id"]
    client.patch(f"/api/api-keys/{key_id}", json={"name": "CI renamed"})

    keys = client.get("/api/api-keys").json()["keys"]
    assert keys[0]["id"] == key_id
    assert keys[0]["name"] == "CI renamed"


def test_edit_an_unknown_key_is_404(setup) -> None:
    client, _ = setup
    _as_admin(client)
    response = client.patch("/api/api-keys/999999", json={"name": "ghost"})
    assert response.status_code == 404


def test_edit_rejects_an_unknown_scope(setup) -> None:
    client, _ = setup
    _as_admin(client)
    key_id = client.post(
        "/api/api-keys", json={"name": "CI", "scopes": ["api"]}
    ).json()["api_key"]["id"]
    response = client.patch(
        f"/api/api-keys/{key_id}", json={"scopes": ["api", "superuser"]}
    )
    # Pydantic validation at the boundary -> 422.
    assert response.status_code == 422


def test_delete_an_unknown_key_is_404(setup) -> None:
    client, _ = setup
    _as_admin(client)
    assert client.delete("/api/api-keys/999999").status_code == 404


def test_create_rejects_an_unknown_scope(setup) -> None:
    client, _ = setup
    _as_admin(client)
    response = client.post(
        "/api/api-keys",
        json={"name": "CI", "scopes": ["api", "superuser"]},
    )
    # Pydantic validation at the boundary -> 422.
    assert response.status_code == 422


def test_create_rejects_an_empty_scope_list(setup) -> None:
    client, _ = setup
    _as_admin(client)
    response = client.post("/api/api-keys", json={"name": "CI", "scopes": []})
    assert response.status_code == 422


def test_api_key_management_requires_authentication(setup) -> None:
    client, _ = setup
    # No sign-in, no key — the management endpoints reject with 401.
    assert client.get("/api/api-keys").status_code == 401
    assert (
        client.post("/api/api-keys", json={"name": "x", "scopes": ["api"]}).status_code
        == 401
    )
    assert client.patch("/api/api-keys/1", json={"name": "x"}).status_code == 401
    assert client.delete("/api/api-keys/1").status_code == 401
