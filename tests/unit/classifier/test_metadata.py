"""Tests for classifier.metadata."""

from __future__ import annotations

import datetime as dt
from unittest.mock import patch

import structlog

from classifier.metadata import (
    is_empty_classification,
    normalise_language,
    parse_document_date,
    resolve_date_for_tags,
    update_custom_fields,
)
from classifier.result import ClassificationResult

# Injected as "today" so the fallback-to-today paths do not depend on the clock.
_FIXED_TODAY = dt.date(2025, 5, 20)


def _make_result(**overrides) -> ClassificationResult:
    """Build a ClassificationResult with every field empty unless overridden."""
    defaults = {
        "title": "",
        "correspondent": "",
        "tags": (),
        "document_date": "",
        "document_type": "",
        "language": "",
        "person": "",
    }
    defaults.update(overrides)
    return ClassificationResult(**defaults)


class TestParseDocumentDate:
    def test_valid_iso_date(self):
        assert parse_document_date("2024-01-15") == "2024-01-15"

    def test_date_with_time_component(self):
        assert parse_document_date("2024-01-15T10:30:00") == "2024-01-15"

    def test_empty_string_returns_none(self):
        assert parse_document_date("") is None

    def test_invalid_date_returns_none(self):
        assert parse_document_date("not-a-date") is None

    def test_whitespace_only_returns_none(self):
        assert parse_document_date("   ") is None

    def test_date_with_leading_trailing_whitespace(self):
        assert parse_document_date("  2024-06-01  ") == "2024-06-01"

    def test_invalid_date_logs_warning(self):
        with patch("classifier.metadata.log") as mock_log:
            result = parse_document_date("bad-date")
            assert result is None
            mock_log.warning.assert_called_once()

    def test_date_before_1900_rejected(self):
        assert parse_document_date("1899-12-31") is None

    def test_date_1900_01_01_accepted(self):
        assert parse_document_date("1900-01-01") == "1900-01-01"

    def test_far_future_date_rejected(self):
        assert parse_document_date("9999-12-31") is None

    def test_slightly_future_date_accepted(self):
        import datetime as dt

        soon = (dt.date.today() + dt.timedelta(days=10)).isoformat()
        assert parse_document_date(soon) == soon

    def test_date_exactly_at_1900_accepted(self):
        assert parse_document_date("1900-01-01") == "1900-01-01"

    def test_far_future_logs_warning(self):
        with patch("classifier.metadata.log") as mock_log:
            result = parse_document_date("9999-12-31")
            assert result is None
            mock_log.warning.assert_called_once()

    def test_ancient_date_logs_warning(self):
        with patch("classifier.metadata.log") as mock_log:
            result = parse_document_date("0001-01-01")
            assert result is None
            mock_log.warning.assert_called_once()


class TestFutureDateGuard:
    def test_date_a_month_and_a_half_ahead_is_rejected(self):
        # An expiry or renewal date read as the document date sits months out.
        ahead = _FIXED_TODAY + dt.timedelta(days=45)
        assert (
            parse_document_date(ahead.isoformat(), today=lambda: _FIXED_TODAY) is None
        )

    def test_post_dated_letter_within_thirty_days_is_kept(self):
        ahead = (_FIXED_TODAY + dt.timedelta(days=30)).isoformat()
        assert parse_document_date(ahead, today=lambda: _FIXED_TODAY) == ahead


class TestResolveDateForTags:
    def test_prefers_result_date_when_valid(self):
        result = resolve_date_for_tags("2024-03-01", "2023-12-01")
        assert result == "2024-03-01"

    def test_falls_back_to_existing_date(self):
        result = resolve_date_for_tags("", "2023-12-01")
        assert result == "2023-12-01"

    def test_falls_back_to_none_result_date(self):
        result = resolve_date_for_tags(None, "2023-12-01")
        assert result == "2023-12-01"

    def test_falls_back_to_today_when_both_invalid(self):
        result = resolve_date_for_tags(
            "invalid", "also-invalid", today=lambda: _FIXED_TODAY
        )
        assert result == _FIXED_TODAY.isoformat()

    def test_falls_back_to_today_when_both_empty(self):
        result = resolve_date_for_tags("", "", today=lambda: _FIXED_TODAY)
        assert result == _FIXED_TODAY.isoformat()

    def test_future_existing_date_gives_no_date_for_tags(self):
        # Paperless can take an expiry date as the created date at upload; the
        # current year would be a guess, so no year is better.
        result = resolve_date_for_tags(None, "2031-06-15", today=lambda: _FIXED_TODAY)
        assert result is None

    def test_falls_back_to_today_when_both_none(self):
        result = resolve_date_for_tags(None, None, today=lambda: _FIXED_TODAY)
        assert result == _FIXED_TODAY.isoformat()

    def test_result_date_with_time_component(self):
        result = resolve_date_for_tags("2024-03-01T12:00:00", None)
        assert result == "2024-03-01"


class TestNormaliseLanguage:
    def test_two_letter_code(self):
        assert normalise_language("en") == "en"

    def test_locale_with_hyphen(self):
        assert normalise_language("en-US") == "en"

    def test_locale_with_underscore(self):
        assert normalise_language("pt_BR") == "pt"

    def test_undetermined(self):
        assert normalise_language("und") == "und"

    def test_empty_string_returns_none(self):
        assert normalise_language("") is None

    def test_long_non_locale_returns_und(self):
        assert normalise_language("english") == "und"

    def test_two_letters_returned_as_is(self):
        assert normalise_language("de") == "de"
        assert normalise_language("fr") == "fr"

    def test_uppercase_normalised_to_lower(self):
        assert normalise_language("EN") == "en"

    def test_whitespace_stripped(self):
        assert normalise_language("  en  ") == "en"

    def test_three_letter_non_locale_returns_und(self):
        assert normalise_language("eng") == "und"


class TestUpdateCustomFields:
    def test_upserts_existing_field(self):
        existing = [{"field": 1, "value": "old"}, {"field": 2, "value": "keep"}]
        result = update_custom_fields(existing, 1, "new")
        assert result == [{"field": 1, "value": "new"}, {"field": 2, "value": "keep"}]

    def test_appends_new_field(self):
        existing = [{"field": 1, "value": "keep"}]
        result = update_custom_fields(existing, 2, "added")
        assert result == [{"field": 1, "value": "keep"}, {"field": 2, "value": "added"}]

    def test_handles_none_existing_list(self):
        result = update_custom_fields(None, 1, "value")
        assert result == [{"field": 1, "value": "value"}]

    def test_does_not_mutate_original(self):
        existing = [{"field": 1, "value": "old"}]
        original_copy = [{"field": 1, "value": "old"}]
        update_custom_fields(existing, 1, "new")
        assert existing == original_copy

    def test_empty_existing_list(self):
        result = update_custom_fields([], 5, "val")
        assert result == [{"field": 5, "value": "val"}]


class TestIsEmptyClassification:
    def test_all_empty_fields_returns_true(self):
        result = _make_result()
        assert is_empty_classification(result) is True

    def test_has_title_returns_false(self):
        result = _make_result(title="Invoice")
        assert is_empty_classification(result) is False

    def test_has_tags_returns_false(self):
        result = _make_result(tags=("bills",))
        assert is_empty_classification(result) is False

    def test_whitespace_only_tags_returns_true(self):
        result = _make_result(tags=("  ", "\t"))
        assert is_empty_classification(result) is True

    def test_has_correspondent_returns_false(self):
        result = _make_result(correspondent="Acme")
        assert is_empty_classification(result) is False

    def test_has_document_type_returns_false(self):
        result = _make_result(document_type="Invoice")
        assert is_empty_classification(result) is False

    def test_has_person_returns_false(self):
        result = _make_result(person="John Doe")
        assert is_empty_classification(result) is False

    def test_has_language_returns_false(self):
        result = _make_result(language="en")
        assert is_empty_classification(result) is False

    def test_has_document_date_returns_false(self):
        result = _make_result(document_date="2024-01-01")
        assert is_empty_classification(result) is False

    def test_empty_tags_list_returns_true(self):
        result = _make_result(tags=())
        assert is_empty_classification(result) is True


class TestDateLogsCarryLengthNotValue:
    def test_unparseable_date_log_carries_its_length(self):
        secret = "SECRET-DATE-a81f"
        with structlog.testing.capture_logs() as logs:
            parse_document_date(secret)
        assert secret not in repr(logs)
        assert logs[0]["length"] == len(secret)

    def test_implausible_date_log_carries_its_length(self):
        value = "1066-10-14TSECRET-DATE-a81f"
        with structlog.testing.capture_logs() as logs:
            assert parse_document_date(value) is None
        assert "SECRET-DATE-a81f" not in repr(logs)
        assert logs[0]["event"] == "classification.implausible_date"
        assert logs[0]["length"] == len(value)
