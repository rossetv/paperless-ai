"""Tests for the search wire models in search.wire.search.

SearchRequest rejects an empty, whitespace-only or over-long query at the HTTP
boundary, so it never reaches the LLM pipeline, and trims a valid one.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from search.wire import (
    MAX_QUERY_LENGTH,
    FilterRequest,
    SearchRequest,
    to_search_filters,
)


def test_search_request_accepts_a_normal_query() -> None:
    """A non-empty query within bounds validates and is preserved."""
    request = SearchRequest(query="what is my gas bill total")
    assert request.query == "what is my gas bill total"


def test_search_request_rejects_an_empty_query() -> None:
    """An empty query is rejected at the boundary, never dispatched to the LLM."""
    with pytest.raises(ValidationError):
        SearchRequest(query="")


def test_search_request_rejects_a_whitespace_only_query() -> None:
    """A whitespace-only query is rejected — it is empty after trimming."""
    with pytest.raises(ValidationError):
        SearchRequest(query="   \t\n  ")


def test_search_request_trims_surrounding_whitespace() -> None:
    """A valid query is trimmed so the pipeline sees one normalised form."""
    request = SearchRequest(query="  invoices from acme  ")
    assert request.query == "invoices from acme"


def test_search_request_rejects_a_query_over_the_maximum_length() -> None:
    """A query longer than MAX_QUERY_LENGTH is rejected at the boundary."""
    with pytest.raises(ValidationError):
        SearchRequest(query="x" * (MAX_QUERY_LENGTH + 1))


def test_search_request_accepts_a_query_at_the_maximum_length() -> None:
    """A query of exactly MAX_QUERY_LENGTH characters validates."""
    request = SearchRequest(query="x" * MAX_QUERY_LENGTH)
    assert len(request.query) == MAX_QUERY_LENGTH


def test_filter_request_accepts_up_to_64_tag_ids() -> None:
    """A filter naming up to 64 tags validates."""
    filters = FilterRequest(tag_ids=list(range(64)))
    assert len(filters.tag_ids) == 64


def test_filter_request_rejects_over_64_tag_ids() -> None:
    """A filter naming more than 64 tags is rejected, matching the GET bound."""
    with pytest.raises(ValidationError):
        FilterRequest(tag_ids=list(range(65)))


@pytest.mark.parametrize("bad", ["April 2025", "2025-4-01", "2025-13-40"])
def test_an_unreadable_date_is_refused(bad: str) -> None:
    with pytest.raises(ValidationError, match="date_from"):
        FilterRequest(date_from=bad)
    with pytest.raises(ValidationError, match="date_to"):
        FilterRequest(date_to=bad)


def test_a_timestamp_date_from_keeps_only_its_day() -> None:
    result = to_search_filters(FilterRequest(date_from="2025-04-01T10:00:00Z"))

    assert result is not None
    assert result.date_from == "2025-04-01"


def test_search_request_history_defaults_to_empty() -> None:
    assert SearchRequest(query="q").history == []


def test_search_request_accepts_three_history_turns() -> None:
    turns = [{"question": f"q{i}", "answer": f"a{i}"} for i in range(3)]
    assert len(SearchRequest(query="and the second one?", history=turns).history) == 3


def test_search_request_rejects_a_fourth_history_turn() -> None:
    turns = [{"question": f"q{i}", "answer": f"a{i}"} for i in range(4)]
    with pytest.raises(ValidationError):
        SearchRequest(query="q", history=turns)


def test_search_request_rejects_an_empty_history_answer() -> None:
    with pytest.raises(ValidationError):
        SearchRequest(query="q", history=[{"question": "q", "answer": ""}])


def test_filter_request_caps_document_ids_at_fifty() -> None:
    FilterRequest(document_ids=list(range(50)))
    with pytest.raises(ValidationError):
        FilterRequest(document_ids=list(range(51)))


def test_document_ids_reach_the_store_filters() -> None:
    filters = to_search_filters(FilterRequest(document_ids=[4, 9]))
    assert filters is not None
    assert filters.document_ids == (4, 9)


def test_search_request_rejects_a_reversed_date_range() -> None:
    with pytest.raises(ValidationError, match="must not be after"):
        SearchRequest(
            query="q",
            filters=FilterRequest(date_from="2024-06-02", date_to="2024-06-01"),
        )


def test_search_request_accepts_equal_and_open_date_bounds() -> None:
    SearchRequest(
        query="q", filters=FilterRequest(date_from="2024-06-01", date_to="2024-06-01")
    )
    SearchRequest(query="q", filters=FilterRequest(date_from="2024-06-01"))
