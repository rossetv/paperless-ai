"""Tests for classifier.quality_gates."""

from __future__ import annotations

from classifier.quality_gates import content_error_reason, is_generic_document_type


class TestIsGenericDocumentType:
    def test_generic_document(self):
        assert is_generic_document_type("Document") is True

    def test_specific_type(self):
        assert is_generic_document_type("Invoice") is False

    def test_empty_string(self):
        assert is_generic_document_type("") is True

    def test_case_insensitive(self):
        assert is_generic_document_type("DOCUMENT") is True
        assert is_generic_document_type("document") is True

    def test_other_generic_types(self):
        assert is_generic_document_type("Other") is True
        assert is_generic_document_type("Unknown") is True


class TestContentErrorReason:
    def test_refusal_phrase(self):
        assert content_error_reason("I'm sorry, I can't assist with that.") == "refusal"

    def test_normal_text(self):
        assert content_error_reason("This is a normal invoice from Acme Corp.") is None

    def test_a_page_that_is_only_a_redaction_marker_is_flagged(self):
        content = (
            "--- Page 1 ---\nInvoice 7 from Acme\n\n--- Page 2 ---\n[REDACTED]"
            "\n\nTranscribed by model: gpt-6-luna"
        )
        assert content_error_reason(content) == "redacted_marker"

    def test_a_single_page_redaction_marker_with_footer_is_flagged(self):
        content = "[REDACTED]\n\nTranscribed by model: gpt-6-luna"
        assert content_error_reason(content) == "redacted_marker"

    def test_text_quoting_a_redaction_marker_is_not_flagged(self):
        assert content_error_reason("Customer name: [REDACTED]") is None

    def test_empty_string(self):
        assert content_error_reason("") is None

    def test_long_document_quoting_a_soft_phrase_is_not_flagged(self):
        letter = (
            "Dear Mr Smith, regarding your application of 3 March: I cannot assist "
            "you with this request at this time due to regulatory requirements. "
            "Please contact your local office for further information about the "
            "matter described in your application."
        )
        assert len(letter) > 200

        assert content_error_reason(letter) is None

    def test_a_page_that_is_only_a_soft_refusal_in_a_long_document_is_flagged(self):
        letter = "Dear Mr Smith, please find the details of your account below. " * 5
        content = (
            f"--- Page 1 ---\n{letter}\n\n--- Page 2 ---\n"
            "I'm sorry, I can't assist with that.\n\nTranscribed by model: m"
        )

        assert content_error_reason(content) == "refusal"

    def test_hard_markers_flag_a_long_document(self):
        letter = "Dear Mr Smith, please find the details of your account below. " * 5

        assert (
            content_error_reason(f"{letter} MODEL REFUSED TO TRANSCRIBE") == "refusal"
        )
        assert (
            content_error_reason(f"{letter} CHATGPT REFUSED TO TRANSCRIBE") == "refusal"
        )
