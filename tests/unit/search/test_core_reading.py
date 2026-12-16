"""How the answer step's reading is filled within its budget, and how much of
the matching set the result says it covered."""

from __future__ import annotations

import json
import re
import time
from unittest.mock import MagicMock

from search.cache import reset_search_result_cache
from search import core as core_module
from search.core import _aggregates_allowed, _MatchSet
from search.lookup_path import SMALL_SET, Candidate, Reading, fill
from search.models import Coverage, RetrievedChunk
from search.prompts import MAX_NOTE_LINES
from search.synthesizer import Synthesizer
from store import StoreError
from tests.eval.archive import RecordingLLM
from tests.helpers.factories import (
    make_chunk_hit,
    make_facet_set,
    make_index_stats,
    make_indexed_document,
    make_search_settings,
)
from tests.helpers.llm import (
    ScriptedLLMClient,
    _make_spec,
    answered_response_json,
    needs_more_response_json,
    note_writer_response_json,
    planner_response_json,
)
from tests.unit.search.conftest import build_search_core

NEWEST, MIDDLE, OLDEST = 1, 2, 3
# Every chunk is ten tokens.
CHUNK = "x" * 40
BUDGET = 40
_ENTRY = re.compile(r"<<<ENTRY [^>]+>>>\n\[(\d+)\]")


def _chunk(document_id: int, index: int, rrf: float = 0.0) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=document_id * 100 + index,
        document_id=document_id,
        text=CHUNK,
        page_hint=None,
        rrf_score=rrf,
    )


def _candidate(document_id: int, chunks: int, found: int = 0) -> Candidate:
    """A document of *chunks* chunks, retrieval having found chunk *found*."""
    every = tuple(_chunk(document_id, i) for i in range(chunks))
    return Candidate(
        document_id, found=(_chunk(document_id, found, 0.1),), chunks=every
    )


def _read(reading: Reading) -> list[tuple[int, int]]:
    return [(c.document_id, c.chunk_id) for c in reading.chunks]


def test_the_reading_stays_within_the_budget() -> None:
    reading = fill(
        [_candidate(NEWEST, 6), _candidate(MIDDLE, 2), _candidate(OLDEST, 1)], BUDGET
    )

    assert len(reading.chunks) * 10 <= BUDGET


def test_a_document_too_long_for_the_room_sends_what_was_found_of_it_in_part() -> None:
    reading = fill(
        [_candidate(NEWEST, 6, found=3), _candidate(MIDDLE, 2), _candidate(OLDEST, 1)],
        BUDGET,
    )

    assert _read(reading) == [
        (NEWEST, 103),
        (MIDDLE, 200),
        (MIDDLE, 201),
        (OLDEST, 300),
    ]
    assert reading.in_part == (NEWEST,)
    assert reading.whole == (MIDDLE, OLDEST)


def test_a_later_document_never_pushes_out_an_earlier_one() -> None:
    # The middle document alone would fill the budget.
    reading = fill([_candidate(NEWEST, 6), _candidate(MIDDLE, 4)], BUDGET)

    assert _read(reading)[0] == (NEWEST, 100)
    assert MIDDLE in reading.in_part


def test_more_read_than_matched_is_never_a_complete_set() -> None:
    assert not _aggregates_allowed(Coverage(matched=3, read=5, basis="filters"), True)
    assert _aggregates_allowed(Coverage(matched=3, read=3, basis="filters"), True)


def _store_reader() -> MagicMock:
    store_reader = MagicMock()
    store_reader.list_facets.return_value = make_facet_set()
    store_reader.vector_search.return_value = [
        make_chunk_hit(chunk_id=1, document_id=1),
        make_chunk_hit(chunk_id=2, document_id=2),
    ]
    store_reader.keyword_search.return_value = []
    store_reader.get_documents.side_effect = lambda ids: [
        make_indexed_document(document_id=document_id) for document_id in ids
    ]
    store_reader.get_stats.return_value = make_index_stats(
        document_count=3, chunk_count=10
    )
    store_reader.matching_document_ids.return_value = frozenset({1})
    store_reader.keyword_document_ids.return_value = frozenset({1})
    return store_reader


def _core(llm_client, store_reader=None, **overrides):  # type: ignore[no-untyped-def]
    embedding_client = MagicMock()
    embedding_client.embed.return_value = [[0.1, 0.2, 0.3]]
    return build_search_core(
        settings=make_search_settings(**overrides),
        llm_client=llm_client,
        store_reader=store_reader or _store_reader(),
        embedding_client=embedding_client,
    )


def _chunks(*ids: int) -> list[RetrievedChunk]:
    return [
        RetrievedChunk(
            chunk_id=10 * i, document_id=i, text="", page_hint=None, rrf_score=0.0
        )
        for i in ids
    ]


def test_a_document_counts_as_read_only_when_every_chunk_of_it_was() -> None:
    store_reader = _store_reader()
    # Document 1 has two chunks, document 2 one.
    store_reader.chunk_counts.return_value = {1: 2, 2: 1}
    core = _core(ScriptedLLMClient(planner_response_json(), []), store_reader)

    coverage = core._coverage(_MatchSet(frozenset({1, 2}), "filters"), _chunks(1, 2))

    assert (coverage.matched, coverage.read) == (2, 1)


def test_a_matching_document_seen_only_as_a_note_counts_as_noted() -> None:
    store_reader = _store_reader()
    store_reader.chunk_counts.return_value = {1: 2, 2: 1}
    core = _core(ScriptedLLMClient(planner_response_json(), []), store_reader)
    matched = _MatchSet(frozenset({1, 2, 3, 4}), "filters")

    # 2 read whole; 1 read in part and noted; 3 noted; 5 noted, outside the set.
    coverage = core._coverage(matched, _chunks(1, 2), noted=frozenset({1, 3, 5}))

    assert (coverage.matched, coverage.read, coverage.noted) == (4, 1, 2)


def test_an_unreadable_chunk_count_counts_nothing_as_read() -> None:
    store_reader = _store_reader()
    store_reader.chunk_counts.side_effect = StoreError("chunk_counts query failed")
    core = _core(ScriptedLLMClient(planner_response_json(), []), store_reader)

    coverage = core._coverage(_MatchSet(frozenset({1}), "filters"), _chunks(1))

    assert (coverage.matched, coverage.read) == (1, 0)


def test_sources_keep_the_descending_fused_score_order() -> None:
    reset_search_result_cache()
    store_reader = _store_reader()
    store_reader.vector_search.return_value = [
        make_chunk_hit(chunk_id=1, document_id=1, score=0.1),
        make_chunk_hit(chunk_id=2, document_id=2, score=0.9),
    ]
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("a [1][2].", citations=[1, 2])],
    )

    result = _core(llm_client, store_reader).answer("warranty?")

    scores = [s.score for s in result.sources]
    assert len(scores) == 2
    assert scores == sorted(scores, reverse=True)


def test_a_refinement_reads_its_new_finds_first_and_keeps_every_earlier_one() -> None:
    reset_search_result_cache()
    llm_client = RecordingLLM(
        planner_response_json(),
        [
            needs_more_response_json("Look for the certificate."),
            answered_response_json("To 2028 [1][3].", citations=[1, 3]),
        ],
        replan_response=planner_response_json(
            specs=[_make_spec(semantic="the boiler certificate")]
        ),
    )
    store_reader = _store_reader()
    store_reader.vector_search.side_effect = [
        [
            make_chunk_hit(chunk_id=1, document_id=1, text="pass one doc ONE"),
            make_chunk_hit(chunk_id=2, document_id=2, text="pass one doc TWO"),
        ],
        [
            make_chunk_hit(chunk_id=2, document_id=2, text="pass one doc TWO"),
            make_chunk_hit(chunk_id=3, document_id=3, text="pass two doc THREE"),
        ],
    ]

    result = _core(llm_client, store_reader, SEARCH_MAX_REFINEMENTS=1).answer(
        "boiler warranty?"
    )

    second = llm_client.synthesiser_prompts[1]
    assert second.index("doc THREE") < second.index("doc ONE")
    assert "doc TWO" in second
    assert second.count("pass one doc TWO") == 1
    assert {s.document_id for s in result.sources} == {1, 3}


def test_a_refinement_notes_only_what_it_cannot_read_and_has_not_noted() -> None:
    reset_search_result_cache()
    llm_client = RecordingLLM(
        planner_response_json(),
        [
            needs_more_response_json("Look for the certificate."),
            answered_response_json("To 2028 [3].", citations=[3]),
        ],
        replan_response=planner_response_json(
            specs=[_make_spec(semantic="the boiler certificate")]
        ),
    )
    store_reader = _store_reader()
    store_reader.vector_search.side_effect = [
        [make_chunk_hit(chunk_id=i, document_id=i, text=CHUNK) for i in (1, 2)],
        [make_chunk_hit(chunk_id=i, document_id=i, text=CHUNK) for i in (2, 3)],
    ]

    # Room for one document: pass one notes 2, the refinement reads 3 and
    # notes 1, and never notes 2 again.
    _core(
        llm_client, store_reader, SEARCH_MAX_REFINEMENTS=1, SEARCH_LOOKUP_READ_TOKENS=10
    ).answer("boiler warranty?")

    entries = [_ENTRY.findall(prompt) for prompt in llm_client.note_prompts]
    assert entries == [["2"], ["1"]]


def test_a_candidate_setting_past_the_listing_s_limit_is_held_to_what_can_be_listed() -> (
    None
):
    reset_search_result_cache()
    many = MAX_NOTE_LINES + 30

    def notes(user: str) -> str:
        return note_writer_response_json(
            [
                {"document_id": int(i), "contents": "a note"}
                for i in _ENTRY.findall(user)
            ]
        )

    llm_client = RecordingLLM(
        planner_response_json(),
        [answered_response_json("It [1].", citations=[1])],
        note_writer_response=notes,
    )
    store_reader = _store_reader()
    store_reader.vector_search.return_value = [
        make_chunk_hit(chunk_id=i, document_id=i, text=CHUNK) for i in range(1, many)
    ]

    result = _core(
        llm_client,
        store_reader,
        SEARCH_LOOKUP_CANDIDATES=many,
        SEARCH_LOOKUP_READ_TOKENS=10,
        SEARCH_MAX_REFINEMENTS=0,
    ).answer("boiler warranty?")

    (prompt,) = llm_client.synthesiser_prompts
    noted = {i for p in llm_client.note_prompts for i in _ENTRY.findall(p)}
    _, _, listing = prompt.partition("<<<NOTES ")
    listed = set(re.findall(r"^\[(\d+)\]", listing, re.MULTILINE))
    assert MAX_NOTE_LINES - SMALL_SET - 5 < len(listed) <= MAX_NOTE_LINES - SMALL_SET
    assert noted == listed
    assert result.coverage is not None
    assert result.coverage.noted == len(listed)


def _lookup_that_needs_notes():  # type: ignore[no-untyped-def]
    """A scripted model, and a store whose three long documents do not all fit."""
    reset_search_result_cache()
    llm_client = RecordingLLM(
        planner_response_json(),
        [answered_response_json("It is on the first [1].", citations=[1])],
        note_writer_response=lambda user: note_writer_response_json(
            [
                {"document_id": int(i), "contents": "a note"}
                for i in _ENTRY.findall(user)
            ]
        ),
    )
    store_reader = _store_reader()
    store_reader.vector_search.return_value = [
        make_chunk_hit(chunk_id=i, document_id=i, text=CHUNK) for i in range(1, 4)
    ]
    return llm_client, store_reader


def test_a_lookup_over_its_total_time_answers_partial_and_says_time_ran_out() -> None:
    llm_client, store_reader = _lookup_that_needs_notes()

    result = _core(llm_client, store_reader, SEARCH_LOOKUP_READ_TOKENS=10).answer(
        "boiler warranty?", total_deadline_s=0
    )

    assert result.answer
    assert result.answer_status == "partial"
    assert result.status_reason == "time ran out before every document could be checked"


def test_a_lookup_with_time_to_spare_notes_its_documents_and_stays_direct() -> None:
    llm_client, store_reader = _lookup_that_needs_notes()

    result = _core(llm_client, store_reader, SEARCH_LOOKUP_READ_TOKENS=10).answer(
        "boiler warranty?", total_deadline_s=600
    )

    assert llm_client.note_prompts
    assert result.answer_status == "direct"


def test_a_lookup_hands_its_answer_call_the_request_s_deadline(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    llm_client, store_reader = _lookup_that_needs_notes()
    seen: list[float | None] = []
    real = Synthesizer.synthesise

    def spy(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        seen.append(kwargs.get("deadline"))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Synthesizer, "synthesise", spy)
    core = _core(llm_client, store_reader, SEARCH_LOOKUP_READ_TOKENS=10)
    core.answer("boiler warranty?", total_deadline_s=300)
    reset_search_result_cache()
    core.answer("boiler warranty?")

    assert seen[0] is not None and seen[0] > time.monotonic() + 200
    assert seen[1] is None


def test_candidates_cut_past_the_listing_are_said_in_a_partial_reason(
    monkeypatch,  # type: ignore[no-untyped-def]
) -> None:
    reset_search_result_cache()
    llm_client = RecordingLLM(
        planner_response_json(),
        [
            json.dumps(
                {
                    "outcome": "answered",
                    "answer": "Some of them [1].",
                    "citations": [1],
                    "answer_status": "partial",
                    "partial_reason": "",
                }
            )
        ],
        note_writer_response=lambda user: note_writer_response_json(
            [
                {"document_id": int(i), "contents": "a note"}
                for i in _ENTRY.findall(user)
            ]
        ),
    )
    store_reader = _store_reader()
    store_reader.vector_search.return_value = [
        make_chunk_hit(chunk_id=i, document_id=i, text=CHUNK) for i in range(1, 31)
    ]
    real_take_in = core_module.SearchCore._take_in

    def take_in_then_shrink_the_listing(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        taken = real_take_in(self, *args, **kwargs)
        monkeypatch.setattr(core_module, "MAX_NOTE_LINES", 5)
        return taken

    monkeypatch.setattr(
        core_module.SearchCore, "_take_in", take_in_then_shrink_the_listing
    )

    result = _core(llm_client, store_reader, SEARCH_LOOKUP_READ_TOKENS=10).answer(
        "boiler warranty?"
    )

    assert result.answer_status == "partial"
    assert result.status_reason is not None
    assert "more matching documents were not looked at" in result.status_reason
