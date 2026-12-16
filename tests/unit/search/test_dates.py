"""Tests for search.dates, the ISO date normaliser."""

from __future__ import annotations

from search.dates import normalise_iso_date


def test_normalise_iso() -> None:
    """normalise_iso_date accepts valid ISO dates/timestamps and rejects garbage."""
    assert normalise_iso_date("2025-13-99") is None
    assert normalise_iso_date("April 2025") is None
    assert normalise_iso_date("2025-04-25T00:00:00+00:00") == "2025-04-25"
    assert normalise_iso_date("2025-04-25") == "2025-04-25"
