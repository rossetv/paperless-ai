"""Tests for the OCR worker's attempt count, page limit and size limit."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from appdb.connection import connect
from appdb.document_attempts import get_attempts, record_attempt
from appdb.schema import ensure_schema
from common.paperless import DocumentTooLargeError
from common.per_document import WriteBackOutcome
from ocr.born_digital import BornDigitalDecision
from ocr.image_converter import PageSource
from ocr.worker import MAX_OCR_ATTEMPTS, OcrProcessor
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


def _pages(count: int, expected: int | None = None) -> PageSource:
    return PageSource(
        images=[make_image() for _ in range(count)], expected_pages=expected
    )


class TestAttemptCount:
    def test_document_is_error_tagged_after_repeated_failed_attempts(self, app_db_path):
        proc, state = _processor(app_db_path)
        proc.paperless_client.download_content.side_effect = OSError("unreachable")

        for _ in range(MAX_OCR_ATTEMPTS):
            with pytest.raises(OSError):
                proc.process()
        assert ERROR_TAG not in state["tags"]

        assert proc.process() is None

        assert ERROR_TAG in state["tags"]
        assert proc.paperless_client.download_content.call_count == MAX_OCR_ATTEMPTS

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
