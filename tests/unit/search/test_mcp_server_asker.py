"""Tests that the MCP asker threads from the session/API-key caller.

``semantic_search`` is pure RAG with no LLM stage, so it never forwards an asker.
"""

from __future__ import annotations

import atexit
import os
import tempfile

import pytest

from appdb.connection import connect
from appdb.schema import ensure_schema
from appdb.users import create as create_user
from search.identity import mcp_asker
from search.mcp_server import build_mcp_app as _real_build_mcp_app
from search.offload import LazySemaphore
from tests.helpers.factories import make_search_result, make_search_settings
from tests.helpers.search import mint_api_key


@pytest.fixture(autouse=True)
def _api_keys_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """MCP API keys are off by default; these tests exercise them switched on."""
    settings = make_search_settings(
        SEARCH_CF_ACCESS_ISSUER=None, SEARCH_MCP_API_KEYS_ENABLED=True
    )
    monkeypatch.setattr(
        "search.mcp_server.current_settings_or_placeholder",
        lambda _path=None: (settings, []),
    )


def build_mcp_app(core: object, settings: object, app_db_path: str) -> object:
    """Build the MCP app from a stub *core*, mirroring the production wiring.

    *settings* is accepted for call-site compatibility and unused.
    """
    del settings
    raw_limit = core.settings.SEARCH_MAX_CONCURRENT
    limit = raw_limit if isinstance(raw_limit, int) else 0
    return _real_build_mcp_app(
        lambda _app_db_path: core,
        app_db_path,
        search_semaphore=LazySemaphore(limit),
    )


def _make_core(settings: object) -> object:
    """A stub SearchCore with scripted empty results."""
    from unittest.mock import MagicMock

    core = MagicMock()
    core.answer.return_value = make_search_result(answer="ok", sources=())
    core.retrieve.return_value = make_search_result(answer="", sources=())
    core.settings = settings
    return core


def _app_db_with_user(display_name: str | None = None) -> tuple[str, str]:
    """A migrated app.db with an mcp-scoped API key belonging to a user.

    Returns ``(app_db_path, raw_key)`` for use with the Starlette TestClient.
    """
    handle, path = tempfile.mkstemp(prefix="mcp-asker-test-", suffix=".db")
    os.close(handle)
    atexit.register(lambda: os.path.exists(path) and os.remove(path))

    conn = connect(path)
    ensure_schema(conn)
    user = create_user(
        conn,
        username="mcp-caller",
        password_hash="h",
        role="member",
        display_name=display_name,
    )
    raw_key = mint_api_key(conn, owner_user_id=user.id, scopes="mcp")
    conn.close()
    return path, raw_key


def _app_db_empty() -> str:
    """A fresh migrated app.db path with no users/keys — for rejection tests."""
    handle, path = tempfile.mkstemp(prefix="mcp-empty-test-", suffix=".db")
    os.close(handle)
    atexit.register(lambda: os.path.exists(path) and os.remove(path))
    conn = connect(path)
    ensure_schema(conn)
    conn.close()
    return path


async def _noop_asgi(scope: object, receive: object, send: object) -> None:
    """An inner ASGI app that must never run in a ``_resolve_caller`` unit test."""
    raise AssertionError("the inner app must not run while testing _resolve_caller")


def test_resolve_caller_returns_the_api_key_owners_display_name() -> None:
    """The middleware resolves an mcp-scoped key to (True, owner display name).

    The positive half of the contextvar bridge: ``__call__`` puts exactly this
    name on ``mcp_asker``. The raw (unsanitised) name is returned — sanitising
    happens in ``resolve_asker`` at dispatch time.
    """
    from search.mcp_server import _BearerAuthMiddleware

    app_db_path, raw_key = _app_db_with_user(display_name="Alex Example")
    middleware = _BearerAuthMiddleware(_noop_asgi, app_db_path)

    authenticated, display_name, api_key_id = middleware._resolve_caller(raw_key, None)

    assert authenticated is True
    assert display_name == "Alex Example"
    assert api_key_id is not None


def test_resolve_caller_rejects_an_unknown_credential() -> None:
    """An unresolvable credential is (False, None, None) — no identity, no access."""
    from search.mcp_server import _BearerAuthMiddleware

    middleware = _BearerAuthMiddleware(_noop_asgi, _app_db_empty())

    assert middleware._resolve_caller("sk-pls-bogus", None) == (False, None, None)


def test_mcp_middleware_resets_mcp_asker_after_request() -> None:
    """mcp_asker is None before and after a request; the reset is in a finally."""
    from starlette.testclient import TestClient

    settings = make_search_settings(SEARCH_IDENTITY_AWARE=True)
    app_db_path, raw_key = _app_db_with_user(display_name="Someone")
    core = _make_core(settings)

    assert mcp_asker.get() is None

    asgi_app = build_mcp_app(core, settings, app_db_path)
    client = TestClient(asgi_app, raise_server_exceptions=False)
    client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {raw_key}"},
        json={
            "jsonrpc": "2.0",
            "method": "initialize",
            "id": 1,
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "0.1"},
            },
        },
    )

    assert mcp_asker.get() is None


@pytest.mark.anyio
async def test_semantic_search_never_threads_asker() -> None:
    """semantic_search is pure RAG (no LLM), so it never forwards an asker.

    Even with an identity on the contextvar and SEARCH_IDENTITY_AWARE on, the
    free retrieval path passes no asker to core.retrieve — there is no
    planner/judge/synth stage to resolve a first-person reference.
    """
    from tests.helpers.mcp_client import connect_client

    settings = make_search_settings(SEARCH_IDENTITY_AWARE=True)
    core = _make_core(settings)
    mcp_app = build_mcp_app(core, settings, _app_db_empty())

    token = mcp_asker.set("Dave Jones")
    try:
        async with connect_client(mcp_app._server) as client:
            await client.call_tool("semantic_search", {"query": "my documents"})
    finally:
        mcp_asker.reset(token)

    core.retrieve.assert_called_once()
    assert "asker" not in core.retrieve.call_args.kwargs
