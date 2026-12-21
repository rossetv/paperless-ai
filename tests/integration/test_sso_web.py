"""The web app with sign-in through Cloudflare Access on, and with it off."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import httpx
import jwt
import pytest
from structlog.testing import capture_logs
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from starlette.requests import Request
from jwt.algorithms import RSAAlgorithm

import search.api as api_module
from appdb.users import create as create_user
from appdb.users import update as update_user
from search.appstate import get_app_state
from search.auth import SESSION_COOKIE_NAME
from search.cf_access import AccessVerifier
from search.sessions import begin_session
from store.reader import StoreReader
from tests.helpers.search import mint_api_key
from tests.integration.accounts_helpers import (
    build_account_client,
    make_settings,
    open_app_db,
    seed_admin,
    seed_store,
)

ISSUER = "https://team.example.com"
AUD = "site-aud"
MCP_AUD = "mcp-aud"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
HEADER = "Cf-Access-Jwt-Assertion"


def _jwks() -> dict:
    jwk = json.loads(RSAAlgorithm.to_jwk(KEY.public_key()))
    jwk.update(kid="k1", alg="RS256", use="sig")
    return {"keys": [jwk]}


def _token(email: str = "alice@example.com", *, aud: str = AUD, **over) -> str:
    claims = {"iss": ISSUER, "aud": [aud], "exp": 4_000_000_000, "email": email}
    claims.update(over)
    return jwt.encode(claims, KEY, algorithm="RS256", headers={"kid": "k1"})


@dataclass
class _World:
    client: TestClient
    app_db: object


def _world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, sso: bool):
    settings = make_settings(
        tmp_path,
        SEARCH_CF_ACCESS_ISSUER=ISSUER if sso else None,
        SEARCH_CF_ACCESS_AUDIENCES=(AUD,) if sso else (),
        SEARCH_CF_ACCESS_MCP_AUDIENCES=(MCP_AUD,) if sso else (),
        SEARCH_FORWARDED_ALLOW_IPS="127.0.0.1",
    )
    seed_store(settings)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=_jwks()))
    monkeypatch.setattr(
        api_module, "AccessVerifier", partial(AccessVerifier, transport=transport)
    )
    app_db = open_app_db(tmp_path)
    reader = StoreReader(settings)
    return settings, app_db, reader


@pytest.fixture()
def sso_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_World]:
    settings, app_db, reader = _world(tmp_path, monkeypatch, sso=True)
    try:
        yield _World(build_account_client(settings, app_db, reader), app_db)
    finally:
        reader.close()
        app_db.close()


@pytest.fixture()
def plain_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_World]:
    settings, app_db, reader = _world(tmp_path, monkeypatch, sso=False)
    try:
        yield _World(build_account_client(settings, app_db, reader), app_db)
    finally:
        reader.close()
        app_db.close()


def _alice(world: _World, role: str = "member"):
    return create_user(
        world.app_db,
        username="alice",
        password_hash="h",
        role=role,
        email="alice@example.com",
    )


def _as(token: str) -> dict[str, str]:
    return {HEADER: token}


def test_a_valid_token_signs_the_matching_user_in_without_a_cookie(
    sso_world: _World,
) -> None:
    _alice(sso_world)
    response = sso_world.client.get("/api/auth/me", headers=_as(_token()))
    assert response.status_code == 200
    assert response.json()["user"]["username"] == "alice"
    assert "set-cookie" not in response.headers


def test_the_email_case_in_the_token_does_not_matter(sso_world: _World) -> None:
    _alice(sso_world)
    response = sso_world.client.get(
        "/api/auth/me", headers=_as(_token("ALICE@Example.COM"))
    )
    assert response.status_code == 200


@pytest.mark.parametrize(
    "token",
    [
        _token(aud="someone-else"),
        _token(aud=MCP_AUD),
        _token(exp=1_000_000_000),
        _token(iss="https://evil.example.com"),
        "not-a-jwt",
    ],
    ids=["other-aud", "mcp-aud", "expired", "other-issuer", "garbage"],
)
def test_a_token_that_is_not_valid_for_the_site_is_plain_401(
    sso_world: _World, token: str
) -> None:
    _alice(sso_world)
    response = sso_world.client.get("/api/auth/me", headers=_as(token))
    assert response.status_code == 401
    assert response.json() == {"detail": "Not authenticated"}


def test_a_token_signed_by_another_key_is_refused(sso_world: _World) -> None:
    _alice(sso_world)
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    forged = jwt.encode(
        {
            "iss": ISSUER,
            "aud": [AUD],
            "exp": 4_000_000_000,
            "email": "alice@example.com",
        },
        other,
        algorithm="RS256",
        headers={"kid": "k1"},
    )
    assert sso_world.client.get("/api/auth/me", headers=_as(forged)).status_code == 401


def test_no_token_is_plain_401(sso_world: _World) -> None:
    _alice(sso_world)
    response = sso_world.client.get("/api/auth/me")
    assert response.status_code == 401
    assert response.json() == {"detail": "Not authenticated"}


def test_a_valid_token_for_an_unknown_email_says_sso_not_set_up(
    sso_world: _World,
) -> None:
    _alice(sso_world)
    response = sso_world.client.get(
        "/api/auth/me", headers=_as(_token("stranger@example.com"))
    )
    assert response.status_code == 401
    assert response.json() == {"error": "sso_not_set_up"}


def test_a_suspended_user_is_not_signed_in(sso_world: _World) -> None:
    user = _alice(sso_world)
    update_user(sso_world.app_db, user.id, status="suspended")
    response = sso_world.client.get("/api/auth/me", headers=_as(_token()))
    assert response.json() == {"error": "sso_not_set_up"}


def test_an_email_shared_by_two_users_signs_nobody_in(sso_world: _World) -> None:
    _alice(sso_world)
    create_user(
        sso_world.app_db,
        username="bob",
        password_hash="h",
        role="member",
        email="Alice@example.com",
    )
    response = sso_world.client.get("/api/auth/me", headers=_as(_token()))
    assert response.json() == {"error": "sso_not_set_up"}


def test_a_valid_token_with_no_users_says_sso_no_users(sso_world: _World) -> None:
    response = sso_world.client.get("/api/auth/me", headers=_as(_token()))
    assert response.status_code == 401
    assert response.json() == {"error": "sso_no_users"}


def test_the_session_cookie_is_ignored_under_sso(sso_world: _World) -> None:
    user = _alice(sso_world)
    session = begin_session(sso_world.app_db, user_id=user.id, ttl_seconds=3600)
    sso_world.client.cookies.set(SESSION_COOKIE_NAME, session.token)
    assert sso_world.client.get("/api/auth/me").status_code == 401
    assert sso_world.client.get("/api/users").status_code == 401


def test_the_forwarded_email_header_is_not_trusted(sso_world: _World) -> None:
    _alice(sso_world)
    response = sso_world.client.get(
        "/api/auth/me",
        headers={"Cf-Access-Authenticated-User-Email": "alice@example.com"},
    )
    assert response.status_code == 401


def test_password_login_and_setup_are_closed_under_sso(sso_world: _World) -> None:
    login = sso_world.client.post(
        "/api/auth/login",
        json={"username": "alice", "password": "long-enough-password"},
    )
    assert login.status_code == 404
    setup = sso_world.client.post(
        "/api/setup",
        json={"token": "t", "username": "root", "password": "long-enough-password"},
    )
    assert setup.status_code == 403
    assert "single sign-on switched off" in setup.json()["detail"]


def test_logout_under_sso_ends_nothing_and_answers_204(sso_world: _World) -> None:
    assert sso_world.client.post("/api/auth/logout").status_code == 204


def test_setup_status_reports_the_sso_block(
    sso_world: _World, plain_world: _World
) -> None:
    on = sso_world.client.get("/api/setup/status").json()
    assert on["needed"] is True
    assert on["sso"] == {
        "enabled": True,
        "logoutUrl": f"{ISSUER}/cdn-cgi/access/logout",
    }
    off = plain_world.client.get("/api/setup/status").json()
    assert off["sso"] == {"enabled": False, "logoutUrl": None}


def test_open_routes_stay_open_under_sso(sso_world: _World) -> None:
    assert sso_world.client.get("/api/healthz").status_code in (200, 503)
    assert sso_world.client.get("/api/setup/status").status_code == 200


def test_an_api_key_still_works_under_sso(sso_world: _World) -> None:
    user = _alice(sso_world, role="admin")
    key = mint_api_key(sso_world.app_db, owner_user_id=user.id, scopes="api")
    response = sso_world.client.get(
        "/api/auth/me", headers={"Authorization": f"Bearer {key}"}
    )
    assert response.status_code == 200


def test_a_cross_site_post_with_the_token_is_refused(sso_world: _World) -> None:
    _alice(sso_world, role="admin")
    response = sso_world.client.post(
        "/api/auth/logout",
        headers={**_as(_token()), "Sec-Fetch-Site": "cross-site"},
    )
    assert response.status_code == 403
    same = sso_world.client.post(
        "/api/auth/logout", headers={**_as(_token()), "Sec-Fetch-Site": "same-origin"}
    )
    assert same.status_code == 204


def test_changing_your_own_email_is_refused_under_sso(sso_world: _World) -> None:
    _alice(sso_world)
    headers = _as(_token())
    changed = sso_world.client.patch(
        "/api/auth/me", json={"email": "new@example.com"}, headers=headers
    )
    assert changed.status_code == 403
    same = sso_world.client.patch(
        "/api/auth/me",
        json={"email": "Alice@Example.com", "display_name": "Al"},
        headers=headers,
    )
    assert same.status_code == 200
    assert same.json()["user"]["display_name"] == "Al"


def test_an_admin_cannot_edit_their_own_email_through_the_user_list(
    sso_world: _World,
) -> None:
    admin = _alice(sso_world, role="admin")
    response = sso_world.client.patch(
        f"/api/users/{admin.id}", json={"email": "x@example.com"}, headers=_as(_token())
    )
    assert response.status_code == 403


def test_a_duplicate_email_is_allowed_with_sso_off(plain_world: _World) -> None:
    admin = seed_admin(plain_world.app_db)
    update_user(plain_world.app_db, admin.id, email="boss@example.com")
    client = plain_world.client
    assert (
        client.post(
            "/api/auth/login", json={"username": "admin", "password": "admin-password"}
        ).status_code
        == 200
    )
    created = client.post(
        "/api/users",
        json={
            "username": "dup",
            "password": "long-enough-password",
            "role": "member",
            "email": "BOSS@example.com",
        },
    )
    assert created.status_code == 201
    dup = created.json()["user"]["id"]
    assert (
        client.patch(
            f"/api/users/{dup}", json={"email": "Boss@Example.com"}
        ).status_code
        == 200
    )
    assert (
        client.patch("/api/auth/me", json={"email": "BOSS@example.com"}).status_code
        == 200
    )


def test_a_duplicate_email_is_refused_in_any_case_under_sso(sso_world: _World) -> None:
    admin = _alice(sso_world, role="admin")
    headers = _as(_token())
    body = {"password": "long-enough-password", "role": "member"}
    created = sso_world.client.post(
        "/api/users",
        json={**body, "username": "dup", "email": "ALICE@example.com"},
        headers=headers,
    )
    assert created.status_code == 409
    fresh = sso_world.client.post(
        "/api/users",
        json={**body, "username": "carol", "email": "carol@example.com"},
        headers=headers,
    )
    assert fresh.status_code == 201
    carol = fresh.json()["user"]["id"]
    edit = sso_world.client.patch(
        f"/api/users/{carol}", json={"email": "Alice@Example.com"}, headers=headers
    )
    assert edit.status_code == 409
    assert admin.id != carol


def test_a_non_ascii_lookalike_of_your_own_email_is_a_change(
    sso_world: _World,
) -> None:
    create_user(
        sso_world.app_db,
        username="kay",
        password_hash="h",
        role="member",
        email="kay@example.com",
    )
    # U+212A (Kelvin sign) lowers to "k" in Python but not in sign-in matching.
    response = sso_world.client.patch(
        "/api/auth/me",
        json={"email": "\u212aay@example.com"},
        headers=_as(_token("kay@example.com")),
    )
    assert response.status_code == 403


def test_no_setup_token_is_minted_or_accepted_under_sso(sso_world: _World) -> None:
    state = get_app_state(Request({"type": "http", "app": sso_world.client.app}))
    assert state.setup_state.token is None
    for path in ("/api/setup/readiness", "/api/setup/pipeline-tags"):
        assert (
            sso_world.client.get(path, headers={"X-Setup-Token": ""}).status_code == 401
        )
    forged = sso_world.client.get(
        "/api/setup/readiness", headers={"X-Setup-Token": "anything"}
    )
    assert forged.status_code == 401


def test_a_setup_token_is_still_minted_with_sso_off(plain_world: _World) -> None:
    state = get_app_state(Request({"type": "http", "app": plain_world.client.app}))
    assert state.setup_state.token is not None


def test_sessions_and_login_work_as_before_with_sso_off(plain_world: _World) -> None:
    seed_admin(plain_world.app_db)
    client = plain_world.client
    ok = client.post(
        "/api/auth/login", json={"username": "admin", "password": "admin-password"}
    )
    assert ok.status_code == 200
    assert client.get("/api/auth/me").status_code == 200
    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/auth/me").status_code == 401
    # A token means nothing when sign-in through Access is off.
    assert client.get("/api/auth/me", headers=_as(_token())).status_code == 401


def test_startup_warns_with_ids_not_emails_when_users_share_an_email(
    sso_world: _World,
) -> None:
    ids = [
        create_user(
            sso_world.app_db,
            username=name,
            password_hash="h",
            role="member",
            email=email,
        ).id
        for name, email in (
            ("a", "Same@example.com"),
            ("b", "same@EXAMPLE.com"),
            ("c", "other@example.com"),
        )
    ]
    with capture_logs() as logs:
        api_module._warn_shared_emails(sso_world.app_db)
    (entry,) = [e for e in logs if e["event"] == "search.sso_shared_emails"]
    assert entry["user_ids"] == ids[:2]
    assert "example.com" not in str(entry)
