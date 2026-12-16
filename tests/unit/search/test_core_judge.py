"""Tests for the Layer-3 relevance judge wired into SearchCore."""

from __future__ import annotations

from unittest.mock import MagicMock

from search.cache import reset_search_result_cache
from store.models import SearchFilters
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
    judge_response_json,
    needs_more_response_json,
    planner_response_json,
)
from tests.unit.search.conftest import build_search_core


def _store_reader() -> MagicMock:
    store_reader = MagicMock()
    store_reader.list_facets.return_value = make_facet_set()
    store_reader.vector_search.return_value = [
        make_chunk_hit(chunk_id=1, document_id=1),
        make_chunk_hit(chunk_id=2, document_id=2),
    ]
    store_reader.keyword_search.return_value = []
    store_reader.get_documents.return_value = [
        make_indexed_document(document_id=1),
        make_indexed_document(document_id=2),
    ]
    store_reader.get_stats.return_value = make_index_stats(
        document_count=3, chunk_count=10
    )
    store_reader.matching_document_ids.return_value = frozenset({1})
    store_reader.keyword_document_ids.return_value = frozenset({1})
    return store_reader


def _embedding_client() -> MagicMock:
    embedding_client = MagicMock()
    embedding_client.embed.return_value = [[0.1, 0.2, 0.3]]
    return embedding_client


def _core(llm_client, **overrides):
    settings = make_search_settings(SEARCH_GATE_JUDGE=True, **overrides)
    return build_search_core(
        settings=settings,
        llm_client=llm_client,
        store_reader=_store_reader(),
        embedding_client=_embedding_client(),
    )


def test_judge_empty_verdict_bails_without_synthesis() -> None:
    """Explicit keep=false for every candidate → no_match without synthesis."""
    reset_search_result_cache()
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("unreachable", citations=[])],
        # The judge drops only on an explicit verdict; an empty list keeps all.
        judge_response=judge_response_json([], dropped_document_ids=[1, 2]),
    )
    result = _core(llm_client).answer("anything")
    assert result.outcome_kind == "no_match"
    assert llm_client.judge_calls == 1
    assert llm_client.synthesiser_calls == 0


def test_judge_filters_to_relevant_documents() -> None:
    reset_search_result_cache()
    # The answer cites BOTH documents, so the citation filter (_cited_sources)
    # alone would keep both — pinning the drop of doc 2 to the judge, not the
    # citation step. Doc 2's chunks never reach synthesis, so it has no source.
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("a [1][2].", citations=[1, 2])],
        judge_response=judge_response_json(
            [1], dropped_document_ids=[2]
        ),  # keep doc 1, drop doc 2
    )
    result = _core(llm_client).answer("warranty?")
    assert result.outcome_kind == "answered"
    assert {s.document_id for s in result.sources} == {1}
    assert llm_client.judge_calls == 1


def test_judge_degraded_response_fails_open_and_still_synthesises() -> None:
    """A broken judge (unparseable verdict) must NEVER suppress an answer: the
    pipeline keeps every chunk and synthesises as if the judge were off. This is
    the safety net that makes default-on acceptable."""
    reset_search_result_cache()
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("a [1][2].", citations=[1, 2])],
        judge_response="not valid json at all",  # judge fails open → keep all
    )
    result = _core(llm_client).answer("warranty?")
    assert result.outcome_kind == "answered"
    assert llm_client.judge_calls == 1
    assert llm_client.synthesiser_calls == 1
    # Both documents survived the degraded judge (nothing was dropped).
    assert {s.document_id for s in result.sources} == {1, 2}


def test_judge_off_makes_no_judge_call() -> None:
    reset_search_result_cache()
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("a [1].", citations=[1])],
    )
    settings = make_search_settings(SEARCH_GATE_JUDGE=False)
    core = build_search_core(
        settings=settings,
        llm_client=llm_client,
        store_reader=_store_reader(),
        embedding_client=_embedding_client(),
    )
    core.answer("warranty?")
    assert llm_client.judge_calls == 0


def test_judge_call_counts_against_the_budget() -> None:
    reset_search_result_cache()
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("a [1].", citations=[1])],
        judge_response=judge_response_json([1, 2]),
    )
    result = _core(llm_client, SEARCH_MAX_REFINEMENTS=1).answer("warranty?")
    # planner + judge + one synthesise (answered first pass).
    assert result.stats.llm_calls == 3


def test_judge_keep_true_with_low_score_is_retained() -> None:
    """keep=true with a LOW score is retained; ``score`` only ranks sources."""
    reset_search_result_cache()
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("a [1][2].", citations=[1, 2])],
        # Both kept: doc 2's low score (0.31) does not gate inclusion.
        judge_response=judge_response_json(
            verdicts=[
                {"document_id": 1, "keep": True, "reason": "", "score": 0.9},
                {"document_id": 2, "keep": True, "reason": "", "score": 0.31},
            ]
        ),
    )
    result = _core(llm_client).answer("warranty?")
    assert result.outcome_kind == "answered"
    assert {s.document_id for s in result.sources} == {1, 2}


def test_judge_keep_false_doc_is_excluded() -> None:
    """keep=false explicitly excludes a document regardless of its score."""
    reset_search_result_cache()
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("a [1][2].", citations=[1, 2])],
        judge_response=judge_response_json(
            verdicts=[
                {"document_id": 1, "keep": True, "reason": "", "score": 0.9},
                {
                    "document_id": 2,
                    "keep": False,
                    "reason": "not relevant",
                    "score": 0.8,
                },
            ]
        ),
    )
    result = _core(llm_client).answer("warranty?")
    assert result.outcome_kind == "answered"
    assert {s.document_id for s in result.sources} == {1}


def test_degraded_judge_keeps_all_documents() -> None:
    """A fail-open verdict keeps every document — degraded judge never blocks."""
    reset_search_result_cache()
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("a [1][2].", citations=[1, 2])],
        judge_response="not valid json",  # → degraded fail-open
    )
    result = _core(llm_client).answer("warranty?")
    assert result.outcome_kind == "answered"
    assert {s.document_id for s in result.sources} == {1, 2}


def test_all_keep_false_bails_to_no_match() -> None:
    """Every candidate explicitly keep=false → no_match, no synthesis."""
    reset_search_result_cache()
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("unreachable", citations=[])],
        judge_response=judge_response_json(
            verdicts=[
                {"document_id": 1, "keep": False, "reason": "no", "score": 0.9},
                {"document_id": 2, "keep": False, "reason": "no", "score": 0.8},
            ]
        ),
    )
    result = _core(llm_client).answer("warranty?")
    assert result.outcome_kind == "no_match"
    assert llm_client.synthesiser_calls == 0


def test_judge_bail_no_match_reason_is_judge_rejected() -> None:
    """Judge bailing (all docs dropped) sets no_match_reason='judge_rejected'."""
    reset_search_result_cache()
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("unreachable", citations=[])],
        judge_response=judge_response_json([], dropped_document_ids=[1, 2]),
    )
    result = _core(llm_client).answer("anything")
    assert result.no_match_reason == "judge_rejected"


def test_judge_bail_candidate_count_is_distinct_document_count() -> None:
    """Judge bail sets candidate_count to the number of distinct judged documents.

    The default _store_reader returns chunks for doc 1 and doc 2, so the
    candidate count should be 2.
    """
    reset_search_result_cache()
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("unreachable", citations=[])],
        judge_response=judge_response_json([], dropped_document_ids=[1, 2]),
    )
    result = _core(llm_client).answer("anything")
    assert result.candidate_count == 2


def test_judge_answered_result_leaves_no_match_reason_none() -> None:
    """A successful judge pass (docs kept) leaves no_match_reason as None."""
    reset_search_result_cache()
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("Found it [1].", citations=[1])],
        judge_response=judge_response_json([1], dropped_document_ids=[2]),
    )
    result = _core(llm_client).answer("warranty?")
    assert result.no_match_reason is None


def test_judge_answered_result_leaves_candidate_count_none() -> None:
    """A successful judge pass leaves candidate_count as None."""
    reset_search_result_cache()
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("Found it [1].", citations=[1])],
        judge_response=judge_response_json([1], dropped_document_ids=[2]),
    )
    result = _core(llm_client).answer("warranty?")
    assert result.candidate_count is None


def test_sources_are_ranked_by_judge_score_over_rrf() -> None:
    """A higher judge score outranks a higher RRF score in the source order.

    Doc 2 has the stronger RRF (vector) score but the weaker judge score, so the
    sources must lead with doc 1.
    """
    reset_search_result_cache()
    store_reader = _store_reader()
    # Doc 2 wins on RRF (higher vector score).
    store_reader.vector_search.return_value = [
        make_chunk_hit(chunk_id=1, document_id=1, score=0.1),
        make_chunk_hit(chunk_id=2, document_id=2, score=0.9),
    ]
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("a [1][2].", citations=[1, 2])],
        # Doc 1 is the stronger judge verdict (0.9 vs 0.6).
        judge_response=judge_response_json(
            verdicts=[
                {"document_id": 1, "keep": True, "reason": "", "score": 0.9},
                {"document_id": 2, "keep": True, "reason": "", "score": 0.6},
            ]
        ),
    )
    core = build_search_core(
        settings=make_search_settings(SEARCH_GATE_JUDGE=True),
        llm_client=llm_client,
        store_reader=store_reader,
        embedding_client=_embedding_client(),
    )
    result = core.answer("warranty?")
    ordered_ids = [s.document_id for s in result.sources]
    assert ordered_ids == [1, 2]


def test_sources_without_judge_scores_fall_back_to_rrf_order() -> None:
    """With the judge off, sources keep the descending-RRF order (degraded path)."""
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
    core = build_search_core(
        settings=make_search_settings(SEARCH_GATE_JUDGE=False),
        llm_client=llm_client,
        store_reader=store_reader,
        embedding_client=_embedding_client(),
    )
    result = core.answer("warranty?")
    # With no judge scores the order falls back to the fused score, descending.
    scores = [s.score for s in result.sources]
    assert scores == sorted(scores, reverse=True)


def test_judge_candidates_carry_resolved_metadata() -> None:
    """_judge_candidates populates title/date/correspondent/type from get_documents.

    The store look-up returns taxonomy-resolved IndexedDocuments, so the judge
    candidate's correspondent/type are names, not ids. Asserted via the judge
    user message the scripted client receives.
    """
    reset_search_result_cache()
    captured: dict[str, str] = {}

    class _CapturingClient(ScriptedLLMClient):
        def route(self, *, model, messages, **kw):
            system = next((m["content"] for m in messages if m["role"] == "system"), "")
            if "document-relevance judge" in system:
                captured["user"] = next(
                    (m["content"] for m in messages if m["role"] == "user"), ""
                )
            return super().route(model=model, messages=messages, **kw)

    llm_client = _CapturingClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("a [1].", citations=[1])],
        judge_response=judge_response_json([1, 2]),
    )
    store_reader = _store_reader()
    store_reader.get_documents.return_value = [
        make_indexed_document(
            document_id=1,
            title="Payslip April 2025",
            correspondent="Acme Ltd",
            document_type="Payslip",
            created="2025-04-28T00:00:00+00:00",
        ),
        make_indexed_document(document_id=2, title="Holiday photos"),
    ]
    core = build_search_core(
        settings=make_search_settings(SEARCH_GATE_JUDGE=True),
        llm_client=llm_client,
        store_reader=store_reader,
        embedding_client=_embedding_client(),
    )
    core.answer("April salary?")
    user = captured["user"]
    assert "title: Payslip April 2025" in user
    assert "from: Acme Ltd" in user
    assert "type: Payslip" in user
    assert "date: 2025-04-28T00:00:00+00:00" in user


class _RecordingClient(ScriptedLLMClient):
    """Records the user turn of every judge and synthesiser call."""

    def __init__(self, *args, **kwargs) -> None:  # type: ignore[no-untyped-def]
        super().__init__(*args, **kwargs)
        self.judge_users: list[str] = []
        self.synth_users: list[str] = []

    def route(self, *, model, messages, **kw):  # type: ignore[no-untyped-def]
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        user = next((m["content"] for m in messages if m["role"] == "user"), "")
        if "document-relevance judge" in system:
            self.judge_users.append(user)
        elif "search-query planning engine" not in system:
            self.synth_users.append(user)
        return super().route(model=model, messages=messages, **kw)


def test_refinement_judges_only_documents_not_judged_before() -> None:
    """Pass 1 judges 1 and 2 (keeps 1); the refinement finds 2 again and 3."""
    reset_search_result_cache()
    llm_client = _RecordingClient(
        planner_response=planner_response_json(),
        replan_response=planner_response_json(
            specs=[_make_spec(semantic="the boiler certificate")]
        ),
        synthesiser_responses=[
            needs_more_response_json("Look for the certificate."),
            answered_response_json("To 2028 [1][3].", citations=[1, 3]),
        ],
        judge_response=judge_response_json([1, 3], dropped_document_ids=[2]),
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
    store_reader.get_documents.side_effect = lambda ids: [
        make_indexed_document(document_id=document_id) for document_id in ids
    ]
    result = _core_with(llm_client, store_reader, SEARCH_MAX_REFINEMENTS=1).answer(
        "boiler warranty?"
    )

    assert len(llm_client.judge_users) == 2
    second = llm_client.judge_users[1]
    assert "doc THREE" in second
    assert "doc ONE" not in second and "doc TWO" not in second
    # Document 2 stays dropped and document 1 stays kept without a second look.
    assert "doc TWO" not in llm_client.synth_users[1]
    assert "doc ONE" in llm_client.synth_users[1]
    assert {s.document_id for s in result.sources} == {1, 3}


def test_refinement_that_finds_nothing_new_makes_no_judge_call() -> None:
    reset_search_result_cache()
    llm_client = _RecordingClient(
        planner_response=planner_response_json(),
        replan_response=planner_response_json(
            specs=[_make_spec(semantic="something else")]
        ),
        synthesiser_responses=[
            needs_more_response_json("More please."),
            answered_response_json("Yes [1].", citations=[1]),
        ],
        judge_response=judge_response_json([1, 2]),
    )
    result = _core(llm_client, SEARCH_MAX_REFINEMENTS=1).answer("warranty?")
    assert llm_client.judge_calls == 1
    assert result.outcome_kind == "answered"


def test_judge_sees_the_part_of_a_long_chunk_that_matches_the_question() -> None:
    reset_search_result_cache()
    llm_client = _RecordingClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("D [1].", citations=[1])],
        judge_response=judge_response_json([1]),
    )
    store_reader = _store_reader()
    store_reader.vector_search.return_value = [
        make_chunk_hit(
            chunk_id=1,
            document_id=1,
            text="Payment terms apply. " * 40 + "Your council tax band is D.",
        )
    ]
    _core_with(llm_client, store_reader).answer("what is my council tax band")
    assert "council tax band is D" in llm_client.judge_users[0]


def test_a_search_scoped_to_chosen_documents_skips_the_judge() -> None:
    reset_search_result_cache()
    llm_client = ScriptedLLMClient(
        planner_response=planner_response_json(),
        synthesiser_responses=[answered_response_json("a [1].", citations=[1])],
        judge_response=judge_response_json([], dropped_document_ids=[1, 2]),
    )
    scope = SearchFilters(
        date_from=None,
        date_to=None,
        correspondent_id=None,
        document_type_id=None,
        tag_ids=(),
        document_ids=(1, 2),
    )
    result = _core(llm_client).answer("what does it say?", ui_filters=scope)
    assert llm_client.judge_calls == 0
    assert result.outcome_kind == "answered"


def _core_with(llm_client, store_reader, **overrides):  # type: ignore[no-untyped-def]
    return build_search_core(
        settings=make_search_settings(SEARCH_GATE_JUDGE=True, **overrides),
        llm_client=llm_client,
        store_reader=store_reader,
        embedding_client=_embedding_client(),
    )


def test_more_read_than_matched_is_never_a_complete_set() -> None:
    from search.core import _aggregates_allowed
    from search.models import Coverage

    assert not _aggregates_allowed(Coverage(matched=3, read=5, basis="filters"), True)
    assert _aggregates_allowed(Coverage(matched=3, read=3, basis="filters"), True)


def test_a_document_counts_as_read_only_when_every_chunk_of_it_was() -> None:
    from search.core import _MatchSet
    from search.models import RetrievedChunk

    store_reader = _store_reader()
    # Document 1 has two chunks, document 2 one.
    store_reader.chunk_counts.return_value = {1: 2, 2: 1}
    core = _core(ScriptedLLMClient(planner_response_json(), []))
    core._store_reader = store_reader
    chunks = [
        RetrievedChunk(
            chunk_id=10, document_id=1, text="", page_hint=None, rrf_score=0.0
        ),
        RetrievedChunk(
            chunk_id=20, document_id=2, text="", page_hint=None, rrf_score=0.0
        ),
    ]

    coverage = core._coverage(_MatchSet(frozenset({1, 2}), "filters"), chunks)

    assert (coverage.matched, coverage.read) == (2, 1)


def test_an_unreadable_chunk_count_counts_nothing_as_read() -> None:
    from search.core import _MatchSet
    from search.models import RetrievedChunk
    from store import StoreError

    store_reader = _store_reader()
    store_reader.chunk_counts.side_effect = StoreError("chunk_counts query failed")
    core = _core(ScriptedLLMClient(planner_response_json(), []))
    core._store_reader = store_reader
    chunks = [
        RetrievedChunk(
            chunk_id=10, document_id=1, text="", page_hint=None, rrf_score=0.0
        )
    ]

    coverage = core._coverage(_MatchSet(frozenset({1}), "filters"), chunks)

    assert (coverage.matched, coverage.read) == (1, 0)
