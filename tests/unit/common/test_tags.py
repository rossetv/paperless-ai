"""Tests for common.tags."""

from __future__ import annotations

from unittest.mock import MagicMock

import httpx
import pytest

from appdb.connection import connect
from appdb.document_errors import get_error
from appdb.schema import ensure_schema

from common.tags import (
    clean_pipeline_tags,
    extract_tags,
    finalise_document_with_error,
    get_latest_tags,
    release_processing_tag,
    remove_stale_queue_tag,
)
from tests.helpers.factories import make_settings_obj


def _http_status_error(status: int) -> httpx.HTTPStatusError:
    """Build an ``httpx.HTTPStatusError`` carrying *status*."""
    request = httpx.Request("PATCH", "http://paperless:8000/api/documents/1/")
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError(f"{status}", request=request, response=response)


class TestExtractTags:
    def test_returns_set_of_ints_from_doc_tags(self):
        doc = {"tags": [1, 2, 3]}

        result = extract_tags(doc, doc_id=1, context="test")

        assert result == {1, 2, 3}

    def test_returns_empty_set_when_tags_key_missing(self):
        doc = {"id": 1, "title": "No tags key"}

        result = extract_tags(doc, doc_id=1, context="test")

        assert result == set()

    def test_returns_empty_set_when_tags_is_none(self):
        doc = {"tags": None}

        result = extract_tags(doc, doc_id=1, context="test")

        assert result == set()

    def test_returns_empty_set_when_tags_is_not_a_list(self):
        doc = {"tags": "not-a-list"}

        result = extract_tags(doc, doc_id=1, context="test")

        assert result == set()

    def test_handles_empty_list(self):
        doc = {"tags": []}

        result = extract_tags(doc, doc_id=1, context="test")

        assert result == set()

    def test_returns_set_preserving_unique_ids(self):
        doc = {"tags": [5, 5, 10]}

        result = extract_tags(doc, doc_id=1, context="test")

        assert result == {5, 10}


class TestGetLatestTags:
    def test_fetches_fresh_document_and_extracts_tags(self):
        client = MagicMock()
        client.get_document.return_value = {"tags": [10, 20]}

        result = get_latest_tags(client, doc_id=42)

        client.get_document.assert_called_once_with(42)
        assert result == {10, 20}

    def test_falls_back_to_fallback_doc_on_exception(self):
        client = MagicMock()
        client.get_document.side_effect = ConnectionError("network down")
        fallback = {"tags": [99, 100]}

        result = get_latest_tags(client, doc_id=42, fallback_doc=fallback)

        assert result == {99, 100}

    def test_returns_empty_set_when_exception_and_no_fallback(self):
        client = MagicMock()
        client.get_document.side_effect = ConnectionError("network down")

        result = get_latest_tags(client, doc_id=42)

        assert result == set()

    def test_returns_empty_set_when_exception_and_fallback_is_none(self):
        client = MagicMock()
        client.get_document.side_effect = OSError("fail")

        result = get_latest_tags(client, doc_id=42, fallback_doc=None)

        assert result == set()


class TestRemoveStaleQueueTag:
    def test_removes_pre_tag_id_from_tags_and_updates(self):
        client = MagicMock()
        tags = {10, 20, 30}
        pre_tag_id = 10

        remove_stale_queue_tag(client, doc_id=1, tags=tags, pre_tag_id=pre_tag_id)

        call_args = client.update_document_metadata.call_args
        assert pre_tag_id not in call_args.kwargs["tags"]

    def test_also_removes_processing_tag_id_when_provided(self):
        client = MagicMock()
        tags = {10, 20, 30}

        remove_stale_queue_tag(
            client,
            doc_id=1,
            tags=tags,
            pre_tag_id=10,
            processing_tag_id=20,
        )

        call_args = client.update_document_metadata.call_args
        updated_tags = set(call_args.kwargs["tags"])
        assert 10 not in updated_tags
        assert 20 not in updated_tags
        assert 30 in updated_tags

    def test_handles_api_error_gracefully(self):
        client = MagicMock()
        client.update_document_metadata.side_effect = ConnectionError("API error")
        tags = {10, 20}

        remove_stale_queue_tag(client, doc_id=1, tags=tags, pre_tag_id=10)

        client.update_document_metadata.assert_called_once()

    def test_does_not_mutate_original_tags_set(self):
        client = MagicMock()
        original_tags = {10, 20, 30}
        tags_copy = set(original_tags)

        remove_stale_queue_tag(client, doc_id=1, tags=original_tags, pre_tag_id=10)

        assert original_tags == tags_copy


class TestReleaseProcessingTag:
    def test_does_nothing_when_tag_id_is_none(self):
        client = MagicMock()

        release_processing_tag(client, doc_id=1, tag_id=None, purpose="test")

        client.get_document.assert_not_called()
        client.update_document_metadata.assert_not_called()

    def test_removes_tag_when_present_in_document(self):
        client = MagicMock()
        client.get_document.return_value = {"tags": [50, 60, 70]}
        tag_to_remove = 60

        release_processing_tag(client, doc_id=1, tag_id=tag_to_remove, purpose="test")

        call_args = client.update_document_metadata.call_args
        updated_tags = set(call_args.kwargs["tags"])
        assert tag_to_remove not in updated_tags
        assert 50 in updated_tags
        assert 70 in updated_tags

    def test_does_nothing_when_tag_not_present_in_document(self):
        client = MagicMock()
        client.get_document.return_value = {"tags": [50, 70]}

        release_processing_tag(client, doc_id=1, tag_id=999, purpose="test")

        client.update_document_metadata.assert_not_called()

    def test_handles_refresh_exception_gracefully(self):
        client = MagicMock()
        client.get_document.side_effect = ConnectionError("fail")

        release_processing_tag(client, doc_id=1, tag_id=50, purpose="test")

        client.update_document_metadata.assert_not_called()

    def test_handles_update_exception_gracefully(self):
        client = MagicMock()
        client.get_document.return_value = {"tags": [50, 60]}
        client.update_document_metadata.side_effect = ConnectionError("patch fail")

        release_processing_tag(client, doc_id=1, tag_id=50, purpose="test")

        client.update_document_metadata.assert_called_once()


class TestCleanPipelineTags:
    def test_removes_pre_post_and_classify_pre_tag_ids(self):
        settings = make_settings_obj(
            PRE_TAG_ID=1,
            POST_TAG_ID=2,
            CLASSIFY_PRE_TAG_ID=3,
            OCR_PROCESSING_TAG_ID=None,
            CLASSIFY_PROCESSING_TAG_ID=None,
            CLASSIFY_POST_TAG_ID=None,
            ERROR_TAG_ID=None,
        )
        tags = {1, 2, 3, 100, 200}

        result = clean_pipeline_tags(tags, settings)

        assert result == {100, 200}

    def test_removes_optional_tags_when_configured(self):
        settings = make_settings_obj(
            PRE_TAG_ID=1,
            POST_TAG_ID=2,
            CLASSIFY_PRE_TAG_ID=3,
            OCR_PROCESSING_TAG_ID=10,
            CLASSIFY_PROCESSING_TAG_ID=11,
            CLASSIFY_POST_TAG_ID=12,
            ERROR_TAG_ID=13,
        )
        tags = {1, 2, 3, 10, 11, 12, 13, 500}

        result = clean_pipeline_tags(tags, settings)

        assert result == {500}

    def test_skips_optional_tags_when_none(self):
        settings = make_settings_obj(
            PRE_TAG_ID=1,
            POST_TAG_ID=2,
            CLASSIFY_PRE_TAG_ID=3,
            OCR_PROCESSING_TAG_ID=None,
            CLASSIFY_PROCESSING_TAG_ID=None,
            CLASSIFY_POST_TAG_ID=None,
            ERROR_TAG_ID=None,
        )
        tags = {1, 2, 3, 42}

        result = clean_pipeline_tags(tags, settings)

        assert result == {42}

    def test_preserves_user_assigned_tags(self):
        settings = make_settings_obj(
            PRE_TAG_ID=1,
            POST_TAG_ID=2,
            CLASSIFY_PRE_TAG_ID=3,
            OCR_PROCESSING_TAG_ID=None,
            CLASSIFY_PROCESSING_TAG_ID=None,
            CLASSIFY_POST_TAG_ID=None,
            ERROR_TAG_ID=None,
        )
        user_tags = {800, 900, 1000}
        tags = {1, 2, 3} | user_tags

        result = clean_pipeline_tags(tags, settings)

        assert result == user_tags

    def test_returns_new_set_does_not_mutate_original(self):
        settings = make_settings_obj(
            PRE_TAG_ID=1,
            POST_TAG_ID=2,
            CLASSIFY_PRE_TAG_ID=3,
            OCR_PROCESSING_TAG_ID=None,
            CLASSIFY_PROCESSING_TAG_ID=None,
            CLASSIFY_POST_TAG_ID=None,
            ERROR_TAG_ID=None,
        )
        original = {1, 2, 3, 42}
        original_copy = set(original)

        result = clean_pipeline_tags(original, settings)

        assert original == original_copy
        assert result is not original

    def test_skips_optional_tags_when_zero(self):
        # 0 is falsy, so it is treated like None.
        settings = make_settings_obj(
            PRE_TAG_ID=1,
            POST_TAG_ID=2,
            CLASSIFY_PRE_TAG_ID=3,
            OCR_PROCESSING_TAG_ID=0,
            CLASSIFY_PROCESSING_TAG_ID=0,
            CLASSIFY_POST_TAG_ID=0,
            ERROR_TAG_ID=0,
        )
        tags = {1, 2, 3, 42}

        result = clean_pipeline_tags(tags, settings)

        assert result == {42}


class TestFinaliseDocumentWithError:
    """finalise_document_with_error must always de-queue the document.

    If applying the error tag fails (a deleted ERROR_TAG_ID is a permanent 4xx),
    the fallback strips the pipeline tags without it; otherwise the document
    would be reprocessed forever, re-spending LLM tokens.
    """

    def _settings(self, **overrides):
        base = dict(
            PRE_TAG_ID=443,
            POST_TAG_ID=444,
            CLASSIFY_PRE_TAG_ID=445,
            OCR_PROCESSING_TAG_ID=None,
            CLASSIFY_PROCESSING_TAG_ID=None,
            CLASSIFY_POST_TAG_ID=None,
            ERROR_TAG_ID=552,
        )
        base.update(overrides)
        return make_settings_obj(**base)

    def test_applies_error_tag_on_the_happy_path(self):
        client = MagicMock()
        settings = self._settings()

        finalise_document_with_error(client, 1, {443, 100}, settings)

        client.update_document_metadata.assert_called_once()
        tags = client.update_document_metadata.call_args.kwargs["tags"]
        assert tags == {100, 552}

    def test_falls_back_to_stripping_tags_when_error_tag_rejected(self):
        client = MagicMock()
        # First write (with the error tag) is rejected 400; the fallback
        # (pipeline tags stripped, no error tag) then succeeds.
        client.update_document_metadata.side_effect = [_http_status_error(400), None]
        settings = self._settings()

        finalise_document_with_error(client, 1, {443, 100}, settings)

        assert client.update_document_metadata.call_count == 2
        first = client.update_document_metadata.call_args_list[0].kwargs["tags"]
        second = client.update_document_metadata.call_args_list[1].kwargs["tags"]
        assert 552 in first  # attempted with the error tag
        assert second == {100}  # fallback: queue tag gone, no error tag

    def test_no_fallback_when_error_tag_unconfigured(self):
        client = MagicMock()
        client.update_document_metadata.side_effect = _http_status_error(400)
        settings = self._settings(ERROR_TAG_ID=None)

        finalise_document_with_error(client, 1, {443, 100}, settings)

        # Nothing to fall back to — the payload already had no error tag.
        client.update_document_metadata.assert_called_once()

    def test_fallback_uses_update_document_when_content_supplied(self):
        client = MagicMock()
        client.update_document.side_effect = [_http_status_error(400), None]
        settings = self._settings()

        finalise_document_with_error(
            client, 1, {443, 100}, settings, content="ocr text"
        )

        assert client.update_document.call_count == 2
        second_tags = client.update_document.call_args_list[1][0][2]
        assert second_tags == {100}

    def test_both_writes_failing_leaves_document_queued(self):
        client = MagicMock()
        client.update_document_metadata.side_effect = _http_status_error(503)
        settings = self._settings()

        # Must not raise — finalisation is best-effort.
        finalise_document_with_error(client, 1, {443, 100}, settings)

        assert client.update_document_metadata.call_count == 2

    @pytest.mark.parametrize(
        ("side_effect", "error_tag", "finalised"),
        [
            (None, 552, True),
            ([_http_status_error(400), None], 552, True),
            (_http_status_error(503), 552, False),
            (_http_status_error(503), None, False),
        ],
        ids=["tagged", "fallback-dequeued", "both-failed", "no-error-tag-failed"],
    )
    def test_reports_whether_the_document_left_the_queue(
        self, side_effect, error_tag, finalised
    ):
        client = MagicMock()
        client.update_document_metadata.side_effect = side_effect

        result = finalise_document_with_error(
            client, 1, {443, 100}, self._settings(ERROR_TAG_ID=error_tag)
        )

        assert result is finalised


class TestFinaliseRecordsReason:
    def _settings(self, db_path):
        return make_settings_obj(
            PRE_TAG_ID=443,
            POST_TAG_ID=444,
            CLASSIFY_PRE_TAG_ID=445,
            OCR_PROCESSING_TAG_ID=None,
            CLASSIFY_PROCESSING_TAG_ID=None,
            CLASSIFY_POST_TAG_ID=None,
            ERROR_TAG_ID=552,
            APP_DB_PATH=str(db_path),
        )

    def _db(self, tmp_path):
        path = tmp_path / "app.db"
        conn = connect(str(path))
        ensure_schema(conn)
        return path, conn

    def test_records_reason_and_detail(self, tmp_path):
        path, conn = self._db(tmp_path)

        finalise_document_with_error(
            MagicMock(),
            7,
            {443},
            self._settings(path),
            reason="refusal",
            stage="ocr",
            detail="Every model declined to transcribe the document.",
        )

        row = get_error(conn, 7)
        assert (row.stage, row.reason) == ("ocr", "refusal")
        assert row.detail == "Every model declined to transcribe the document."

    def test_no_reason_writes_no_row(self, tmp_path):
        path, conn = self._db(tmp_path)

        finalise_document_with_error(MagicMock(), 7, {443}, self._settings(path))

        assert get_error(conn, 7) is None

    def test_missing_app_db_never_raises(self, tmp_path):
        client = MagicMock()

        finalise_document_with_error(
            client,
            7,
            {443},
            self._settings(tmp_path / "absent.db"),
            reason="refusal",
            stage="ocr",
        )

        client.update_document_metadata.assert_called_once()
        assert not (tmp_path / "absent.db").exists()

    def test_no_row_when_the_error_tag_is_not_applied(self, tmp_path):
        path, conn = self._db(tmp_path)
        client = MagicMock()
        client.update_document_metadata.side_effect = _http_status_error(400)

        finalise_document_with_error(
            client, 7, {443}, self._settings(path), reason="refusal", stage="ocr"
        )

        assert get_error(conn, 7) is None

    def test_reason_is_recorded_when_only_the_fallback_write_lands(self, tmp_path):
        path, conn = self._db(tmp_path)
        client = MagicMock()
        client.update_document_metadata.side_effect = [_http_status_error(400), None]

        finalise_document_with_error(
            client, 7, {443}, self._settings(path), reason="refusal", stage="ocr"
        )

        assert get_error(conn, 7).reason == "refusal"
