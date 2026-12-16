"""Tests for search.dates, the deterministic date-range extractor."""

from __future__ import annotations

from datetime import date

from search.dates import extract_date_range, normalise_iso_date

T = date(2026, 6, 10)


def test_month_year() -> None:
    """A '<month> YYYY' phrase extracts to the first and last day of that month."""
    assert extract_date_range("salary in April 2025", T) == ("2025-04-01", "2025-04-30")


def test_year_only() -> None:
    """A bare 4-digit year extracts to 1 Jan – 31 Dec of that year."""
    assert extract_date_range("documents from 2024", T) == ("2024-01-01", "2024-12-31")


def test_quarter() -> None:
    """A 'Q<n> YYYY' phrase extracts to the correct quarter's first and last day."""
    assert extract_date_range("Q2 2025 invoices", T) == ("2025-04-01", "2025-06-30")


def test_relative_last_month() -> None:
    """'last month' resolves relative to *today* to the previous calendar month."""
    assert extract_date_range("last month", T) == ("2026-05-01", "2026-05-31")


def test_iso_passthrough() -> None:
    """An ISO date in the text extracts as a single-day range."""
    assert extract_date_range("2025-04-25", T) == ("2025-04-25", "2025-04-25")


def test_none_when_no_temporal() -> None:
    """Text with no recognisable temporal expression returns (None, None)."""
    assert extract_date_range("my salary", T) == (None, None)


def test_normalise_iso() -> None:
    """normalise_iso_date accepts valid ISO dates/timestamps and rejects garbage."""
    assert normalise_iso_date("2025-13-99") is None
    assert normalise_iso_date("April 2025") is None
    assert normalise_iso_date("2025-04-25T00:00:00+00:00") == "2025-04-25"
    assert normalise_iso_date("2025-04-25") == "2025-04-25"


def test_sept_abbreviation() -> None:
    """'sept' (4-letter informal abbreviation) resolves to September."""
    assert extract_date_range("sept 2025", T) == ("2025-09-01", "2025-09-30")


def test_malformed_iso_returns_none_none() -> None:
    """A malformed ISO literal (e.g. "2025-13-99") must not widen to the whole year."""
    assert extract_date_range("2025-13-99", T) == (None, None)


def test_bare_year_resolves_to_the_full_year() -> None:
    """A bare 4-digit year with no following hyphen still resolves to the full year."""
    assert extract_date_range("documents from 2024", T) == ("2024-01-01", "2024-12-31")


def test_valid_iso_date_still_works_as_single_day() -> None:
    """A valid ISO date in text resolves to a single-day range (Rule 1 wins)."""
    assert extract_date_range("2025-04-25", T) == ("2025-04-25", "2025-04-25")


def test_normalise_iso_date_returns_the_canonical_day_for_other_iso_spellings() -> None:
    result = normalise_iso_date("2024-W03-1")
    assert result == "2024-01-15"


def test_year_and_month_resolves_to_that_month() -> None:
    assert extract_date_range("2024-02", date(2026, 6, 10)) == (
        "2024-02-01",
        "2024-02-29",
    )


def test_malformed_full_date_does_not_widen_to_its_month() -> None:
    assert extract_date_range("2025-04-31", date(2026, 6, 10)) == (None, None)


def test_a_year_month_outside_1900_to_2199_is_not_a_date() -> None:
    assert extract_date_range("policy 4471-02", T) == (None, None)


def test_a_quarter_outside_1900_to_2199_is_not_a_date() -> None:
    assert extract_date_range("Q2 4471", T) == (None, None)


def test_a_month_name_with_a_year_outside_1900_to_2199_is_not_a_date() -> None:
    assert extract_date_range("May 0000", T) == (None, None)


class TestNamedPeriod:
    """The one period a question names, to bound a whole set by; none when unsure."""

    TODAY = date(2026, 6, 15)

    def test_a_single_year_or_month_is_the_period(self) -> None:
        from search.dates import named_period

        assert named_period("How much did I pay for gas in 2025?", self.TODAY) == (
            "2025-01-01",
            "2025-12-31",
        )
        assert named_period("my bills from March 2024", self.TODAY) == (
            "2024-03-01",
            "2024-03-31",
        )

    def test_an_open_or_spanning_period_bounds_nothing(self) -> None:
        from search.dates import named_period

        for question in (
            "How much have I spent on receipts since 2020?",
            "gas bills between 2021 and 2023",
            "every payslip from 2022 to 2024",
            "receipts before 2024",
            "what did I pay after 2021",
            "my 2023 and 2024 water bills",
        ):
            assert named_period(question, self.TODAY) == (None, None), question
