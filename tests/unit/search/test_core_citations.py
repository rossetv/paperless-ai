"""Tests for the inline citation markers of an answer.

Every marker the client sees must name a source, and rewriting markers must
never change the prose around them.
"""

from __future__ import annotations

from unittest.mock import MagicMock

from search.core import _cited_sources
from search.models import Answered, SearchResult, SourceDocument
from tests.helpers.factories import (
    make_chunk_hit,
    make_facet_set,
    make_indexed_document,
    make_search_settings,
)
from tests.helpers.llm import (
    ScriptedLLMClient,
    answered_response_json,
    planner_response_json,
)
from tests.unit.search.conftest import build_search_core


def _answer(text: str, citations: list[int] | None = None) -> SearchResult:
    """Answer with *text* over documents 11 and 12."""
    store_reader = MagicMock()
    store_reader.list_facets.return_value = make_facet_set()
    store_reader.vector_search.return_value = [
        make_chunk_hit(chunk_id=1, document_id=11),
        make_chunk_hit(chunk_id=2, document_id=12),
    ]
    store_reader.keyword_search.return_value = []
    store_reader.get_documents.return_value = [
        make_indexed_document(document_id=11),
        make_indexed_document(document_id=12),
    ]
    embedding_client = MagicMock()
    embedding_client.embed.return_value = [[0.1]]
    core = build_search_core(
        settings=make_search_settings(),
        llm_client=ScriptedLLMClient(
            planner_response=planner_response_json(),
            synthesiser_responses=[
                answered_response_json(text, citations=citations or [])
            ],
        ),
        store_reader=store_reader,
        embedding_client=embedding_client,
    )
    return core.answer("what was the bonus?")


def test_removing_a_marker_at_the_start_of_a_paragraph_keeps_the_paragraphs() -> None:
    result = _answer("Rent rose [11].\n\n[99] Gas fell [12].")

    assert result.answer == "Rent rose [11].\n\nGas fell [12]."


def test_a_year_in_brackets_is_kept() -> None:
    result = _answer("The bonus in [2023] was £500 [12].")

    assert result.answer == "The bonus in [2023] was £500 [12]."


def test_a_marker_naming_a_document_not_given_is_removed() -> None:
    result = _answer("The bonus was £500 [13] in March [12].")

    assert result.answer == "The bonus was £500 in March [12]."


def test_a_range_of_documents_becomes_one_marker_each() -> None:
    result = _answer("Both payslips show it [11-12].")

    assert result.answer == "Both payslips show it [11][12]."
    assert {source.document_id for source in result.sources} == {11, 12}


def test_a_number_longer_than_any_given_document_id_is_kept() -> None:
    result = _answer("The deposit of [1500] was returned [11].")

    assert result.answer == "The deposit of [1500] was returned [11]."


def test_passages_quote_the_chunk_the_answer_drew_on() -> None:
    store_reader = MagicMock()
    store_reader.list_facets.return_value = make_facet_set()
    store_reader.vector_search.return_value = [
        make_chunk_hit(chunk_id=1, document_id=11, text="Staff car park permits."),
        make_chunk_hit(
            chunk_id=2, document_id=11, text="A bonus of 500 pounds is paid in March."
        ),
    ]
    store_reader.keyword_search.return_value = []
    store_reader.get_documents.return_value = [make_indexed_document(document_id=11)]
    embedding_client = MagicMock()
    embedding_client.embed.return_value = [[0.1]]
    core = build_search_core(
        settings=make_search_settings(),
        llm_client=ScriptedLLMClient(
            planner_response=planner_response_json(),
            synthesiser_responses=[
                answered_response_json("The bonus was 500 pounds [11].", [11])
            ],
        ),
        store_reader=store_reader,
        embedding_client=embedding_client,
    )

    result = core.answer("what was the bonus?")

    assert [p.text for p in result.sources[0].passages] == [
        "A bonus of 500 pounds is paid in March."
    ]


def _cite(text: str, *document_ids: int) -> tuple[str, set[int]]:
    sources = tuple(
        SourceDocument(
            document_id=i,
            title=None,
            correspondent=None,
            document_type=None,
            created=None,
            snippet="",
            paperless_url="",
            score=0.0,
        )
        for i in document_ids
    )
    answer, cited = _cited_sources(sources, Answered(answer=text, citations=()))
    return answer, {source.document_id for source in cited}


def test_a_year_is_kept_beside_document_ids_as_long_as_a_year() -> None:
    answer, cited = _cite("Paid in [2023] [1500].", 1500, 1501)

    assert answer == "Paid in [2023] [1500]."
    assert cited == {1500}


def test_a_range_with_neither_end_a_given_document_stays_prose() -> None:
    answer, cited = _cite("Pages [5-50] list it [11].", 11, 12)

    assert answer == "Pages [5-50] list it [11]."
    assert cited == {11}


def test_a_range_fills_in_the_given_documents_between_its_ends() -> None:
    answer, cited = _cite("All three agree [11-13].", 11, 12, 13)

    assert answer == "All three agree [11][12][13]."
    assert cited == {11, 12, 13}


def test_removing_a_marker_before_a_kept_one_keeps_the_space() -> None:
    answer, _ = _cite("A [5][12] b", 11, 12)

    assert answer == "A [12] b"


def test_removing_a_run_of_markers_takes_the_space_before_it() -> None:
    answer, _ = _cite("A [5][6].", 11, 12)

    assert answer == "A."
