"""The classifier keeps edits made during the model call, caps its attempts and
records why it error-tagged a document."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest

from appdb.connection import connect
from appdb.document_attempts import get_attempts, record_attempt
from appdb.document_errors import get_error, record_error
from appdb.schema import ensure_schema
from classifier.constants import MAX_CLASSIFY_ATTEMPTS
from classifier.worker import ClassificationProcessor
from common.llm import ProviderUnavailable
from common.per_document import WriteBackOutcome
from tests.helpers.factories import make_classification_result
from tests.unit.classifier.conftest import make_doc_with_content, make_processor

DOC_ID = 1
ERROR_TAG = 552


@pytest.fixture(autouse=True)
def _claim():
    with (
        patch("classifier.worker.claim_processing_tag", return_value=True),
        patch("classifier.worker.release_processing_tag"),
    ):
        yield


@pytest.fixture
def app_db_path(tmp_path: Path) -> str:
    path = str(tmp_path / "app.db")
    conn = connect(path)
    ensure_schema(conn)
    conn.close()
    return path


def _http_status_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("PATCH", "http://paperless:8000/api/documents/1/")
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError(f"{status}", request=request, response=response)


def _processor(app_db_path: str, content: str = "Invoice 7 from Acme, 10 EUR."):
    doc = make_doc_with_content(content)
    proc = make_processor(doc=doc, settings_overrides={"APP_DB_PATH": app_db_path})
    proc.paperless_client.get_document.return_value = doc
    return proc


def _fail_classification_write(proc: ClassificationProcessor, status: int) -> None:
    """Make the classification PATCH fail; an error-tag write still succeeds."""

    def update(doc_id: int, **kwargs: Any) -> None:
        if "title" in kwargs:
            raise _http_status_error(status)

    proc.paperless_client.update_document_metadata.side_effect = update


def _written_tags(proc: ClassificationProcessor) -> set[int]:
    return set(proc.paperless_client.update_document_metadata.call_args.kwargs["tags"])


def _attempts(app_db_path: str) -> int:
    conn = connect(app_db_path)
    try:
        return get_attempts(conn, DOC_ID, stage="classifier")
    finally:
        conn.close()


def _reason(app_db_path: str) -> tuple[str, str, str] | None:
    conn = connect(app_db_path)
    try:
        error = get_error(conn, DOC_ID)
    finally:
        conn.close()
    return None if error is None else (error.stage, error.reason, error.detail)


class TestEditsDuringTheModelCall:
    def test_a_tag_and_field_the_user_adds_meanwhile_are_kept(self):
        doc = make_doc_with_content("Invoice 7 from Acme, 10 EUR.", tags=[443])
        edited = {
            **doc,
            "tags": [443, 999],
            "custom_fields": [{"field": 3, "value": "user note"}],
        }
        proc = make_processor(
            doc=doc, settings_overrides={"CLASSIFY_PERSON_FIELD_ID": 7}
        )
        reads = [doc, edited]
        proc.paperless_client.get_document.side_effect = lambda _id: (
            reads.pop(0) if len(reads) > 1 else reads[0]
        )
        proc.classifier.classify_text.return_value = (
            make_classification_result(person="Jane Roe"),
            "model",
        )

        assert proc.process() is WriteBackOutcome.SAVED

        kwargs = proc.paperless_client.update_document_metadata.call_args.kwargs
        assert 999 in kwargs["tags"]
        assert {"field": 3, "value": "user note"} in kwargs["custom_fields"]
        assert {"field": 7, "value": "Jane Roe"} in kwargs["custom_fields"]

    def test_a_tag_and_field_the_user_removes_meanwhile_stay_removed(self):
        doc = {
            **make_doc_with_content("Invoice 7 from Acme, 10 EUR.", tags=[443, 999]),
            "custom_fields": [{"field": 3, "value": "user note"}],
        }
        edited = {**doc, "tags": [443], "custom_fields": []}
        proc = make_processor(
            doc=doc, settings_overrides={"CLASSIFY_PERSON_FIELD_ID": 7}
        )
        reads = [doc, edited]
        proc.paperless_client.get_document.side_effect = lambda _id: (
            reads.pop(0) if len(reads) > 1 else reads[0]
        )
        proc.classifier.classify_text.return_value = (
            make_classification_result(person="Jane Roe"),
            "model",
        )

        assert proc.process() is WriteBackOutcome.SAVED

        kwargs = proc.paperless_client.update_document_metadata.call_args.kwargs
        assert 999 not in kwargs["tags"]
        assert [f["field"] for f in kwargs["custom_fields"]] == [7]

    @pytest.mark.parametrize(
        ("result", "write_status"),
        [
            ((None, ""), None),
            ((make_classification_result(document_type="Other"), "model"), None),
            ((make_classification_result(), "model"), 400),
        ],
        ids=["empty-result", "generic-type", "rejected-write"],
    )
    def test_an_error_tag_after_the_model_call_keeps_a_tag_added_meanwhile(
        self, result, write_status
    ):
        doc = make_doc_with_content("Invoice 7 from Acme, 10 EUR.", tags=[443])
        edited = {**doc, "tags": [443, 999]}
        proc = make_processor(doc=doc)
        reads = [doc, edited]
        proc.paperless_client.get_document.side_effect = lambda _id: (
            reads.pop(0) if len(reads) > 1 else reads[0]
        )
        proc.classifier.classify_text.return_value = result
        if write_status is not None:
            _fail_classification_write(proc, write_status)

        proc.process()

        assert {ERROR_TAG, 999} <= _written_tags(proc)

    def test_a_failed_re_read_still_writes_the_classification(self):
        doc = make_doc_with_content("Invoice 7 from Acme, 10 EUR.", tags=[443])
        proc = make_processor(doc=doc)
        reads: list[Any] = [doc, httpx.ConnectError("down")]

        def get_document(_id: int) -> dict:
            item = reads.pop(0) if reads else doc
            if isinstance(item, Exception):
                raise item
            return item

        proc.paperless_client.get_document.side_effect = get_document

        assert proc.process() is WriteBackOutcome.SAVED
        assert {301, 302} <= _written_tags(proc)


class TestAttemptCap:
    def test_a_write_that_keeps_failing_with_5xx_is_error_tagged_after_the_cap(
        self, app_db_path
    ):
        for _ in range(MAX_CLASSIFY_ATTEMPTS):
            proc = _processor(app_db_path)
            _fail_classification_write(proc, 500)
            with pytest.raises(httpx.HTTPStatusError):
                proc.process()

        last = _processor(app_db_path)
        assert last.process() is None

        last.classifier.classify_text.assert_not_called()
        assert ERROR_TAG in _written_tags(last)
        stage, reason, _ = _reason(app_db_path) or ("", "", "")
        assert (stage, reason) == ("classifier", "attempts_exceeded")
        # The document starts afresh if someone queues it again.
        assert _attempts(app_db_path) == 0

    def test_a_failed_error_tag_write_retries_only_the_tag_write_next_time(
        self, app_db_path
    ):
        conn = connect(app_db_path)
        for _ in range(MAX_CLASSIFY_ATTEMPTS):
            record_attempt(conn, DOC_ID, stage="classifier")
        conn.close()

        for _ in range(2):
            proc = _processor(app_db_path)
            proc.paperless_client.update_document_metadata.side_effect = (
                _http_status_error(503)
            )
            assert proc.process() is None
            proc.classifier.classify_text.assert_not_called()

        assert _attempts(app_db_path) > MAX_CLASSIFY_ATTEMPTS

    @pytest.mark.parametrize("status", [502, 503, 504])
    def test_a_proxy_error_on_the_write_does_not_count(self, app_db_path, status):
        proc = _processor(app_db_path)
        _fail_classification_write(proc, status)

        with pytest.raises(httpx.HTTPStatusError):
            proc.process()

        assert _attempts(app_db_path) == 0

    def test_a_server_error_creating_a_correspondent_does_not_count(self, app_db_path):
        proc = _processor(app_db_path)
        proc.taxonomy_cache.get_or_create_correspondent_id.side_effect = (
            _http_status_error(500)
        )

        with pytest.raises(httpx.HTTPStatusError):
            proc.process()

        assert _attempts(app_db_path) == 0

    def test_a_provider_outage_does_not_count(self, app_db_path, monkeypatch):
        # A pause that never holds documents back, so every run reaches the model.
        monkeypatch.setattr(
            "classifier.worker._outage_pause", MagicMock(active=lambda: False)
        )
        for _ in range(MAX_CLASSIFY_ATTEMPTS + 1):
            proc = _processor(app_db_path)
            proc.classifier.classify_text.side_effect = ProviderUnavailable(
                "openai", "out of credit or quota"
            )
            assert proc.process() is None
            proc.classifier.classify_text.assert_called_once()

        assert _attempts(app_db_path) == 0

    def test_paperless_unreachable_on_write_does_not_count(self, app_db_path):
        proc = _processor(app_db_path)
        proc.paperless_client.update_document_metadata.side_effect = httpx.ConnectError(
            "down"
        )

        with pytest.raises(httpx.ConnectError):
            proc.process()

        assert _attempts(app_db_path) == 0

    def test_a_saved_document_forgets_its_attempts_and_old_error(self, app_db_path):
        conn = connect(app_db_path)
        record_attempt(conn, DOC_ID, stage="classifier")
        record_error(conn, DOC_ID, "classifier", "empty_result")
        conn.close()

        assert _processor(app_db_path).process() is WriteBackOutcome.SAVED

        assert _attempts(app_db_path) == 0
        assert _reason(app_db_path) is None


class TestErrorReasons:
    def test_a_refused_transcription_is_recorded_as_a_refusal(self, app_db_path):
        proc = _processor(app_db_path, content="MODEL REFUSED TO TRANSCRIBE")

        proc.process()

        assert ERROR_TAG in _written_tags(proc)
        assert _reason(app_db_path)[:2] == ("classifier", "refusal")  # type: ignore[index]

    def test_an_empty_model_result_is_recorded(self, app_db_path):
        proc = _processor(app_db_path)
        proc.classifier.classify_text.return_value = (None, "")

        proc.process()

        assert _reason(app_db_path)[:2] == ("classifier", "empty_result")  # type: ignore[index]

    def test_a_generic_document_type_is_recorded_without_document_text(
        self, app_db_path
    ):
        content = "Private letter to Jane Roe about her loan."
        proc = _processor(app_db_path, content=content)
        proc.classifier.classify_text.return_value = (
            make_classification_result(document_type="Document"),
            "model",
        )

        proc.process()

        stage, reason, detail = _reason(app_db_path) or ("", "", "")
        assert (stage, reason) == ("classifier", "generic_type")
        assert detail
        assert "Jane Roe" not in detail

    def test_a_rejected_write_is_recorded_with_its_status(self, app_db_path):
        proc = _processor(app_db_path)
        _fail_classification_write(proc, 400)

        assert proc.process() is WriteBackOutcome.QUARANTINED

        stage, reason, detail = _reason(app_db_path) or ("", "", "")
        assert (stage, reason) == ("classifier", "paperless_rejected_4xx")
        assert "400" in detail
