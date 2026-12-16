"""Tests for search.retriever: RRF fusion and the retrieve() entry point.

Multi-spec behaviour is in :mod:`test_retriever_multispec` and ``resolve_specs``
in :mod:`test_resolve_specs`.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import openai
import pytest
import structlog

from common.embeddings import EmbeddingError
from search.models import RetrievalSignal, RetrievalSpec
from search.retriever import _RRF_K, Retriever
from store.reader import SearchFilters
from tests.helpers.factories import make_chunk_hit, make_search_settings


def _no_filters() -> SearchFilters:
    """An all-None SearchFilters — the "no restriction" candidate set."""
    return SearchFilters(
        date_from=None,
        date_to=None,
        correspondent_id=None,
        document_type_id=None,
        tag_ids=(),
    )


def _semantic(text: str) -> RetrievalSpec:
    """A semantic RetrievalSpec over the given query text, no filters."""
    return RetrievalSpec(
        mode="semantic",
        semantic=text,
        keywords=(),
        filters=_no_filters(),
        rationale="semantic",
    )


def _keyword(*terms: str) -> RetrievalSpec:
    """A keyword RetrievalSpec over the given terms, no filters."""
    return RetrievalSpec(
        mode="keyword",
        semantic=None,
        keywords=terms,
        filters=_no_filters(),
        rationale="keyword",
    )


def _retriever(top_k: int = 5) -> tuple[Retriever, MagicMock, MagicMock]:
    """Build a Retriever over fresh mocks; return it with the store and client.

    The caller scripts ``store_reader.vector_search`` /
    ``store_reader.keyword_search`` and ``embedding_client.embed``.
    """
    store_reader = MagicMock()
    embedding_client = MagicMock()
    retriever = Retriever(
        make_search_settings(SEARCH_TOP_K=top_k, SEARCH_PER_SPEC_K=top_k),
        store_reader,
        embedding_client,
    )
    return retriever, store_reader, embedding_client


def test_rrf_k_constant_is_sixty() -> None:
    """_RRF_K must be the canonical RRF constant, 60."""
    assert _RRF_K == 60


def test_rrf_fusion_hand_computed_two_lists() -> None:
    """RRF fuses two ranked lists; assert exact fused scores.

    List A (vector): chunk_id=1 at rank 0, chunk_id=2 at rank 1.
    List B (keyword): chunk_id=2 at rank 0, chunk_id=3 at rank 1.

    Expected RRF scores (1-based rank convention — rank 1 = position 0):
      chunk 1: 1/(60+1) = 1/61
      chunk 2: 1/(60+2) + 1/(60+1)   <- appears in both
      chunk 3: 1/(60+2) = 1/62
    """
    retriever, store_reader, embedding_client = _retriever(top_k=10)
    store_reader.vector_search.return_value = [
        make_chunk_hit(chunk_id=1, document_id=10),
        make_chunk_hit(chunk_id=2, document_id=20),
    ]
    store_reader.keyword_search.return_value = [
        make_chunk_hit(chunk_id=2, document_id=20),
        make_chunk_hit(chunk_id=3, document_id=30),
    ]
    embedding_client.embed.return_value = [[0.1, 0.2, 0.3]]

    chunks, _ = retriever.retrieve((_semantic("find me something"), _keyword("term")))

    score_by_chunk = {chunk.chunk_id: chunk.rrf_score for chunk in chunks}
    expected_chunk1 = 1 / (60 + 1)
    expected_chunk2 = 1 / (60 + 2) + 1 / (60 + 1)
    expected_chunk3 = 1 / (60 + 2)

    assert score_by_chunk[2] == pytest.approx(expected_chunk2)
    assert score_by_chunk[1] == pytest.approx(expected_chunk1)
    assert score_by_chunk[3] == pytest.approx(expected_chunk3)


def test_chunk_in_multiple_lists_ranks_above_single_list() -> None:
    """A chunk appearing in two ranked lists must have a higher fused score."""
    retriever, store_reader, embedding_client = _retriever(top_k=10)
    store_reader.vector_search.return_value = [
        make_chunk_hit(chunk_id=1, document_id=1),
        make_chunk_hit(chunk_id=2, document_id=2),
    ]
    store_reader.keyword_search.return_value = [
        make_chunk_hit(chunk_id=2, document_id=2),
    ]
    embedding_client.embed.return_value = [[0.1, 0.2]]

    chunks, _ = retriever.retrieve((_semantic("query"), _keyword("term")))

    score_by_chunk = {chunk.chunk_id: chunk.rrf_score for chunk in chunks}
    # chunk 2 is in both lists; chunk 1 is only in the vector list.
    assert score_by_chunk[2] > score_by_chunk[1]


def test_retrieve_empty_when_all_ranked_lists_are_empty() -> None:
    """retrieve returns ([], signal) when no chunks are found by any search method."""
    retriever, store_reader, embedding_client = _retriever(top_k=10)
    store_reader.vector_search.return_value = []
    store_reader.keyword_search.return_value = []
    embedding_client.embed.return_value = [[0.0, 0.0]]

    chunks, signal = retriever.retrieve(
        (_semantic("obscure query"), _keyword("unknown"))
    )

    assert chunks == []
    assert signal.best_vector_similarity is None
    assert signal.has_keyword_hit is False


def test_retrieve_embeds_all_semantic_specs_in_one_batch() -> None:
    """retrieve embeds every semantic spec's text in a single embed() call."""
    retriever, store_reader, embedding_client = _retriever(top_k=10)
    store_reader.vector_search.return_value = []
    store_reader.keyword_search.return_value = []
    embedding_client.embed.return_value = [[0.1], [0.2]]

    retriever.retrieve((_semantic("main query"), _semantic("second query")))

    embedding_client.embed.assert_called_once()
    texts_embedded = embedding_client.embed.call_args[0][0]
    assert "main query" in texts_embedded
    assert "second query" in texts_embedded


def _retryable_openai_error() -> openai.APIConnectionError:
    """A retryable OpenAI error — what embed() re-raises after exhausting retries.

    The retriever catches ``EMBEDDING_FAILURE_EXCEPTIONS``, whose retryable half is
    ``openai.APIError``.
    """
    return openai.APIConnectionError(request=MagicMock())


class TestRetrieveEmbeddingFailure:
    """An embedding failure makes the query contribute nothing — retrieve never raises.

    ``EmbeddingClient.embed`` raises ``EmbeddingError`` on a non-retryable failure
    (bad key, 400) and re-raises a retryable OpenAI error once its retries are
    exhausted; either would otherwise turn every search into a 500.
    """

    def test_embedding_error_degrades_to_empty(self) -> None:
        """An EmbeddingError out of embed() yields [] — keyword-less plan, no hit."""
        retriever, store_reader, embedding_client = _retriever(top_k=10)
        embedding_client.embed.side_effect = EmbeddingError("bad API key")

        # Must NOT raise.
        chunks, signal = retriever.retrieve((_semantic("a query"),))

        assert chunks == []
        assert signal.best_vector_similarity is None
        # Vector search is never reached when embedding fails.
        store_reader.vector_search.assert_not_called()

    def test_retryable_openai_error_degrades_to_empty(self) -> None:
        """A retry-exhausted retryable OpenAI error out of embed() also degrades."""
        retriever, store_reader, embedding_client = _retriever(top_k=10)
        embedding_client.embed.side_effect = _retryable_openai_error()

        chunks, _ = retriever.retrieve((_semantic("a query"),))

        assert chunks == []

    def test_embedding_failure_log_omits_the_error_message(self) -> None:
        retriever, _store_reader, embedding_client = _retriever(top_k=10)
        embedding_client.embed.side_effect = EmbeddingError("SENTINEL")

        with structlog.testing.capture_logs() as captured:
            retriever.retrieve((_semantic("a query"),))

        failed = [e for e in captured if e["event"] == "retriever.embedding_failed"]
        assert failed[0]["error_type"] == "EmbeddingError"
        assert "SENTINEL" not in repr(captured)

    def test_embedding_failure_still_allows_keyword_results(self) -> None:
        """When vector embedding fails, keyword search still contributes hits."""
        retriever, store_reader, embedding_client = _retriever(top_k=10)
        embedding_client.embed.side_effect = EmbeddingError("embedding endpoint down")
        store_reader.keyword_search.return_value = [
            make_chunk_hit(chunk_id=1, document_id=10),
        ]

        chunks, _ = retriever.retrieve((_semantic("a query"), _keyword("term")))

        # The keyword hit survives even though vector embedding failed.
        assert {chunk.chunk_id for chunk in chunks} == {1}


class TestRetrievalSignal:
    """retrieve() carries a RetrievalSignal alongside the fused chunks.

    The signal captures absolute retrieval quality that RRF discards:
    - best_vector_similarity: 1/(1+distance) for the closest vector hit
      (None when no vector pass ran or returned nothing).
    - has_keyword_hit: True when FTS5 returned ≥1 row.
    """

    def test_signal_is_second_element_of_return_tuple(self) -> None:
        """retrieve() returns a 2-tuple whose second element is a RetrievalSignal."""
        retriever, store_reader, embedding_client = _retriever(top_k=10)
        store_reader.vector_search.return_value = [
            make_chunk_hit(chunk_id=1, document_id=1, score=0.2)
        ]
        embedding_client.embed.return_value = [[0.1]]

        result = retriever.retrieve((_semantic("q"),))

        assert isinstance(result, tuple)
        assert len(result) == 2
        assert isinstance(result[1], RetrievalSignal)

    def test_best_vector_similarity_from_single_vector_hit(self) -> None:
        """best_vector_similarity = 1/(1+distance) for the one vector hit.

        Vector hit has distance 0.2.  Expected similarity = 1/(1+0.2) = 1/1.2.
        """
        retriever, store_reader, embedding_client = _retriever(top_k=10)
        store_reader.vector_search.return_value = [
            make_chunk_hit(chunk_id=1, document_id=1, score=0.2),
        ]
        embedding_client.embed.return_value = [[0.1]]

        _, signal = retriever.retrieve((_semantic("query"),))

        assert signal.best_vector_similarity == pytest.approx(1.0 / (1.0 + 0.2))

    def test_best_vector_similarity_is_minimum_distance_hit(self) -> None:
        """best_vector_similarity uses the hit with the smallest cosine distance.

        Two hits: distances 0.3 and 0.1.  Best similarity = 1/(1+0.1).
        """
        retriever, store_reader, embedding_client = _retriever(top_k=10)
        store_reader.vector_search.return_value = [
            make_chunk_hit(chunk_id=1, document_id=1, score=0.3),
            make_chunk_hit(chunk_id=2, document_id=2, score=0.1),
        ]
        embedding_client.embed.return_value = [[0.1]]

        _, signal = retriever.retrieve((_semantic("query"),))

        assert signal.best_vector_similarity == pytest.approx(1.0 / (1.0 + 0.1))

    def test_best_vector_similarity_across_multiple_vector_passes(self) -> None:
        """best_vector_similarity is taken across ALL vector passes.

        Two semantic specs → two vector_search calls.
        Pass 1 returns distance 0.4; pass 2 returns distance 0.05.
        Expected best similarity = 1/(1+0.05).
        """
        retriever, store_reader, embedding_client = _retriever(top_k=10)
        embedding_client.embed.return_value = [[0.1], [0.2]]
        store_reader.vector_search.side_effect = [
            [make_chunk_hit(chunk_id=1, document_id=1, score=0.4)],
            [make_chunk_hit(chunk_id=2, document_id=2, score=0.05)],
        ]

        _, signal = retriever.retrieve((_semantic("q1"), _semantic("q2")))

        assert signal.best_vector_similarity == pytest.approx(1.0 / (1.0 + 0.05))

    def test_best_vector_similarity_none_when_vector_search_empty(self) -> None:
        """best_vector_similarity is None when vector_search returns no hits."""
        retriever, store_reader, embedding_client = _retriever(top_k=10)
        store_reader.vector_search.return_value = []
        store_reader.keyword_search.return_value = [
            make_chunk_hit(chunk_id=1, document_id=1),
        ]
        embedding_client.embed.return_value = [[0.1]]

        _, signal = retriever.retrieve((_semantic("query"), _keyword("term")))

        assert signal.best_vector_similarity is None

    def test_best_vector_similarity_none_when_no_semantic_specs(self) -> None:
        """best_vector_similarity is None when there are no semantic specs.

        No semantic specs means no embedding call, so no vector pass runs.
        """
        retriever, store_reader, embedding_client = _retriever(top_k=10)
        store_reader.keyword_search.return_value = [
            make_chunk_hit(chunk_id=1, document_id=1),
        ]

        _, signal = retriever.retrieve((_keyword("term"),))

        assert signal.best_vector_similarity is None
        embedding_client.embed.assert_not_called()

    def test_best_vector_similarity_none_when_embedding_fails(self) -> None:
        """When embedding fails, no vector pass runs — best_vector_similarity is None."""
        retriever, store_reader, embedding_client = _retriever(top_k=10)
        embedding_client.embed.side_effect = EmbeddingError("no key")
        store_reader.keyword_search.return_value = [
            make_chunk_hit(chunk_id=1, document_id=1),
        ]

        _, signal = retriever.retrieve((_semantic("q"), _keyword("term")))

        assert signal.best_vector_similarity is None

    def test_has_keyword_hit_true_when_keyword_search_returns_rows(self) -> None:
        """has_keyword_hit is True when keyword_search returns ≥1 row."""
        retriever, store_reader, embedding_client = _retriever(top_k=10)
        store_reader.vector_search.return_value = []
        store_reader.keyword_search.return_value = [
            make_chunk_hit(chunk_id=1, document_id=1),
        ]
        embedding_client.embed.return_value = [[0.1]]

        _, signal = retriever.retrieve((_semantic("q"), _keyword("term")))

        assert signal.has_keyword_hit is True

    def test_has_keyword_hit_false_when_keyword_search_returns_empty(self) -> None:
        """has_keyword_hit is False when keyword_search returns nothing."""
        retriever, store_reader, embedding_client = _retriever(top_k=10)
        store_reader.vector_search.return_value = [
            make_chunk_hit(chunk_id=1, document_id=1, score=0.1)
        ]
        store_reader.keyword_search.return_value = []
        embedding_client.embed.return_value = [[0.1]]

        _, signal = retriever.retrieve((_semantic("q"), _keyword("term")))

        assert signal.has_keyword_hit is False

    def test_has_keyword_hit_false_when_no_keyword_specs(self) -> None:
        """has_keyword_hit is False when there are no keyword specs.

        No keyword specs means keyword_search is never called.
        """
        retriever, store_reader, embedding_client = _retriever(top_k=10)
        store_reader.vector_search.return_value = [
            make_chunk_hit(chunk_id=1, document_id=1, score=0.1)
        ]
        embedding_client.embed.return_value = [[0.1]]

        _, signal = retriever.retrieve((_semantic("q"),))

        assert signal.has_keyword_hit is False
        store_reader.keyword_search.assert_not_called()

    def test_signal_correct_with_both_vector_and_keyword_hits(self) -> None:
        """Signal is populated correctly when both vector and keyword search return hits."""
        retriever, store_reader, embedding_client = _retriever(top_k=10)
        store_reader.vector_search.return_value = [
            make_chunk_hit(chunk_id=1, document_id=1, score=0.15),
        ]
        store_reader.keyword_search.return_value = [
            make_chunk_hit(chunk_id=2, document_id=2),
        ]
        embedding_client.embed.return_value = [[0.1]]

        _, signal = retriever.retrieve((_semantic("q"), _keyword("term")))

        assert signal.best_vector_similarity == pytest.approx(1.0 / (1.0 + 0.15))
        assert signal.has_keyword_hit is True

    def test_signal_both_none_false_when_all_searches_empty(self) -> None:
        """Signal defaults when every search pass returns nothing."""
        retriever, store_reader, embedding_client = _retriever(top_k=10)
        store_reader.vector_search.return_value = []
        store_reader.keyword_search.return_value = []
        embedding_client.embed.return_value = [[0.1]]

        _, signal = retriever.retrieve((_semantic("q"), _keyword("term")))

        assert signal.best_vector_similarity is None
        assert signal.has_keyword_hit is False


def test_a_bad_ui_date_from_does_not_beat_the_planners_date_from() -> None:
    from search.retriever import _intersect

    spec = SearchFilters(
        date_from="2025-04-01",
        date_to=None,
        correspondent_id=None,
        document_type_id=None,
        tag_ids=(),
    )
    ui = SearchFilters(
        date_from="April 2025",
        date_to=None,
        correspondent_id=None,
        document_type_id=None,
        tag_ids=(),
    )

    assert _intersect(spec, ui).date_from == "2025-04-01"


def test_a_bad_ui_date_to_does_not_beat_the_planners_date_to() -> None:
    from search.retriever import _intersect

    spec = SearchFilters(
        date_from=None,
        date_to="2025-01-31",
        correspondent_id=None,
        document_type_id=None,
        tag_ids=(),
    )
    ui = SearchFilters(
        date_from=None,
        date_to="2024-13-45",
        correspondent_id=None,
        document_type_id=None,
        tag_ids=(),
    )

    assert _intersect(spec, ui).date_to == "2025-01-31"


def test_strict_resolution_keeps_every_spec_inside_the_user_filters() -> None:
    """Strict mode adds no unfiltered twin and no date-guessing spec."""
    from datetime import date

    from search.refinement import raw_rag_plan
    from search.retriever import resolve_specs
    from tests.helpers.factories import make_facet_set

    ui = SearchFilters(
        date_from="2024-01-01",
        date_to="2024-12-31",
        correspondent_id=7,
        document_type_id=None,
        tag_ids=(3,),
    )
    args = dict(
        facets=make_facet_set(),
        ui_filters=ui,
        today=date(2026, 6, 10),
        query="electricity bill in March 2023",
        max_specs=8,
    )
    plan = raw_rag_plan("electricity bill in March 2023")

    assert len(resolve_specs(plan, **args)) > len(plan.specs)  # twins by default
    strict = resolve_specs(plan, strict=True, **args)
    assert len(strict) == len(plan.specs)
    assert all(spec.filters.correspondent_id == 7 for spec in strict)
