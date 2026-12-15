"""What an MCP call records: a use of the API key and one log line per tool call.

The key-use tests send requests through the auth middleware against a real
migrated app.db; the log tests drive the tools through the in-memory MCP
transport with a stubbed core.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any
from unittest.mock import MagicMock

import pytest
import structlog.testing
from starlette.responses import Response
from starlette.testclient import TestClient

from appdb import api_keys as key_store
from appdb.connection import connect
from appdb.schema import ensure_schema
from appdb.users import create as create_user
from search.api_keys import hash_key
from search.mcp_server import _BearerAuthMiddleware, build_mcp_app
from search.models import FetchedDocument, SearchResult
from search.offload import LazySemaphore
from search.spend_quota import mcp_api_key_id
from store.models import (
    DocumentSummary,
    FilterCatalog,
    FilterFacet,
    KeywordHit,
    KeywordPage,
)
from tests.helpers.factories import (
    make_search_result,
    make_search_settings,
    make_source_document,
)
from tests.helpers.search import mint_api_key

API_KEY_ID = 7

# Planted in every query and every piece of document text: no log line may
# carry it.
PRIVATE = "PRIVATE-MARKER"


@pytest.fixture()
def app_db_path(tmp_path) -> str:
    """A migrated app.db with no users or keys."""
    path = str(tmp_path / "app.db")
    conn = connect(path)
    ensure_schema(conn)
    conn.close()
    return path


def _mint_key(app_db_path: str, *, scopes: str) -> str:
    conn = connect(app_db_path)
    try:
        user = create_user(
            conn, username="mcp-caller", password_hash="h", role="member"
        )
        return mint_api_key(conn, owner_user_id=user.id, scopes=scopes)
    finally:
        conn.close()


def _key_row(app_db_path: str, raw_key: str) -> key_store.ApiKey:
    conn = connect(app_db_path)
    try:
        record = key_store.get_by_hash(conn, hash_key(raw_key))
    finally:
        conn.close()
    assert record is not None
    return record


async def _inner_ok(scope: Any, receive: Any, send: Any) -> None:
    """Stands in for the MCP transport behind the auth middleware."""
    await Response(status_code=204)(scope, receive, send)


def _post_with_key(app_db_path: str, raw_key: str) -> int:
    """POST to the auth middleware with *raw_key*; return the status code."""
    client = TestClient(_BearerAuthMiddleware(_inner_ok, app_db_path))
    response = client.post("/mcp", headers={"Authorization": f"Bearer {raw_key}"})
    return response.status_code


def test_an_mcp_request_records_a_use_of_its_api_key(app_db_path: str) -> None:
    raw_key = _mint_key(app_db_path, scopes="mcp")
    before = _key_row(app_db_path, raw_key)
    assert (before.last_used_at, before.request_count) == (None, 0)

    assert _post_with_key(app_db_path, raw_key) == 204

    after = _key_row(app_db_path, raw_key)
    assert after.last_used_at is not None
    assert after.request_count == 1


def test_a_second_request_inside_the_refresh_interval_is_counted_without_a_new_stamp(
    app_db_path: str,
) -> None:
    """Every call counts; only the last-used stamp is throttled."""
    raw_key = _mint_key(app_db_path, scopes="mcp")

    assert _post_with_key(app_db_path, raw_key) == 204
    first = _key_row(app_db_path, raw_key)
    assert _post_with_key(app_db_path, raw_key) == 204

    second = _key_row(app_db_path, raw_key)
    assert second.request_count == 2
    assert second.last_used_at == first.last_used_at


def test_a_key_without_the_mcp_scope_is_refused_but_its_use_is_recorded(
    app_db_path: str,
) -> None:
    """As on the REST surface, where a key is counted before its scope is checked."""
    raw_key = _mint_key(app_db_path, scopes="api")

    assert _post_with_key(app_db_path, raw_key) == 401

    assert _key_row(app_db_path, raw_key).request_count == 1


def _hold_write_lock(
    app_db_path: str, monkeypatch: pytest.MonkeyPatch
) -> sqlite3.Connection:
    """Lock the database for writing, with a busy timeout a test can wait out."""
    monkeypatch.setattr("appdb.connection._BUSY_TIMEOUT_MS", 50)
    writer = connect(app_db_path)
    writer.execute("BEGIN IMMEDIATE")
    return writer


def test_a_request_goes_on_when_the_use_of_its_key_cannot_be_recorded(
    app_db_path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw_key = _mint_key(app_db_path, scopes="mcp")
    key_id = _key_row(app_db_path, raw_key).id
    writer = _hold_write_lock(app_db_path, monkeypatch)
    try:
        with structlog.testing.capture_logs() as logs:
            status = _post_with_key(app_db_path, raw_key)
    finally:
        writer.rollback()
        writer.close()

    assert status == 204
    assert [
        (entry["log_level"], entry["api_key_id"])
        for entry in logs
        if entry["event"] == "mcp.key_use_not_recorded"
    ] == [("warning", key_id)]
    assert raw_key not in repr(logs)
    assert _key_row(app_db_path, raw_key).request_count == 0


def test_a_key_without_the_mcp_scope_is_refused_when_its_use_cannot_be_recorded(
    app_db_path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw_key = _mint_key(app_db_path, scopes="api")
    writer = _hold_write_lock(app_db_path, monkeypatch)
    try:
        status = _post_with_key(app_db_path, raw_key)
    finally:
        writer.rollback()
        writer.close()

    assert status == 401


def test_a_last_used_time_with_no_offset_does_not_fail_the_request(
    app_db_path: str,
) -> None:
    """A hand-edited row may hold one; it is read as UTC."""
    raw_key = _mint_key(app_db_path, scopes="mcp")
    conn = connect(app_db_path)
    try:
        with conn:
            conn.execute("UPDATE api_keys SET last_used_at = '2000-01-01T00:00:00'")
    finally:
        conn.close()

    assert _post_with_key(app_db_path, raw_key) == 204

    assert _key_row(app_db_path, raw_key).request_count == 1


@pytest.fixture()
def as_api_key():
    """Run the tool call as API key ``API_KEY_ID``, as the auth middleware would."""
    token = mcp_api_key_id.set(API_KEY_ID)
    yield
    mcp_api_key_id.reset(token)


def _summary(doc_id: int) -> DocumentSummary:
    return DocumentSummary(
        id=doc_id,
        title=f"{PRIVATE} title",
        correspondent=PRIVATE,
        document_type=PRIVATE,
        tags=(PRIVATE,),
        created="2024-01-01T00:00:00+00:00",
        page_count=1,
    )


def _fetched(doc_id: int, *, error: str | None = None) -> FetchedDocument:
    content = "" if error else f"{PRIVATE} full text"
    return FetchedDocument(
        document_id=doc_id,
        title=None if error else f"{PRIVATE} title",
        page_count=None if error else 1,
        paperless_url=f"http://paperless.example:8000/documents/{doc_id}/",
        content=content,
        truncated=False,
        total_chars=len(content),
        returned_chars=len(content),
        error=error,
    )


def _make_core() -> MagicMock:
    """A stub core whose every result carries ``PRIVATE`` in its document text."""
    core = MagicMock()
    core.settings = make_search_settings()
    found = make_search_result(
        answer=f"{PRIVATE} answer",
        sources=(
            make_source_document(document_id=3, title=PRIVATE, snippet=PRIVATE),
            make_source_document(document_id=8, title=PRIVATE, snippet=PRIVATE),
        ),
    )
    core.retrieve.return_value = found
    core.answer.return_value = found
    core.keyword_search.return_value = KeywordPage(
        hits=(
            KeywordHit(document=_summary(42), snippet=PRIVATE, rank=-1.2),
            KeywordHit(document=_summary(43), snippet=PRIVATE, rank=-1.1),
        ),
        total=2,
        offset=0,
        limit=20,
    )
    core.list_filters.return_value = FilterCatalog(
        correspondents=(FilterFacet(id=10, name=PRIVATE, count=2),),
        document_types=(FilterFacet(id=20, name=PRIVATE, count=5),),
        tags=(
            FilterFacet(id=101, name=PRIVATE, count=3),
            FilterFacet(id=102, name=PRIVATE, count=7),
        ),
        earliest="2023-01-01T00:00:00+00:00",
        latest="2024-06-15T00:00:00+00:00",
    )
    core.fetch_documents.return_value = [_fetched(1), _fetched(9, error="not found")]
    return core


async def _call(
    core: MagicMock, tool: str, arguments: dict[str, Any]
) -> tuple[Any, list[dict]]:
    """Call *tool* on an app built over *core*; return its result and the logs."""
    from tests.helpers.mcp_client import connect_client

    app = build_mcp_app(
        lambda _app_db_path: core,
        "unused-app-db-path",
        search_semaphore=LazySemaphore(0),
        paperless_factory=lambda _settings: MagicMock(),
    )
    with structlog.testing.capture_logs() as logs:
        async with connect_client(app._server) as client:
            result = await client.call_tool(tool, arguments)
    return result, logs


def _completed(logs: list[dict]) -> list[dict]:
    return [entry for entry in logs if entry["event"] == "mcp.tool_completed"]


def _completed_event(
    tool: str,
    *,
    result_count: int,
    document_ids: list[int],
    api_key_id: int | None = API_KEY_ID,
) -> dict:
    """The whole success line: a field beyond these would fail the comparison."""
    return {
        "event": "mcp.tool_completed",
        "log_level": "info",
        "tool": tool,
        "api_key_id": api_key_id,
        "result_count": result_count,
        "document_ids": document_ids,
    }


@pytest.mark.anyio
async def test_fetch_documents_logs_the_key_and_the_ids_whose_text_it_returned(
    as_api_key: None,
) -> None:
    result, logs = await _call(
        _make_core(), "fetch_documents", {"document_ids": [1, 9]}
    )

    assert result.isError is False
    assert PRIVATE in result.content[0].text
    # Document 9 came back as "not found", so no text of it was returned.
    assert _completed(logs) == [
        _completed_event("fetch_documents", result_count=1, document_ids=[1])
    ]
    assert PRIVATE not in repr(logs)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("semantic_search", {"query": f"{PRIVATE} invoice"}),
        ("deep_search", {"question": f"{PRIVATE} invoice"}),
    ],
)
async def test_a_search_tool_logs_the_documents_it_returned_but_not_the_query(
    as_api_key: None, tool: str, arguments: dict[str, Any]
) -> None:
    result, logs = await _call(_make_core(), tool, arguments)

    assert result.isError is False
    assert _completed(logs) == [
        _completed_event(tool, result_count=2, document_ids=[3, 8])
    ]
    assert PRIVATE not in repr(logs)


def _answer_citing_one_of_three_documents() -> SearchResult:
    """An answer written from documents 3, 8 and 12 that cites only 3."""
    return make_search_result(
        answer=f"{PRIVATE} answer",
        sources=(make_source_document(document_id=3, title=PRIVATE, snippet=PRIVATE),),
        synthesised_document_ids=(3, 8, 12),
    )


@pytest.mark.anyio
async def test_deep_search_logs_every_document_its_answer_was_written_from(
    as_api_key: None,
) -> None:
    """The count stays the number of sources returned; the ids go beyond them."""
    core = _make_core()
    core.answer.return_value = _answer_citing_one_of_three_documents()

    result, logs = await _call(core, "deep_search", {"question": PRIVATE})

    assert result.isError is False
    assert _completed(logs) == [
        _completed_event("deep_search", result_count=1, document_ids=[3, 8, 12])
    ]
    assert PRIVATE not in repr(logs)


@pytest.mark.anyio
async def test_deep_search_returns_only_its_sources_to_the_caller(
    as_api_key: None,
) -> None:
    """The ids of the uncited documents are for the log, not the result."""
    core = _make_core()
    core.answer.return_value = _answer_citing_one_of_three_documents()

    result, _logs = await _call(core, "deep_search", {"question": PRIVATE})

    payload = json.loads(result.content[0].text)
    assert "synthesised_document_ids" not in payload
    assert [source["document_id"] for source in payload["sources"]] == [3]


@pytest.mark.anyio
async def test_keyword_search_logs_the_documents_it_returned_but_not_the_query(
    as_api_key: None,
) -> None:
    result, logs = await _call(_make_core(), "keyword_search", {"query": PRIVATE})

    assert result.isError is False
    assert _completed(logs) == [
        _completed_event("keyword_search", result_count=2, document_ids=[42, 43])
    ]
    assert PRIVATE not in repr(logs)


@pytest.mark.anyio
async def test_list_filters_logs_how_many_filters_it_returned(
    as_api_key: None,
) -> None:
    result, logs = await _call(_make_core(), "list_filters", {})

    assert result.isError is False
    assert _completed(logs) == [
        _completed_event("list_filters", result_count=4, document_ids=[])
    ]
    assert PRIVATE not in repr(logs)


@pytest.mark.anyio
async def test_a_signed_in_caller_is_logged_with_no_key_id() -> None:
    _result, logs = await _call(_make_core(), "list_filters", {})

    assert _completed(logs) == [
        _completed_event(
            "list_filters", result_count=4, document_ids=[], api_key_id=None
        )
    ]


@pytest.mark.anyio
async def test_a_failed_tool_call_logs_its_failure_and_no_success_line(
    as_api_key: None,
) -> None:
    core = _make_core()
    core.retrieve.side_effect = RuntimeError("index unavailable")

    result, logs = await _call(core, "semantic_search", {"query": PRIVATE})

    assert result.isError is True
    assert _completed(logs) == []
    assert [entry["event"] for entry in logs] == ["mcp.semantic_search_error"]
    assert PRIVATE not in repr(logs)
