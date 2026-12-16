"""How a set question's documents are read whole within the answer step's budget."""

from __future__ import annotations

from unittest.mock import MagicMock

from search.models import RetrievedChunk
from tests.helpers.factories import (
    make_chunk_hit,
    make_indexed_document,
    make_search_settings,
)
from tests.helpers.llm import ScriptedLLMClient, planner_response_json
from tests.unit.search.conftest import build_search_core

# SEARCH_TOP_K documents of SEARCH_MAX_CHUNKS_PER_DOC chunks: 2 x 2.
BUDGET = 4
NEWEST, MIDDLE, OLDEST = 1, 2, 3
# Chunks per document in the store; the newest is longer than the budget.
LENGTHS = {NEWEST: 6, MIDDLE: 2, OLDEST: 1}
DATES = {NEWEST: "2025-03-05", MIDDLE: "2025-02-05", OLDEST: "2025-01-05"}


def _chunk_id(document_id: int, index: int) -> int:
    return document_id * 100 + index


def _found(document_id: int) -> RetrievedChunk:
    """The one chunk of a document retrieval found."""
    return RetrievedChunk(
        chunk_id=_chunk_id(document_id, 0),
        document_id=document_id,
        text="",
        page_hint=None,
        rrf_score=0.1,
    )


def _whole(
    documents: list[int], lengths: dict[int, int] = LENGTHS
) -> list[tuple[int, int]]:
    store_reader = MagicMock()
    store_reader.document_chunks.side_effect = lambda ids: [
        make_chunk_hit(chunk_id=_chunk_id(d, i), document_id=d)
        for d in sorted(ids)
        for i in range(lengths[d])
    ]
    core = build_search_core(
        settings=make_search_settings(SEARCH_TOP_K=2, SEARCH_MAX_CHUNKS_PER_DOC=2),
        llm_client=ScriptedLLMClient(planner_response_json(), []),
        store_reader=store_reader,
        embedding_client=MagicMock(),
    )
    by_id = {
        d: make_indexed_document(document_id=d, created=DATES[d]) for d in documents
    }
    reading = core._whole([_found(d) for d in documents], by_id)
    return [(c.document_id, c.chunk_id) for c in reading]


def test_the_reading_stays_within_the_budget() -> None:
    assert len(_whole([OLDEST, NEWEST, MIDDLE])) <= BUDGET


def test_a_document_too_long_to_read_whole_keeps_what_was_found_first() -> None:
    reading = _whole([OLDEST, NEWEST, MIDDLE])

    # Newest first: its found chunk, then the middle one whole, then the oldest.
    assert reading == [
        (NEWEST, _chunk_id(NEWEST, 0)),
        (MIDDLE, _chunk_id(MIDDLE, 0)),
        (MIDDLE, _chunk_id(MIDDLE, 1)),
        (OLDEST, _chunk_id(OLDEST, 0)),
    ]


def test_an_older_document_never_pushes_out_a_newer_one() -> None:
    # The middle document alone would fill the budget.
    reading = _whole([OLDEST, NEWEST, MIDDLE], {**LENGTHS, MIDDLE: BUDGET})

    assert reading[0] == (NEWEST, _chunk_id(NEWEST, 0))
