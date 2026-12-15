"""Tests for the OCR worker's attempt count, page limit and size limit."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import anthropic
import httpx
import httpx2
import openai
import pytest

from appdb.connection import connect
from appdb.document_attempts import get_attempts, record_attempt
from appdb.document_errors import get_error, record_error
from appdb.schema import ensure_schema
from common.paperless import DocumentTooLargeError
from common.per_document import WriteBackOutcome
from ocr.born_digital import BornDigitalDecision
from ocr.image_converter import PageSource
from ocr.text_assembly import OCR_ERROR_MARKER, PageResult
from ocr.worker import MAX_OCR_ATTEMPTS, PAGE_TRIES, OcrProcessor
from tests.helpers.factories import make_document, make_settings_obj
from tests.helpers.mocks import make_mock_ocr_provider, make_stateful_paperless
from tests.unit.ocr.conftest import make_image

DOC_ID = 7
PRE_TAG = 443
POST_TAG = 444
ERROR_TAG = 552


@pytest.fixture
def app_db_path(tmp_path: Path) -> str:
    path = str(tmp_path / "app.db")
    conn = connect(path)
    ensure_schema(conn)
    conn.close()
    return path


def _processor(
    app_db_path: str, **overrides: Any
) -> tuple[OcrProcessor, dict[str, Any]]:
    fields: dict[str, Any] = {
        "APP_DB_PATH": app_db_path,
        "OCR_PROCESSING_TAG_ID": None,
        "OCR_MAX_PAGES": 0,
        "MAX_DOCUMENT_MB": 0,
    }
    settings = make_settings_obj(**(fields | overrides))
    doc = make_document(id=DOC_ID, tags=[PRE_TAG], content="existing text")
    client, state = make_stateful_paperless(doc)
    client.download_content.return_value = (b"data", "application/pdf")
    proc = OcrProcessor(doc, client, make_mock_ocr_provider(), settings)
    return proc, state


def _attempts(app_db_path: str) -> int:
    conn = connect(app_db_path)
    try:
        return get_attempts(conn, DOC_ID)
    finally:
        conn.close()


def _reason(app_db_path: str) -> str | None:
    conn = connect(app_db_path)
    try:
        error = get_error(conn, DOC_ID)
    finally:
        conn.close()
    return error.reason if error is not None else None


def _server_error(status: int) -> httpx.HTTPStatusError:
    return httpx.HTTPStatusError(
        f"{status}",
        request=httpx.Request("PATCH", "http://paperless/"),
        response=httpx.Response(status),
    )


def _fail_the_transcription_write(proc: OcrProcessor, error: Exception) -> None:
    """Make the transcription write raise *error*; the error-tag write still lands."""
    save = proc.paperless_client.update_document.side_effect

    def write(doc_id, content, tags):
        if POST_TAG in tags:
            raise error
        save(doc_id, content, tags)

    proc.paperless_client.update_document.side_effect = write


def _pages(count: int, expected: int | None = None) -> PageSource:
    return PageSource(
        images=[make_image() for _ in range(count)], expected_pages=expected
    )


class TestAttemptCount:
    def test_document_is_error_tagged_after_repeated_failed_attempts(self, app_db_path):
        proc, state = _processor(app_db_path)

        with patch("ocr.worker.open_page_source", side_effect=MemoryError) as opened:
            for _ in range(MAX_OCR_ATTEMPTS):
                with pytest.raises(MemoryError):
                    proc.process()
            assert ERROR_TAG not in state["tags"]

            assert proc.process() is None

        assert ERROR_TAG in state["tags"]
        assert opened.call_count == MAX_OCR_ATTEMPTS

    def test_a_failed_error_tag_write_retries_only_the_tag_write_next_time(
        self, app_db_path
    ):
        conn = connect(app_db_path)
        for _ in range(MAX_OCR_ATTEMPTS):
            record_attempt(conn, DOC_ID)
        conn.close()
        proc, state = _processor(app_db_path)
        proc.paperless_client.update_document_metadata.side_effect = _server_error(503)

        with patch("ocr.worker.open_page_source", return_value=_pages(1)):
            assert proc.process() is None
            assert proc.process() is None

        proc.ocr_provider.transcribe_image.assert_not_called()
        assert ERROR_TAG not in state["tags"]
        assert _attempts(app_db_path) > MAX_OCR_ATTEMPTS

    @pytest.mark.parametrize(
        "error",
        [
            httpx.ConnectError("refused"),
            httpx.ReadTimeout("slow"),
            httpx.HTTPStatusError(
                "unavailable",
                request=httpx.Request("GET", "http://paperless/"),
                response=httpx.Response(503),
            ),
            ConnectionResetError("reset"),
            openai.APIConnectionError(request=httpx.Request("POST", "http://llm/")),
            anthropic.APIConnectionError(
                request=httpx2.Request("POST", "https://api.anthropic.com/")
            ),
            anthropic.OverloadedError(
                "overloaded",
                response=httpx2.Response(
                    529, request=httpx2.Request("POST", "https://api.anthropic.com/")
                ),
                body=None,
            ),
        ],
        ids=["connect", "timeout", "5xx", "socket", "llm", "claude", "claude-busy"],
    )
    def test_an_outage_does_not_use_up_an_attempt(self, app_db_path, error):
        proc, state = _processor(app_db_path)
        proc.paperless_client.download_content.side_effect = error

        for _ in range(MAX_OCR_ATTEMPTS + 1):
            with pytest.raises(type(error)):
                proc.process()

        assert _attempts(app_db_path) == 0
        assert ERROR_TAG not in state["tags"]

    def test_a_document_left_queued_by_a_shutdown_does_not_use_up_an_attempt(
        self, app_db_path
    ):
        proc, state = _processor(app_db_path)
        proc.ocr_provider.transcribe_image.return_value = PageResult(
            OCR_ERROR_MARKER, ""
        )

        with (
            patch("ocr.worker.open_page_source", side_effect=lambda *a, **k: _pages(1)),
            patch("ocr.worker.is_shutdown_requested", return_value=True),
        ):
            for _ in range(MAX_OCR_ATTEMPTS + 1):
                assert proc.process() is None

        assert _attempts(app_db_path) == 0
        assert ERROR_TAG not in state["tags"]

    def test_a_worker_interrupted_by_a_signal_does_not_use_up_an_attempt(
        self, app_db_path
    ):
        proc, _ = _processor(app_db_path)

        with patch("ocr.worker.open_page_source", side_effect=KeyboardInterrupt):
            with pytest.raises(KeyboardInterrupt):
                proc.process()

        assert _attempts(app_db_path) == 0

    @pytest.mark.parametrize("how", ["error-tagged", "quarantined"])
    def test_a_document_the_worker_gives_up_on_starts_afresh_when_retried(
        self, app_db_path, how
    ):
        conn = connect(app_db_path)
        record_attempt(conn, DOC_ID)
        conn.close()
        proc, state = _processor(app_db_path, OCR_MAX_PAGES=2)
        if how == "error-tagged":
            pages = _pages(3)
        else:
            pages = _pages(1)
            save = proc.paperless_client.update_document.side_effect
            rejected = httpx.HTTPStatusError(
                "rejected",
                request=httpx.Request("PATCH", "http://paperless/"),
                response=httpx.Response(400),
            )

            def reject_the_transcription(doc_id, content, tags):
                # The error-tagging write that follows goes through.
                if POST_TAG in tags:
                    raise rejected
                save(doc_id, content, tags)

            proc.paperless_client.update_document.side_effect = reject_the_transcription

        with patch("ocr.worker.open_page_source", return_value=pages):
            proc.process()

        assert ERROR_TAG in state["tags"]
        assert _attempts(app_db_path) == 0

    def test_saved_document_clears_its_attempt_count(self, app_db_path):
        conn = connect(app_db_path)
        record_attempt(conn, DOC_ID)
        record_attempt(conn, DOC_ID)
        conn.close()
        proc, state = _processor(app_db_path)

        with patch("ocr.worker.open_page_source", return_value=_pages(1)):
            outcome = proc.process()

        assert outcome is WriteBackOutcome.SAVED
        assert _attempts(app_db_path) == 0


class TestIncompleteRender:
    @pytest.mark.parametrize(
        ("rendered", "expected"), [(1, 3), (0, 0)], ids=["part", "none"]
    )
    def test_incomplete_render_is_error_tagged_and_text_kept(
        self, app_db_path, rendered, expected
    ):
        proc, state = _processor(app_db_path)

        with patch(
            "ocr.worker.open_page_source", return_value=_pages(rendered, expected)
        ):
            outcome = proc.process()

        assert outcome is None
        assert ERROR_TAG in state["tags"]
        proc.paperless_client.update_document.assert_not_called()
        proc.ocr_provider.transcribe_image.assert_not_called()


class TestPageLimit:
    def test_document_over_page_limit_is_error_tagged_without_ocr(self, app_db_path):
        proc, state = _processor(app_db_path, OCR_MAX_PAGES=2)

        with patch("ocr.worker.open_page_source", return_value=_pages(3)):
            outcome = proc.process()

        assert outcome is None
        assert ERROR_TAG in state["tags"]
        proc.paperless_client.update_document.assert_not_called()
        proc.ocr_provider.transcribe_image.assert_not_called()

    def test_page_limit_is_handed_to_the_page_source_so_it_refuses_before_render(
        self, app_db_path
    ):
        proc, _ = _processor(app_db_path, OCR_MAX_PAGES=2)

        with patch("ocr.worker.open_page_source", return_value=_pages(1)) as opened:
            proc.process()

        assert opened.call_args.kwargs["max_pages"] == 2

    def test_document_at_page_limit_is_processed(self, app_db_path):
        proc, state = _processor(app_db_path, OCR_MAX_PAGES=2)

        with patch("ocr.worker.open_page_source", return_value=_pages(2)):
            outcome = proc.process()

        assert outcome is WriteBackOutcome.SAVED
        assert ERROR_TAG not in state["tags"]

    def test_born_digital_document_is_not_held_to_page_limit(self, app_db_path):
        proc, state = _processor(
            app_db_path, OCR_MAX_PAGES=1, OCR_SKIP_BORN_DIGITAL=True
        )
        proc.paperless_client.download_original.return_value = (
            b"data",
            "application/pdf",
        )

        with (
            patch(
                "ocr.worker.classify_original",
                return_value=BornDigitalDecision(True, "born-digital", {}),
            ),
            patch("ocr.worker.open_page_source", return_value=_pages(3)),
        ):
            outcome = proc.process()

        assert outcome is None
        assert ERROR_TAG not in state["tags"]
        assert POST_TAG in state["tags"]


class TestDownloadLimit:
    @pytest.mark.parametrize("download", ["download_content", "download_original"])
    def test_document_over_download_limit_is_error_tagged_and_text_kept(
        self, app_db_path, download
    ):
        proc, state = _processor(app_db_path, OCR_SKIP_BORN_DIGITAL=True)
        getattr(proc.paperless_client, download).side_effect = DocumentTooLargeError(5)
        proc.paperless_client.download_original.return_value = (b"data", "image/png")

        outcome = proc.process()

        assert outcome is None
        assert ERROR_TAG in state["tags"]
        proc.paperless_client.update_document.assert_not_called()
        proc.ocr_provider.transcribe_image.assert_not_called()


class TestWriteServerError:
    def test_a_server_error_on_the_write_uses_up_an_attempt(self, app_db_path):
        proc, state = _processor(app_db_path)
        _fail_the_transcription_write(proc, _server_error(500))

        with patch(
            "ocr.worker.open_page_source", side_effect=lambda *a, **k: _pages(1)
        ):
            for _ in range(MAX_OCR_ATTEMPTS):
                with pytest.raises(httpx.HTTPStatusError):
                    proc.process()
            assert ERROR_TAG not in state["tags"]

            assert proc.process() is None

        assert ERROR_TAG in state["tags"]
        assert _reason(app_db_path) == "attempts_exceeded"
        assert _attempts(app_db_path) == 0

    @pytest.mark.parametrize("status", [502, 503, 504])
    def test_a_proxy_error_on_the_write_does_not_use_up_an_attempt(
        self, app_db_path, status
    ):
        proc, _ = _processor(app_db_path)
        _fail_the_transcription_write(proc, _server_error(status))

        with patch("ocr.worker.open_page_source", return_value=_pages(1)):
            with pytest.raises(httpx.HTTPStatusError):
                proc.process()

        assert _attempts(app_db_path) == 0

    def test_a_dropped_connection_on_the_write_does_not_use_up_an_attempt(
        self, app_db_path
    ):
        proc, _ = _processor(app_db_path)
        _fail_the_transcription_write(proc, httpx.ConnectError("refused"))

        with patch("ocr.worker.open_page_source", return_value=_pages(1)):
            with pytest.raises(httpx.ConnectError):
                proc.process()

        assert _attempts(app_db_path) == 0

    def test_a_server_error_on_the_born_digital_tag_write_uses_up_an_attempt(
        self, app_db_path
    ):
        proc, _ = _processor(app_db_path, OCR_SKIP_BORN_DIGITAL=True)
        proc.paperless_client.download_original.return_value = (
            b"data",
            "application/pdf",
        )
        proc.paperless_client.update_document_metadata.side_effect = _server_error(500)

        with patch(
            "ocr.worker.classify_original",
            return_value=BornDigitalDecision(True, "born-digital", {}),
        ):
            with pytest.raises(httpx.HTTPStatusError):
                proc.process()

        assert _attempts(app_db_path) == 1


class TestFailingPages:
    def test_a_page_that_fails_once_is_retried_and_the_document_saved(
        self, app_db_path
    ):
        proc, state = _processor(app_db_path)
        proc.ocr_provider.transcribe_image.side_effect = [
            RuntimeError("page broke"),
            PageResult("Page text", "m"),
        ]

        with patch("ocr.worker.open_page_source", return_value=_pages(1)):
            outcome = proc.process()

        assert outcome is WriteBackOutcome.SAVED
        assert ERROR_TAG not in state["tags"]
        assert "Page text" in proc.paperless_client.update_document.call_args[0][1]

    def test_a_page_every_model_failed_once_is_retried_and_the_document_saved(
        self, app_db_path
    ):
        proc, state = _processor(app_db_path)
        proc.ocr_provider.transcribe_image.side_effect = [
            PageResult(proc.settings.REFUSAL_MARK, ""),
            PageResult("Page text", "m"),
        ]

        with patch("ocr.worker.open_page_source", return_value=_pages(1)):
            outcome = proc.process()

        assert outcome is WriteBackOutcome.SAVED
        assert ERROR_TAG not in state["tags"]
        assert "Page text" in proc.paperless_client.update_document.call_args[0][1]

    def test_a_page_that_keeps_failing_error_tags_and_keeps_the_old_content(
        self, app_db_path
    ):
        proc, state = _processor(app_db_path, PAGE_WORKERS=1)
        proc.ocr_provider.transcribe_image.side_effect = [
            PageResult("Page one", "m"),
            *[RuntimeError("page broke")] * PAGE_TRIES,
        ]

        with patch("ocr.worker.open_page_source", return_value=_pages(2)):
            outcome = proc.process()

        assert outcome is None
        assert ERROR_TAG in state["tags"]
        proc.paperless_client.update_document.assert_not_called()
        assert proc.ocr_provider.transcribe_image.call_count == 1 + PAGE_TRIES
        assert _reason(app_db_path) == "page_failed"

    def test_a_failing_page_during_shutdown_leaves_the_document_queued(
        self, app_db_path
    ):
        proc, state = _processor(app_db_path)
        proc.ocr_provider.transcribe_image.side_effect = RuntimeError("page broke")

        with (
            patch("ocr.worker.open_page_source", return_value=_pages(1)),
            patch("ocr.worker.is_shutdown_requested", return_value=True),
        ):
            assert proc.process() is None

        assert ERROR_TAG not in state["tags"]
        assert proc.ocr_provider.transcribe_image.call_count == 1
        assert _attempts(app_db_path) == 0


class TestRedactedPages:
    def test_a_page_that_quotes_a_redaction_marker_is_saved(self, app_db_path):
        proc, state = _processor(app_db_path)
        proc.ocr_provider.transcribe_image.return_value = PageResult(
            "Account holder: [REDACTED] at the address below", "m"
        )

        with patch("ocr.worker.open_page_source", return_value=_pages(1)):
            outcome = proc.process()

        assert outcome is WriteBackOutcome.SAVED
        assert ERROR_TAG not in state["tags"]

    def test_a_page_that_is_only_a_redaction_marker_is_error_tagged(self, app_db_path):
        proc, state = _processor(app_db_path, PAGE_WORKERS=1)
        proc.ocr_provider.transcribe_image.side_effect = [
            PageResult("Page one text", "m"),
            PageResult(" [REDACTED] ", "m"),
        ]

        with patch("ocr.worker.open_page_source", return_value=_pages(2)):
            outcome = proc.process()

        assert outcome is None
        assert ERROR_TAG in state["tags"]
        assert _reason(app_db_path) == "redacted_marker"


class TestErrorReasons:
    @pytest.mark.parametrize(
        ("pages", "overrides", "reason"),
        [
            (
                PageSource(images=[make_image()], expected_pages=3),
                {},
                "render_incomplete",
            ),
            (None, {"OCR_MAX_PAGES": 1}, "too_many_pages"),
        ],
        ids=["render", "pages"],
    )
    def test_a_document_that_cannot_be_paged_records_why(
        self, app_db_path, pages, overrides, reason
    ):
        proc, _ = _processor(app_db_path, **overrides)
        source = pages if pages is not None else _pages(2)

        with patch("ocr.worker.open_page_source", return_value=source):
            proc.process()

        assert _reason(app_db_path) == reason

    def test_an_oversized_download_records_why(self, app_db_path):
        proc, _ = _processor(app_db_path)
        proc.paperless_client.download_content.side_effect = DocumentTooLargeError(5)

        proc.process()

        assert _reason(app_db_path) == "too_large"

    def test_a_refused_transcription_records_why(self, app_db_path):
        proc, _ = _processor(app_db_path, REFUSAL_MARK="MODEL REFUSED TO TRANSCRIBE")
        proc.ocr_provider.transcribe_image.return_value = PageResult(
            "MODEL REFUSED TO TRANSCRIBE", ""
        )

        with patch("ocr.worker.open_page_source", return_value=_pages(1)):
            proc.process()

        assert _reason(app_db_path) == "refusal"

    def test_a_rejected_write_records_why(self, app_db_path):
        proc, _ = _processor(app_db_path)
        _fail_the_transcription_write(proc, _server_error(400))

        with patch("ocr.worker.open_page_source", return_value=_pages(1)):
            assert proc.process() is WriteBackOutcome.QUARANTINED

        assert _reason(app_db_path) == "paperless_rejected_4xx"

    def test_a_saved_document_forgets_an_earlier_reason(self, app_db_path):
        conn = connect(app_db_path)
        record_error(conn, DOC_ID, "ocr", "page_failed")
        conn.close()
        proc, _ = _processor(app_db_path)

        with patch("ocr.worker.open_page_source", return_value=_pages(1)):
            assert proc.process() is WriteBackOutcome.SAVED

        assert _reason(app_db_path) is None
