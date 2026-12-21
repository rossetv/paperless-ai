"""Regression test: the MCP endpoint must be live over the real ASGI mount.

Unit tests drive ``build_mcp_app`` standalone, so they miss two wiring failures:
a doubled ``/mcp/mcp`` path that lets ``/mcp`` fall through to the SPA
catch-all, and a mounted sub-app whose lifespan never starts the session
manager's task group (500). A real ``initialize`` returns 200 only when both
are right.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
import structlog.testing
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm

from appdb import api_keys as key_store
from appdb.users import create as create_user
from search.api import create_app
from search.api_keys import hash_key
from search.cf_access import AccessVerifier
from store.reader import StoreReader
from tests.integration.accounts_helpers import (
    make_mock_core,
    make_settings,
    open_app_db,
    seed_store,
    seed_user,
)
from tests.helpers.factories import make_search_settings
from tests.helpers.search import mint_api_key

# The streamable-HTTP transport requires the client to accept both media types;
# omitting either yields 406 Not Acceptable before the handler runs.
_MCP_ACCEPT = "application/json, text/event-stream"
_INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "regression", "version": "0"},
    },
}


@pytest.fixture()
def api_keys_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """Switch on API keys at /mcp (off by default) with sign-in through Access off."""
    keys_on = make_search_settings(
        SEARCH_CF_ACCESS_ISSUER=None, SEARCH_MCP_API_KEYS_ENABLED=True
    )
    monkeypatch.setattr(
        "search.mcp_server.current_settings_or_placeholder",
        lambda _path=None: (keys_on, []),
    )


@pytest.mark.usefixtures("api_keys_enabled")
def test_mcp_initialize_succeeds_through_the_real_mount(tmp_path: Path) -> None:
    """An authenticated ``initialize`` POST to ``/mcp`` returns 200, not 404/405/500."""
    settings = make_settings(tmp_path)
    seed_store(settings)

    app_db = open_app_db(tmp_path)
    try:
        user = seed_user(app_db, username="agent", role="member")
        raw_key = mint_api_key(app_db, owner_user_id=user.id, scopes="mcp")
    finally:
        app_db.close()

    app = create_app(
        settings, core=make_mock_core(), store_reader=StoreReader(settings)
    )

    # The context manager runs the lifespan, which starts the MCP session
    # manager's task group; without it the request 500s.
    with TestClient(
        app, raise_server_exceptions=False, base_url="https://testserver"
    ) as client:
        response = client.post(
            "/mcp",
            headers={
                "Authorization": f"Bearer {raw_key}",
                "Accept": _MCP_ACCEPT,
            },
            json=_INITIALIZE,
        )

    assert response.status_code == 200, (
        f"/mcp initialize returned {response.status_code}, not 200 "
        f"(404=wrong path, 405=SPA catch-all, 500=dead task group): {response.text!r}"
    )
    # The initialize result carries the server's identity — proof the request
    # reached the live MCP handler, not a stray 200 from elsewhere.
    assert "paperless-search" in response.text


@pytest.mark.usefixtures("api_keys_enabled")
def test_a_tool_call_with_an_api_key_is_logged_under_that_key_and_counted(
    tmp_path: Path,
) -> None:
    """The key's id must reach the tool across the transport, not only the middleware."""
    settings = make_settings(tmp_path)
    seed_store(settings)

    app_db = open_app_db(tmp_path)
    try:
        user = seed_user(app_db, username="agent", role="member")
        raw_key = mint_api_key(app_db, owner_user_id=user.id, scopes="mcp")
        key_id = key_store.get_by_hash(app_db, hash_key(raw_key)).id
    finally:
        app_db.close()

    core = make_mock_core()
    core.retrieve.return_value = core.answer.return_value
    app = create_app(settings, core=core, store_reader=StoreReader(settings))

    with TestClient(
        app, raise_server_exceptions=False, base_url="https://testserver"
    ) as client:
        with structlog.testing.capture_logs() as logs:
            response = client.post(
                "/mcp",
                headers={
                    "Authorization": f"Bearer {raw_key}",
                    "Accept": _MCP_ACCEPT,
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "semantic_search",
                        "arguments": {"query": "gas bill"},
                    },
                },
            )

    assert response.status_code == 200, response.text
    completed = [e for e in logs if e["event"] == "mcp.tool_completed"]
    assert completed == [
        {
            "event": "mcp.tool_completed",
            "log_level": "info",
            "tool": "semantic_search",
            "api_key_id": key_id,
            "result_count": 1,
            "document_ids": [100],
        }
    ]
    app_db = open_app_db(tmp_path)
    try:
        assert key_store.get_by_hash(app_db, hash_key(raw_key)).request_count == 1
    finally:
        app_db.close()


_ISSUER = "https://team.example.com"
_SITE_AUD = "site-aud"
_MCP_AUD = "mcp-aud"
_RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwks(_request: httpx.Request) -> httpx.Response:
    jwk = json.loads(RSAAlgorithm.to_jwk(_RSA_KEY.public_key()))
    jwk.update(kid="k1", alg="RS256", use="sig")
    return httpx.Response(200, json={"keys": [jwk]})


def _access_token(aud: str) -> str:
    claims = {
        "iss": _ISSUER,
        "aud": [aud],
        "exp": 4_000_000_000,
        "email": "owner@example.com",
    }
    return jwt.encode(claims, _RSA_KEY, algorithm="RS256", headers={"kid": "k1"})


def _post_initialize_with_access_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, token: str
) -> Any:
    overrides: dict[str, Any] = {
        "SEARCH_CF_ACCESS_ISSUER": _ISSUER,
        "SEARCH_CF_ACCESS_AUDIENCES": (_SITE_AUD,),
        "SEARCH_CF_ACCESS_MCP_AUDIENCES": (_MCP_AUD,),
        "SEARCH_MCP_API_KEYS_ENABLED": False,
    }
    settings = make_settings(tmp_path, **overrides)
    seed_store(settings)
    monkeypatch.setattr(
        "search.mcp_server.current_settings_or_placeholder",
        lambda _path=None: (settings, []),
    )
    # The real app builds its own verifier; give it a fake key endpoint.
    monkeypatch.setattr(
        "search.api.AccessVerifier",
        lambda issuer: AccessVerifier(issuer, transport=httpx.MockTransport(_jwks)),
    )
    app_db = open_app_db(tmp_path)
    try:
        create_user(
            app_db,
            username="owner",
            password_hash="h",
            role="member",
            email="owner@example.com",
        )
    finally:
        app_db.close()

    app = create_app(
        settings, core=make_mock_core(), store_reader=StoreReader(settings)
    )
    with TestClient(
        app, raise_server_exceptions=False, base_url="https://testserver"
    ) as client:
        return client.post(
            "/mcp",
            headers={"Cf-Access-Jwt-Assertion": token, "Accept": _MCP_ACCEPT},
            json=_INITIALIZE,
        )


def test_a_valid_access_token_reaches_mcp_through_the_real_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The app hands its Access verifier to /mcp, so a signed-in user gets in."""
    response = _post_initialize_with_access_token(
        tmp_path, monkeypatch, _access_token(_MCP_AUD)
    )
    assert response.status_code == 200, response.text
    assert "paperless-search" in response.text


def test_an_access_token_for_another_audience_is_refused_through_the_real_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    response = _post_initialize_with_access_token(
        tmp_path, monkeypatch, _access_token("someone-else")
    )
    assert response.status_code == 401
