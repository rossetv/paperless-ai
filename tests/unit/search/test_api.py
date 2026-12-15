"""Unit tests for search.api, the FastAPI search server.

Healthz and the SEARCH_MAX_CONCURRENT cap are covered in :mod:`test_api_healthz`.
"""

from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tests.helpers.factories import (
    make_index_stats,
    make_search_result,
    make_search_settings,
    make_source_document,
)
from search.models import SourcePassage
from store.models import FilterCatalog, FilterFacet
from tests.helpers.search import mint_api_key
from tests.unit.search.conftest import build_test_client


def _settings(
    *, db_path: str = "/nonexistent/index.db", **overrides: object
) -> MagicMock:
    """Build a Settings-like mock for API tests, with a chosen index DB path."""
    return make_search_settings(INDEX_DB_PATH=db_path, **overrides)


def _seed_api_key(settings: MagicMock) -> str:
    """Seed a user and an API key in *settings.APP_DB_PATH*; return the raw key."""
    from appdb.connection import connect
    from appdb.passwords import hash_password
    from appdb.users import create as create_user

    conn = connect(settings.APP_DB_PATH)
    try:
        user = create_user(
            conn,
            username="api-user",
            password_hash=hash_password("pw"),
            role="member",
        )
        return mint_api_key(conn, owner_user_id=user.id, scopes="api")
    finally:
        conn.close()


def _bearer_headers(raw_key: str) -> dict[str, str]:
    """Return an Authorization header carrying *raw_key* as a Bearer token."""
    return {"Authorization": f"Bearer {raw_key}"}


def _seeded_facets() -> object:
    """A FilterCatalog with one counted entry of each kind, for the facets test."""
    return FilterCatalog(
        correspondents=(FilterFacet(id=1, name="ACME", count=4),),
        document_types=(FilterFacet(id=2, name="Invoice", count=3),),
        tags=(FilterFacet(id=3, name="important", count=2),),
        earliest="2020-01-01T00:00:00Z",
        latest="2024-12-31T00:00:00Z",
    )


def test_unauthenticated_search_returns_401() -> None:
    """An unauthenticated POST /api/search must return 401."""
    client = build_test_client(_settings())
    response = client.post("/api/search", json={"query": "test"})
    assert response.status_code == 401


def test_unauthenticated_facets_returns_401() -> None:
    client = build_test_client(_settings())
    assert client.get("/api/facets").status_code == 401


def test_unauthenticated_stats_returns_401() -> None:
    client = build_test_client(_settings())
    assert client.get("/api/stats").status_code == 401


def test_unauthenticated_reconcile_returns_401() -> None:
    client = build_test_client(_settings())
    assert client.post("/api/reconcile").status_code == 401


def test_bearer_token_authorises_search() -> None:
    """A valid DB-backed API key Bearer token must authorise /api/search."""
    settings = _settings()
    client = build_test_client(settings)
    raw_key = _seed_api_key(settings)
    response = client.post(
        "/api/search",
        json={"query": "boiler warranty"},
        headers=_bearer_headers(raw_key),
    )
    assert response.status_code == 200


def test_wrong_bearer_token_returns_401() -> None:
    client = build_test_client(_settings())
    response = client.post(
        "/api/search", json={"query": "test"}, headers=_bearer_headers("wrong")
    )
    assert response.status_code == 401


def test_reconcile_writes_sentinel_and_returns_202(tmp_path: Path) -> None:
    """POST /api/reconcile must touch the sentinel file and return 202."""
    settings = _settings(db_path=str(tmp_path / "index.db"))
    client = build_test_client(settings)
    raw_key = _seed_api_key(settings)

    response = client.post("/api/reconcile", headers=_bearer_headers(raw_key))
    assert response.status_code == 202
    assert (tmp_path / "reconcile.request").exists(), "Sentinel was not created."


def test_reconcile_answers_503_when_the_sentinel_cannot_be_written(
    tmp_path: Path,
) -> None:
    settings = _settings(db_path=str(tmp_path / "missing-dir" / "index.db"))
    client = build_test_client(settings)
    raw_key = _seed_api_key(settings)

    response = client.post("/api/reconcile", headers=_bearer_headers(raw_key))

    assert response.status_code == 503
    assert "not writable" in response.json()["detail"]


def test_reconcile_does_not_write_index_db(tmp_path: Path) -> None:
    """POST /api/reconcile must ONLY write the sentinel; never the index DB."""
    settings = _settings(db_path=str(tmp_path / "index.db"))
    client = build_test_client(settings)
    raw_key = _seed_api_key(settings)
    client.post("/api/reconcile", headers=_bearer_headers(raw_key))

    assert not (tmp_path / "index.db").exists(), (
        "Reconcile must never write the index DB."
    )


def test_search_returns_correctly_mapped_response() -> None:
    """POST /api/search must return a correctly-mapped SearchResponse."""
    core = MagicMock()
    core.answer.return_value = make_search_result(
        answer="The boiler warranty is 5 years.",
        sources=(
            make_source_document(
                document_id=42,
                title="Test Doc",
                correspondent="ACME",
                document_type="Invoice",
                score=0.9,
            ),
        ),
    )
    settings = _settings()
    client = build_test_client(settings, core=core)
    raw_key = _seed_api_key(settings)

    response = client.post(
        "/api/search",
        json={"query": "boiler warranty"},
        headers=_bearer_headers(raw_key),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == "The boiler warranty is 5 years."
    assert len(body["sources"]) == 1
    source = body["sources"][0]
    assert source["document_id"] == 42
    assert source["title"] == "Test Doc"
    assert source["correspondent"] == "ACME"
    assert source["score"] == pytest.approx(0.9)
    assert "plan" in body
    assert "stats" in body
    assert body["stats"]["llm_calls"] == 2
    assert body["stats"]["refined"] is False


def test_search_with_filters_passes_filters_to_core() -> None:
    """Filters in the search request must be forwarded to SearchCore."""
    core = MagicMock()
    core.answer.return_value = make_search_result()
    settings = _settings()
    client = build_test_client(settings, core=core)
    raw_key = _seed_api_key(settings)

    client.post(
        "/api/search",
        json={
            "query": "invoice",
            "filters": {
                "correspondent_id": 5,
                "document_type_id": 2,
                "tag_ids": [10, 20],
            },
        },
        headers=_bearer_headers(raw_key),
    )

    call_args = core.answer.call_args
    assert call_args is not None
    ui_filters = call_args.kwargs.get("ui_filters") or call_args.args[1]
    assert ui_filters is not None
    assert ui_filters.correspondent_id == 5
    assert ui_filters.document_type_id == 2
    assert 10 in ui_filters.tag_ids


def test_facets_returns_correctly_mapped_response() -> None:
    """GET /api/facets must return a correctly-mapped FacetsResponse."""
    store_reader = MagicMock()
    store_reader.list_filters_with_counts.return_value = _seeded_facets()
    store_reader.quick_check.return_value = True
    settings = _settings()
    client = build_test_client(settings, store_reader=store_reader)
    raw_key = _seed_api_key(settings)

    response = client.get("/api/facets", headers=_bearer_headers(raw_key))
    assert response.status_code == 200
    body = response.json()
    assert len(body["correspondents"]) == 1
    assert body["correspondents"][0]["name"] == "ACME"
    assert body["correspondents"][0]["count"] == 4
    assert len(body["document_types"]) == 1
    assert body["document_types"][0]["name"] == "Invoice"
    assert len(body["tags"]) == 1
    assert body["tags"][0]["name"] == "important"
    assert body["earliest"] == "2020-01-01T00:00:00Z"
    assert body["latest"] == "2024-12-31T00:00:00Z"


def test_stats_returns_correctly_mapped_response() -> None:
    """GET /api/stats must return a correctly-mapped StatsResponse."""
    store_reader = MagicMock()
    store_reader.get_stats.return_value = make_index_stats(
        document_count=100,
        chunk_count=450,
        last_reconcile_at="2024-06-01T12:00:00Z",
        embedding_model="text-embedding-3-small",
    )
    store_reader.quick_check.return_value = True
    settings = _settings()
    client = build_test_client(settings, store_reader=store_reader)
    raw_key = _seed_api_key(settings)

    response = client.get("/api/stats", headers=_bearer_headers(raw_key))
    assert response.status_code == 200
    body = response.json()
    assert body["document_count"] == 100
    assert body["chunk_count"] == 450
    assert body["last_reconcile_at"] == "2024-06-01T12:00:00Z"
    assert body["embedding_model"] == "text-embedding-3-small"


def test_index_db_is_not_served_over_http(tmp_path: Path) -> None:
    """The index DB must never be served via the SPA static mount.

    ``/index.db`` does not resolve inside ``web/dist``, so the catch-all returns the
    SPA shell instead.
    """
    db_path = tmp_path / "index.db"
    db_path.write_text("sensitive data")
    # No auth: the SPA mount is unauthenticated; the invariant is path containment.
    settings = _settings(db_path=str(db_path))
    client = build_test_client(settings)

    response = client.get("/index.db")
    assert "sensitive data" not in response.text


def test_path_traversal_on_static_mount_is_rejected(tmp_path: Path) -> None:
    """Path traversal on the SPA mount must not escape the frontend directory.

    A percent-encoded ``..`` survives client-side URL normalisation and reaches the
    catch-all as a literal traversal segment.
    """
    probe = tmp_path / "traversal_probe.txt"
    probe.write_text("out-of-tree-secret")
    client = build_test_client(_settings())

    response = client.get("/%2e%2e/%2e%2e/%2e%2e/etc/passwd")
    assert "out-of-tree-secret" not in response.text
    assert "root:" not in response.text


def test_main_runs_the_shared_process_bootstrap() -> None:
    """main() delegates startup to common.bootstrap.bootstrap_process().

    Inlining that sequence risks dropping a step such as llm_limiter.init(), which
    makes every /api/search query fail with a 500.
    """
    from search.api import main

    valid_settings = MagicMock()
    valid_settings.SEARCH_TLS_CERT_FILE = None
    valid_settings.SEARCH_TLS_KEY_FILE = None

    with (
        patch(
            "common.bootstrap.bootstrap_process", return_value=valid_settings
        ) as mock_bootstrap,
        patch("search.api.create_app"),
        patch("search.api.uvicorn.run"),
    ):
        main()

    mock_bootstrap.assert_called_once()


def test_search_returns_422_when_query_exceeds_max_length() -> None:
    """POST /api/search returns 422 when query exceeds the 4000-character limit.

    The body schema rejects it before the auth dependency runs, so no key is needed.
    """
    settings = _settings()
    client = build_test_client(settings)
    raw_key = _seed_api_key(settings)

    too_long_query = "x" * 4001
    response = client.post(
        "/api/search", json={"query": too_long_query}, headers=_bearer_headers(raw_key)
    )
    assert response.status_code == 422


def test_search_heartbeat_connects_to_settings_app_db_path(tmp_path: Path) -> None:
    """``_start_search_heartbeat`` opens ``settings.APP_DB_PATH``, not the env default.

    Reading ``os.environ["APP_DB_PATH"]`` would write the heartbeat to the wrong
    file wherever app.db lives elsewhere, and the Index dashboard would report the
    server as stopped.
    """
    from search.api import _start_search_heartbeat

    app_db_path = str(tmp_path / "elsewhere" / "app.db")
    (tmp_path / "elsewhere").mkdir()
    settings = _settings(APP_DB_PATH=app_db_path)

    opened_paths: list[str] = []

    def _record_connect(path: str) -> MagicMock:
        opened_paths.append(path)
        return MagicMock()

    # Point the env default at a wrong path so reading the environment is caught.
    with (
        patch("search.api.connect_app_db", side_effect=_record_connect),
        patch("search.api.ensure_app_db_schema"),
        # No-op the ticker so the daemon thread returns immediately after the
        # connect under test, rather than looping until stopped.
        patch("search.api.run_heartbeat_ticker"),
        patch.dict("os.environ", {"APP_DB_PATH": "/data/wrong.db"}),
    ):
        stop_heartbeat = _start_search_heartbeat(settings)
        # The returned stop callable joins only this call's thread, never the
        # same-named threads other tests started.
        stop_heartbeat()

    assert opened_paths == [app_db_path]
    assert "/data/wrong.db" not in opened_paths


def test_search_heartbeat_stop_terminates_the_thread(tmp_path: Path) -> None:
    """The stop callable returned by ``_start_search_heartbeat`` ends the thread.

    Drives the real ticker so a leaked "search-heartbeat" thread per app instance
    would fail the test.
    """
    from search.api import _start_search_heartbeat

    settings = _settings(APP_DB_PATH=str(tmp_path / "app.db"))
    threads_before = set(threading.enumerate())
    with (
        patch("search.api.connect_app_db", return_value=MagicMock()),
        patch("search.api.ensure_app_db_schema"),
    ):
        stop_heartbeat = _start_search_heartbeat(settings)
        stop_heartbeat()

    leaked = {
        thread
        for thread in set(threading.enumerate()) - threads_before
        if thread.name == "search-heartbeat" and thread.is_alive()
    }
    assert leaked == set()


@pytest.mark.parametrize(
    ("upstream_status", "expected"),
    [
        (401, "rejected the server's API token"),
        (403, "denied the server's API token permission"),
    ],
)
def test_paperless_rejecting_the_server_token_is_a_502_not_a_login_prompt(
    upstream_status: int,
    expected: str,
) -> None:
    """The browser must not read the server's own rejected token as "log in"."""
    import httpx
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from search.api import register_paperless_exception_handlers

    app = FastAPI()
    register_paperless_exception_handlers(app)

    @app.get("/boom")
    def boom() -> None:
        request = httpx.Request("GET", "http://paperless/api/x")
        raise httpx.HTTPStatusError(
            "rejected",
            request=request,
            response=httpx.Response(upstream_status, request=request),
        )

    response = TestClient(app).get("/boom")
    assert response.status_code == 502
    assert expected in response.json()["detail"]


@pytest.mark.parametrize(
    ("upstream_status", "event"),
    [(401, "paperless.token_rejected"), (403, "paperless.permission_denied")],
)
def test_paperless_401_and_403_are_logged_as_different_events(
    upstream_status: int,
    event: str,
) -> None:
    import httpx
    import structlog.testing
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from search.api import register_paperless_exception_handlers

    app = FastAPI()
    register_paperless_exception_handlers(app)

    @app.get("/boom")
    def boom() -> None:
        request = httpx.Request("GET", "http://paperless/api/x")
        raise httpx.HTTPStatusError(
            "rejected",
            request=request,
            response=httpx.Response(upstream_status, request=request),
        )

    with structlog.testing.capture_logs() as logs:
        TestClient(app).get("/boom")

    assert [e["event"] for e in logs] == [event]


def test_search_heartbeat_says_it_is_waiting_while_unconfigured() -> None:
    """An unconfigured server answers 503, so its status must not claim to serve."""
    from search.api import _search_heartbeat_detail

    with patch(
        "search.api.current_settings_or_placeholder",
        return_value=(MagicMock(), ["PAPERLESS_TOKEN"]),
    ):
        assert "waiting for configuration" in _search_heartbeat_detail("x.db")
    with patch(
        "search.api.current_settings_or_placeholder",
        return_value=(MagicMock(), []),
    ):
        assert _search_heartbeat_detail("x.db") == "serving search requests"


def test_search_forwards_history_as_pairs_to_core() -> None:
    core = MagicMock()
    core.answer.return_value = make_search_result()
    settings = _settings()
    client = build_test_client(settings, core=core)
    raw_key = _seed_api_key(settings)

    response = client.post(
        "/api/search",
        json={
            "query": "and the second?",
            "history": [{"question": "first?", "answer": "one"}],
        },
        headers=_bearer_headers(raw_key),
    )

    assert response.status_code == 200
    assert core.answer.call_args.kwargs["history"] == (("first?", "one"),)


def test_search_response_carries_status_query_and_passages() -> None:
    core = MagicMock()
    source = replace(make_source_document(), passages=(SourcePassage("a quote", 2),))
    core.answer.return_value = replace(
        make_search_result(sources=(source,)), answer_status="partial"
    )
    settings = _settings()
    client = build_test_client(settings, core=core)
    raw_key = _seed_api_key(settings)

    body = client.post(
        "/api/search", json={"query": "q"}, headers=_bearer_headers(raw_key)
    ).json()

    assert body["answer_status"] == "partial"
    assert "standalone_query" in body
    assert body["sources"][0]["passages"] == [{"text": "a quote", "page_hint": 2}]


@pytest.mark.parametrize("path", ["/api/search", "/api/search/stream"])
def test_search_with_reversed_dates_is_422_and_never_reaches_core(path: str) -> None:
    core = MagicMock()
    settings = _settings()
    client = build_test_client(settings, core=core)
    raw_key = _seed_api_key(settings)

    response = client.post(
        path,
        json={
            "query": "q",
            "filters": {"date_from": "2024-05-02", "date_to": "2024-05-01"},
        },
        headers=_bearer_headers(raw_key),
    )

    assert response.status_code == 422
    assert response.json() == {"detail": "date_from must not be after date_to"}
    core.answer.assert_not_called()


def test_other_validation_errors_keep_the_list_detail() -> None:
    settings = _settings()
    client = build_test_client(settings, core=MagicMock())
    raw_key = _seed_api_key(settings)

    response = client.post(
        "/api/search", json={"query": "  "}, headers=_bearer_headers(raw_key)
    )

    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)
