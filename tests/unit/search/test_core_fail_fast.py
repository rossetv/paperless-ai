"""Tests for the fail-fast layers in search.core.

Layer 0 rejects degenerate (too short) queries before the planner. A weak
match (Layer 2) no longer ends a search: the answer step is told how weak it
is and decides. The similarity floor is 0.0 in the test settings, so these
tests set a non-zero one. retrieve() applies Layer 0 and never checks
closeness.
"""

from __future__ import annotations

import json
import re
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
    planner_response_json,
)
from tests.eval.archive import RecordingLLM
from tests.unit.search.conftest import build_search_core

_NOT_FOUND = json.dumps(
    {
        "outcome": "answered",
        "answer": "No document mentions house deeds in Spain.",
        "citations": [],
        "answer_status": "not_found",
    }
)


def _store_reader_with_hits(
    *,
    vector_hits: list | None = None,
    keyword_hits: list | None = None,
) -> MagicMock:
    """A StoreReader returning the supplied hits; both default to a single hit."""
    store_reader = MagicMock()
    store_reader.list_facets.return_value = make_facet_set()
    store_reader.vector_search.return_value = (
        vector_hits
        if vector_hits is not None
        else [make_chunk_hit(chunk_id=1, document_id=1, score=0.1)]
    )
    store_reader.keyword_search.return_value = (
        keyword_hits if keyword_hits is not None else []
    )
    store_reader.get_documents.return_value = [make_indexed_document()]
    store_reader.get_stats.return_value = make_index_stats(
        document_count=1, chunk_count=3
    )
    store_reader.matching_document_ids.return_value = frozenset({1})
    store_reader.keyword_document_ids.return_value = frozenset({1})
    return store_reader


def _empty_store_reader() -> MagicMock:
    """A StoreReader that returns no hits at all."""
    store_reader = MagicMock()
    store_reader.list_facets.return_value = make_facet_set()
    store_reader.vector_search.return_value = []
    store_reader.keyword_search.return_value = []
    return store_reader


def _embedding_client() -> MagicMock:
    client = MagicMock()
    client.embed.return_value = [[0.1, 0.2, 0.3]]
    return client


def _core(llm_client, store_reader, **overrides):
    settings = make_search_settings(**overrides)
    return build_search_core(
        settings=settings,
        llm_client=llm_client,
        store_reader=store_reader,
        embedding_client=_embedding_client(),
    )


def _answered_llm(*, planner_json: str | None = None) -> ScriptedLLMClient:
    """LLM client that returns a normal planner plan and a simple Answered."""
    return ScriptedLLMClient(
        planner_response=planner_json
        if planner_json is not None
        else planner_response_json(),
        synthesiser_responses=[
            answered_response_json("Good answer [1].", citations=[1])
        ],
    )


class TestLayer0ShortQueryGuard:
    """A query shorter than SEARCH_MIN_QUERY_CHARS is rejected before the planner."""

    def setup_method(self) -> None:
        reset_search_result_cache()

    def test_single_char_query_returns_clarify_outcome(self) -> None:
        """A single-character query → outcome_kind == 'clarify'."""
        llm_client = _answered_llm()
        core = _core(llm_client, _store_reader_with_hits(), SEARCH_MIN_QUERY_CHARS=2)
        result = core.answer("a")
        assert result.outcome_kind == "clarify"

    def test_empty_query_returns_clarify_outcome(self) -> None:
        """An empty string → outcome_kind == 'clarify'."""
        llm_client = _answered_llm()
        core = _core(llm_client, _store_reader_with_hits(), SEARCH_MIN_QUERY_CHARS=2)
        result = core.answer("")
        assert result.outcome_kind == "clarify"

    def test_whitespace_only_query_returns_clarify_outcome(self) -> None:
        """Pure whitespace is treated as degenerate (strip() reduces it below floor)."""
        llm_client = _answered_llm()
        core = _core(llm_client, _store_reader_with_hits(), SEARCH_MIN_QUERY_CHARS=2)
        result = core.answer("   ")
        assert result.outcome_kind == "clarify"

    def test_short_query_planner_is_not_called(self) -> None:
        """Layer 0 fires before the planner — zero LLM calls."""
        llm_client = _answered_llm()
        core = _core(llm_client, _store_reader_with_hits(), SEARCH_MIN_QUERY_CHARS=2)
        core.answer("x")
        assert llm_client.planner_calls == 0

    def test_short_query_synthesiser_is_not_called(self) -> None:
        """Layer 0 fires before synthesis — zero LLM calls."""
        llm_client = _answered_llm()
        core = _core(llm_client, _store_reader_with_hits(), SEARCH_MIN_QUERY_CHARS=2)
        core.answer("x")
        assert llm_client.synthesiser_calls == 0

    def test_short_query_makes_zero_llm_calls(self) -> None:
        """Layer 0 costs absolutely no LLM calls."""
        llm_client = _answered_llm()
        core = _core(llm_client, _store_reader_with_hits(), SEARCH_MIN_QUERY_CHARS=2)
        result = core.answer("a")
        assert llm_client.total_calls == 0
        assert result.stats.llm_calls == 0

    def test_query_at_exactly_the_floor_proceeds(self) -> None:
        """A query of exactly SEARCH_MIN_QUERY_CHARS chars is NOT rejected."""
        llm_client = _answered_llm()
        store_reader = _store_reader_with_hits()
        core = _core(llm_client, store_reader, SEARCH_MIN_QUERY_CHARS=2)
        result = core.answer("ab")
        # Planner was called — Layer 0 did not fire.
        assert llm_client.planner_calls == 1
        assert result.outcome_kind != "clarify"

    def test_query_above_floor_proceeds(self) -> None:
        """A query well above the floor is answered normally."""
        llm_client = _answered_llm()
        core = _core(llm_client, _store_reader_with_hits(), SEARCH_MIN_QUERY_CHARS=2)
        result = core.answer("boiler warranty")
        assert result.outcome_kind == "answered"
        assert llm_client.total_calls == 2

    def test_short_query_has_no_sources(self) -> None:
        """Layer 0 clarify result carries no sources."""
        llm_client = _answered_llm()
        core = _core(llm_client, _store_reader_with_hits(), SEARCH_MIN_QUERY_CHARS=2)
        result = core.answer("z")
        assert result.sources == ()

    def test_layer0_in_retrieve_also_returns_clarify(self) -> None:
        """retrieve() also applies Layer 0 — short query → clarify, retriever not called."""
        llm_client = _answered_llm()
        store_reader = _store_reader_with_hits()
        core = _core(llm_client, store_reader, SEARCH_MIN_QUERY_CHARS=2)
        result = core.retrieve("a")
        assert result.outcome_kind == "clarify"
        assert llm_client.planner_calls == 0
        store_reader.vector_search.assert_not_called()

    def test_short_query_ceiling_respected(self) -> None:
        """Layer 0 path makes at most 3 LLM calls (actually 0)."""
        llm_client = _answered_llm()
        core = _core(llm_client, _store_reader_with_hits(), SEARCH_MIN_QUERY_CHARS=2)
        result = core.answer("a")
        assert result.stats.llm_calls <= 3


class TestEmptyPlanDatedQuery:
    """A planner ``{"specs": []}`` response over a dated query is handled cleanly.

    With the adequacy gate off it parses to ``RetrievalPlan(specs=())`` and the date
    safety net fires with an empty resolved list; it must synthesise a
    broad-semantic base from the raw query rather than raise IndexError.
    """

    def setup_method(self) -> None:
        reset_search_result_cache()

    def _empty_specs_llm(self) -> ScriptedLLMClient:
        return ScriptedLLMClient(
            planner_response=planner_response_json(specs=[]),
            synthesiser_responses=[
                answered_response_json("Found something [1].", citations=[1])
            ],
        )

    def test_answer_empty_plan_dated_query_does_not_500(self) -> None:
        """core.answer with an empty plan + a year in the query returns cleanly."""
        llm_client = self._empty_specs_llm()
        core = _core(
            llm_client,
            _store_reader_with_hits(),
            SEARCH_GATE_ADEQUACY=False,
            SEARCH_GATE_JUDGE=False,
        )

        # The query names an explicit period, so the date safety net fires.
        result = core.answer("invoices 2025")

        assert result.outcome_kind in ("answered", "no_match")
        assert llm_client.planner_calls == 1

    def test_retrieve_empty_plan_dated_query_does_not_500(self) -> None:
        """core.retrieve with an empty plan + a dated query returns cleanly too."""
        llm_client = self._empty_specs_llm()
        core = _core(
            llm_client,
            _store_reader_with_hits(),
            SEARCH_GATE_ADEQUACY=False,
        )

        result = core.retrieve("invoices 2025")

        # retrieve() never synthesises; it returns sources (or none) without raising.
        assert result.outcome_kind in ("answered", "no_match")

    def test_answer_empty_plan_non_dated_query_no_match(self) -> None:
        """An empty plan + a non-temporal query yields a clean no-match, not a crash."""
        llm_client = self._empty_specs_llm()
        core = _core(
            llm_client,
            _empty_store_reader(),
            SEARCH_GATE_ADEQUACY=False,
        )

        result = core.answer("invoices")

        # No specs, no safety net, no hits — a no-match, never an exception.
        assert result.outcome_kind == "no_match"


class TestLayer2RelevanceGate:
    """A match with low absolute similarity and no keyword hit is weak: the
    answer step is told, and still answers.

    The retriever converts distance to similarity via 1/(1+distance): score 0.9
    gives about 0.526 and score 5.0 about 0.167, either side of the 0.5 threshold.
    """

    _MIN_SIM = 0.5  # non-zero threshold used in all Layer-2 tests

    def setup_method(self) -> None:
        reset_search_result_cache()

    def test_a_weak_match_is_answered_not_a_no_match(self) -> None:
        """Low similarity + no keyword hit → the answer step still answers."""
        # score=5.0 → similarity=1/6≈0.167, which is below 0.5.
        weak_hits = [make_chunk_hit(chunk_id=1, document_id=1, score=5.0)]
        llm_client = _answered_llm()
        core = _core(
            llm_client,
            _store_reader_with_hits(vector_hits=weak_hits, keyword_hits=[]),
            SEARCH_GATE_RELEVANCE=True,
            SEARCH_RELEVANCE_MIN_SIMILARITY=self._MIN_SIM,
        )
        result = core.answer("house deeds in Spain")
        assert result.outcome_kind == "answered"
        assert result.answer == "Good answer [1]."

    def test_a_weak_match_tells_the_answer_step_how_weak(self) -> None:
        """The answer step is called once and told the closest match's score."""
        weak_hits = [make_chunk_hit(chunk_id=1, document_id=1, score=5.0)]
        llm_client = RecordingLLM(
            planner_response_json(),
            [answered_response_json("Good answer [1].", citations=[1])],
        )
        core = _core(
            llm_client,
            _store_reader_with_hits(vector_hits=weak_hits, keyword_hits=[]),
            SEARCH_GATE_RELEVANCE=True,
            SEARCH_RELEVANCE_MIN_SIMILARITY=self._MIN_SIM,
        )
        core.answer("house deeds in Spain")
        (prompt,) = llm_client.synthesiser_prompts
        assert "The closest match is weak (0.17)." in prompt

    def test_a_weak_match_the_model_finds_nothing_in_has_no_sources(self) -> None:
        """Not found by the answer step: no unrelated document is shown."""
        weak_hits = [make_chunk_hit(chunk_id=1, document_id=1, score=5.0)]
        llm_client = ScriptedLLMClient(
            planner_response=planner_response_json(),
            synthesiser_responses=[_NOT_FOUND],
        )
        core = _core(
            llm_client,
            _store_reader_with_hits(vector_hits=weak_hits, keyword_hits=[]),
            SEARCH_GATE_RELEVANCE=True,
            SEARCH_RELEVANCE_MIN_SIMILARITY=self._MIN_SIM,
        )
        result = core.answer("house deeds in Spain")
        assert result.answer_status == "not_found"
        assert result.sources == ()

    def test_a_weak_match_is_never_given_the_no_match_message(self) -> None:
        """The answer is the answer step's own, not the fixed no-match text."""
        weak_hits = [make_chunk_hit(chunk_id=1, document_id=1, score=5.0)]
        llm_client = ScriptedLLMClient(
            planner_response=planner_response_json(),
            synthesiser_responses=[_NOT_FOUND],
        )
        core = _core(
            llm_client,
            _store_reader_with_hits(vector_hits=weak_hits, keyword_hits=[]),
            SEARCH_GATE_RELEVANCE=True,
            SEARCH_RELEVANCE_MIN_SIMILARITY=self._MIN_SIM,
        )
        result = core.answer("house deeds in Spain")
        assert result.answer == "No document mentions house deeds in Spain."

    def test_layer2_ceiling_respected(self) -> None:
        """Layer 2 path: at most 3 LLM calls (only planner ran)."""
        weak_hits = [make_chunk_hit(chunk_id=1, document_id=1, score=5.0)]
        llm_client = _answered_llm()
        core = _core(
            llm_client,
            _store_reader_with_hits(vector_hits=weak_hits, keyword_hits=[]),
            SEARCH_GATE_RELEVANCE=True,
            SEARCH_RELEVANCE_MIN_SIMILARITY=self._MIN_SIM,
        )
        result = core.answer("house deeds in Spain")
        assert result.stats.llm_calls <= 3

    def test_low_similarity_with_keyword_hit_synth_is_called(self) -> None:
        """A keyword hit protects against Layer 2 rejection even when sim is low."""
        weak_hits = [make_chunk_hit(chunk_id=1, document_id=1, score=5.0)]
        keyword_hit = [make_chunk_hit(chunk_id=2, document_id=1, score=1.0)]
        # Use a planner response with keyword_terms so the retriever runs
        # keyword_search and produces has_keyword_hit=True in the signal.
        llm_client = ScriptedLLMClient(
            planner_response=planner_response_json(
                specs=[
                    _make_spec(),
                    _make_spec(mode="keyword", semantic=None, keywords=["warranty"]),
                ]
            ),
            synthesiser_responses=[
                answered_response_json("Found it [1].", citations=[1])
            ],
        )
        core = _core(
            llm_client,
            _store_reader_with_hits(vector_hits=weak_hits, keyword_hits=keyword_hit),
            SEARCH_GATE_RELEVANCE=True,
            SEARCH_RELEVANCE_MIN_SIMILARITY=self._MIN_SIM,
        )
        core.answer("boiler warranty certificate")
        assert llm_client.synthesiser_calls == 1

    def test_low_similarity_with_keyword_hit_outcome_is_answered(self) -> None:
        """Keyword protection: outcome_kind is 'answered', not 'no_match'."""
        weak_hits = [make_chunk_hit(chunk_id=1, document_id=1, score=5.0)]
        keyword_hit = [make_chunk_hit(chunk_id=2, document_id=1, score=1.0)]
        llm_client = ScriptedLLMClient(
            planner_response=planner_response_json(
                specs=[
                    _make_spec(),
                    _make_spec(mode="keyword", semantic=None, keywords=["warranty"]),
                ]
            ),
            synthesiser_responses=[
                answered_response_json("Found it [1].", citations=[1])
            ],
        )
        core = _core(
            llm_client,
            _store_reader_with_hits(vector_hits=weak_hits, keyword_hits=keyword_hit),
            SEARCH_GATE_RELEVANCE=True,
            SEARCH_RELEVANCE_MIN_SIMILARITY=self._MIN_SIM,
        )
        result = core.answer("boiler warranty certificate")
        assert result.outcome_kind == "answered"

    def test_none_similarity_synth_is_called_fail_open(self) -> None:
        """When no vector search ran (sim is None), Layer 2 must NOT reject."""
        # No vector hits → best_vector_similarity is None.
        llm_client = ScriptedLLMClient(
            planner_response=planner_response_json(
                specs=[
                    _make_spec(),
                    _make_spec(mode="keyword", semantic=None, keywords=["warranty"]),
                ]
            ),
            synthesiser_responses=[
                answered_response_json("Found it [1].", citations=[1])
            ],
        )
        # keyword_hits provides chunks so retrieval is non-empty.
        keyword_hit = [make_chunk_hit(chunk_id=1, document_id=1, score=1.0)]
        store_reader = _store_reader_with_hits(vector_hits=[], keyword_hits=keyword_hit)
        core = _core(
            llm_client,
            store_reader,
            SEARCH_GATE_RELEVANCE=True,
            SEARCH_RELEVANCE_MIN_SIMILARITY=self._MIN_SIM,
        )
        core.answer("warranty")
        assert llm_client.synthesiser_calls == 1

    def test_none_similarity_outcome_is_not_no_match(self) -> None:
        """Fail-open path: outcome_kind must not be 'no_match'."""
        llm_client = ScriptedLLMClient(
            planner_response=planner_response_json(
                specs=[
                    _make_spec(),
                    _make_spec(mode="keyword", semantic=None, keywords=["warranty"]),
                ]
            ),
            synthesiser_responses=[
                answered_response_json("Found it [1].", citations=[1])
            ],
        )
        keyword_hit = [make_chunk_hit(chunk_id=1, document_id=1, score=1.0)]
        store_reader = _store_reader_with_hits(vector_hits=[], keyword_hits=keyword_hit)
        core = _core(
            llm_client,
            store_reader,
            SEARCH_GATE_RELEVANCE=True,
            SEARCH_RELEVANCE_MIN_SIMILARITY=self._MIN_SIM,
        )
        result = core.answer("warranty")
        assert result.outcome_kind == "answered"

    def test_gate_disabled_synth_called_even_when_signal_weak(self) -> None:
        """When SEARCH_GATE_RELEVANCE=False the gate is bypassed unconditionally."""
        weak_hits = [make_chunk_hit(chunk_id=1, document_id=1, score=5.0)]
        llm_client = _answered_llm()
        core = _core(
            llm_client,
            _store_reader_with_hits(vector_hits=weak_hits, keyword_hits=[]),
            SEARCH_GATE_RELEVANCE=False,
            SEARCH_RELEVANCE_MIN_SIMILARITY=self._MIN_SIM,
        )
        core.answer("house deeds in Spain")
        assert llm_client.synthesiser_calls == 1

    def test_gate_disabled_outcome_is_answered(self) -> None:
        """Gate off: the result is 'answered', not 'no_match'."""
        weak_hits = [make_chunk_hit(chunk_id=1, document_id=1, score=5.0)]
        llm_client = _answered_llm()
        core = _core(
            llm_client,
            _store_reader_with_hits(vector_hits=weak_hits, keyword_hits=[]),
            SEARCH_GATE_RELEVANCE=False,
            SEARCH_RELEVANCE_MIN_SIMILARITY=self._MIN_SIM,
        )
        result = core.answer("house deeds in Spain")
        assert result.outcome_kind == "answered"

    def test_high_similarity_normal_query_is_answered(self) -> None:
        """A genuine, relevant query follows the normal answered path."""
        # score=0.1 → similarity=1/1.1≈0.909, well above the 0.5 threshold.
        strong_hits = [make_chunk_hit(chunk_id=1, document_id=1, score=0.1)]
        llm_client = _answered_llm()
        core = _core(
            llm_client,
            _store_reader_with_hits(vector_hits=strong_hits, keyword_hits=[]),
            SEARCH_GATE_RELEVANCE=True,
            SEARCH_RELEVANCE_MIN_SIMILARITY=self._MIN_SIM,
        )
        result = core.answer("when does my boiler warranty expire?")
        assert result.outcome_kind == "answered"
        assert llm_client.synthesiser_calls == 1

    def test_high_similarity_ceiling_respected(self) -> None:
        """Normal path: exactly 2 LLM calls (plan + synth) ≤ 3."""
        strong_hits = [make_chunk_hit(chunk_id=1, document_id=1, score=0.1)]
        llm_client = _answered_llm()
        core = _core(
            llm_client,
            _store_reader_with_hits(vector_hits=strong_hits, keyword_hits=[]),
            SEARCH_GATE_RELEVANCE=True,
            SEARCH_RELEVANCE_MIN_SIMILARITY=self._MIN_SIM,
        )
        result = core.answer("when does my boiler warranty expire?")
        assert result.stats.llm_calls <= 3
        assert result.stats.llm_calls == 2

    def test_a_weak_match_is_never_a_weak_relevance_no_match(self) -> None:
        """No result is a no-match for weak relevance any more."""
        weak_hits = [make_chunk_hit(chunk_id=1, document_id=1, score=5.0)]
        llm_client = _answered_llm()
        core = _core(
            llm_client,
            _store_reader_with_hits(vector_hits=weak_hits, keyword_hits=[]),
            SEARCH_GATE_RELEVANCE=True,
            SEARCH_RELEVANCE_MIN_SIMILARITY=self._MIN_SIM,
        )
        result = core.answer("house deeds in Spain")
        assert result.no_match_reason is None
        assert result.candidate_count is None

    def test_a_search_of_chosen_documents_is_answered_however_weak(self) -> None:
        weak_hits = [make_chunk_hit(chunk_id=1, document_id=1, score=5.0)]
        llm_client = _answered_llm()
        core = _core(
            llm_client,
            _store_reader_with_hits(vector_hits=weak_hits, keyword_hits=[]),
            SEARCH_GATE_RELEVANCE=True,
            SEARCH_RELEVANCE_MIN_SIMILARITY=self._MIN_SIM,
        )
        scope = SearchFilters(
            date_from=None,
            date_to=None,
            correspondent_id=None,
            document_type_id=None,
            tag_ids=(),
            document_ids=(1,),
        )
        result = core.answer("what does it say about the deposit?", ui_filters=scope)
        assert result.outcome_kind == "answered"
        assert llm_client.synthesiser_calls == 1

    def test_every_document_of_a_weak_match_reaches_the_answer_step(self) -> None:
        """Both documents retrieved are read, none dropped for being weak."""
        weak_hits = [
            make_chunk_hit(chunk_id=1, document_id=1, score=5.0),
            make_chunk_hit(chunk_id=2, document_id=2, score=5.0),
        ]
        llm_client = RecordingLLM(
            planner_response_json(),
            [answered_response_json("Good answer [1].", citations=[1])],
        )
        core = _core(
            llm_client,
            _store_reader_with_hits(vector_hits=weak_hits, keyword_hits=[]),
            SEARCH_GATE_RELEVANCE=True,
            SEARCH_RELEVANCE_MIN_SIMILARITY=self._MIN_SIM,
        )
        core.answer("house deeds in Spain")
        (prompt,) = llm_client.synthesiser_prompts
        assert set(re.findall(r"^\[(\d+)\]", prompt, re.M)) == {"1", "2"}

    def test_both_chunks_of_one_weak_document_reach_the_answer_step(self) -> None:
        """Two chunks of the same document are read together, as one document."""
        weak_hits = [
            make_chunk_hit(chunk_id=1, document_id=1, score=5.0, text="First part."),
            make_chunk_hit(chunk_id=2, document_id=1, score=5.0, text="Second part."),
        ]
        llm_client = RecordingLLM(
            planner_response_json(),
            [answered_response_json("Good answer [1].", citations=[1])],
        )
        core = _core(
            llm_client,
            _store_reader_with_hits(vector_hits=weak_hits, keyword_hits=[]),
            SEARCH_GATE_RELEVANCE=True,
            SEARCH_RELEVANCE_MIN_SIMILARITY=self._MIN_SIM,
        )
        core.answer("house deeds in Spain")
        (prompt,) = llm_client.synthesiser_prompts
        assert "First part." in prompt and "Second part." in prompt

    def test_answered_result_leaves_no_match_reason_none(self) -> None:
        """An answered result must leave no_match_reason as None."""
        strong_hits = [make_chunk_hit(chunk_id=1, document_id=1, score=0.1)]
        llm_client = _answered_llm()
        core = _core(
            llm_client,
            _store_reader_with_hits(vector_hits=strong_hits, keyword_hits=[]),
            SEARCH_GATE_RELEVANCE=True,
            SEARCH_RELEVANCE_MIN_SIMILARITY=self._MIN_SIM,
        )
        result = core.answer("when does my boiler warranty expire?")
        assert result.no_match_reason is None

    def test_answered_result_leaves_candidate_count_none(self) -> None:
        """An answered result must leave candidate_count as None."""
        strong_hits = [make_chunk_hit(chunk_id=1, document_id=1, score=0.1)]
        llm_client = _answered_llm()
        core = _core(
            llm_client,
            _store_reader_with_hits(vector_hits=strong_hits, keyword_hits=[]),
            SEARCH_GATE_RELEVANCE=True,
            SEARCH_RELEVANCE_MIN_SIMILARITY=self._MIN_SIM,
        )
        result = core.answer("when does my boiler warranty expire?")
        assert result.candidate_count is None

    def test_retrieve_does_not_apply_layer2(self) -> None:
        """retrieve() is advisory — weak retrieval signal does not short-circuit it."""
        # score=5.0 → similarity≈0.167, well below the 0.5 threshold.
        weak_hits = [make_chunk_hit(chunk_id=1, document_id=1, score=5.0)]
        llm_client = _answered_llm()
        store_reader = _store_reader_with_hits(vector_hits=weak_hits, keyword_hits=[])
        core = _core(
            llm_client,
            store_reader,
            SEARCH_GATE_RELEVANCE=True,
            SEARCH_RELEVANCE_MIN_SIMILARITY=self._MIN_SIM,
        )
        result = core.retrieve("house deeds in Spain")
        # retrieve() must NOT return no_match due to the relevance signal.
        assert result.outcome_kind != "no_match"
        # retrieve() is plan-free pure RAG — it makes NO chat LLM call.
        assert llm_client.planner_calls == 0
