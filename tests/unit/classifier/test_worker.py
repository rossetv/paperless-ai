"""Tests for the classifier.worker ``ClassificationProcessor.process()`` lifecycle."""

from __future__ import annotations

from unittest.mock import patch

import httpx
import pytest
import structlog

from common.per_document import WriteBackOutcome
from tests.helpers.factories import make_classification_result
from tests.unit.classifier.conftest import make_doc_with_content, make_processor


def _http_status_error(status: int) -> httpx.HTTPStatusError:
    """Build an ``httpx.HTTPStatusError`` carrying *status*."""
    request = httpx.Request("PATCH", "http://paperless:8000/api/documents/1/")
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError(f"{status}", request=request, response=response)


class TestProcessHappyPath:
    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_applies_metadata(self, mock_release, mock_claim):
        doc = make_doc_with_content("Invoice from Acme Corp. Total: $100.")
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = doc

        outcome = proc.process()

        assert outcome is WriteBackOutcome.SAVED
        proc.paperless_client.update_document_metadata.assert_called()
        update_call = proc.paperless_client.update_document_metadata.call_args
        assert update_call.kwargs.get("title") or update_call[1].get("title")

    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_resolves_correspondent(self, mock_release, mock_claim):
        doc = make_doc_with_content("text")
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = doc

        proc.process()

        proc.taxonomy_cache.get_or_create_correspondent_id.assert_called_once_with(
            "Acme Corp"
        )

    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_resolves_document_type(self, mock_release, mock_claim):
        doc = make_doc_with_content("text")
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = doc

        proc.process()

        proc.taxonomy_cache.get_or_create_document_type_id.assert_called_once_with(
            "Invoice"
        )

    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_resolves_tags(self, mock_release, mock_claim):
        doc = make_doc_with_content("text")
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = doc

        proc.process()

        proc.taxonomy_cache.get_or_create_tag_ids.assert_called_once()

    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_skips_correspondent_resolution_when_empty(self, mock_release, mock_claim):
        result = make_classification_result(correspondent="")
        doc = make_doc_with_content("text")
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = doc
        proc.classifier.classify_text.return_value = (result, "model")

        proc.process()

        proc.taxonomy_cache.get_or_create_correspondent_id.assert_not_called()

    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    @patch("classifier.worker.normalise_language", return_value="en")
    def test_normalises_language(self, mock_norm, mock_release, mock_claim):
        doc = make_doc_with_content("text")
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = doc

        proc.process()

        mock_norm.assert_called_once()
        update_call = proc.paperless_client.update_document_metadata.call_args
        assert update_call.kwargs.get("language") == "en"

    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_includes_post_tag(self, mock_release, mock_claim):
        doc = make_doc_with_content("text")
        proc = make_processor(
            doc=doc,
            settings_overrides={"CLASSIFY_POST_TAG_ID": 555},
        )
        proc.paperless_client.get_document.return_value = doc

        proc.process()

        update_call = proc.paperless_client.update_document_metadata.call_args
        final_tags = update_call.kwargs.get("tags") or update_call[1].get("tags")
        assert 555 in final_tags


class TestProcessEarlyExits:
    """Conditions that make process() exit before LLM classification."""

    @patch("classifier.worker.claim_processing_tag", return_value=False)
    @patch("classifier.worker.release_processing_tag")
    def test_claim_failure_skips_classification(self, mock_release, mock_claim):
        doc = make_doc_with_content("text")
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = doc

        proc.process()

        proc.classifier.classify_text.assert_not_called()

    @patch("classifier.worker.claim_processing_tag", return_value=False)
    @patch("classifier.worker.release_processing_tag")
    def test_claim_failure_does_not_release_tag(self, mock_release, mock_claim):
        doc = make_doc_with_content("text")
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = doc

        proc.process()

        mock_release.assert_not_called()

    @patch("classifier.worker.release_processing_tag")
    def test_skips_when_error_tag_present(self, mock_release):
        doc = make_doc_with_content("text", tags=[443, 552])
        proc = make_processor(doc=doc, settings_overrides={"ERROR_TAG_ID": 552})
        proc.paperless_client.get_document.return_value = doc

        proc.process()

        proc.classifier.classify_text.assert_not_called()
        # ERROR_TAG_ID must survive the pipeline-tag strip so the document
        # remains quarantined and does not re-enter classification.
        proc.paperless_client.update_document_metadata.assert_called()
        tags = proc.paperless_client.update_document_metadata.call_args.kwargs.get(
            "tags"
        )
        assert 552 in tags

    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_empty_content_requeues(self, mock_release, mock_claim):
        doc = make_doc_with_content("")
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = doc

        proc.process()

        proc.classifier.classify_text.assert_not_called()
        proc.paperless_client.update_document_metadata.assert_called()
        tags = proc.paperless_client.update_document_metadata.call_args.kwargs.get(
            "tags"
        )
        assert 443 in tags  # PRE_TAG_ID — document was requeued for OCR

    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_whitespace_content_requeues(self, mock_release, mock_claim):
        doc = make_doc_with_content("   \n\t  ")
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = doc

        proc.process()

        proc.classifier.classify_text.assert_not_called()

    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    @patch("classifier.worker.content_error_reason", return_value="refusal")
    def test_refusal_content_finalises_with_error(
        self, mock_needs, mock_release, mock_claim
    ):
        doc = make_doc_with_content("I'm sorry, I can't assist with that.")
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = doc

        proc.process()

        proc.paperless_client.update_document_metadata.assert_called()


class TestProcessErrorPaths:
    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_none_result_finalises_with_error(self, mock_release, mock_claim):
        doc = make_doc_with_content("valid content")
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = doc
        proc.classifier.classify_text.return_value = (None, "")

        proc.process()

        proc.paperless_client.update_document_metadata.assert_called()
        tags = proc.paperless_client.update_document_metadata.call_args.kwargs.get(
            "tags"
        )
        assert 552 in tags  # ERROR_TAG_ID

    @patch("classifier.worker.is_shutdown_requested", return_value=True)
    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_none_result_during_shutdown_leaves_document_queued(
        self, mock_release, mock_claim, mock_shutdown
    ):
        doc = make_doc_with_content("valid content")
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = doc
        proc.classifier.classify_text.return_value = (None, "")

        proc.process()

        # A shutdown-aborted flex-capacity wait yields the same empty result
        # as a genuine failure; the document must not be error-tagged, so the
        # next boot re-attempts it.
        proc.paperless_client.update_document_metadata.assert_not_called()

    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_empty_fields_result_finalises_with_error(self, mock_release, mock_claim):
        empty_result = make_classification_result(
            title="",
            correspondent="",
            tags=[],
            document_date="",
            document_type="",
            language="",
            person="",
        )
        doc = make_doc_with_content("valid content")
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = doc
        proc.classifier.classify_text.return_value = (empty_result, "model")

        proc.process()

        proc.paperless_client.update_document_metadata.assert_called()
        tags = proc.paperless_client.update_document_metadata.call_args.kwargs.get(
            "tags"
        )
        assert 552 in tags  # ERROR_TAG_ID

    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_generic_type_document_rejected(self, mock_release, mock_claim):
        result = make_classification_result(document_type="Document")
        doc = make_doc_with_content("valid content")
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = doc
        proc.classifier.classify_text.return_value = (result, "model")

        proc.process()

        proc.taxonomy_cache.get_or_create_document_type_id.assert_not_called()

    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_generic_type_other_rejected(self, mock_release, mock_claim):
        result = make_classification_result(document_type="Other")
        doc = make_doc_with_content("valid content")
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = doc
        proc.classifier.classify_text.return_value = (result, "model")

        proc.process()

        proc.taxonomy_cache.get_or_create_document_type_id.assert_not_called()

    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_generic_type_unknown_rejected(self, mock_release, mock_claim):
        result = make_classification_result(document_type="Unknown")
        doc = make_doc_with_content("text")
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = doc
        proc.classifier.classify_text.return_value = (result, "model")

        proc.process()

        proc.taxonomy_cache.get_or_create_document_type_id.assert_not_called()

    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_finalise_without_error_tag_still_updates(self, mock_release, mock_claim):
        doc = make_doc_with_content("text")
        result = make_classification_result(
            title="",
            correspondent="",
            tags=[],
            document_date="",
            document_type="",
            language="",
            person="",
        )
        proc = make_processor(
            doc=doc,
            settings_overrides={"ERROR_TAG_ID": None},
        )
        proc.paperless_client.get_document.return_value = doc
        proc.classifier.classify_text.return_value = (result, "model-a")

        proc.process()

        update_call = proc.paperless_client.update_document_metadata.call_args
        final_tags = update_call.kwargs.get("tags") or update_call[1].get("tags")
        assert 552 not in final_tags


class TestProcessLockRelease:
    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_lock_released_on_success(self, mock_release, mock_claim):
        doc = make_doc_with_content("text")
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = doc

        proc.process()

        mock_release.assert_called_once()

    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_lock_released_on_error_tag_path(self, mock_release, mock_claim):
        doc = make_doc_with_content("text")
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = doc
        proc.classifier.classify_text.return_value = (None, "")

        proc.process()

        mock_release.assert_called_once()

    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_lock_released_on_llm_exception(self, mock_release, mock_claim):
        doc = make_doc_with_content("valid content")
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = doc
        proc.classifier.classify_text.side_effect = RuntimeError("LLM exploded")

        with pytest.raises(RuntimeError, match="LLM exploded"):
            proc.process()

        mock_release.assert_called_once()


class TestProcessWriteBackFailure:
    """A failed metadata write-back must not re-burn tokens forever.

    The LLM call has already spent tokens by the time the write-back runs, so a
    permanent (4xx) rejection has to quarantine the document — leaving it queued
    would re-classify it on every poll. A transient (5xx) rejection re-raises so
    the daemon loop retries once Paperless recovers.
    """

    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_permanent_4xx_quarantines_document(self, mock_release, mock_claim):
        doc = make_doc_with_content("Invoice from Acme Corp. Total: $100.")
        proc = make_processor(doc=doc, settings_overrides={"ERROR_TAG_ID": 552})
        proc.paperless_client.get_document.return_value = doc
        # First call (the metadata write) is rejected with a 400; the second
        # call (the error-tag finalisation) succeeds.
        proc.paperless_client.update_document_metadata.side_effect = [
            _http_status_error(400),
            None,
        ]

        outcome = proc.process()

        assert outcome is WriteBackOutcome.QUARANTINED
        assert proc.paperless_client.update_document_metadata.call_count == 2
        finalise_call = proc.paperless_client.update_document_metadata.call_args
        assert 552 in finalise_call.kwargs["tags"]
        mock_release.assert_called_once()

    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_transient_5xx_reraises_without_quarantine(self, mock_release, mock_claim):
        doc = make_doc_with_content("Invoice from Acme Corp. Total: $100.")
        proc = make_processor(doc=doc, settings_overrides={"ERROR_TAG_ID": 552})
        proc.paperless_client.get_document.return_value = doc
        proc.paperless_client.update_document_metadata.side_effect = _http_status_error(
            503
        )

        with pytest.raises(httpx.HTTPStatusError):
            proc.process()

        # Only the apply was attempted — no error-tag finalisation.
        assert proc.paperless_client.update_document_metadata.call_count == 1
        mock_release.assert_called_once()


class TestLogsKeepDocumentDataOut:
    SECRET = "SECRET-NAME-91c2"

    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_classifying_log_names_the_document_by_id_not_title(
        self, mock_release, mock_claim
    ):
        doc = make_doc_with_content("text")
        doc["id"] = 7
        doc["title"] = self.SECRET
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = {**doc, "title": "x"}

        with structlog.testing.capture_logs() as logs:
            proc.process()

        assert self.SECRET not in repr(logs)
        started = [e for e in logs if e["event"] == "Classifying document"]
        assert started[0]["doc_id"] == 7

    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_generic_type_log_carries_its_length_not_the_value(
        self, mock_release, mock_claim
    ):
        result = make_classification_result(document_type="Document")
        doc = make_doc_with_content("valid content")
        proc = make_processor(doc=doc)
        proc.paperless_client.get_document.return_value = doc
        proc.classifier.classify_text.return_value = (result, "model")

        with structlog.testing.capture_logs() as logs:
            proc.process()

        event = next(e for e in logs if e["event"].endswith("generic document type"))
        assert "document_type" not in event
        assert event["document_type_length"] == len("Document")

    @patch("classifier.worker.claim_processing_tag", return_value=True)
    @patch("classifier.worker.release_processing_tag")
    def test_rejected_write_logs_the_error_class_not_its_message(
        self, mock_release, mock_claim
    ):
        doc = make_doc_with_content("text")
        proc = make_processor(doc=doc, settings_overrides={"ERROR_TAG_ID": 552})
        proc.paperless_client.get_document.return_value = doc
        request = httpx.Request("PATCH", "http://paperless:8000/api/documents/1/")
        rejected = httpx.HTTPStatusError(
            self.SECRET, request=request, response=httpx.Response(400, request=request)
        )
        proc.paperless_client.update_document_metadata.side_effect = [rejected, None]

        with structlog.testing.capture_logs() as logs:
            proc.process()

        assert self.SECRET not in repr(logs)
        event = next(e for e in logs if e["event"].startswith("Paperless rejected"))
        assert event["error"] == "HTTPStatusError"
        assert event["status"] == 400
