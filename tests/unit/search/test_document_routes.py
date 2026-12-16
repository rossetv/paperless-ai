"""Tests for search.document_routes: the PDF proxy and the document routes.

Runs through a tiny FastAPI app with the AppState wired and a stubbed
PaperlessClient, so routing, auth gates, streaming and error mapping are real.
"""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from appdb.connection import connect
from appdb.schema import ensure_schema
from appdb.users import create as create_user
from common.paperless import DocumentStream
from search.api import register_paperless_exception_handlers
from search.appstate import AppState, attach_app_state
from search.auth import SESSION_COOKIE_NAME
from search.document_routes import build_document_router
from search.sessions import begin_session
from search.setup import SetupState
from store import SchemaNotReadyError
from store.models import DocumentSummary

_PDF_BYTES = b"%PDF-1.7\nstreamed document body\n%%EOF"


def _make_404_status_error() -> httpx.HTTPStatusError:
    """Build an httpx.HTTPStatusError carrying a 404 response."""
    request = httpx.Request("GET", "https://paperless.example/x")
    response = httpx.Response(404, request=request)
    return httpx.HTTPStatusError("not found", request=request, response=response)


def _build_app(
    app_db_path: str,
    paperless_client,
    store_reader=None,
    settings=None,
) -> FastAPI:
    """A FastAPI app mounting the document router with a stubbed client.

    *paperless_factory* returns the supplied stub, so no real Paperless call is
    made. *settings* defaults to a fresh MagicMock; pass one to configure tag ids
    on the object the router sees. The production Paperless exception handlers are
    registered so error-mapping tests see the real behaviour.
    """
    app = FastAPI()
    register_paperless_exception_handlers(app)
    attach_app_state(
        app.state,
        AppState(
            app_db_path=app_db_path,
            setup_state=SetupState(),
        ),
    )
    if settings is None:
        settings = MagicMock()
    app.include_router(
        build_document_router(
            lambda: settings,
            paperless_factory=lambda _s: paperless_client,
            store_reader=store_reader if store_reader is not None else MagicMock(),
        )
    )
    return app


@pytest.fixture()
def app_db_path(tmp_path) -> str:
    """Path to a migrated, empty app.db under tmp_path."""
    path = str(tmp_path / "app.db")
    c = connect(path)
    ensure_schema(c)
    c.close()
    return path


@pytest.fixture()
def conn(app_db_path):
    """An open connection to the migrated app.db for seeding test data."""
    c = connect(app_db_path)
    yield c
    c.close()


def _client(
    app_db_path: str, paperless_client, store_reader=None, settings=None
) -> TestClient:
    return TestClient(
        _build_app(
            app_db_path, paperless_client, store_reader=store_reader, settings=settings
        ),
        raise_server_exceptions=False,
        base_url="https://testserver",
    )


def _login(conn, *, role: str = "readonly", username: str = "u") -> str:
    """Create a user of *role* and return a live session token."""
    user = create_user(conn, username=username, password_hash="h", role=role)
    return begin_session(conn, user_id=user.id, ttl_seconds=3600).token


def _stream(content_type, body, status=200, headers=None) -> DocumentStream:
    return DocumentStream(content_type, body, status, headers or {})


def test_pdf_proxy_keeps_an_allowlisted_type_and_passes_length_and_cache(
    app_db_path, conn
) -> None:
    """An image original stays an image; length is passed; the cache is private."""
    paperless = MagicMock()
    paperless.download_stream.return_value = _stream(
        "image/png; x=1", iter([b"png"]), headers={"Content-Length": "3"}
    )
    client = _client(app_db_path, paperless)
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))
    response = client.get("/api/documents/100/pdf")
    assert response.headers["content-type"].startswith("image/png")
    assert response.headers["content-disposition"] == "inline"
    assert response.headers["content-length"] == "3"
    assert response.headers["cache-control"].startswith("private")


def test_pdf_proxy_passes_a_range_through_and_answers_206(app_db_path, conn) -> None:
    """The Range header reaches Paperless and its 206 and Content-Range come back."""
    paperless = MagicMock()
    paperless.download_stream.return_value = _stream(
        "application/pdf",
        iter([b"%PDF"]),
        status=206,
        headers={"Content-Range": "bytes 0-3/40", "Content-Length": "4"},
    )
    client = _client(app_db_path, paperless)
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))
    response = client.get("/api/documents/100/pdf", headers={"Range": "bytes=0-3"})
    assert response.status_code == 206
    assert response.headers["content-range"] == "bytes 0-3/40"
    assert response.content == b"%PDF"
    paperless.download_stream.assert_called_once_with(100, "bytes=0-3")


def test_pdf_proxy_answers_416_with_the_real_size(app_db_path, conn) -> None:
    """An unsatisfiable range is a 416 carrying Content-Range, not a 502."""
    request = httpx.Request("GET", "https://paperless.example/x")
    upstream = httpx.Response(
        416, headers={"Content-Range": "bytes */40"}, request=request
    )
    paperless = MagicMock()
    paperless.download_stream.side_effect = httpx.HTTPStatusError(
        "range", request=request, response=upstream
    )
    client = _client(app_db_path, paperless)
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))
    response = client.get("/api/documents/100/pdf", headers={"Range": "bytes=99-"})
    assert response.status_code == 416
    assert response.headers["content-range"] == "bytes */40"


def test_pdf_proxy_streams_the_document(app_db_path, conn) -> None:
    """A signed-in user gets the document body streamed back, 200."""

    def _chunks() -> Iterator[bytes]:
        yield _PDF_BYTES[:10]
        yield _PDF_BYTES[10:]

    paperless = MagicMock()
    paperless.download_stream.return_value = _stream("application/pdf", _chunks())
    client = _client(app_db_path, paperless)
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))
    response = client.get("/api/documents/100/pdf")
    assert response.status_code == 200
    assert response.content == _PDF_BYTES


def test_pdf_proxy_serves_an_unsafe_content_type_as_an_attachment(
    app_db_path, conn
) -> None:
    """A script-capable type is never forwarded; it becomes an opaque download.

    A malicious .html/.svg in the library reports text/html / image/svg+xml;
    forwarding that into the same-origin viewer iframe would execute script
    in the app origin. The proxy pins application/pdf with nosniff so the
    browser cannot be tricked into rendering active content.
    """
    paperless = MagicMock()
    # Paperless reports a script-executing content type for a hostile file.
    paperless.download_stream.return_value = _stream(
        "text/html", iter([b"<script>steal()</script>"])
    )
    client = _client(app_db_path, paperless)
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))
    response = client.get("/api/documents/100/pdf")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/octet-stream")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"] == "attachment"


def test_pdf_proxy_allows_same_origin_framing(app_db_path, conn) -> None:
    """The PDF stream permits same-origin framing — and only same-origin.

    The SPA embeds this stream in a same-origin <iframe>. The global security
    middleware otherwise stamps X-Frame-Options: DENY / CSP frame-ancestors
    'none' on every response, which makes the browser refuse to frame the PDF.
    This route overrides both framing controls to 'self' so the viewer renders,
    without exposing the stream to cross-origin framing.
    """
    paperless = MagicMock()
    paperless.download_stream.return_value = _stream(
        "application/pdf", iter([_PDF_BYTES])
    )
    client = _client(app_db_path, paperless)
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))
    response = client.get("/api/documents/100/pdf")
    assert response.status_code == 200
    assert response.headers["x-frame-options"] == "SAMEORIGIN"
    assert response.headers["content-security-policy"] == "frame-ancestors 'self'"


def test_pdf_proxy_closes_the_client_on_success(app_db_path, conn) -> None:
    """The per-request Paperless client is closed once the body is drained.

    The client owns an httpx connection pool; without a deterministic close
    every PDF request leaks a socket until the server hits EMFILE.
    """
    paperless = MagicMock()
    paperless.download_stream.return_value = _stream(
        "application/pdf", iter([_PDF_BYTES])
    )
    client = _client(app_db_path, paperless)
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))
    response = client.get("/api/documents/100/pdf")
    assert response.status_code == 200
    paperless.close.assert_called_once()


def test_pdf_proxy_closes_the_client_on_an_upstream_error(app_db_path, conn) -> None:
    """The client is closed even when download_stream raises before a body."""
    paperless = MagicMock()
    paperless.download_stream.side_effect = httpx.ConnectError("refused")
    client = _client(app_db_path, paperless)
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))
    response = client.get("/api/documents/100/pdf")
    assert response.status_code == 502
    paperless.close.assert_called_once()


def test_pdf_proxy_404_for_an_unknown_document(app_db_path, conn) -> None:
    """An unknown id — Paperless 404 — maps to a 404 from the proxy."""
    paperless = MagicMock()
    paperless.download_stream.side_effect = _make_404_status_error()
    client = _client(app_db_path, paperless)
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))
    response = client.get("/api/documents/999/pdf")
    assert response.status_code == 404


@pytest.mark.parametrize(
    ("upstream_status", "detail", "event"),
    [
        (401, "rejected the server's API token", "paperless.token_rejected"),
        (
            403,
            "denied the server's API token permission",
            "paperless.permission_denied",
        ),
    ],
)
@pytest.mark.parametrize(
    ("suffix", "method"), [("pdf", "download_stream"), ("thumb", "thumb_stream")]
)
def test_proxy_names_a_rejected_or_unpermitted_server_token(
    app_db_path, conn, suffix, method, upstream_status, detail, event
) -> None:
    """A Paperless 401/403 says the server's token was refused, as the other
    proxied routes do, instead of a generic store outage."""
    import structlog.testing

    request = httpx.Request("GET", "https://paperless.example/x")
    paperless = MagicMock()
    getattr(paperless, method).side_effect = httpx.HTTPStatusError(
        "refused",
        request=request,
        response=httpx.Response(upstream_status, request=request),
    )
    client = _client(app_db_path, paperless)
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))

    with structlog.testing.capture_logs() as logs:
        response = client.get(f"/api/documents/100/{suffix}")

    assert response.status_code == 502
    assert detail in response.json()["detail"]
    assert event in [e["event"] for e in logs]
    paperless.close.assert_called_once()


@pytest.mark.parametrize(
    ("suffix", "method", "event"),
    [
        ("pdf", "download_stream", "api.document_pdf_unreachable"),
        ("thumb", "thumb_stream", "api.document_thumb_unreachable"),
    ],
)
def test_unreachable_paperless_error_text_is_not_logged(
    app_db_path, conn, suffix, method, event
) -> None:
    """The transport error's message (it may hold a URL) never reaches the log."""
    import structlog.testing

    paperless = MagicMock()
    getattr(paperless, method).side_effect = httpx.ConnectError("SENTINEL-host-detail")
    client = _client(app_db_path, paperless)
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))
    with structlog.testing.capture_logs() as logs:
        response = client.get(f"/api/documents/100/{suffix}")
    assert response.status_code == 502
    entry = next(e for e in logs if e["event"] == event)
    assert entry["log_level"] == "warning"
    assert entry["error"] == "ConnectError"
    assert "SENTINEL" not in str(logs)


def test_pdf_proxy_502_when_paperless_is_unreachable(app_db_path, conn) -> None:
    """A Paperless network error maps to a 502 Bad Gateway."""
    paperless = MagicMock()
    paperless.download_stream.side_effect = httpx.ConnectError("connection refused")
    client = _client(app_db_path, paperless)
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))
    response = client.get("/api/documents/100/pdf")
    assert response.status_code == 502


def test_pdf_proxy_502_on_a_paperless_server_error(app_db_path, conn) -> None:
    """A Paperless 5xx maps to a 502 (it is not the client's fault)."""
    request = httpx.Request("GET", "https://paperless.example/x")
    response500 = httpx.Response(500, request=request)
    paperless = MagicMock()
    paperless.download_stream.side_effect = httpx.HTTPStatusError(
        "server error", request=request, response=response500
    )
    client = _client(app_db_path, paperless)
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))
    response = client.get("/api/documents/100/pdf")
    assert response.status_code == 502


def test_pdf_proxy_401_when_unauthenticated(app_db_path) -> None:
    """An unauthenticated request is rejected before any Paperless call."""
    paperless = MagicMock()
    client = _client(app_db_path, paperless)
    response = client.get("/api/documents/100/pdf")
    assert response.status_code == 401
    paperless.download_stream.assert_not_called()


class TestRecentSearchesRoute:
    """GET /api/recent-searches returns the current user's search history."""

    @staticmethod
    def _build_app_no_paperless(app_db_path: str) -> FastAPI:
        """A FastAPI app with the document router; Paperless is never called."""
        app = FastAPI()
        register_paperless_exception_handlers(app)
        attach_app_state(
            app.state,
            AppState(
                app_db_path=app_db_path,
                setup_state=SetupState(),
            ),
        )
        settings = MagicMock()
        app.include_router(
            build_document_router(
                lambda: settings,
                paperless_factory=lambda _s: MagicMock(),
                store_reader=MagicMock(),
            )
        )
        return app

    def _client_no_paperless(self, app_db_path: str) -> TestClient:
        return TestClient(
            self._build_app_no_paperless(app_db_path),
            raise_server_exceptions=False,
            base_url="https://testserver",
        )

    def test_recent_searches_returns_the_users_history(self, app_db_path, conn) -> None:
        """A signed-in user's recorded searches come back newest-first."""
        from appdb.recent_searches import record

        user = create_user(conn, username="alice", password_hash="h", role="readonly")
        record(conn, user_id=user.id, query="first query")
        record(conn, user_id=user.id, query="second query")
        token = begin_session(conn, user_id=user.id, ttl_seconds=3600).token

        client = self._client_no_paperless(app_db_path)
        client.cookies.set(SESSION_COOKIE_NAME, token)
        response = client.get("/api/recent-searches")
        assert response.status_code == 200
        queries = [s["query"] for s in response.json()["searches"]]
        assert queries == ["second query", "first query"]

    def test_recent_searches_empty_for_a_user_with_no_history(
        self, app_db_path, conn
    ) -> None:
        """A user who has never searched gets an empty list, 200."""
        user = create_user(conn, username="bob", password_hash="h", role="readonly")
        token = begin_session(conn, user_id=user.id, ttl_seconds=3600).token
        client = self._client_no_paperless(app_db_path)
        client.cookies.set(SESSION_COOKIE_NAME, token)
        response = client.get("/api/recent-searches")
        assert response.status_code == 200
        assert response.json() == {"searches": []}

    def test_recent_searches_isolates_users(self, app_db_path, conn) -> None:
        """One user never sees another user's recent searches."""
        from appdb.recent_searches import record

        alice = create_user(conn, username="alice", password_hash="h", role="readonly")
        bob = create_user(conn, username="bob", password_hash="h", role="readonly")
        record(conn, user_id=alice.id, query="alice secret")
        record(conn, user_id=bob.id, query="bob query")
        token = begin_session(conn, user_id=bob.id, ttl_seconds=3600).token

        client = self._client_no_paperless(app_db_path)
        client.cookies.set(SESSION_COOKIE_NAME, token)
        response = client.get("/api/recent-searches")
        queries = [s["query"] for s in response.json()["searches"]]
        assert queries == ["bob query"]
        assert "alice secret" not in queries

    def test_recent_searches_401_when_unauthenticated(self, app_db_path) -> None:
        """An unauthenticated request is rejected 401."""
        client = self._client_no_paperless(app_db_path)
        assert client.get("/api/recent-searches").status_code == 401


_DOCUMENT_SUMMARY = DocumentSummary(
    id=42,
    title="Test Invoice",
    correspondent="ACME Ltd",
    document_type="Invoice",
    tags=("tax", "2024"),
    created="2024-01-15T00:00:00Z",
    page_count=3,
)


def _build_app_with_paperless_url(
    app_db_path: str,
    paperless_client,
    paperless_url: str,
    store_reader=None,
    paperless_public_url: str | None = None,
) -> FastAPI:
    """A FastAPI app mounting the document router with a configured PAPERLESS_URL.

    ``paperless_public_url`` sets the browser-facing ``PAPERLESS_PUBLIC_URL`` the
    document deep-links are built from; it defaults to ``paperless_url`` to
    mirror the production fallback when no distinct public URL is configured.
    """
    app = FastAPI()
    register_paperless_exception_handlers(app)
    attach_app_state(
        app.state,
        AppState(
            app_db_path=app_db_path,
            setup_state=SetupState(),
        ),
    )
    settings = MagicMock()
    settings.PAPERLESS_URL = paperless_url
    settings.PAPERLESS_PUBLIC_URL = (
        paperless_public_url if paperless_public_url is not None else paperless_url
    )
    app.include_router(
        build_document_router(
            lambda: settings,
            paperless_factory=lambda _s: paperless_client,
            store_reader=store_reader if store_reader is not None else MagicMock(),
        )
    )
    return app


def test_get_document_returns_summary(app_db_path, conn) -> None:
    """GET /api/documents/{id} returns the wire DocumentSummaryResponse for the id."""
    store_reader = MagicMock()
    store_reader.get_document_summary.return_value = _DOCUMENT_SUMMARY
    app = _build_app_with_paperless_url(
        app_db_path, MagicMock(), "https://paperless.example", store_reader=store_reader
    )
    client = TestClient(
        app, raise_server_exceptions=False, base_url="https://testserver"
    )
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))

    response = client.get("/api/documents/42")

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == 42
    assert body["title"] == "Test Invoice"
    assert body["correspondent"] == "ACME Ltd"
    assert body["document_type"] == "Invoice"
    assert body["created"] == "2024-01-15T00:00:00Z"
    assert body["tags"] == ["tax", "2024"]
    assert body["page_count"] == 3
    store_reader.get_document_summary.assert_called_once_with(42)


def test_get_document_includes_paperless_url(app_db_path, conn) -> None:
    """GET /api/documents/{id} includes the paperless_url for the document."""
    store_reader = MagicMock()
    store_reader.get_document_summary.return_value = _DOCUMENT_SUMMARY
    app = _build_app_with_paperless_url(
        app_db_path, MagicMock(), "https://paperless.example", store_reader=store_reader
    )
    client = TestClient(
        app, raise_server_exceptions=False, base_url="https://testserver"
    )
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))

    response = client.get("/api/documents/42")

    assert response.status_code == 200
    paperless_url = response.json()["paperless_url"]
    assert paperless_url  # non-empty
    assert paperless_url.endswith("/documents/42/")


def test_get_document_deeplink_uses_public_url(app_db_path, conn) -> None:
    """The deep-link is built from PAPERLESS_PUBLIC_URL, not the internal URL.

    The container-internal PAPERLESS_URL (e.g. http://paperless:8000) is
    unreachable from a browser.
    """
    store_reader = MagicMock()
    store_reader.get_document_summary.return_value = _DOCUMENT_SUMMARY
    app = _build_app_with_paperless_url(
        app_db_path,
        MagicMock(),
        "http://paperless:8000",
        store_reader=store_reader,
        paperless_public_url="https://docs.example.com",
    )
    client = TestClient(
        app, raise_server_exceptions=False, base_url="https://testserver"
    )
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))

    response = client.get("/api/documents/42")

    assert response.status_code == 200
    assert response.json()["paperless_url"] == "https://docs.example.com/documents/42/"


def test_get_document_404_for_missing_id(app_db_path, conn) -> None:
    """Stub get_document_summary returning None yields a 404."""
    store_reader = MagicMock()
    store_reader.get_document_summary.return_value = None
    client = _client(app_db_path, MagicMock(), store_reader=store_reader)
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))

    response = client.get("/api/documents/999")

    assert response.status_code == 404
    assert response.json()["detail"] == "document not found"


def test_get_document_503_while_the_index_is_not_ready(app_db_path, conn) -> None:
    store_reader = MagicMock()
    store_reader.get_document_summary.side_effect = SchemaNotReadyError("no schema")
    client = _client(app_db_path, MagicMock(), store_reader=store_reader)
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))

    response = client.get("/api/documents/42")

    assert response.status_code == 503
    assert response.json()["detail"] == "The search index is not ready"


@pytest.mark.parametrize(
    ("method", "suffix"),
    [("GET", ""), ("PATCH", ""), ("DELETE", ""), ("POST", "/reclassify")],
)
def test_a_document_id_outside_the_index_id_range_is_rejected(
    app_db_path, conn, method: str, suffix: str
) -> None:
    store_reader = MagicMock()
    client = _client(app_db_path, MagicMock(), store_reader=store_reader)
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn, role="admin"))

    for bad_id in (2**63, -(2**63) - 1):
        response = client.request(method, f"/api/documents/{bad_id}{suffix}", json={})
        assert response.status_code == 422
    store_reader.get_document_summary.assert_not_called()


def test_a_negative_document_id_in_range_is_still_a_404(app_db_path, conn) -> None:
    store_reader = MagicMock()
    store_reader.get_document_summary.return_value = None
    client = _client(app_db_path, MagicMock(), store_reader=store_reader)
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))

    response = client.get("/api/documents/-5")

    assert response.status_code == 404


def test_get_document_requires_auth(app_db_path) -> None:
    """An unauthenticated request to GET /api/documents/{id} is rejected 401."""
    store_reader = MagicMock()
    client = _client(app_db_path, MagicMock(), store_reader=store_reader)

    response = client.get("/api/documents/42")

    assert response.status_code == 401
    store_reader.get_document_summary.assert_not_called()


# PATCH /api/documents/{id}


def _min_summary(doc_id: int) -> DocumentSummary:
    """A minimal :class:`DocumentSummary` factory for PATCH tests."""
    return DocumentSummary(
        id=doc_id,
        title=None,
        correspondent=None,
        document_type=None,
        tags=(),
        created=None,
        page_count=None,
    )


class PaperlessStub:
    """A minimal Paperless stub recording metadata updates and taxonomy calls.

    Also supports ``get_document`` (pipeline tag-swap tests) and
    ``delete_document`` (delete-document tests).
    """

    def __init__(self) -> None:
        self._update_calls: list[tuple[int, dict]] = []
        self._list_returns: dict[str, list] = {}
        self._create_returns: dict[str, dict] = {}
        self._create_calls: list[tuple[str, str]] = []
        self._get_document_return: dict[str, object] | None = None
        self._delete_calls: list[int] = []
        self._modify_tags_calls: list[tuple[int, list[int], list[int]]] = []
        # Needed by the router; handlers call close() in a finally.
        self.close = MagicMock()
        # When set, the corresponding method raises instead of returning a value.
        self.raise_on_get_document: Exception | None = None
        self.raise_on_update: Exception | None = None

    def update_document_metadata(self, doc_id: int, **kwargs) -> None:
        """Record the call, or raise if ``raise_on_update`` is set."""
        if self.raise_on_update is not None:
            raise self.raise_on_update
        self._update_calls.append((doc_id, dict(kwargs)))

    def assert_update_document_metadata_called_with(
        self, doc_id: int, **expected_kwargs
    ) -> None:
        """Assert exactly one call was made with the given document id and kwargs."""
        assert self._update_calls, "update_document_metadata was never called"
        assert len(self._update_calls) == 1, (
            f"expected one call, got {len(self._update_calls)}: {self._update_calls}"
        )
        actual_id, actual_kwargs = self._update_calls[0]
        assert actual_id == doc_id, f"expected doc_id={doc_id}, got {actual_id}"
        assert actual_kwargs == expected_kwargs, (
            f"expected kwargs {expected_kwargs!r}, got {actual_kwargs!r}"
        )

    def set_list_return(self, method_name: str, items: list) -> None:
        """Configure what a list_* method returns."""
        self._list_returns[method_name] = items

    def set_create_return(self, method_name: str, item: dict) -> None:
        """Configure what a create_* method returns."""
        self._create_returns[method_name] = item

    def list_correspondents(self) -> list:
        return self._list_returns.get("list_correspondents", [])

    def list_document_types(self) -> list:
        return self._list_returns.get("list_document_types", [])

    def list_tags(self) -> list:
        return self._list_returns.get("list_tags", [])

    def create_correspondent(self, name: str) -> dict:
        self._create_calls.append(("create_correspondent", name))
        return self._create_returns.get("create_correspondent", {"id": 0, "name": name})

    def create_document_type(self, name: str) -> dict:
        self._create_calls.append(("create_document_type", name))
        return self._create_returns.get("create_document_type", {"id": 0, "name": name})

    def create_tag(self, name: str) -> dict:
        self._create_calls.append(("create_tag", name))
        return self._create_returns.get("create_tag", {"id": 0, "name": name})

    def assert_create_called_with(self, method_name: str, name: str) -> None:
        """Assert that *method_name* was called with *name*."""
        assert (method_name, name) in self._create_calls, (
            f"expected {method_name}({name!r}); calls were {self._create_calls}"
        )

    def set_get_document_return(self, doc: dict) -> None:
        """Configure the dict returned by :meth:`get_document`."""
        self._get_document_return = doc

    def get_document(self, doc_id: int) -> dict:
        """Return the pre-configured document dict, or raise if ``raise_on_get_document`` is set."""
        if self.raise_on_get_document is not None:
            raise self.raise_on_get_document
        if self._get_document_return is None:
            return {"id": doc_id, "tags": []}
        return self._get_document_return

    def modify_tags(self, doc_id: int, *, add=(), remove=()) -> None:
        self._modify_tags_calls.append((doc_id, sorted(add), sorted(remove)))

    def assert_modify_tags_called_with(
        self, doc_id: int, *, add: list[int], remove: list[int]
    ) -> None:
        """Assert exactly one modify_tags call, and that no full tag list was written."""
        assert self._modify_tags_calls == [(doc_id, add, remove)], (
            f"modify_tags calls were {self._modify_tags_calls}"
        )
        assert not self._update_calls, "the tag list must not be rewritten"

    def delete_document(self, doc_id: int) -> None:
        self._delete_calls.append(doc_id)

    def assert_delete_document_called_with(self, doc_id: int) -> None:
        """Assert that :meth:`delete_document` was called with *doc_id*."""
        assert doc_id in self._delete_calls, (
            f"expected delete({doc_id}); calls were {self._delete_calls}"
        )


def test_patch_document_forwards_metadata_to_paperless(app_db_path, conn) -> None:
    """PATCH /api/documents/{id} proxies the request body to Paperless."""
    paperless = PaperlessStub()
    store_reader = MagicMock()
    store_reader.get_document_summary.return_value = DocumentSummary(
        id=42,
        title="Renamed",
        correspondent=None,
        document_type=None,
        tags=(),
        created=None,
        page_count=None,
    )
    app = _build_app_with_paperless_url(
        app_db_path, paperless, "https://paperless.example", store_reader=store_reader
    )
    client = TestClient(
        app, raise_server_exceptions=False, base_url="https://testserver"
    )
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn, role="member"))

    response = client.patch(
        "/api/documents/42", json={"title": "Renamed", "tags": [1, 2, 3]}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == 42
    assert body["title"] == "Renamed"
    paperless.assert_update_document_metadata_called_with(
        42, title="Renamed", tags={1, 2, 3}
    )


def test_patch_document_not_yet_indexed_returns_paperless_copy(
    app_db_path, conn
) -> None:
    """An edit to a document the index has not seen is answered, not a 404."""
    paperless = PaperlessStub()
    paperless.set_get_document_return(
        {
            "id": 42,
            "title": "Fresh",
            "correspondent": 7,
            "document_type": None,
            "tags": [1],
            "created_date": "2025-03-01",
            "page_count": 2,
        }
    )
    paperless.list_correspondents = lambda: [{"id": 7, "name": "Acme"}]
    paperless.list_tags = lambda: [{"id": 1, "name": "inbox"}]
    store_reader = MagicMock()
    store_reader.get_document_summary.return_value = None
    app = _build_app_with_paperless_url(
        app_db_path, paperless, "https://paperless.example", store_reader=store_reader
    )
    client = TestClient(
        app, raise_server_exceptions=False, base_url="https://testserver"
    )
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn, role="member"))

    response = client.patch("/api/documents/42", json={"title": "Fresh"})

    assert response.status_code == 200
    body = response.json()
    assert (body["title"], body["correspondent"], body["tags"]) == (
        "Fresh",
        "Acme",
        ["inbox"],
    )
    assert body["page_count"] == 2


def test_patch_document_answers_a_minimal_summary_when_the_reread_fails(
    app_db_path, conn
) -> None:
    """The edit was saved, so a failed read-back is not a 5xx."""
    paperless = PaperlessStub()

    def _down(_doc_id):
        raise httpx.ConnectError("paperless went away")

    paperless.get_document = _down
    store_reader = MagicMock()
    store_reader.get_document_summary.return_value = None
    app = _build_app_with_paperless_url(
        app_db_path, paperless, "https://paperless.example", store_reader=store_reader
    )
    client = TestClient(
        app, raise_server_exceptions=False, base_url="https://testserver"
    )
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn, role="member"))

    response = client.patch("/api/documents/42", json={"title": "Fresh"})

    assert response.status_code == 200
    body = response.json()
    assert (body["id"], body["title"], body["tags"]) == (42, "Fresh", [])
    assert body["correspondent"] is None


def test_the_minimal_patch_summary_carries_the_fields_the_request_set(
    app_db_path, conn
) -> None:
    """Title and date come back as sent; ids never stand in for names."""
    paperless = PaperlessStub()

    def _down(_doc_id):
        raise httpx.ConnectError("paperless went away")

    paperless.get_document = _down
    store_reader = MagicMock()
    store_reader.get_document_summary.return_value = None
    app = _build_app_with_paperless_url(
        app_db_path, paperless, "https://paperless.example", store_reader=store_reader
    )
    client = TestClient(
        app, raise_server_exceptions=False, base_url="https://testserver"
    )
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn, role="member"))

    response = client.patch(
        "/api/documents/42",
        json={
            "title": "Fresh",
            "document_date": "2024-03-01",
            "tags": [3, 5],
            "correspondent_id": 7,
            "document_type_id": 9,
        },
    )

    body = response.json()
    assert (body["title"], body["created"]) == ("Fresh", "2024-03-01")
    assert body["tags"] == []
    assert body["correspondent"] is None
    assert body["document_type"] is None


def test_patch_document_with_notes_field(app_db_path, conn) -> None:
    """PATCH with only ``notes`` passes the note text through to Paperless."""
    paperless = PaperlessStub()
    store_reader = MagicMock()
    store_reader.get_document_summary.return_value = _min_summary(42)
    app = _build_app_with_paperless_url(
        app_db_path, paperless, "https://paperless.example", store_reader=store_reader
    )
    client = TestClient(
        app, raise_server_exceptions=False, base_url="https://testserver"
    )
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn, role="member"))

    response = client.patch("/api/documents/42", json={"notes": "hello"})

    assert response.status_code == 200
    paperless.assert_update_document_metadata_called_with(42, notes="hello")


def test_patch_document_deeplink_uses_public_url(app_db_path, conn) -> None:
    """The PATCH response deep-link is built from PAPERLESS_PUBLIC_URL."""
    paperless = PaperlessStub()
    store_reader = MagicMock()
    store_reader.get_document_summary.return_value = _min_summary(42)
    app = _build_app_with_paperless_url(
        app_db_path,
        paperless,
        "http://paperless:8000",
        store_reader=store_reader,
        paperless_public_url="https://docs.example.com",
    )
    client = TestClient(
        app, raise_server_exceptions=False, base_url="https://testserver"
    )
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn, role="member"))

    response = client.patch("/api/documents/42", json={"notes": "hello"})

    assert response.status_code == 200
    assert response.json()["paperless_url"] == "https://docs.example.com/documents/42/"


def test_patch_document_readonly_forbidden(app_db_path, conn) -> None:
    """A read-only user is rejected 403 from PATCH /api/documents/{id}."""
    client = _client(app_db_path, PaperlessStub())
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn, role="readonly"))

    response = client.patch("/api/documents/42", json={"title": "x"})

    assert response.status_code == 403


def test_patch_document_unauthenticated(app_db_path) -> None:
    """An unauthenticated PATCH request is rejected 401."""
    client = _client(app_db_path, PaperlessStub())

    response = client.patch("/api/documents/42", json={"title": "x"})

    assert response.status_code == 401


def test_patch_document_returns_404_when_document_missing(app_db_path, conn) -> None:
    """Neither the index nor Paperless knows the id: a 404 is returned."""
    paperless = PaperlessStub()
    paperless.raise_on_get_document = _make_404_status_error()
    store_reader = MagicMock()
    store_reader.get_document_summary.return_value = None
    app = _build_app_with_paperless_url(
        app_db_path, paperless, "https://paperless.example", store_reader=store_reader
    )
    client = TestClient(
        app, raise_server_exceptions=False, base_url="https://testserver"
    )
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn, role="member"))

    response = client.patch("/api/documents/42", json={"title": "x"})

    assert response.status_code == 404
    assert response.json()["detail"] == "document not found"


def test_patch_document_null_clears_field(app_db_path, conn) -> None:
    """Sending null for a field clears it — the backend must forward null, not skip it."""
    paperless = PaperlessStub()
    store_reader = MagicMock()
    store_reader.get_document_summary.return_value = _min_summary(42)
    app = _build_app_with_paperless_url(
        app_db_path, paperless, "https://paperless.example", store_reader=store_reader
    )
    client = TestClient(
        app, raise_server_exceptions=False, base_url="https://testserver"
    )
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn, role="member"))

    response = client.patch("/api/documents/42", json={"title": None})

    assert response.status_code == 200
    paperless.assert_update_document_metadata_called_with(42, title=None)


# Taxonomy routes: /api/correspondents, /api/document-types, /api/tags


@pytest.fixture()
def paperless_stub() -> PaperlessStub:
    """A fresh :class:`PaperlessStub` for taxonomy tests."""
    return PaperlessStub()


@pytest.fixture()
def settings() -> MagicMock:
    """A :class:`~unittest.mock.MagicMock` wired into the test app as ``settings``.

    Shared between the app under test and the test body, so tests that need
    to configure ``CLASSIFY_PRE_TAG_ID`` etc. write to the same object the
    router closure sees.
    """
    return MagicMock()


@pytest.fixture()
def api_client(app_db_path, conn, paperless_stub, settings) -> TestClient:
    """A :class:`TestClient` signed in as a ``member`` user."""
    client = _client(app_db_path, paperless_stub, settings=settings)
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn, role="member"))
    return client


@pytest.fixture()
def readonly_client(app_db_path, conn, paperless_stub, settings) -> TestClient:
    """A :class:`TestClient` signed in as a ``readonly`` user."""
    client = _client(app_db_path, paperless_stub, settings=settings)
    client.cookies.set(
        SESSION_COOKIE_NAME, _login(conn, role="readonly", username="readonly_u")
    )
    return client


@pytest.fixture()
def unauthenticated_client(app_db_path, paperless_stub, settings) -> TestClient:
    """A :class:`TestClient` with no session cookie."""
    return _client(app_db_path, paperless_stub, settings=settings)


@pytest.fixture()
def member_client(app_db_path, conn, paperless_stub, settings) -> TestClient:
    """A :class:`TestClient` signed in as a ``member`` user.

    Exposed separately from :func:`api_client` so auth-gate tests can name
    both ``member_client`` and ``readonly_client`` (or ``admin_client``)
    explicitly without a username collision.
    """
    client = _client(app_db_path, paperless_stub, settings=settings)
    client.cookies.set(
        SESSION_COOKIE_NAME, _login(conn, role="member", username="member_u")
    )
    return client


@pytest.fixture()
def admin_client(app_db_path, conn, paperless_stub, settings) -> TestClient:
    """A :class:`TestClient` signed in as an ``admin`` user."""
    client = _client(app_db_path, paperless_stub, settings=settings)
    client.cookies.set(
        SESSION_COOKIE_NAME, _login(conn, role="admin", username="admin_u")
    )
    return client


@pytest.mark.parametrize(
    "path,list_method",
    [
        ("/api/correspondents", "list_correspondents"),
        ("/api/document-types", "list_document_types"),
        ("/api/tags", "list_tags"),
    ],
)
def test_taxonomy_get_returns_list(
    api_client, paperless_stub, path, list_method
) -> None:
    """GET on a taxonomy path returns the list from Paperless as JSON."""
    paperless_stub.set_list_return(
        list_method, [{"id": 1, "name": "ACME", "document_count": 7}]
    )
    r = api_client.get(path)
    assert r.status_code == 200
    body = r.json()
    assert body == [{"id": 1, "name": "ACME", "document_count": 7}]


def test_taxonomy_get_handles_alternate_count_field(api_client, paperless_stub) -> None:
    """Older Paperless versions return ``documents_count`` (plural) or ``documents`` (list)."""
    paperless_stub.set_list_return(
        "list_tags",
        [
            {"id": 1, "name": "with-plural", "documents_count": 5},
            {"id": 2, "name": "with-list", "documents": [10, 11, 12]},
            {"id": 3, "name": "with-string-count", "document_count": "9"},
            {"id": 4, "name": "with-none-count"},
        ],
    )
    body = api_client.get("/api/tags").json()
    assert {"id": 1, "name": "with-plural", "document_count": 5} in body
    # ``documents`` is a list — the helper reports 0 (does not infer from the list).
    assert {"id": 2, "name": "with-list", "document_count": 0} in body
    # String count must be coerced to int.
    assert {"id": 3, "name": "with-string-count", "document_count": 9} in body
    # Missing count defaults to 0.
    assert {"id": 4, "name": "with-none-count", "document_count": 0} in body


@pytest.mark.parametrize(
    "path,create_method",
    [
        ("/api/correspondents", "create_correspondent"),
        ("/api/document-types", "create_document_type"),
        ("/api/tags", "create_tag"),
    ],
)
def test_taxonomy_create_member_returns_201(
    api_client, paperless_stub, path, create_method
) -> None:
    """POST on a taxonomy path creates the item and returns 201."""
    paperless_stub.set_create_return(
        create_method, {"id": 99, "name": "New", "document_count": 0}
    )
    r = api_client.post(path, json={"name": "New"})
    assert r.status_code == 201
    assert r.json()["id"] == 99
    paperless_stub.assert_create_called_with(create_method, "New")


def test_taxonomy_create_readonly_forbidden(readonly_client) -> None:
    """A read-only user is rejected 403 from POST /api/tags."""
    r = readonly_client.post("/api/tags", json={"name": "x"})
    assert r.status_code == 403


def test_taxonomy_create_unauthenticated(unauthenticated_client) -> None:
    """An unauthenticated POST /api/tags is rejected 401."""
    r = unauthenticated_client.post("/api/tags", json={"name": "x"})
    assert r.status_code == 401


def test_taxonomy_get_unauthenticated(unauthenticated_client) -> None:
    """An unauthenticated GET /api/tags is rejected 401."""
    r = unauthenticated_client.get("/api/tags")
    assert r.status_code == 401


# Pipeline re-runs (reclassify, retranscribe) and DELETE /api/documents/{id}


def test_reclassify_swaps_post_tag_for_pre_tag(
    api_client, paperless_stub, settings
) -> None:
    """POST /reclassify removes the classify-post tag and adds the classify-pre tag."""
    paperless_stub.set_get_document_return({"id": 42, "tags": [444, 555]})
    settings.CLASSIFY_PRE_TAG_ID = 333
    settings.CLASSIFY_POST_TAG_ID = 444
    r = api_client.post("/api/documents/42/reclassify")
    assert r.status_code == 202
    paperless_stub.assert_modify_tags_called_with(42, add=[333], remove=[444])


def test_retranscribe_swaps_post_tag_for_pre_tag(
    api_client, paperless_stub, settings
) -> None:
    """POST /retranscribe removes the OCR-post tag and adds the OCR-pre tag."""
    paperless_stub.set_get_document_return({"id": 42, "tags": [444]})
    settings.PRE_TAG_ID = 222
    settings.POST_TAG_ID = 444
    r = api_client.post("/api/documents/42/retranscribe")
    assert r.status_code == 202
    paperless_stub.assert_modify_tags_called_with(42, add=[222], remove=[444])


def test_reclassify_without_a_classify_post_tag_only_adds(
    api_client, paperless_stub, settings
) -> None:
    """With CLASSIFY_POST_TAG_ID unset there is nothing to remove."""
    settings.CLASSIFY_PRE_TAG_ID = 333
    settings.CLASSIFY_POST_TAG_ID = None
    r = api_client.post("/api/documents/42/reclassify")
    assert r.status_code == 202
    paperless_stub.assert_modify_tags_called_with(42, add=[333], remove=[])


def test_reclassify_member_only(
    member_client, readonly_client, paperless_stub, settings
) -> None:
    """POST /reclassify is open to members, forbidden for read-only users."""
    paperless_stub.set_get_document_return({"id": 42, "tags": []})
    settings.CLASSIFY_PRE_TAG_ID = 333
    settings.CLASSIFY_POST_TAG_ID = 444
    assert member_client.post("/api/documents/42/reclassify").status_code == 202
    assert readonly_client.post("/api/documents/42/reclassify").status_code == 403


def test_reclassify_unauthenticated(unauthenticated_client) -> None:
    """An unauthenticated POST /reclassify is rejected 401."""
    assert (
        unauthenticated_client.post("/api/documents/42/reclassify").status_code == 401
    )


def test_retranscribe_member_only(
    member_client, readonly_client, paperless_stub, settings
) -> None:
    """POST /retranscribe is open to members, forbidden for read-only users."""
    paperless_stub.set_get_document_return({"id": 42, "tags": []})
    settings.PRE_TAG_ID = 222
    settings.POST_TAG_ID = 444
    assert member_client.post("/api/documents/42/retranscribe").status_code == 202
    assert readonly_client.post("/api/documents/42/retranscribe").status_code == 403


def test_retranscribe_unauthenticated(unauthenticated_client) -> None:
    """An unauthenticated POST /retranscribe is rejected 401."""
    assert (
        unauthenticated_client.post("/api/documents/42/retranscribe").status_code == 401
    )


def test_delete_document_admin(admin_client, paperless_stub) -> None:
    """DELETE /api/documents/{id} succeeds for an admin user and returns 204."""
    r = admin_client.delete("/api/documents/42")
    assert r.status_code == 204
    paperless_stub.assert_delete_document_called_with(42)


def test_delete_document_member_forbidden(member_client, readonly_client) -> None:
    """DELETE /api/documents/{id} is forbidden for non-admin callers."""
    assert member_client.delete("/api/documents/42").status_code == 403
    assert readonly_client.delete("/api/documents/42").status_code == 403


def test_delete_document_unauthenticated(unauthenticated_client) -> None:
    """An unauthenticated DELETE /api/documents/{id} is rejected 401."""
    assert unauthenticated_client.delete("/api/documents/42").status_code == 401


# Paperless upstream errors map to 404/502 through the shared handlers.


def test_reclassify_paperless_404_returns_404(
    api_client, paperless_stub, settings
) -> None:
    """If Paperless doesn't know the document, the SPA should see 404, not 500.

    _swap_pipeline_tag calls paperless.get_document, which raises
    httpx.HTTPStatusError(404) for an unknown id.
    """
    settings.CLASSIFY_PRE_TAG_ID = 333
    settings.CLASSIFY_POST_TAG_ID = 444
    paperless_stub.raise_on_get_document = httpx.HTTPStatusError(
        "not found",
        request=httpx.Request("GET", "https://paperless.example/x"),
        response=httpx.Response(
            404, request=httpx.Request("GET", "https://paperless.example/x")
        ),
    )
    r = api_client.post("/api/documents/42/reclassify")
    assert r.status_code == 404


def test_patch_paperless_upstream_500_returns_502(
    api_client, paperless_stub, settings
) -> None:
    """A Paperless 5xx on PATCH /api/documents/{id} surfaces as 502, not 500."""
    paperless_stub.raise_on_update = httpx.HTTPStatusError(
        "server error",
        request=httpx.Request("PATCH", "https://paperless.example/x"),
        response=httpx.Response(
            500, request=httpx.Request("PATCH", "https://paperless.example/x")
        ),
    )
    r = api_client.patch("/api/documents/42", json={"title": "x"})
    assert r.status_code == 502


def test_paperless_network_error_returns_502(
    api_client, paperless_stub, settings
) -> None:
    """A network-level failure reaching Paperless surfaces as 502, not 500.

    Covers any httpx.RequestError, such as ConnectError or a timeout.
    """
    settings.CLASSIFY_PRE_TAG_ID = 333
    settings.CLASSIFY_POST_TAG_ID = 444
    paperless_stub.raise_on_get_document = httpx.ConnectError("connection refused")
    r = api_client.post("/api/documents/42/reclassify")
    assert r.status_code == 502


@pytest.mark.parametrize(
    ("method", "suffix"),
    [
        ("GET", ""),
        ("GET", "/pdf"),
        ("GET", "/thumb"),
        ("PATCH", ""),
        ("POST", "/reclassify"),
        ("POST", "/retranscribe"),
        ("DELETE", ""),
    ],
)
def test_a_document_id_beyond_the_index_id_range_is_rejected(
    admin_client, method, suffix
) -> None:
    """An id no stored document can have answers 422, not an upstream error."""
    response = admin_client.request(
        method, f"/api/documents/{2**63}{suffix}", json={"title": "t"}
    )
    assert response.status_code == 422


class TestDocumentTextRoute:
    """GET /api/documents/{id}/text: the document's text for the reading view."""

    def _signed_in(self, app_db_path, conn, paperless, store_reader=None) -> TestClient:
        from tests.helpers.factories import make_settings

        client = _client(app_db_path, paperless, store_reader, make_settings())
        client.cookies.set(SESSION_COOKIE_NAME, _login(conn))
        return client

    def test_returns_the_paperless_content_whole_and_in_order(
        self, app_db_path, conn
    ) -> None:
        content = "--- Page 1 ---\nFirst line.\n\n--- Page 2 ---\nSecond line."
        paperless = MagicMock()
        paperless.get_document.return_value = {"id": 7, "content": content}
        response = self._signed_in(app_db_path, conn, paperless).get(
            "/api/documents/7/text"
        )
        assert response.status_code == 200
        assert response.json() == {
            "id": 7,
            "text": content,
            "truncated": False,
            "total_chars": len(content),
            "source": "paperless",
        }
        paperless.get_document.assert_called_once_with(7)
        paperless.close.assert_called_once()

    def test_text_past_the_cap_is_cut_and_flagged(self, app_db_path, conn) -> None:
        from search.core import FETCH_MAX_CHARS

        content = "a" * FETCH_MAX_CHARS + "TAIL"
        paperless = MagicMock()
        paperless.get_document.return_value = {"content": content}
        body = (
            self._signed_in(app_db_path, conn, paperless)
            .get("/api/documents/7/text")
            .json()
        )
        assert body["truncated"] is True
        assert body["text"] == "a" * FETCH_MAX_CHARS
        assert body["total_chars"] == FETCH_MAX_CHARS + 4

    def test_a_document_without_content_reads_as_empty_text(
        self, app_db_path, conn
    ) -> None:
        paperless = MagicMock()
        paperless.get_document.return_value = {"content": None}
        body = (
            self._signed_in(app_db_path, conn, paperless)
            .get("/api/documents/7/text")
            .json()
        )
        assert body["text"] == ""
        assert body["truncated"] is False

    def test_an_unknown_document_is_a_404(self, app_db_path, conn) -> None:
        paperless = MagicMock()
        paperless.get_document.side_effect = _make_404_status_error()
        response = self._signed_in(app_db_path, conn, paperless).get(
            "/api/documents/999/text"
        )
        assert response.status_code == 404
        paperless.close.assert_called_once()

    def test_refused_without_credentials(self, app_db_path) -> None:
        paperless = MagicMock()
        response = _client(app_db_path, paperless).get("/api/documents/7/text")
        assert response.status_code == 401
        paperless.get_document.assert_not_called()

    @pytest.mark.parametrize(
        "error",
        [
            httpx.ConnectError("refused"),
            httpx.HTTPStatusError(
                "bad gateway",
                request=httpx.Request("GET", "https://paperless.example/x"),
                response=httpx.Response(
                    502, request=httpx.Request("GET", "https://paperless.example/x")
                ),
            ),
        ],
    )
    def test_paperless_down_falls_back_to_the_indexed_text_once_over(
        self, app_db_path, conn, error
    ) -> None:
        paperless = MagicMock()
        paperless.get_document.side_effect = error
        store_reader = MagicMock()
        store_reader.get_document_chunk_texts.return_value = [
            "The lease runs for twelve months from March.",
            "twelve months from March.\n\nRent is due on the first.",
            "A fresh paragraph.",
        ]
        client = self._signed_in(app_db_path, conn, paperless, store_reader)
        response = client.get("/api/documents/7/text")
        assert response.status_code == 200
        body = response.json()
        assert body["source"] == "index"
        assert body["text"] == (
            "The lease runs for twelve months from March."
            "\n\nRent is due on the first.\n\nA fresh paragraph."
        )
        assert body["total_chars"] == len(body["text"])
        store_reader.get_document_chunk_texts.assert_called_once_with(7)

    def test_paperless_down_is_asked_once_and_briefly_before_the_indexed_text(
        self, app_db_path, conn, monkeypatch
    ) -> None:
        """A reader is not kept waiting through retries and backoff for text the index holds."""
        from common import retry as retry_module
        from common.paperless import PaperlessClient
        from tests.helpers.factories import make_settings

        monkeypatch.setattr(retry_module.time, "sleep", lambda _s: None)
        asked: list[httpx.Request] = []

        def paperless_down(request: httpx.Request) -> httpx.Response:
            asked.append(request)
            return httpx.Response(502, request=request)

        def factory(settings) -> PaperlessClient:
            client = PaperlessClient(settings)
            client._client = httpx.Client(
                transport=httpx.MockTransport(paperless_down),
                timeout=client._client.timeout,
            )
            return client

        store_reader = MagicMock()
        store_reader.get_document_chunk_texts.return_value = ["The lease text."]
        settings = make_settings(MAX_RETRIES="3", REQUEST_TIMEOUT="180")
        app = FastAPI()
        register_paperless_exception_handlers(app)
        attach_app_state(
            app.state, AppState(app_db_path=app_db_path, setup_state=SetupState())
        )
        app.include_router(
            build_document_router(
                lambda: settings, paperless_factory=factory, store_reader=store_reader
            )
        )
        client = TestClient(app, base_url="https://testserver")
        client.cookies.set(SESSION_COOKIE_NAME, _login(conn))

        response = client.get("/api/documents/7/text")

        assert response.json()["source"] == "index"
        assert len(asked) == 1
        assert asked[0].extensions["timeout"]["connect"] <= 10
        assert asked[0].extensions["timeout"]["read"] <= 10

    def test_indexed_chunks_are_joined_off_the_event_loop(
        self, app_db_path, conn, monkeypatch
    ) -> None:
        import asyncio

        from search.document_routes import _documents

        on_loop: list[bool] = []
        real_join = _documents._join_chunks

        def spy(chunks: list[str]) -> str:
            try:
                asyncio.get_running_loop()
                on_loop.append(True)
            except RuntimeError:
                on_loop.append(False)
            return real_join(chunks)

        monkeypatch.setattr(_documents, "_join_chunks", spy)
        paperless = MagicMock()
        paperless.get_document.side_effect = httpx.ConnectError("refused")
        store_reader = MagicMock()
        store_reader.get_document_chunk_texts.return_value = ["one", "two"]
        client = self._signed_in(app_db_path, conn, paperless, store_reader)
        response = client.get("/api/documents/7/text")
        assert response.json()["text"] == "one\n\ntwo"
        assert on_loop == [False]

    def test_joining_indexed_chunks_stops_once_past_the_fetch_cap(
        self, monkeypatch
    ) -> None:
        from search.document_routes import _documents

        chunks = [f"paragraph {n} of the lease." for n in range(40)]
        whole = _documents._join_chunks(chunks)
        monkeypatch.setattr(_documents, "FETCH_MAX_CHARS", 100)
        # A chunk past the cap that cannot be joined proves it is never reached.
        joined = _documents._join_chunks([*chunks, None])  # type: ignore[list-item]
        assert len(joined) > 100
        assert joined[:100] == whole[:100]

    def test_paperless_down_and_nothing_indexed_still_says_so(
        self, app_db_path, conn
    ) -> None:
        paperless = MagicMock()
        paperless.get_document.side_effect = httpx.ConnectError("refused")
        store_reader = MagicMock()
        store_reader.get_document_chunk_texts.return_value = []
        client = self._signed_in(app_db_path, conn, paperless, store_reader)
        response = client.get("/api/documents/7/text")
        assert response.status_code == 502
        assert response.json()["detail"] == "Could not reach Paperless-ngx"

    def test_an_unknown_document_is_not_answered_from_the_index(
        self, app_db_path, conn
    ) -> None:
        paperless = MagicMock()
        paperless.get_document.side_effect = _make_404_status_error()
        store_reader = MagicMock()
        store_reader.get_document_chunk_texts.return_value = ["stale text"]
        client = self._signed_in(app_db_path, conn, paperless, store_reader)
        assert client.get("/api/documents/7/text").status_code == 404


def test_pdf_proxy_is_never_cached_without_revalidation(app_db_path, conn) -> None:
    """A browser must ask again, so an edited or deleted document is not shown stale."""
    paperless = MagicMock()
    paperless.download_stream.return_value = _stream("application/pdf", iter([b"%PDF"]))
    client = _client(app_db_path, paperless)
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))
    response = client.get("/api/documents/100/pdf")
    assert response.headers["cache-control"] == "private, no-cache"


def test_pdf_proxy_drops_a_multi_range_request(app_db_path, conn) -> None:
    """A multipart reply cannot be shown in the viewer, so the whole file is asked for."""
    paperless = MagicMock()
    paperless.download_stream.return_value = _stream("application/pdf", iter([b"%PDF"]))
    client = _client(app_db_path, paperless)
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))
    client.get("/api/documents/100/pdf", headers={"Range": "bytes=0-1,5-9"})
    paperless.download_stream.assert_called_once_with(100, None)


def test_pdf_proxy_416_carries_the_security_headers(app_db_path, conn) -> None:
    """The 416 is framed and sniffed like any other PDF reply."""
    request = httpx.Request("GET", "https://paperless.example/x")
    upstream = httpx.Response(
        416, headers={"Content-Range": "bytes */40"}, request=request
    )
    paperless = MagicMock()
    paperless.download_stream.side_effect = httpx.HTTPStatusError(
        "range", request=request, response=upstream
    )
    client = _client(app_db_path, paperless)
    client.cookies.set(SESSION_COOKIE_NAME, _login(conn))
    response = client.get("/api/documents/100/pdf", headers={"Range": "bytes=99-"})
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "SAMEORIGIN"
    assert response.headers["content-security-policy"] == "frame-ancestors 'self'"
