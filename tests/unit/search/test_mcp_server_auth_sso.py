"""Who may call /mcp: a verified Access token, or a key or cookie when allowed."""

from __future__ import annotations

import json
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from starlette.responses import Response
from starlette.testclient import TestClient

from appdb.connection import connect
from appdb.schema import ensure_schema
from appdb.users import create as create_user
from search.cf_access import AccessVerifier
from search.mcp_server import _BearerAuthMiddleware
from tests.helpers.factories import make_search_settings
from tests.helpers.search import mint_api_key

ISSUER = "https://team.example.com"
SITE_AUD = "site-aud"
MCP_AUD = "mcp-aud"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)
HEADER = "Cf-Access-Jwt-Assertion"


def _jwks(request: httpx.Request) -> httpx.Response:
    jwk = json.loads(RSAAlgorithm.to_jwk(KEY.public_key()))
    jwk.update(kid="k1", alg="RS256", use="sig")
    return httpx.Response(200, json={"keys": [jwk]})


def _token(key: Any = KEY, aud: str = SITE_AUD, exp: int = 4_000_000_000) -> str:
    claims = {"iss": ISSUER, "aud": [aud], "exp": exp, "email": "Owner@Example.com"}
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "k1"})


async def _inner(scope: Any, receive: Any, send: Any) -> None:
    await Response(content="ok", status_code=200)(scope, receive, send)


@pytest.fixture()
def db(tmp_path) -> str:
    path = str(tmp_path / "app.db")
    conn = connect(path)
    ensure_schema(conn)
    create_user(
        conn,
        username="owner",
        password_hash="h",
        role="admin",
        display_name="Olive Owner",
        email="owner@example.com",
    )
    conn.close()
    return path


def _configure(monkeypatch: pytest.MonkeyPatch, *, sso: bool, keys: bool) -> None:
    settings = make_search_settings(
        SEARCH_CF_ACCESS_ISSUER=ISSUER if sso else None,
        SEARCH_CF_ACCESS_AUDIENCES=(SITE_AUD,),
        SEARCH_CF_ACCESS_MCP_AUDIENCES=(MCP_AUD,),
        SEARCH_MCP_API_KEYS_ENABLED=keys,
    )
    monkeypatch.setattr(
        "search.mcp_server.current_settings_or_placeholder",
        lambda _path=None: (settings, []),
    )


def _client(db: str) -> TestClient:
    verifier = AccessVerifier(ISSUER, transport=httpx.MockTransport(_jwks))
    return TestClient(_BearerAuthMiddleware(_inner, db, verifier))


def _post(db: str, **headers: str) -> httpx.Response:
    return _client(db).post("/mcp", headers=headers)


def _key(db: str, scopes: str = "mcp") -> str:
    conn = connect(db)
    try:
        return mint_api_key(conn, owner_user_id=1, scopes=scopes)
    finally:
        conn.close()


def test_a_valid_token_signs_in_the_user(db, monkeypatch):
    _configure(monkeypatch, sso=True, keys=False)
    response = _post(db, **{HEADER: _token()})
    assert (response.status_code, response.text) == (200, "ok")


def test_a_token_for_the_mcp_audience_is_accepted(db, monkeypatch):
    _configure(monkeypatch, sso=True, keys=False)
    assert _post(db, **{HEADER: _token(aud=MCP_AUD)}).status_code == 200


@pytest.mark.parametrize(
    "token",
    [
        _token(key=OTHER),
        _token(exp=1),
        _token(aud="someone-else"),
        "not-a-jwt",
    ],
    ids=["forged", "expired", "wrong-audience", "garbage"],
)
def test_a_bad_token_is_refused(db, monkeypatch, token):
    _configure(monkeypatch, sso=True, keys=False)
    assert _post(db, **{HEADER: token}).status_code == 401


def test_a_valid_token_of_an_unknown_email_is_refused(db, monkeypatch):
    _configure(monkeypatch, sso=True, keys=False)
    conn = connect(db)
    conn.execute("UPDATE users SET email = 'else@example.com'")
    conn.commit()
    conn.close()
    assert _post(db, **{HEADER: _token()}).status_code == 401


def test_a_valid_token_of_an_ambiguous_email_is_refused(db, monkeypatch):
    _configure(monkeypatch, sso=True, keys=False)
    conn = connect(db)
    create_user(
        conn,
        username="twin",
        password_hash="h",
        role="member",
        email="OWNER@example.com",
    )
    conn.close()
    assert _post(db, **{HEADER: _token()}).status_code == 401


def test_a_junk_bearer_beside_a_valid_token_does_not_refuse(db, monkeypatch):
    _configure(monkeypatch, sso=True, keys=False)
    response = _post(db, **{HEADER: _token(), "Authorization": "Bearer opaque-xyz"})
    assert response.status_code == 200


def test_a_bad_token_beside_a_valid_mcp_key_falls_through_to_the_key(db, monkeypatch):
    _configure(monkeypatch, sso=True, keys=True)
    response = _post(
        db, **{HEADER: _token(key=OTHER), "Authorization": f"Bearer {_key(db)}"}
    )
    assert response.status_code == 200


def test_a_bad_token_beside_a_valid_mcp_key_is_refused_while_keys_are_off(
    db, monkeypatch
):
    _configure(monkeypatch, sso=True, keys=False)
    response = _post(
        db, **{HEADER: _token(key=OTHER), "Authorization": f"Bearer {_key(db)}"}
    )
    assert response.status_code == 401


def test_a_bad_token_with_keys_on_but_no_key_is_refused(db, monkeypatch):
    _configure(monkeypatch, sso=True, keys=True)
    assert _post(db, **{HEADER: _token(key=OTHER)}).status_code == 401


def test_a_bad_token_beside_a_session_cookie_is_refused_under_sso(db, monkeypatch):
    from search.auth import SESSION_COOKIE_NAME
    from search.sessions import begin_session

    _configure(monkeypatch, sso=True, keys=True)
    conn = connect(db)
    cookie = begin_session(conn, user_id=1, ttl_seconds=3600).token
    conn.close()
    client = _client(db)
    client.cookies.set(SESSION_COOKIE_NAME, cookie)
    assert client.post("/mcp", headers={HEADER: _token(key=OTHER)}).status_code == 401


def test_the_plain_email_header_alone_is_refused(db, monkeypatch):
    _configure(monkeypatch, sso=True, keys=True)
    response = _post(db, **{"Cf-Access-Authenticated-User-Email": "owner@example.com"})
    assert response.status_code == 401


def test_a_token_is_ignored_when_sso_is_off(db, monkeypatch):
    _configure(monkeypatch, sso=False, keys=False)
    assert _post(db, **{HEADER: _token()}).status_code == 401


def test_an_mcp_key_is_refused_while_keys_are_off(db, monkeypatch):
    _configure(monkeypatch, sso=True, keys=False)
    assert _post(db, Authorization=f"Bearer {_key(db)}").status_code == 401


def test_an_mcp_key_works_while_keys_are_on(db, monkeypatch):
    _configure(monkeypatch, sso=True, keys=True)
    assert _post(db, Authorization=f"Bearer {_key(db)}").status_code == 200


def test_a_key_without_the_mcp_scope_is_refused_even_when_keys_are_on(db, monkeypatch):
    _configure(monkeypatch, sso=True, keys=True)
    assert _post(db, Authorization=f"Bearer {_key(db, 'api')}").status_code == 401


def test_a_session_cookie_is_refused_when_sso_is_on(db, monkeypatch):
    from search.auth import SESSION_COOKIE_NAME
    from search.sessions import begin_session

    _configure(monkeypatch, sso=True, keys=False)
    conn = connect(db)
    cookie = begin_session(conn, user_id=1, ttl_seconds=3600).token
    conn.close()
    client = _client(db)
    client.cookies.set(SESSION_COOKIE_NAME, cookie)
    assert client.post("/mcp").status_code == 401


def test_a_session_cookie_is_accepted_when_sso_is_off(db, monkeypatch):
    from search.auth import SESSION_COOKIE_NAME
    from search.sessions import begin_session

    _configure(monkeypatch, sso=False, keys=False)
    conn = connect(db)
    cookie = begin_session(conn, user_id=1, ttl_seconds=3600).token
    conn.close()
    client = _client(db)
    client.cookies.set(SESSION_COOKIE_NAME, cookie)
    assert client.post("/mcp").status_code == 200
