"""Tests for common.paperless.PaperlessClient.

iter_all_documents, document_exists and create-named-item edge cases are in
test_paperless_iter.py.
"""

from __future__ import annotations

import json as json_mod
from unittest.mock import MagicMock

import httpx
import pytest
import respx

import structlog.testing

from common.paperless import (
    PAPERLESS_CALL_EXCEPTIONS,
    DocumentTooLargeError,
    PaperlessClient,
    is_permanent_paperless_error,
)
from tests.helpers.factories import make_settings_obj

BASE = "http://paperless:8000"


def _make_settings(**overrides):
    defaults = dict(
        PAPERLESS_URL=BASE,
        PAPERLESS_TOKEN="test-token-abc",
        REQUEST_TIMEOUT=30,
        MAX_RETRIES=3,
        MAX_RETRY_BACKOFF_SECONDS=0,  # no real sleeping in tests
        MAX_DOCUMENT_MB=0,
    )
    defaults.update(overrides)
    return make_settings_obj(**defaults)


class _ClientRegistry:
    """Tracks PaperlessClient instances for automatic cleanup."""

    def __init__(self) -> None:
        self.clients: list[PaperlessClient] = []

    def register(self, client: PaperlessClient) -> PaperlessClient:
        self.clients.append(client)
        return client

    def close_all(self) -> None:
        # close() only closes the httpx session and is idempotent.
        for client in self.clients:
            client.close()
        self.clients.clear()


_registry = _ClientRegistry()


@pytest.fixture(autouse=True)
def _auto_close_clients():
    """Guarantee every PaperlessClient created during a test is closed."""
    _registry.close_all()
    yield
    _registry.close_all()


def _make_client(settings=None):
    """Create a PaperlessClient that ``_auto_close_clients`` closes after the test."""
    if settings is None:
        settings = _make_settings()
    c = PaperlessClient(settings)
    return _registry.register(c)


class TestInitialization:
    def test_creates_httpx_client_with_auth_header_and_timeout(self):
        settings = _make_settings()
        client = _make_client(settings)

        assert client._client.headers["authorization"] == "Token test-token-abc"
        assert client._client.timeout == httpx.Timeout(30)
        client.close()


class TestListAllPagination:
    def test_follows_next_links_across_multiple_pages(self):
        url1 = f"{BASE}/api/things/"
        url2 = f"{BASE}/api/things/?page=2"
        url3 = f"{BASE}/api/things/?page=3"
        with respx.mock:
            respx.get(url__eq=url1).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "results": [{"id": 1}],
                        "next": url2,
                    },
                )
            )
            respx.get(url__eq=url2).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "results": [{"id": 2}],
                        "next": url3,
                    },
                )
            )
            respx.get(url__eq=url3).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "results": [{"id": 3}],
                        "next": None,
                    },
                )
            )

            client = _make_client()

            results = list(client._list_all(url1))

        assert results == [{"id": 1}, {"id": 2}, {"id": 3}]
        client.close()

    def test_yields_all_results_from_all_pages(self):
        url1 = f"{BASE}/api/x/"
        url2 = f"{BASE}/api/x/?page=2"
        with respx.mock:
            respx.get(url__eq=url1).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "results": [{"id": 1}, {"id": 2}],
                        "next": url2,
                    },
                )
            )
            respx.get(url__eq=url2).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "results": [{"id": 3}],
                        "next": None,
                    },
                )
            )

            client = _make_client()

            results = list(client._list_all(url1))

        assert len(results) == 3
        client.close()


class TestListAllNextLinkOrigin:
    def test_next_link_naming_another_host_is_requested_on_the_configured_origin(self):
        url1 = f"{BASE}/api/things/"
        with respx.mock:
            respx.get(url__eq=url1).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "results": [{"id": 1}],
                        "next": "https://other.example:9000/api/things/?page=2",
                    },
                )
            )
            page2 = respx.get(url__eq=f"{BASE}/api/things/?page=2").mock(
                return_value=httpx.Response(
                    200, json={"results": [{"id": 2}], "next": None}
                )
            )
            client = _make_client()

            results = list(client._list_all(url1))

        assert results == [{"id": 1}, {"id": 2}]
        assert page2.calls.last.request.headers["authorization"] == (
            "Token test-token-abc"
        )
        client.close()

    def test_next_link_with_a_different_scheme_keeps_the_configured_scheme(self):
        base = "https://paperless.example"
        client = _make_client(_make_settings(PAPERLESS_URL=base))
        with respx.mock:
            respx.get(url__eq=f"{base}/api/things/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "results": [{"id": 1}],
                        "next": "http://paperless.example/api/things/?page=2",
                    },
                )
            )
            respx.get(url__eq=f"{base}/api/things/?page=2").mock(
                return_value=httpx.Response(
                    200, json={"results": [{"id": 2}], "next": None}
                )
            )

            results = list(client._list_all(f"{base}/api/things/"))

        assert results == [{"id": 1}, {"id": 2}]
        client.close()

    def test_configured_path_prefix_is_kept_whether_or_not_next_repeats_it(self):
        base = "http://proxy.example/paperless"
        client = _make_client(_make_settings(PAPERLESS_URL=base))
        with respx.mock:
            respx.get(url__eq=f"{base}/api/things/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "results": [{"id": 1}],
                        "next": "http://internal:8000/api/things/?page=2",
                    },
                )
            )
            respx.get(url__eq=f"{base}/api/things/?page=2").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "results": [{"id": 2}],
                        "next": "http://internal:8000/paperless/api/things/?page=3",
                    },
                )
            )
            respx.get(url__eq=f"{base}/api/things/?page=3").mock(
                return_value=httpx.Response(
                    200, json={"results": [{"id": 3}], "next": None}
                )
            )

            results = list(client._list_all(f"{base}/api/things/"))

        assert results == [{"id": 1}, {"id": 2}, {"id": 3}]
        client.close()


class TestGetDocumentsByTag:
    def test_constructs_correct_url_with_tag_id(self):
        url = f"{BASE}/api/documents/?tags__id=443&page_size=100"
        with respx.mock:
            respx.get(url__eq=url).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "results": [{"id": 10}],
                        "next": None,
                    },
                )
            )
            client = _make_client()

            results = list(client.get_documents_by_tag(443))

        assert results == [{"id": 10}]
        client.close()

    def test_returns_all_documents_via_pagination(self):
        url1 = f"{BASE}/api/documents/?tags__id=5&page_size=100"
        url2 = f"{BASE}/api/documents/?tags__id=5&page_size=100&page=2"
        with respx.mock:
            respx.get(url__eq=url1).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "results": [{"id": 1}],
                        "next": url2,
                    },
                )
            )
            respx.get(url__eq=url2).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "results": [{"id": 2}],
                        "next": None,
                    },
                )
            )
            client = _make_client()

            results = list(client.get_documents_by_tag(5))

        assert len(results) == 2
        client.close()


class TestGetDocument:
    def test_fetches_single_document_by_id(self):
        doc = {"id": 42, "title": "Test", "tags": [1]}
        with respx.mock:
            respx.get(f"{BASE}/api/documents/42/").mock(
                return_value=httpx.Response(200, json=doc),
            )
            client = _make_client()

            result = client.get_document(42)

        assert result == doc
        client.close()

    def test_raises_on_http_error(self):
        with respx.mock:
            respx.get(f"{BASE}/api/documents/99/").mock(
                return_value=httpx.Response(404),
            )
            client = _make_client()

            with pytest.raises(httpx.HTTPStatusError):
                client.get_document(99)
        client.close()


class TestDownloadContent:
    def test_returns_bytes_and_content_type_tuple(self):
        with respx.mock:
            respx.get(f"{BASE}/api/documents/1/download/").mock(
                return_value=httpx.Response(
                    200,
                    content=b"PDF-bytes-here",
                    headers={"Content-Type": "application/pdf"},
                ),
            )
            client = _make_client()

            content, ct = client.download_content(1)

        assert content == b"PDF-bytes-here"
        assert ct == "application/pdf"
        client.close()

    def test_defaults_content_type_to_application_pdf(self):
        with respx.mock:
            respx.get(f"{BASE}/api/documents/1/download/").mock(
                return_value=httpx.Response(200, content=b"data"),
            )
            client = _make_client()

            _, ct = client.download_content(1)

        assert ct == "application/pdf"
        client.close()


class TestDownloadSizeCap:
    """MAX_DOCUMENT_MB stops a download part-way; 0 leaves it unlimited."""

    ONE_MB = 1024 * 1024

    def _download(self, body: bytes, *, cap_mb: int, headers=None, original=False):
        url = f"{BASE}/api/documents/1/download/"
        with respx.mock:
            respx.get(url__startswith=url).mock(
                return_value=httpx.Response(200, content=body, headers=headers)
            )
            client = _make_client(_make_settings(MAX_DOCUMENT_MB=cap_mb))
            fetch = client.download_original if original else client.download_content
            return fetch(1)

    @pytest.mark.parametrize("original", [False, True])
    def test_body_over_the_cap_raises(self, original):
        with pytest.raises(DocumentTooLargeError):
            self._download(b"x" * (self.ONE_MB + 1), cap_mb=1, original=original)

    def test_body_exactly_at_the_cap_is_returned(self):
        data, _ = self._download(b"x" * self.ONE_MB, cap_mb=1)
        assert len(data) == self.ONE_MB

    def test_zero_means_no_cap(self):
        data, _ = self._download(b"x" * (2 * self.ONE_MB), cap_mb=0)
        assert len(data) == 2 * self.ONE_MB

    def test_declared_length_over_the_cap_is_refused_without_reading(self):
        """A true Content-Length is enough to refuse; the body is not pulled in."""
        url = f"{BASE}/api/documents/1/download/"
        chunks_read = []

        def _body():
            chunks_read.append(1)
            yield b"x"

        with respx.mock:
            respx.get(url).mock(
                return_value=httpx.Response(
                    200,
                    content=_body(),
                    headers={"Content-Length": str(2 * self.ONE_MB)},
                )
            )
            client = _make_client(_make_settings(MAX_DOCUMENT_MB=1))
            with pytest.raises(DocumentTooLargeError):
                client.download_content(1)
        assert chunks_read == []

    def test_false_small_declared_length_does_not_get_past_the_cap(self):
        with pytest.raises(DocumentTooLargeError):
            self._download(
                b"x" * (self.ONE_MB + 1),
                cap_mb=1,
                headers={"Content-Length": "10"},
            )

    @pytest.mark.parametrize("cap_mb", [0, 1])
    def test_gzip_encoded_body_is_returned_decoded_once(self, cap_mb):
        import gzip

        original = b"%PDF-1.7 " + b"hello " * 100
        packed = gzip.compress(original)
        data, ct = self._download(
            packed,
            cap_mb=cap_mb,
            headers={
                "Content-Encoding": "gzip",
                "Content-Length": str(len(packed)),
                "Content-Type": "application/pdf",
            },
        )
        assert data == original
        assert ct == "application/pdf"

    def test_too_large_is_not_one_of_the_errors_callers_swallow(self):
        assert not issubclass(DocumentTooLargeError, PAPERLESS_CALL_EXCEPTIONS)

    def test_too_large_is_not_retried(self):
        url = f"{BASE}/api/documents/1/download/"
        with respx.mock:
            route = respx.get(url).mock(
                return_value=httpx.Response(200, content=b"x" * (self.ONE_MB + 1))
            )
            client = _make_client(_make_settings(MAX_DOCUMENT_MB=1))
            with pytest.raises(DocumentTooLargeError):
                client.download_content(1)
        assert route.call_count == 1

    def test_server_error_is_still_retried(self):
        url = f"{BASE}/api/documents/1/download/"
        with respx.mock:
            route = respx.get(url).mock(
                side_effect=[httpx.Response(503), httpx.Response(200, content=b"ok")]
            )
            client = _make_client(_make_settings(MAX_DOCUMENT_MB=1))
            data, _ = client.download_content(1)
        assert data == b"ok" and route.call_count == 2

    def test_not_found_raises_once_without_retry(self):
        url = f"{BASE}/api/documents/1/download/"
        with respx.mock:
            route = respx.get(url).mock(return_value=httpx.Response(404))
            client = _make_client(_make_settings(MAX_DOCUMENT_MB=1))
            with pytest.raises(httpx.HTTPStatusError):
                client.download_content(1)
        assert route.call_count == 1


class TestDownloadOriginal:
    def test_download_original_uses_original_true(self):
        url = f"{BASE}/api/documents/5/download/?original=true"
        with respx.mock:
            respx.get(url__eq=url).mock(
                return_value=httpx.Response(
                    200,
                    content=b"%PDF-1.4 orig",
                    headers={"Content-Type": "application/pdf"},
                )
            )
            client = _make_client()
            data, ct = client.download_original(5)
        assert data == b"%PDF-1.4 orig" and ct == "application/pdf"
        client.close()


class TestUpdateDocument:
    def test_sends_patch_with_content_and_tags(self):
        with respx.mock:
            route = respx.patch(f"{BASE}/api/documents/1/").mock(
                return_value=httpx.Response(200, json={}),
            )
            client = _make_client()

            client.update_document(1, "new content", [10, 20])

        assert route.called
        body = route.calls[0].request.content
        assert b"new content" in body
        client.close()


class TestUpdateDocumentMetadata:
    def test_sends_only_non_none_fields(self):
        with respx.mock:
            route = respx.patch(f"{BASE}/api/documents/1/").mock(
                return_value=httpx.Response(200, json={}),
            )
            client = _make_client()

            client.update_document_metadata(1, title="New Title", tags=[5])

        assert route.called
        body = json_mod.loads(route.calls[0].request.content)
        assert body["title"] == "New Title"
        assert body["tags"] == [5]
        assert "correspondent" not in body
        client.close()

    def test_does_nothing_when_all_fields_are_none(self):
        with respx.mock:
            route = respx.patch(f"{BASE}/api/documents/1/").mock(
                return_value=httpx.Response(200, json={}),
            )
            client = _make_client()

            client.update_document_metadata(1)

        assert not route.called
        client.close()

    def test_forwards_null_to_clear_field(self):
        """Explicit None is forwarded to Paperless as null — clears the field."""
        with respx.mock:
            route = respx.patch(f"{BASE}/api/documents/42/").mock(
                return_value=httpx.Response(200, json={"id": 42}),
            )
            client = _make_client()

            client.update_document_metadata(42, title=None, correspondent_id=None)

        assert route.called
        body = json_mod.loads(route.calls[0].request.content)
        assert body == {"title": None, "correspondent": None}
        client.close()

    def test_omits_custom_fields_when_none(self):
        """None means "leave unchanged": Paperless rejects ``custom_fields: null``.

        Clearing is done with an empty list.
        """
        with respx.mock:
            route = respx.patch(f"{BASE}/api/documents/7/").mock(
                return_value=httpx.Response(200, json={"id": 7}),
            )
            client = _make_client()

            client.update_document_metadata(7, title="t", custom_fields=None)

        assert route.called
        body = json_mod.loads(route.calls[0].request.content)
        assert body == {"title": "t"}
        assert "custom_fields" not in body
        client.close()

    def test_omits_document_date_when_none(self):
        """None means "leave unchanged": Paperless rejects ``created: null``.

        The classifier passes None whenever it cannot extract a date.
        """
        with respx.mock:
            route = respx.patch(f"{BASE}/api/documents/9/").mock(
                return_value=httpx.Response(200, json={"id": 9}),
            )
            client = _make_client()

            client.update_document_metadata(9, title="t", document_date=None)

        assert route.called
        body = json_mod.loads(route.calls[0].request.content)
        assert body == {"title": "t"}
        assert "created" not in body
        client.close()

    def test_skips_absent_fields(self):
        with respx.mock:
            route = respx.patch(f"{BASE}/api/documents/42/").mock(
                return_value=httpx.Response(200, json={"id": 42}),
            )
            client = _make_client()

            client.update_document_metadata(42, title="just title")

        assert route.called
        body = json_mod.loads(route.calls[0].request.content)
        assert body == {"title": "just title"}
        client.close()


def _status_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("PATCH", f"{BASE}/api/documents/1/")
    return httpx.HTTPStatusError(
        f"{status}", request=request, response=httpx.Response(status, request=request)
    )


class TestIsPermanentPaperlessError:
    """The 4xx/transient split that decides quarantine vs retry."""

    def test_4xx_is_permanent(self):
        assert is_permanent_paperless_error(_status_error(400)) is True
        assert is_permanent_paperless_error(_status_error(404)) is True
        assert is_permanent_paperless_error(_status_error(422)) is True

    def test_5xx_is_not_permanent(self):
        assert is_permanent_paperless_error(_status_error(500)) is False
        assert is_permanent_paperless_error(_status_error(503)) is False

    def test_transient_4xx_codes_are_not_permanent(self):
        # 408 Request Timeout and 429 Too Many Requests are retryable.
        assert is_permanent_paperless_error(_status_error(408)) is False
        assert is_permanent_paperless_error(_status_error(429)) is False

    def test_network_error_is_not_permanent(self):
        exc = httpx.ConnectError("connection refused")
        assert is_permanent_paperless_error(exc) is False

    def test_unrelated_exception_is_not_permanent(self):
        assert is_permanent_paperless_error(ValueError("nope")) is False


class TestMetadataWriteLogsRejectionBody:
    """A 4xx PATCH must log the Paperless error body before raising.

    httpx.HTTPStatusError carries only the status line, so without the response
    body the rejected field is invisible.
    """

    def test_update_document_metadata_logs_body_on_400(self):
        body = {"tags": ['Invalid pk "47" - object does not exist.']}
        with respx.mock:
            respx.patch(f"{BASE}/api/documents/1/").mock(
                return_value=httpx.Response(400, json=body),
            )
            client = _make_client()
            with structlog.testing.capture_logs() as captured:
                with pytest.raises(httpx.HTTPStatusError):
                    client.update_document_metadata(1, title="t", tags=[47])
            client.close()

        rejected = [
            e for e in captured if e["event"] == "Paperless rejected document write"
        ]
        assert rejected, "expected a rejection log carrying the body"
        assert rejected[0]["status_code"] == 400
        assert rejected[0]["rejected_fields"] == ["tags"]
        assert rejected[0]["field_errors"] == body
        assert "tags" in rejected[0]["payload_keys"]

    def test_rejection_log_omits_messages_of_text_fields(self):
        body = {
            "title": ["SENTINEL-TITLE is too long."],
            "correspondent": ['Invalid pk "9" - object does not exist.'],
        }
        with respx.mock:
            respx.patch(f"{BASE}/api/documents/1/").mock(
                return_value=httpx.Response(400, json=body),
            )
            client = _make_client()
            with structlog.testing.capture_logs() as captured:
                with pytest.raises(httpx.HTTPStatusError):
                    client.update_document_metadata(1, title="t", correspondent_id=9)
            client.close()

        rejected = [
            e for e in captured if e["event"] == "Paperless rejected document write"
        ]
        assert rejected[0]["rejected_fields"] == ["correspondent", "title"]
        assert rejected[0]["field_errors"] == {"correspondent": body["correspondent"]}
        assert "SENTINEL" not in repr(captured)

    def test_update_document_logs_body_on_400(self):
        with respx.mock:
            respx.patch(f"{BASE}/api/documents/1/").mock(
                return_value=httpx.Response(
                    400,
                    text="SENTINEL bad request",
                    headers={"content-type": "text/plain"},
                ),
            )
            client = _make_client()
            with structlog.testing.capture_logs() as captured:
                with pytest.raises(httpx.HTTPStatusError):
                    client.update_document(1, "content", [5])
            client.close()

        rejected = [
            e for e in captured if e["event"] == "Paperless rejected document write"
        ]
        assert rejected
        assert rejected[0]["status_code"] == 400
        assert rejected[0]["body_length"] == len("SENTINEL bad request")
        assert rejected[0]["content_type"] == "text/plain"
        assert "SENTINEL" not in repr(captured)

    def test_successful_metadata_write_does_not_log_rejection(self):
        with respx.mock:
            respx.patch(f"{BASE}/api/documents/1/").mock(
                return_value=httpx.Response(200, json={"id": 1}),
            )
            client = _make_client()
            with structlog.testing.capture_logs() as captured:
                client.update_document_metadata(1, title="t")
            client.close()

        assert not [
            e for e in captured if e["event"] == "Paperless rejected document write"
        ]


class TestListEndpoints:
    def test_list_correspondents(self):
        url = f"{BASE}/api/correspondents/?page_size=100"
        with respx.mock:
            respx.get(url__eq=url).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "results": [{"id": 1, "name": "Alice"}],
                        "next": None,
                    },
                ),
            )
            client = _make_client()

            result = client.list_correspondents()

        assert result == [{"id": 1, "name": "Alice"}]
        client.close()

    def test_list_document_types(self):
        url = f"{BASE}/api/document_types/?page_size=100"
        with respx.mock:
            respx.get(url__eq=url).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "results": [{"id": 2, "name": "Invoice"}],
                        "next": None,
                    },
                ),
            )
            client = _make_client()

            result = client.list_document_types()

        assert result == [{"id": 2, "name": "Invoice"}]
        client.close()

    def test_list_tags(self):
        url = f"{BASE}/api/tags/?page_size=100"
        with respx.mock:
            respx.get(url__eq=url).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "results": [{"id": 3, "name": "ocr"}],
                        "next": None,
                    },
                ),
            )
            client = _make_client()

            result = client.list_tags()

        assert result == [{"id": 3, "name": "ocr"}]
        client.close()


class TestCreateNamedItems:
    def test_creates_item_with_matching_algorithm(self):
        with respx.mock:
            respx.post(f"{BASE}/api/tags/").mock(
                return_value=httpx.Response(201, json={"id": 10, "name": "new-tag"}),
            )
            client = _make_client()

            result = client.create_tag("new-tag", matching_algorithm="none")

        assert result == {"id": 10, "name": "new-tag"}
        client.close()

    def test_creation_log_carries_kind_and_length_not_name(self):
        with respx.mock:
            respx.post(f"{BASE}/api/tags/").mock(
                return_value=httpx.Response(201, json={"id": 10, "name": "x"}),
            )
            client = _make_client()
            with structlog.testing.capture_logs() as captured:
                client.create_tag("SENTINEL-NAME", matching_algorithm="none")
            client.close()

        creating = [e for e in captured if e["event"] == "paperless.item_creating"]
        assert creating[0]["item_label"] == "tag"
        assert creating[0]["name_length"] == len("SENTINEL-NAME")
        assert "SENTINEL" not in repr(captured)

    def test_falls_back_string_to_int_on_400_error(self):
        # "none" is rejected with a 400; the retry with 0 succeeds.
        with respx.mock:
            route = respx.post(f"{BASE}/api/correspondents/")
            route.side_effect = [
                httpx.Response(400, json={"error": "bad"}),
                httpx.Response(201, json={"id": 1, "name": "X"}),
            ]
            client = _make_client()

            result = client.create_correspondent("X", matching_algorithm="none")

        assert result == {"id": 1, "name": "X"}
        assert route.call_count == 2
        client.close()

    def test_falls_back_int_to_string_on_400_error(self):
        # 0 is rejected with a 400; the retry with "none" succeeds.
        with respx.mock:
            route = respx.post(f"{BASE}/api/document_types/")
            route.side_effect = [
                httpx.Response(400, json={"error": "bad"}),
                httpx.Response(201, json={"id": 2, "name": "Y"}),
            ]
            client = _make_client()

            result = client.create_document_type("Y", matching_algorithm=0)

        assert result == {"id": 2, "name": "Y"}
        client.close()

    def test_passes_matching_algorithm_none_correctly(self):
        with respx.mock:
            route = respx.post(f"{BASE}/api/tags/")
            route.mock(return_value=httpx.Response(201, json={"id": 5, "name": "Z"}))
            client = _make_client()

            result = client.create_tag("Z", matching_algorithm=None)

        body = json_mod.loads(route.calls[0].request.content)
        assert "matching_algorithm" not in body
        assert result == {"id": 5, "name": "Z"}
        client.close()

    def test_raises_on_non_400_error(self):
        with respx.mock:
            respx.post(f"{BASE}/api/tags/").mock(
                return_value=httpx.Response(500),
            )
            client = _make_client()

            # The 500 is retried until MAX_RETRIES is exhausted.
            with pytest.raises(httpx.HTTPStatusError):
                client.create_tag("fail-tag", matching_algorithm="none")
        client.close()


class TestRetryBehavior:
    def test_retries_on_network_error(self):
        with respx.mock:
            route = respx.get(f"{BASE}/api/documents/1/")
            route.side_effect = [
                httpx.ConnectError("conn refused"),
                httpx.Response(200, json={"id": 1}),
            ]
            client = _make_client()

            result = client.get_document(1)

        assert result == {"id": 1}
        assert route.call_count == 2
        client.close()

    def test_retries_on_5xx_server_error(self):
        with respx.mock:
            route = respx.get(f"{BASE}/api/documents/1/")
            route.side_effect = [
                httpx.Response(503),
                httpx.Response(200, json={"id": 1}),
            ]
            client = _make_client()

            result = client.get_document(1)

        assert result == {"id": 1}
        client.close()

    def test_does_not_retry_on_4xx_client_error(self):
        with respx.mock:
            route = respx.get(f"{BASE}/api/documents/1/")
            route.mock(return_value=httpx.Response(404))
            client = _make_client()

            with pytest.raises(httpx.HTTPStatusError) as exc_info:
                client.get_document(1)
            assert exc_info.value.response.status_code == 404
            assert route.call_count == 1
        client.close()

    def test_raises_after_max_retries_exhausted(self):
        with respx.mock:
            route = respx.get(f"{BASE}/api/documents/1/")
            route.side_effect = [
                httpx.ConnectError("fail1"),
                httpx.ConnectError("fail2"),
                httpx.ConnectError("fail3"),
            ]
            client = _make_client()

            with pytest.raises(httpx.ConnectError):
                client.get_document(1)
            assert route.call_count == 3
        client.close()


class TestPostRetryBehaviour:
    """A POST is non-idempotent: it retries only on the connect phase, never on
    a response-read drop the server may already have applied."""

    def test_post_is_not_retried_on_read_timeout(self):
        # A ReadTimeout drops while reading the RESPONSE to a request the server
        # may already have processed — re-POSTing would double-write the note.
        with respx.mock:
            route = respx.post(f"{BASE}/api/documents/42/notes/")
            route.side_effect = [
                httpx.ReadTimeout("response read timed out"),
                httpx.Response(201, json={"id": 7, "note": "hi"}),
            ]
            client = _make_client()

            with pytest.raises(httpx.ReadTimeout):
                client.add_note(42, "hi")
            assert route.call_count == 1
        client.close()

    def test_post_is_not_retried_on_remote_protocol_error(self):
        # RemoteProtocolError likewise occurs after the request was sent.
        with respx.mock:
            route = respx.post(f"{BASE}/api/documents/42/notes/")
            route.side_effect = [
                httpx.RemoteProtocolError("server disconnected mid-response"),
                httpx.Response(201, json={"id": 7, "note": "hi"}),
            ]
            client = _make_client()

            with pytest.raises(httpx.RemoteProtocolError):
                client.add_note(42, "hi")
            assert route.call_count == 1
        client.close()

    def test_post_is_retried_on_connect_error(self):
        # A ConnectError proves the request never reached the server, so a retry
        # is safe.
        with respx.mock:
            route = respx.post(f"{BASE}/api/documents/42/notes/")
            route.side_effect = [
                httpx.ConnectError("connection refused"),
                httpx.Response(201, json={"id": 7, "note": "hi"}),
            ]
            client = _make_client()

            client.add_note(42, "hi")
            assert route.call_count == 2
        client.close()

    def test_add_note_is_not_retried_on_5xx_server_error(self):
        # A 5xx may have stored the note, so re-sending could duplicate it.
        with respx.mock:
            route = respx.post(f"{BASE}/api/documents/42/notes/")
            route.side_effect = [
                httpx.Response(503),
                httpx.Response(201, json={"id": 7, "note": "hi"}),
            ]
            client = _make_client()

            with pytest.raises(httpx.HTTPStatusError):
                client.add_note(42, "hi")
            assert route.call_count == 1
        client.close()


class TestPing:
    def test_single_request_without_retry(self):
        with respx.mock:
            route = respx.get(f"{BASE}/api/").mock(
                return_value=httpx.Response(200, json={}),
            )
            client = _make_client()

            client.ping()

        assert route.call_count == 1
        client.close()

    def test_follows_redirect(self):
        # Paperless-ngx may redirect /api/ to schema/view/.
        with respx.mock:
            respx.get(f"{BASE}/api/").mock(
                return_value=httpx.Response(
                    302,
                    headers={"Location": f"{BASE}/api/schema/view/"},
                ),
            )
            respx.get(f"{BASE}/api/schema/view/").mock(
                return_value=httpx.Response(200, json={}),
            )
            client = _make_client()

            client.ping()

        client.close()

    def test_raises_on_failure(self):
        with respx.mock:
            respx.get(f"{BASE}/api/").mock(
                return_value=httpx.Response(500),
            )
            client = _make_client()

            with pytest.raises(httpx.HTTPStatusError):
                client.ping()
        client.close()


class TestCountDocuments:
    def test_count_documents_returns_the_paperless_count(self):
        url = f"{BASE}/api/documents/?page_size=1"
        with respx.mock:
            respx.get(url__eq=url).mock(
                return_value=httpx.Response(
                    200,
                    json={"count": 14238, "results": []},
                )
            )
            client = _make_client()
            count = client.count_documents()

        assert count == 14238
        client.close()

    @pytest.mark.parametrize("body", [[], "ok", 5, None])
    def test_count_documents_rejects_a_body_that_is_not_an_object(self, body):
        url = f"{BASE}/api/documents/?page_size=1"
        with respx.mock:
            respx.get(url__eq=url).mock(
                return_value=httpx.Response(200, json=body)
            )
            client = _make_client()
            with pytest.raises(ValueError):
                client.count_documents()
        client.close()

    def test_count_documents_raises_on_http_error(self):
        url = f"{BASE}/api/documents/?page_size=1"
        with respx.mock:
            respx.get(url__eq=url).mock(
                return_value=httpx.Response(401),
            )
            client = _make_client()
            with pytest.raises(httpx.HTTPStatusError):
                client.count_documents()
        client.close()


class TestClose:
    def test_closes_underlying_httpx_client(self):
        client = _make_client()

        client.close()

        assert client._client.is_closed


class TestDeleteDocument:
    def test_modify_tags_posts_a_bulk_edit(self):
        with respx.mock:
            route = respx.post(f"{BASE}/api/documents/bulk_edit/").mock(
                return_value=httpx.Response(200, json={"result": "OK"})
            )
            client = _make_client()
            client.modify_tags(42, add=[7], remove=[9, 3])
        assert json_mod.loads(route.calls.last.request.content) == {
            "documents": [42],
            "method": "modify_tags",
            "parameters": {"add_tags": [7], "remove_tags": [3, 9]},
        }
        client.close()

    def test_modify_tags_raises_on_rejection(self):
        with respx.mock:
            respx.post(f"{BASE}/api/documents/bulk_edit/").mock(
                return_value=httpx.Response(400, json={"documents": ["bad"]})
            )
            client = _make_client()
            with pytest.raises(httpx.HTTPStatusError):
                client.modify_tags(42, add=[7])
        client.close()

    def test_delete_document_sends_delete_request(self):
        with respx.mock:
            route = respx.delete(f"{BASE}/api/documents/42/").mock(
                return_value=httpx.Response(204)
            )
            client = _make_client()
            client.delete_document(42)
        assert route.called
        client.close()


class TestNoteHelpers:
    def test_add_note_posts_to_notes_endpoint(self):
        with respx.mock:
            route = respx.post(f"{BASE}/api/documents/42/notes/").mock(
                return_value=httpx.Response(201, json={"id": 7, "note": "hi"})
            )
            client = _make_client()
            client.add_note(42, "hi")
        assert route.called
        body = json_mod.loads(route.calls[0].request.content)
        assert body == {"note": "hi"}
        client.close()

    def test_delete_note_sends_delete_with_id_query(self):
        with respx.mock:
            route = respx.delete(
                f"{BASE}/api/documents/42/notes/",
                params={"id": "7"},
            ).mock(return_value=httpx.Response(204))
            client = _make_client()
            client.delete_note(42, 7)
        assert route.called
        client.close()

    def test_list_notes_reads_document_notes_array(self):
        with respx.mock:
            respx.get(f"{BASE}/api/documents/42/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "id": 42,
                        "notes": [
                            {"id": 1, "note": "first"},
                            {"id": 2, "note": "second"},
                        ],
                    },
                )
            )
            client = _make_client()
            notes = client.list_notes(42)
        assert notes == [{"id": 1, "note": "first"}, {"id": 2, "note": "second"}]
        client.close()

    def test_list_notes_handles_missing_notes_field(self):
        with respx.mock:
            respx.get(f"{BASE}/api/documents/42/").mock(
                return_value=httpx.Response(200, json={"id": 42})
            )
            client = _make_client()
            assert client.list_notes(42) == []
        client.close()


class TestUpdateDocumentMetadataNotes:
    def test_update_document_metadata_supports_notes_replace(self):
        """Notes go through the notes endpoint: add the new note, delete the old."""
        with respx.mock:
            respx.get(f"{BASE}/api/documents/42/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "id": 42,
                        "notes": [{"id": 1, "note": "old"}, {"id": 5, "note": "older"}],
                    },
                )
            )
            delete_route = respx.delete(f"{BASE}/api/documents/42/notes/").mock(
                return_value=httpx.Response(204)
            )
            post_route = respx.post(f"{BASE}/api/documents/42/notes/").mock(
                return_value=httpx.Response(201, json={"id": 9, "note": "fresh"})
            )

            client = _make_client()
            client.update_document_metadata(42, notes="fresh")

        assert delete_route.call_count == 2
        assert post_route.called
        client.close()

    def test_update_document_metadata_notes_adds_before_deleting(self):
        """Adding first means a failure mid-operation never leaves zero notes."""
        request_methods: list[str] = []

        def _record(request: httpx.Request) -> httpx.Response:
            request_methods.append(request.method)
            if request.method == "POST":
                return httpx.Response(201, json={"id": 9, "note": "fresh"})
            return httpx.Response(204)

        with respx.mock:
            respx.get(f"{BASE}/api/documents/42/").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "id": 42,
                        "notes": [{"id": 1, "note": "old"}, {"id": 5, "note": "older"}],
                    },
                )
            )
            respx.post(f"{BASE}/api/documents/42/notes/").mock(side_effect=_record)
            respx.delete(f"{BASE}/api/documents/42/notes/").mock(side_effect=_record)

            client = _make_client()
            client.update_document_metadata(42, notes="fresh")

        assert request_methods == ["POST", "DELETE", "DELETE"]
        client.close()

    def test_update_document_metadata_notes_does_not_delete_the_new_note(self):
        """Only the snapshot of pre-existing note ids is deleted."""
        deleted_ids: list[str] = []

        def _record_delete(request: httpx.Request) -> httpx.Response:
            deleted_ids.append(request.url.params.get("id"))
            return httpx.Response(204)

        with respx.mock:
            respx.get(f"{BASE}/api/documents/42/").mock(
                return_value=httpx.Response(
                    200, json={"id": 42, "notes": [{"id": 1, "note": "old"}]}
                )
            )
            respx.post(f"{BASE}/api/documents/42/notes/").mock(
                return_value=httpx.Response(201, json={"id": 9, "note": "fresh"})
            )
            respx.delete(f"{BASE}/api/documents/42/notes/").mock(
                side_effect=_record_delete
            )

            client = _make_client()
            client.update_document_metadata(42, notes="fresh")

        assert deleted_ids == ["1"]
        client.close()

    def test_update_document_metadata_notes_empty_string_deletes_all(self):
        with respx.mock:
            respx.get(f"{BASE}/api/documents/42/").mock(
                return_value=httpx.Response(
                    200, json={"id": 42, "notes": [{"id": 1, "note": "old"}]}
                )
            )
            delete_route = respx.delete(f"{BASE}/api/documents/42/notes/").mock(
                return_value=httpx.Response(204)
            )
            post_route = respx.post(f"{BASE}/api/documents/42/notes/").mock(
                return_value=httpx.Response(201)
            )

            client = _make_client()
            client.update_document_metadata(42, notes="")

        assert delete_route.called
        assert not post_route.called
        client.close()

    def test_update_document_metadata_supports_asn(self):
        with respx.mock:
            route = respx.patch(f"{BASE}/api/documents/42/").mock(
                return_value=httpx.Response(200, json={"id": 42})
            )
            client = _make_client()
            client.update_document_metadata(42, archive_serial_number=12345)
        assert route.called
        body = json_mod.loads(route.calls[0].request.content)
        assert body == {"archive_serial_number": 12345}
        client.close()


class TestDownloadStream:
    """PaperlessClient.download_stream streams a document without buffering."""

    @staticmethod
    def _streaming_client(
        monkeypatch: pytest.MonkeyPatch,
        *,
        body: bytes,
        status_code: int = 200,
        content_type: str = "application/pdf",
    ) -> PaperlessClient:
        """Build a PaperlessClient whose httpx session is a MockTransport.

        The transport answers any request with *body*, *status_code* and
        *content_type*, so download_stream is exercised with no network.
        """
        settings = MagicMock()
        settings.PAPERLESS_URL = "https://paperless.example"
        settings.PAPERLESS_TOKEN = "tok"
        settings.REQUEST_TIMEOUT = 30
        settings.SELF_HOSTED_TLS_MIN_VERSION = "1.2"

        def _handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                status_code,
                content=body,
                headers={"Content-Type": content_type},
            )

        client = PaperlessClient(settings)
        # Replace the real httpx session with one backed by the mock
        # transport; close the original first so no socket leaks.
        client._client.close()
        client._client = httpx.Client(transport=httpx.MockTransport(_handler))
        return client

    def test_download_stream_yields_the_body(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pdf = b"%PDF-1.7\nfake pdf payload\n%%EOF"
        client = self._streaming_client(monkeypatch, body=pdf)
        try:
            assembled = b"".join(client.download_stream(100).body)
        finally:
            client.close()
        assert assembled == pdf

    def test_download_stream_returns_the_content_type(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = self._streaming_client(
            monkeypatch, body=b"%PDF-1.7", content_type="application/pdf"
        )
        try:
            stream = client.download_stream(100)
            content_type, chunks = stream.content_type, stream.body
            list(chunks)  # drain so the stream context closes cleanly
        finally:
            client.close()
        assert content_type == "application/pdf"

    def test_download_stream_defaults_content_type_when_absent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"%PDF-1.7")

        settings = MagicMock()
        settings.PAPERLESS_URL = "https://paperless.example"
        settings.PAPERLESS_TOKEN = "tok"
        settings.REQUEST_TIMEOUT = 30
        settings.SELF_HOSTED_TLS_MIN_VERSION = "1.2"
        client = PaperlessClient(settings)
        client._client.close()
        client._client = httpx.Client(transport=httpx.MockTransport(_handler))
        try:
            stream = client.download_stream(100)
            content_type, chunks = stream.content_type, stream.body
            list(chunks)
        finally:
            client.close()
        assert content_type == "application/pdf"

    def test_download_stream_forwards_range_and_returns_length_headers(self) -> None:
        """Range goes upstream uncompressed; status and range headers come back."""
        seen: list[httpx.Request] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(
                206,
                content=b"%PDF",
                headers={
                    "Content-Type": "application/pdf",
                    "Content-Length": "4",
                    "Content-Range": "bytes 0-3/40",
                },
            )

        settings = MagicMock()
        settings.PAPERLESS_URL = "https://paperless.example"
        settings.PAPERLESS_TOKEN = "tok"
        settings.REQUEST_TIMEOUT = 30
        settings.SELF_HOSTED_TLS_MIN_VERSION = "1.2"
        client = PaperlessClient(settings)
        client._client.close()
        client._client = httpx.Client(transport=httpx.MockTransport(_handler))

        stream = client.download_stream(100, "bytes=0-3")
        assert b"".join(stream.body) == b"%PDF"

        assert seen[0].headers["Range"] == "bytes=0-3"
        assert seen[0].headers["Accept-Encoding"] == "identity"
        assert stream.status_code == 206
        assert stream.headers["Content-Range"] == "bytes 0-3/40"
        assert stream.headers["Content-Length"] == "4"

    def _encoded_client(self, seen: list[httpx.Request]) -> PaperlessClient:
        """A client whose upstream gzips: a range answers 206, no range 200."""
        import gzip

        def _handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            ranged = "Range" in request.headers
            body = gzip.compress(b"%PDF" if ranged else b"%PDF-whole")
            headers = {
                "Content-Type": "application/pdf",
                "Content-Encoding": "gzip",
                "Content-Length": str(len(body)),
                "Accept-Ranges": "bytes",
            }
            if ranged:
                headers["Content-Range"] = "bytes 0-3/40"
            return httpx.Response(206 if ranged else 200, content=body, headers=headers)

        settings = MagicMock()
        settings.PAPERLESS_URL = "https://paperless.example"
        settings.PAPERLESS_TOKEN = "tok"
        settings.REQUEST_TIMEOUT = 30
        settings.SELF_HOSTED_TLS_MIN_VERSION = "1.2"
        client = PaperlessClient(settings)
        client._client.close()
        client._client = httpx.Client(transport=httpx.MockTransport(_handler))
        return client

    def test_an_encoded_upstream_reply_drops_the_length_it_cannot_keep(self) -> None:
        """iter_bytes decodes, so the upstream byte count no longer matches."""
        client = self._encoded_client([])

        stream = client.download_stream(100)

        assert b"".join(stream.body) == b"%PDF-whole"
        assert "Content-Length" not in stream.headers
        assert "Content-Range" not in stream.headers

    def test_an_encoded_upstream_range_reply_is_refetched_whole(self) -> None:
        """A decoded 206 slice cannot honour its Content-Range, so send the whole."""
        seen: list[httpx.Request] = []
        client = self._encoded_client(seen)

        stream = client.download_stream(100, "bytes=0-3")

        assert b"".join(stream.body) == b"%PDF-whole"
        assert stream.status_code == 200
        assert "Range" not in seen[-1].headers
        assert "Content-Range" not in stream.headers

    def test_download_stream_raises_on_404(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The error is raised by download_stream itself, before any iteration."""
        client = self._streaming_client(monkeypatch, body=b"not found", status_code=404)
        try:
            with pytest.raises(httpx.HTTPStatusError):
                client.download_stream(999)
        finally:
            client.close()

    def test_download_stream_makes_a_single_http_request(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Headers are read off the body stream; a probe GET would double the load."""
        requests: list[httpx.Request] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(200, content=b"%PDF-1.7\nbody\n%%EOF")

        settings = MagicMock()
        settings.PAPERLESS_URL = "https://paperless.example"
        settings.PAPERLESS_TOKEN = "tok"
        settings.REQUEST_TIMEOUT = 30
        settings.SELF_HOSTED_TLS_MIN_VERSION = "1.2"
        client = PaperlessClient(settings)
        client._client.close()
        client._client = httpx.Client(transport=httpx.MockTransport(_handler))
        try:
            list(client.download_stream(100).body)
        finally:
            client.close()
        assert len(requests) == 1


class TestThumbStream:
    """thumb_stream shares download_stream's contract, with its own endpoint and
    an image/jpeg default."""

    @staticmethod
    def _streaming_client(
        *,
        body: bytes,
        status_code: int = 200,
        content_type: str | None = "image/webp",
        requests: list[httpx.Request] | None = None,
    ) -> PaperlessClient:
        settings = MagicMock()
        settings.PAPERLESS_URL = "https://paperless.example"
        settings.PAPERLESS_TOKEN = "tok"
        settings.REQUEST_TIMEOUT = 30
        settings.SELF_HOSTED_TLS_MIN_VERSION = "1.2"

        def _handler(request: httpx.Request) -> httpx.Response:
            if requests is not None:
                requests.append(request)
            headers = {"Content-Type": content_type} if content_type else {}
            return httpx.Response(status_code, content=body, headers=headers)

        client = PaperlessClient(settings)
        client._client.close()
        client._client = httpx.Client(transport=httpx.MockTransport(_handler))
        return client

    def test_thumb_stream_yields_the_body(self) -> None:
        thumb = b"RIFF....WEBP fake thumbnail"
        client = self._streaming_client(body=thumb)
        try:
            _content_type, chunks = client.thumb_stream(100)
            assembled = b"".join(chunks)
        finally:
            client.close()
        assert assembled == thumb

    def test_thumb_stream_returns_the_content_type(self) -> None:
        client = self._streaming_client(body=b"img", content_type="image/webp")
        try:
            content_type, chunks = client.thumb_stream(100)
            list(chunks)
        finally:
            client.close()
        assert content_type == "image/webp"

    def test_thumb_stream_defaults_content_type_to_jpeg_when_absent(self) -> None:
        client = self._streaming_client(body=b"img", content_type=None)
        try:
            content_type, chunks = client.thumb_stream(100)
            list(chunks)
        finally:
            client.close()
        assert content_type == "image/jpeg"

    def test_thumb_stream_hits_the_thumb_endpoint(self) -> None:
        requests: list[httpx.Request] = []
        client = self._streaming_client(body=b"img", requests=requests)
        try:
            _content_type, chunks = client.thumb_stream(100)
            list(chunks)
        finally:
            client.close()
        assert len(requests) == 1
        assert requests[0].url.path == "/api/documents/100/thumb/"

    def test_thumb_stream_raises_on_404(self) -> None:
        client = self._streaming_client(body=b"nope", status_code=404)
        try:
            with pytest.raises(httpx.HTTPStatusError):
                client.thumb_stream(999)
        finally:
            client.close()
