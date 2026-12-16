"""SearchCore log events carry lengths and fixed reasons, never the user's
question or the model's prose."""

from __future__ import annotations

import json as _json
from unittest.mock import MagicMock

import pytest
import structlog

from search.cache import reset_search_result_cache
from tests.helpers.factories import (
    make_chunk_hit,
    make_facet_set,
    make_index_stats,
    make_indexed_document,
    make_search_settings,
)
from tests.helpers.llm import (
    ScriptedLLMClient,
    answered_response_json,
    needs_more_response_json,
    planner_response_json,
)
from tests.unit.search.conftest import build_search_core

QUESTION = "what did SECRET-QUESTION-c4 cost last year"
PROSE = "look for SECRET-PROSE-e9"


def _store_reader(*, hits=None) -> MagicMock:
    store_reader = MagicMock()
    store_reader.list_facets.return_value = make_facet_set()
    store_reader.vector_search.return_value = (
        hits
        if hits is not None
        else [
            make_chunk_hit(chunk_id=1, document_id=1),
            make_chunk_hit(chunk_id=2, document_id=2),
        ]
    )
    store_reader.keyword_search.return_value = []
    store_reader.get_documents.return_value = [
        make_indexed_document(document_id=1),
        make_indexed_document(document_id=2),
    ]
    store_reader.get_stats.return_value = make_index_stats(
        document_count=3, chunk_count=10
    )
    return store_reader


def _core(llm_client, *, hits=None, **overrides):
    embedding_client = MagicMock()
    embedding_client.embed.return_value = [[0.1, 0.2, 0.3]]
    return build_search_core(
        settings=make_search_settings(**overrides),
        llm_client=llm_client,
        store_reader=_store_reader(hits=hits),
        embedding_client=embedding_client,
    )


def _answer(core, query: str = QUESTION) -> list[dict]:
    with structlog.testing.capture_logs() as logs:
        core.answer(query)
    assert "SECRET" not in repr(logs)
    return logs


def _event(logs: list[dict], name: str) -> dict:
    return next(e for e in logs if e["event"] == name)


@pytest.fixture(autouse=True)
def _fresh_cache() -> None:
    reset_search_result_cache()


def test_refinement_logs_lengths_of_question_and_adjustment() -> None:
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[
            needs_more_response_json(PROSE),
            answered_response_json("a [1].", citations=[1]),
        ],
    )
    logs = _answer(_core(llm_client, SEARCH_MAX_REFINEMENTS=1))

    event = _event(logs, "search.refined")
    assert event["query_length"] == len(QUESTION)
    assert event["adjustment_length"] == len(PROSE)


def test_cache_hit_logs_the_question_length() -> None:
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("a [1].", citations=[1])],
    )
    core = _core(llm_client, SEARCH_CACHE_TTL_SECONDS=14400)
    _answer(core)

    logs = _answer(core)

    assert _event(logs, "search.cache_hit")["query_length"] == len(QUESTION)


def test_no_matches_logs_the_question_length() -> None:
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(), synthesiser_responses=[]
    )
    logs = _answer(_core(llm_client, hits=[]))

    assert _event(logs, "search.no_matches")["query_length"] == len(QUESTION)


def test_a_weak_match_and_missing_notes_are_logged_as_numbers() -> None:
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("a [1].", citations=[1])],
    )
    # Nothing fits the budget, so both documents are to be noted, and the
    # note writer has no reply for them.
    logs = _answer(
        _core(
            llm_client,
            SEARCH_RELEVANCE_MIN_SIMILARITY=0.99,
            SEARCH_LOOKUP_READ_TOKENS=1,
        )
    )

    assert _event(logs, "search.weak_match")["best_vector_similarity"] < 0.99
    missing = _event(logs, "search.notes_missing")
    assert (missing["missing"], missing["total"]) == (2, 2)


def test_trivial_planner_skip_logs_the_question_length() -> None:
    query = "SECRETWORD invoices"
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("a [1].", citations=[1])],
    )
    core = _core(llm_client, SEARCH_SKIP_PLANNER_FOR_TRIVIAL=True)

    logs = _answer(core, query)

    assert _event(logs, "search.planner_skipped_trivial")["query_length"] == len(query)


def test_model_clarify_reason_is_logged_by_length() -> None:
    llm_client = ScriptedLLMClient(
        planner_response=_json.dumps({"clarify": {"reason": PROSE}}),
        synthesiser_responses=[],
    )
    logs = _answer(_core(llm_client, SEARCH_GATE_ADEQUACY=True))

    event = _event(logs, "search.clarify_needed")
    assert "reason" not in event
    assert event["reason_length"] == len(PROSE)


def test_short_query_clarify_keeps_its_fixed_reason() -> None:
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(), synthesiser_responses=[]
    )
    logs = _answer(_core(llm_client, SEARCH_MIN_QUERY_CHARS=50))

    event = _event(logs, "search.clarify_needed")
    assert event["reason"] == "query below SEARCH_MIN_QUERY_CHARS"
