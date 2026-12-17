"""Tests for search.mcp_server, the MCP endpoint.

Tool tests use ``tests.helpers.mcp_client.connect_client`` for an in-process
round-trip; auth tests use Starlette's ``TestClient`` against the ASGI app.
"""

from __future__ import annotations

import dataclasses
import importlib.metadata
import json
from unittest.mock import MagicMock

import pytest
from starlette.testclient import TestClient

from search.mcp_server import build_mcp_app as _real_build_mcp_app
from search.models import Continuation, Coverage, SearchResult
from search.offload import LazySemaphore
from tests.helpers.factories import (
    make_search_result,
    make_search_settings,
    make_source_document,
)


# A junk bearer that resolves to no api_keys row — used by the rejection tests.
_WRONG_KEY = "sk-pls-this-key-was-never-minted"


def build_mcp_app(core: object, settings: object, app_db_path: str) -> object:
    """Build the MCP app from a stub *core*, mirroring the production wiring.

    Hands the real builder a ``resolve_core`` that returns the stub and a fresh
    per-app semaphore. *settings* is accepted for call-site compatibility and
    unused.
    """
    del settings
    # Some tests pass a bare MagicMock core (no pinned settings); fall back to 0
    # (unbounded) so LazySemaphore gets a real int rather than a truthy mock.
    raw_limit = core.settings.SEARCH_MAX_CONCURRENT
    limit = raw_limit if isinstance(raw_limit, int) else 0
    return _real_build_mcp_app(
        lambda _app_db_path: core,
        app_db_path,
        search_semaphore=LazySemaphore(limit),
    )


def _retrieve_result() -> SearchResult:
    """A retrieve() result — no answer, just one source."""
    return make_search_result(
        answer="",
        sources=(make_source_document(document_id=42, title="Invoice 2024"),),
        stats=None,
    )


def _answer_result() -> SearchResult:
    """An answer() result — a synthesised answer plus one source."""
    return make_search_result(
        answer="The invoice from Acme Ltd covers services rendered in January 2024.",
        sources=(make_source_document(document_id=42, title="Invoice 2024"),),
    )


def _make_settings() -> MagicMock:
    """Create a Settings-like mock for the MCP server."""
    return make_search_settings()


def _make_core(
    retrieve_result: SearchResult | None = None,
    answer_result: SearchResult | None = None,
) -> MagicMock:
    """Create a SearchCore stub returning scripted results."""
    core = MagicMock()
    core.retrieve.return_value = retrieve_result or _retrieve_result()
    core.answer.return_value = answer_result or _answer_result()
    # The MCP search handler reads SEARCH_MAX_CONCURRENT off the live core's
    # settings to size the shared semaphore; give the stub a real int-typed
    # settings object so set_limit receives an int, as the production core does.
    core.settings = make_search_settings()
    return core


def _app_db_path() -> str:
    """A fresh migrated app.db file with no credentials, returning its path.

    Every credential check against it fails, so it backs the unauthenticated and
    junk-bearer rejection tests. The file is removed at process exit.
    """
    import atexit
    import os
    import tempfile

    from appdb.connection import connect
    from appdb.schema import ensure_schema

    handle, path = tempfile.mkstemp(prefix="mcp-test-app-", suffix=".db")
    os.close(handle)
    atexit.register(lambda: os.path.exists(path) and os.remove(path))
    conn = connect(path)
    ensure_schema(conn)
    conn.close()
    return path


def _app_db_with_key(scopes: str = "mcp") -> tuple[str, str]:
    """A migrated app.db holding a Member owner and one API key with *scopes*.

    The middleware opens its own connection on the path, so the key is committed
    before the path is returned. Returns ``(app_db_path, raw_key)``.
    """
    from appdb.api_keys import create as create_key
    from appdb.connection import connect
    from appdb.users import create as create_user
    from search.api_keys import generate_raw_key, hash_key, key_display_prefix

    path = _app_db_path()
    raw = generate_raw_key()
    conn = connect(path)
    try:
        create_user(
            conn,
            username="mcp-owner",
            password_hash="h",
            role="member",
        )
        create_key(
            conn,
            key_hash=hash_key(raw),
            key_prefix=key_display_prefix(raw),
            name="mcp",
            owner_user_id=1,
            scopes=scopes,
        )
    finally:
        conn.close()
    return path, raw


@pytest.mark.anyio
async def test_mcp_tool_call_after_config_bump_uses_the_new_core() -> None:
    """A tool call resolves the live core per dispatch, not a startup capture.

    Otherwise a saved settings change (answer model, API key,
    SEARCH_MAX_CONCURRENT, identity-awareness) would not reach MCP callers until a
    restart. The second resolve returns a different core, as a config_version bump
    would.
    """
    from tests.helpers.mcp_client import connect_client

    core_v1 = _make_core()
    core_v2 = _make_core()
    cores = iter([core_v1, core_v2])

    # Each resolve hands back the next core — modelling _resolve_search_core
    # returning a freshly-rebuilt core after a config_version bump.
    def resolve_core(_app_db_path: str) -> MagicMock:
        return next(cores)

    mcp_app = _real_build_mcp_app(
        resolve_core,
        _app_db_path(),
        search_semaphore=LazySemaphore(0),
    )

    async with connect_client(mcp_app._server) as client:
        await client.call_tool("semantic_search", {"query": "first"})
        await client.call_tool("semantic_search", {"query": "second"})

    # The first dispatch used core_v1; the second used the rebuilt core_v2.
    core_v1.retrieve.assert_called_once()
    core_v2.retrieve.assert_called_once()
    assert core_v1.retrieve.call_args.kwargs.get("query") == "first"
    assert core_v2.retrieve.call_args.kwargs.get("query") == "second"


@pytest.mark.anyio
async def test_semantic_search_calls_retrieve_and_returns_sources() -> None:
    """semantic_search invokes core.retrieve and exposes sources without answer."""
    from tests.helpers.mcp_client import connect_client

    retrieve_result = _retrieve_result()
    core = _make_core(retrieve_result=retrieve_result)
    settings = _make_settings()

    mcp_app = build_mcp_app(core, settings, _app_db_path())

    async with connect_client(
        mcp_app._server  # the MCPServer instance, connected in process
    ) as client:
        result = await client.call_tool("semantic_search", {"query": "invoice 2024"})

    core.retrieve.assert_called_once()
    call_args = core.retrieve.call_args
    assert (
        call_args.kwargs.get("query") == "invoice 2024"
        or call_args.args[0] == "invoice 2024"
    )

    assert result.content
    payload = json.loads(result.content[0].text)
    assert payload["answer"] == ""
    assert len(payload["sources"]) == 1
    assert payload["sources"][0]["document_id"] == 42
    assert payload["sources"][0]["title"] == "Invoice 2024"


@pytest.mark.anyio
async def test_deep_search_calls_answer_and_returns_full_result() -> None:
    """deep_search invokes core.answer and returns answer + sources."""
    from tests.helpers.mcp_client import connect_client

    answer_result = _answer_result()
    core = _make_core(answer_result=answer_result)
    settings = _make_settings()

    mcp_app = build_mcp_app(core, settings, _app_db_path())

    async with connect_client(mcp_app._server) as client:
        result = await client.call_tool(
            "deep_search", {"question": "What does the invoice cover?"}
        )

    core.answer.assert_called_once()
    call_args = core.answer.call_args
    assert (
        call_args.kwargs.get("query") == "What does the invoice cover?"
        or call_args.args[0] == "What does the invoice cover?"
    )

    assert result.content
    payload = json.loads(result.content[0].text)
    assert "Acme Ltd" in payload["answer"]
    assert len(payload["sources"]) == 1
    assert payload["sources"][0]["document_id"] == 42
    assert payload["stats"]["llm_calls"] == 2
    # The verbose per-phase reasoning trace is a SPA-only affordance and must
    # NOT leak through the MCP tool contract; the lightweight cost summary is
    # the intended free by-product (see _serialise_result).
    assert "trace" not in payload["stats"]
    assert "cost" in payload["stats"]


@pytest.mark.anyio
async def test_deep_search_leaves_out_the_answer_blocks() -> None:
    """A tool reads the answer text; the blocks are drawn only by the web app."""
    from tests.helpers.mcp_client import connect_client

    answer_result = dataclasses.replace(
        _answer_result(), blocks=({"type": "facts", "title": None, "items": []},)
    )
    core = _make_core(answer_result=answer_result)
    mcp_app = build_mcp_app(core, _make_settings(), _app_db_path())

    async with connect_client(mcp_app._server) as client:
        result = await client.call_tool("deep_search", {"question": "Invoice?"})

    payload = json.loads(result.content[0].text)
    assert "blocks" not in payload
    assert "Acme Ltd" in payload["answer"]


@pytest.mark.anyio
async def test_semantic_search_with_no_filters_passes_none_ui_filters() -> None:
    """semantic_search with no filters argument passes ui_filters=None."""
    from tests.helpers.mcp_client import connect_client

    core = _make_core()
    settings = _make_settings()

    mcp_app = build_mcp_app(core, settings, _app_db_path())

    async with connect_client(mcp_app._server) as client:
        await client.call_tool("semantic_search", {"query": "boiler warranty"})

    core.retrieve.assert_called_once()
    call_kwargs = core.retrieve.call_args
    # ui_filters should be None when not supplied
    ui_filters = call_kwargs.kwargs.get("ui_filters") or (
        call_kwargs.args[1] if len(call_kwargs.args) > 1 else None
    )
    assert ui_filters is None


@pytest.mark.anyio
async def test_deep_search_with_no_filters_passes_none_ui_filters() -> None:
    """deep_search with no filters argument passes ui_filters=None."""
    from tests.helpers.mcp_client import connect_client

    core = _make_core()
    settings = _make_settings()

    mcp_app = build_mcp_app(core, settings, _app_db_path())

    async with connect_client(mcp_app._server) as client:
        await client.call_tool("deep_search", {"question": "What is my name?"})

    core.answer.assert_called_once()
    call_kwargs = core.answer.call_args
    ui_filters = call_kwargs.kwargs.get("ui_filters") or (
        call_kwargs.args[1] if len(call_kwargs.args) > 1 else None
    )
    assert ui_filters is None


@pytest.mark.anyio
async def test_semantic_search_missing_required_query_is_rejected() -> None:
    """A call to semantic_search without the required 'query' argument is rejected.

    MCPServer validates required arguments and returns an error result
    (``isError=True``) rather than raising an exception, as per the MCP
    protocol's tool-error mechanism.
    """
    from tests.helpers.mcp_client import connect_client

    core = _make_core()
    settings = _make_settings()

    mcp_app = build_mcp_app(core, settings, _app_db_path())

    async with connect_client(mcp_app._server) as client:
        result = await client.call_tool("semantic_search", {})  # missing 'query'

    assert result.isError is True
    # core.retrieve must not have been called — the error is pre-call.
    core.retrieve.assert_not_called()


@pytest.mark.anyio
async def test_deep_search_missing_required_question_is_rejected() -> None:
    """A call to deep_search without the required 'question' argument is rejected.

    MCPServer validates required arguments and returns an error result
    (``isError=True``) rather than raising an exception.
    """
    from tests.helpers.mcp_client import connect_client

    core = _make_core()
    settings = _make_settings()

    mcp_app = build_mcp_app(core, settings, _app_db_path())

    async with connect_client(mcp_app._server) as client:
        result = await client.call_tool("deep_search", {})  # missing 'question'

    assert result.isError is True
    # core.answer must not have been called — the error is pre-call.
    core.answer.assert_not_called()


@pytest.mark.anyio
async def test_tools_list_exposes_the_expected_tools() -> None:
    """The MCP advertises exactly the expected tools and nothing retired."""
    from tests.helpers.mcp_client import connect_client

    core = _make_core()
    settings = _make_settings()

    mcp_app = build_mcp_app(core, settings, _app_db_path())

    async with connect_client(mcp_app._server) as client:
        listed = await client.list_tools()

    names = {tool.name for tool in listed.tools}
    assert names == {
        "semantic_search",
        "keyword_search",
        "deep_search",
        "fetch_documents",
        "list_filters",
    }
    # The retired tool names must be gone (clean break — no aliases).
    assert "query_documents" not in names
    assert "search_documents" not in names


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("semantic_search", {"query": "invoice 2024"}),
        ("deep_search", {"question": "What does the invoice cover?"}),
    ],
)
async def test_search_tools_mark_document_fields_untrusted(
    tool: str, arguments: dict[str, str]
) -> None:
    """Both search tools name answer, sources, plan and the partial reason as untrusted data."""
    from tests.helpers.mcp_client import connect_client, untrusted_fields

    mcp_app = build_mcp_app(_make_core(), _make_settings(), _app_db_path())

    async with connect_client(mcp_app._server) as client:
        result = await client.call_tool(tool, arguments)

    payload = json.loads(result.content[0].text)
    assert untrusted_fields(payload) == ["answer", "sources", "plan", "status_reason"]


@pytest.mark.anyio
async def test_instructions_and_tool_descriptions_warn_of_untrusted_data() -> None:
    """The server instructions and each tool description say results are untrusted."""
    from tests.helpers.mcp_client import connect_client

    mcp_app = build_mcp_app(_make_core(), _make_settings(), _app_db_path())

    async with connect_client(mcp_app._server) as client:
        listed = await client.list_tools()

    assert "untrusted" in (mcp_app._server.instructions or "").lower()
    for tool in listed.tools:
        assert "untrusted" in (tool.description or "").lower(), tool.name


def test_unauthenticated_request_is_rejected_with_401() -> None:
    """An MCP POST with no Authorization header is rejected with HTTP 401."""
    core = _make_core()
    settings = _make_settings()

    asgi_app = build_mcp_app(core, settings, _app_db_path())
    client = TestClient(asgi_app, raise_server_exceptions=False)

    response = client.post(
        "/mcp", json={"jsonrpc": "2.0", "method": "tools/list", "id": 1}
    )

    assert response.status_code == 401


def test_wrong_bearer_token_is_rejected_with_401() -> None:
    """An MCP request with a wrong bearer token is rejected with HTTP 401."""
    core = _make_core()
    settings = _make_settings()

    asgi_app = build_mcp_app(core, settings, _app_db_path())
    client = TestClient(asgi_app, raise_server_exceptions=False)

    response = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {_WRONG_KEY}"},
        json={"jsonrpc": "2.0", "method": "tools/list", "id": 1},
    )

    assert response.status_code == 401


def test_mcp_scoped_api_key_passes_auth_layer() -> None:
    """An MCP request with an ``mcp``-scoped API key reaches the handler (not 401)."""
    core = _make_core()
    settings = _make_settings()
    app_db_path, raw_key = _app_db_with_key(scopes="mcp")

    asgi_app = build_mcp_app(core, settings, app_db_path)
    client = TestClient(asgi_app, raise_server_exceptions=False)

    response = client.post(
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

    # Any response other than 401 means auth passed (may be 200, 202, 406, etc.)
    assert response.status_code != 401


def test_api_key_without_mcp_scope_is_rejected_with_401() -> None:
    """An API key lacking the ``mcp`` scope cannot reach /mcp."""
    core = _make_core()
    settings = _make_settings()
    # An "api"-only key: valid for the data routes, but not for the MCP surface.
    app_db_path, raw_key = _app_db_with_key(scopes="api")

    asgi_app = build_mcp_app(core, settings, app_db_path)
    client = TestClient(asgi_app, raise_server_exceptions=False)

    response = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {raw_key}"},
        json={"jsonrpc": "2.0", "method": "tools/list", "id": 1},
    )

    assert response.status_code == 401


@pytest.mark.parametrize("accept", ["text/event-stream", "*/*"])
def test_authenticated_get_is_answered_405_with_allow_post(accept: str) -> None:
    """The endpoint is stateless, so a GET is refused at once, not held open."""
    core = _make_core()
    settings = _make_settings()
    app_db_path, raw_key = _app_db_with_key(scopes="mcp")

    asgi_app = build_mcp_app(core, settings, app_db_path)
    client = TestClient(asgi_app, raise_server_exceptions=False)

    response = client.get(
        "/mcp",
        headers={"Authorization": f"Bearer {raw_key}", "Accept": accept},
    )

    assert response.status_code == 405
    assert response.headers["allow"] == "POST"


def test_unauthenticated_get_is_still_refused_with_401() -> None:
    """Auth runs before the GET refusal, so a stranger learns nothing more."""
    asgi_app = build_mcp_app(_make_core(), _make_settings(), _app_db_path())
    client = TestClient(asgi_app, raise_server_exceptions=False)

    response = client.get("/mcp", headers={"Accept": "text/event-stream"})

    assert response.status_code == 401


def test_initialize_reports_the_installed_mcp_version() -> None:
    """serverInfo.version is the installed mcp package version, not empty."""
    core = _make_core()
    settings = _make_settings()
    app_db_path, raw_key = _app_db_with_key(scopes="mcp")

    asgi_app = build_mcp_app(core, settings, app_db_path)
    with TestClient(asgi_app, raise_server_exceptions=False) as client:
        response = client.post(
            "/mcp",
            headers={
                "Authorization": f"Bearer {raw_key}",
                "Accept": "application/json, text/event-stream",
            },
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

    body = response.text
    data_line = next(
        (ln[5:] for ln in body.splitlines() if ln.startswith("data:")), body
    )
    version = json.loads(data_line)["result"]["serverInfo"]["version"]
    assert version
    assert version == importlib.metadata.version("mcp")


def test_no_bearer_prefix_is_rejected() -> None:
    """A raw token without 'Bearer ' prefix is rejected with HTTP 401."""
    core = _make_core()
    settings = _make_settings()
    # A real mcp-scoped key exists, but the header omits the 'Bearer ' prefix,
    # so extract_bearer yields None and the key is never looked up.
    app_db_path, raw_key = _app_db_with_key(scopes="mcp")

    asgi_app = build_mcp_app(core, settings, app_db_path)
    client = TestClient(asgi_app, raise_server_exceptions=False)

    # Send the key directly, without the 'Bearer ' prefix.
    response = client.post(
        "/mcp",
        headers={"Authorization": raw_key},
        json={"jsonrpc": "2.0", "method": "tools/list", "id": 1},
    )

    assert response.status_code == 401


def test_cookie_auth_refreshes_last_seen_at() -> None:
    """A session-cookie MCP request must bump last_seen_at.

    The session starts with a last_seen_at past the ~5-minute throttle window, so
    one authenticated request must move it forward.
    """
    from datetime import datetime, timedelta, timezone

    from appdb.connection import connect
    from appdb.schema import ensure_schema
    from appdb.sessions import get_by_token_hash
    from appdb.users import create as create_user
    from search.auth import SESSION_COOKIE_NAME
    from search.sessions import begin_session, hash_token

    import atexit
    import os
    import tempfile

    # Build a real app.db with a user and a session.
    handle, path = tempfile.mkstemp(prefix="mcp-seen-test-", suffix=".db")
    os.close(handle)
    atexit.register(lambda: os.path.exists(path) and os.remove(path))

    conn = connect(path)
    ensure_schema(conn)
    create_user(conn, username="cookie-user", password_hash="h", role="member")
    issued = begin_session(conn, user_id=1, ttl_seconds=3600)
    # Force last_seen_at to be stale — 10 minutes in the past.
    stale = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    conn.execute(
        "UPDATE sessions SET last_seen_at = ? WHERE token_hash = ?",
        (stale, hash_token(issued.token)),
    )
    conn.commit()
    conn.close()

    core = _make_core()
    settings = _make_settings()
    asgi_app = build_mcp_app(core, settings, path)
    client = TestClient(asgi_app, raise_server_exceptions=False)
    client.cookies.set(SESSION_COOKIE_NAME, issued.token)

    # This request should pass auth and refresh last_seen_at.
    client.post(
        "/mcp",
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

    conn2 = connect(path)
    row = get_by_token_hash(conn2, hash_token(issued.token))
    conn2.close()

    assert row is not None, "Session row vanished"
    assert row.last_seen_at != stale, (
        f"last_seen_at was not refreshed: still {row.last_seen_at!r}"
    )


@pytest.mark.anyio
async def test_semantic_search_core_exception_does_not_leak_path() -> None:
    """semantic_search must not expose filesystem paths in error text.

    A core exception whose message contains a path must reach the client only as a
    generic sanitised message, never as ``str(exc)``.
    """
    from tests.helpers.mcp_client import connect_client

    secret_path = "/var/data/paperless/index.db"

    core = MagicMock()
    core.retrieve.side_effect = RuntimeError(
        f"sqlite3 error opening {secret_path}: no such file"
    )
    settings = _make_settings()

    mcp_app = build_mcp_app(core, settings, _app_db_path())

    async with connect_client(mcp_app._server) as client:
        result = await client.call_tool("semantic_search", {"query": "test"})

    assert result.isError is True
    # The raw filesystem path must never reach the client.
    error_text = " ".join(
        block.text for block in result.content if hasattr(block, "text")
    )
    assert secret_path not in error_text, (
        f"Filesystem path leaked to MCP client: {error_text!r}"
    )
    # A generic sanitised message must be present instead.
    assert "search failed" in error_text.lower() or "error" in error_text.lower()


@pytest.mark.anyio
async def test_deep_search_core_exception_does_not_leak_path() -> None:
    """deep_search must not expose filesystem paths in error text."""
    from tests.helpers.mcp_client import connect_client

    secret_path = "/var/data/paperless/index.db"

    core = MagicMock()
    core.answer.side_effect = RuntimeError(
        f"sqlite3 error opening {secret_path}: no such file"
    )
    settings = _make_settings()

    mcp_app = build_mcp_app(core, settings, _app_db_path())

    async with connect_client(mcp_app._server) as client:
        result = await client.call_tool("deep_search", {"question": "test"})

    assert result.isError is True
    error_text = " ".join(
        block.text for block in result.content if hasattr(block, "text")
    )
    assert secret_path not in error_text, (
        f"Filesystem path leaked to MCP client: {error_text!r}"
    )
    assert "search failed" in error_text.lower() or "error" in error_text.lower()


@pytest.mark.anyio
async def test_deep_search_names_an_ai_account_out_of_credit() -> None:
    """The client learns the account is out of credit, not a bare failure."""
    from search.errors import ProviderOutOfCreditError
    from tests.helpers.mcp_client import connect_client

    core = _make_core()
    core.answer.side_effect = ProviderOutOfCreditError()
    mcp_app = build_mcp_app(core, _make_settings(), _app_db_path())

    async with connect_client(mcp_app._server) as client:
        result = await client.call_tool("deep_search", {"question": "test"})

    assert result.isError is True
    error_text = " ".join(
        block.text for block in result.content if hasattr(block, "text")
    )
    assert "out of credit" in error_text


@pytest.mark.anyio
async def test_semantic_search_rejects_over_length_query() -> None:
    """semantic_search must reject a query exceeding 4000 characters."""
    from tests.helpers.mcp_client import connect_client

    core = _make_core()
    settings = _make_settings()

    mcp_app = build_mcp_app(core, settings, _app_db_path())

    too_long = "x" * 4001

    async with connect_client(mcp_app._server) as client:
        result = await client.call_tool("semantic_search", {"query": too_long})

    assert result.isError is True
    # core.retrieve must NOT have been called — rejection is at the boundary.
    core.retrieve.assert_not_called()
    error_text = " ".join(
        block.text for block in result.content if hasattr(block, "text")
    )
    assert "4000" in error_text or "maximum" in error_text.lower()


@pytest.mark.anyio
async def test_deep_search_rejects_over_length_question() -> None:
    """deep_search must reject a question exceeding 4000 characters."""
    from tests.helpers.mcp_client import connect_client

    core = _make_core()
    settings = _make_settings()

    mcp_app = build_mcp_app(core, settings, _app_db_path())

    too_long = "x" * 4001

    async with connect_client(mcp_app._server) as client:
        result = await client.call_tool("deep_search", {"question": too_long})

    assert result.isError is True
    core.answer.assert_not_called()
    error_text = " ".join(
        block.text for block in result.content if hasattr(block, "text")
    )
    assert "4000" in error_text or "maximum" in error_text.lower()


@pytest.mark.anyio
async def test_semantic_search_rejects_empty_query() -> None:
    """An empty query is rejected at the boundary, never reaching the LLM."""
    from tests.helpers.mcp_client import connect_client

    core = _make_core()
    settings = _make_settings()

    mcp_app = build_mcp_app(core, settings, _app_db_path())

    async with connect_client(mcp_app._server) as client:
        result = await client.call_tool("semantic_search", {"query": ""})

    assert result.isError is True
    core.retrieve.assert_not_called()


@pytest.mark.anyio
async def test_deep_search_rejects_whitespace_only_question() -> None:
    """A whitespace-only question is rejected before any LLM spend."""
    from tests.helpers.mcp_client import connect_client

    core = _make_core()
    settings = _make_settings()

    mcp_app = build_mcp_app(core, settings, _app_db_path())

    async with connect_client(mcp_app._server) as client:
        result = await client.call_tool("deep_search", {"question": "   \t  "})

    assert result.isError is True
    core.answer.assert_not_called()


@pytest.mark.anyio
async def test_deep_search_trims_surrounding_whitespace() -> None:
    """A valid question is trimmed so the pipeline sees one normalised form."""
    from tests.helpers.mcp_client import connect_client

    core = _make_core(answer_result=_answer_result())
    settings = _make_settings()

    mcp_app = build_mcp_app(core, settings, _app_db_path())

    async with connect_client(mcp_app._server) as client:
        await client.call_tool("deep_search", {"question": "  what is owed?  "})

    core.answer.assert_called_once()
    call_args = core.answer.call_args
    passed_query = call_args.kwargs.get("query")
    if passed_query is None and call_args.args:
        passed_query = call_args.args[0]
    assert passed_query == "what is owed?"


@pytest.mark.anyio
async def test_deep_search_answers_within_what_an_mcp_client_waits() -> None:
    from tests.helpers.mcp_client import connect_client

    core = _make_core()
    mcp_app = build_mcp_app(core, _make_settings(), _app_db_path())

    async with connect_client(mcp_app._server) as client:
        result = await client.call_tool(
            "deep_search", {"question": "how much did I spend on fuel"}
        )

    assert result.isError is False
    kwargs = core.answer.call_args.kwargs
    # MCP clients give up at about two minutes, well before the agent's own
    # ceiling; searching and the answering turns must both end within it, and
    # the turn that crosses the search time still has room to answer.
    assert kwargs["max_seconds"] == 70
    assert kwargs["answer_seconds"] >= 45
    assert kwargs["max_seconds"] + kwargs["answer_seconds"] < 120


@pytest.mark.anyio
async def test_a_deep_search_cut_short_does_not_send_the_caller_to_settings() -> None:
    from search.agent import UNFINISHED_NOTE
    from search.core import _LIMIT_REASON
    from tests.helpers.mcp_client import connect_client

    core = _make_core(
        answer_result=dataclasses.replace(
            make_search_result(answer=UNFINISHED_NOTE),
            answer_status="partial",
            status_reason=_LIMIT_REASON,
        )
    )
    mcp_app = build_mcp_app(core, _make_settings(), _app_db_path())

    async with connect_client(mcp_app._server) as client:
        result = await client.call_tool("deep_search", {"question": "fuel"})

    payload = json.loads(result.content[0].text)
    assert payload["answer_status"] == "partial"
    for text in (payload["answer"], payload["status_reason"]):
        assert "limits" in text
        assert "Settings" not in text


@pytest.mark.anyio
@pytest.mark.parametrize("read_limit", [0, 2001])
async def test_deep_search_refuses_a_read_limit_outside_1_to_2000(
    read_limit: int,
) -> None:
    from tests.helpers.mcp_client import connect_client

    core = _make_core()
    mcp_app = build_mcp_app(core, _make_settings(), _app_db_path())

    async with connect_client(mcp_app._server) as client:
        result = await client.call_tool(
            "deep_search", {"question": "fuel", "read_limit": read_limit}
        )

    assert result.isError is True
    core.answer.assert_not_called()


@pytest.mark.anyio
async def test_deep_search_returns_how_to_read_the_rest() -> None:
    from tests.helpers.mcp_client import connect_client

    core = _make_core(
        answer_result=dataclasses.replace(
            _answer_result(),
            continuation=Continuation(read_limit=812, remaining=512, reason="time"),
        )
    )
    mcp_app = build_mcp_app(core, _make_settings(), _app_db_path())

    async with connect_client(mcp_app._server) as client:
        result = await client.call_tool("deep_search", {"question": "fuel"})

    payload = json.loads(result.content[0].text)
    assert payload["continuation"] == {
        "read_limit": 812,
        "remaining": 512,
        "reason": "time",
    }


@pytest.mark.anyio
async def test_deep_search_says_why_it_is_partial_and_how_many_were_noted() -> None:
    from tests.helpers.mcp_client import connect_client

    core = _make_core(
        answer_result=dataclasses.replace(
            _answer_result(),
            answer_status="partial",
            status_reason="no receipt found for the 2026 renewal",
            coverage=Coverage(matched=19, read=6, basis="filters", noted=13),
        )
    )
    mcp_app = build_mcp_app(core, _make_settings(), _app_db_path())

    async with connect_client(mcp_app._server) as client:
        result = await client.call_tool("deep_search", {"question": "car insurance"})

    payload = json.loads(result.content[0].text)
    assert payload["status_reason"] == "no receipt found for the 2026 renewal"
    assert payload["coverage"]["noted"] == 13


@pytest.mark.anyio
async def test_deep_search_answers_with_the_agent_and_keeps_no_conversation() -> None:
    from search.models import PhaseRecord
    from tests.helpers.mcp_client import connect_client

    step = PhaseRecord("semantic_search", 'Searched "x"', {"query": "x"}, None, None, 5)
    core = _make_core(
        answer_result=dataclasses.replace(
            _answer_result(), steps=(step,), conversation_id=None
        )
    )
    mcp_app = build_mcp_app(core, _make_settings(), _app_db_path())

    async with connect_client(mcp_app._server) as client:
        result = await client.call_tool(
            "deep_search", {"question": "What does the invoice cover?"}
        )

    kwargs = core.answer.call_args.kwargs
    assert kwargs.get("owner") is None
    assert kwargs.get("conversation_id") is None
    payload = json.loads(result.content[0].text)
    assert "Acme Ltd" in payload["answer"]
    # The agent's steps, like the trace, are for the web app.
    assert "steps" not in payload


@pytest.mark.anyio
async def test_deep_search_with_a_model_that_cannot_call_tools_says_so() -> None:
    from common.tool_chat import ToolsUnsupported
    from tests.helpers.mcp_client import connect_client

    core = _make_core()
    core.answer.side_effect = ToolsUnsupported("The model tiny cannot use tools.")
    mcp_app = build_mcp_app(core, _make_settings(), _app_db_path())

    async with connect_client(mcp_app._server) as client:
        result = await client.call_tool("deep_search", {"question": "Invoice?"})

    assert result.isError is True
    assert "cannot use tools" in result.content[0].text


@pytest.mark.anyio
async def test_deep_search_passes_on_the_answer_models_plain_words() -> None:
    from search.core import AnswerModelError
    from tests.helpers.mcp_client import connect_client

    core = _make_core()
    core.answer.side_effect = AnswerModelError(
        "The AI model declined to answer.", "refused"
    )
    mcp_app = build_mcp_app(core, _make_settings(), _app_db_path())

    async with connect_client(mcp_app._server) as client:
        result = await client.call_tool("deep_search", {"question": "Invoice?"})

    assert result.isError is True
    assert result.content[0].text.endswith(": The AI model declined to answer.")


def test_the_answering_agent_is_never_given_deep_search() -> None:
    from search import agent
    from search.agent_tools import AGENT_TOOLS

    offered = {spec.name for spec in AGENT_TOOLS} | {agent.FINAL_ANSWER_TOOL.name}

    assert "deep_search" not in offered
