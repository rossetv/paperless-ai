"""Tests for search.sources: pure chunk-to-SourceDocument assembly."""

from __future__ import annotations

from unittest.mock import MagicMock

from search.sources import (
    _best_chunk_per_document,
    _snippet,
    assemble_sources,
    snippet_for,
)
from tests.helpers.factories import (
    make_indexed_document,
    make_relevance_thresholds,
    make_retrieved_chunk,
)

_BASE_URL = "http://paperless.example:8000"
_THRESHOLDS = make_relevance_thresholds()


def _reader(*indexed) -> MagicMock:
    store_reader = MagicMock()
    store_reader.get_documents.return_value = list(indexed)
    return store_reader


def _assemble(chunks, reader):
    return assemble_sources(chunks, reader, _BASE_URL, _THRESHOLDS)


class TestAssembleSources:
    def test_empty_chunks_yields_no_sources(self) -> None:
        assert _assemble([], _reader()) == ()

    def test_groups_chunks_by_document_keeping_best_score(self) -> None:
        chunks = [
            make_retrieved_chunk(chunk_id=1, document_id=7, rrf_score=0.2),
            make_retrieved_chunk(chunk_id=2, document_id=7, rrf_score=0.9),
        ]
        sources = _assemble(chunks, _reader(make_indexed_document(document_id=7)))
        assert len(sources) == 1
        assert sources[0].document_id == 7
        assert sources[0].score == 0.9  # best of the two chunks

    def test_sources_are_ordered_by_score_descending(self) -> None:
        chunks = [
            make_retrieved_chunk(chunk_id=1, document_id=1, rrf_score=0.1),
            make_retrieved_chunk(chunk_id=2, document_id=2, rrf_score=0.8),
        ]
        reader = _reader(
            make_indexed_document(document_id=1),
            make_indexed_document(document_id=2),
        )
        sources = _assemble(chunks, reader)
        assert [s.document_id for s in sources] == [2, 1]

    def test_paperless_url_joins_base_and_document_id(self) -> None:
        chunks = [make_retrieved_chunk(chunk_id=1, document_id=42, rrf_score=0.5)]
        sources = _assemble(chunks, _reader(make_indexed_document(document_id=42)))
        assert sources[0].paperless_url == f"{_BASE_URL}/documents/42/"

    def test_resolves_taxonomy_names_from_the_index(self) -> None:
        chunks = [make_retrieved_chunk(chunk_id=1, document_id=5, rrf_score=0.5)]
        indexed = make_indexed_document(
            document_id=5, correspondent="npower", document_type="invoice"
        )
        sources = _assemble(chunks, _reader(indexed))
        assert sources[0].correspondent == "npower"
        assert sources[0].document_type == "invoice"

    def test_missing_index_row_falls_back_to_none_names(self) -> None:
        # Document retrieved but pruned before assembly: get_documents returns [].
        chunks = [make_retrieved_chunk(chunk_id=1, document_id=9, rrf_score=0.5)]
        sources = _assemble(chunks, _reader())
        assert len(sources) == 1
        assert sources[0].title is None
        assert sources[0].correspondent is None
        assert sources[0].paperless_url == f"{_BASE_URL}/documents/9/"


class TestRelevanceTier:
    """The qualitative tier is derived from a document's best vector similarity
    via the standalone cut-points: weak < 0.60 ≤ partial < 0.66 ≤ good < 0.70 ≤
    strong."""

    def _tier_for(self, similarity: float | None) -> str:
        chunks = [
            make_retrieved_chunk(
                chunk_id=1, document_id=1, rrf_score=0.5, vector_similarity=similarity
            )
        ]
        sources = _assemble(chunks, _reader(make_indexed_document(document_id=1)))
        return sources[0].relevance_tier

    def test_strong_at_or_above_floor_plus_010(self) -> None:
        assert self._tier_for(0.74) == "strong"  # e.g. the property-deeds query

    def test_good_band(self) -> None:
        assert self._tier_for(0.68) == "good"

    def test_partial_band(self) -> None:
        assert self._tier_for(0.62) == "partial"

    def test_weak_below_floor(self) -> None:
        assert self._tier_for(0.55) == "weak"  # off-topic / vague

    def test_keyword_only_document_defaults_to_good(self) -> None:
        # No vector similarity (keyword-only hit) → "good", not "weak".
        assert self._tier_for(None) == "good"

    def test_uses_the_best_similarity_across_a_documents_chunks(self) -> None:
        # The higher-similarity chunk decides the tier even when a lower-
        # similarity chunk wins the rrf_score (and thus the snippet).
        chunks = [
            make_retrieved_chunk(
                chunk_id=1, document_id=1, rrf_score=0.9, vector_similarity=0.55
            ),
            make_retrieved_chunk(
                chunk_id=2, document_id=1, rrf_score=0.1, vector_similarity=0.74
            ),
        ]
        sources = _assemble(chunks, _reader(make_indexed_document(document_id=1)))
        assert sources[0].relevance_tier == "strong"


class TestBestChunkPerDocument:
    def test_picks_the_highest_scoring_chunk_snippet(self) -> None:
        chunks = [
            make_retrieved_chunk(chunk_id=1, document_id=1, text="low", rrf_score=0.1),
            make_retrieved_chunk(chunk_id=2, document_id=1, text="high", rrf_score=0.9),
        ]
        best_score, snippet, best_similarity = _best_chunk_per_document(chunks)
        assert best_score == {1: 0.9}
        assert snippet == {1: "high"}
        assert 1 in best_similarity


class TestSnippet:
    def test_collapses_whitespace(self) -> None:
        assert _snippet("a   ragged\n\ntext") == "a ragged text"

    def test_truncates_with_ellipsis(self) -> None:
        long_text = "x " * 400
        snippet = _snippet(long_text)
        assert snippet.endswith("…")
        assert len(snippet) <= 281  # 280 chars + the ellipsis


class TestSnippetFor:
    """The judge's snippet is the part of the chunk that matches the question."""

    def test_a_match_deep_in_a_long_text_is_shown(self) -> None:
        text = "Terms and conditions apply. " * 40 + "Council tax band D for 2024."
        snippet = snippet_for(text, "what is my council tax band")
        assert "Council tax band D" in snippet
        assert len(snippet) <= 282  # 280 chars + an ellipsis at each end

    def test_the_window_with_most_query_words_wins(self) -> None:
        text = (
            "Band practice on Monday. "
            + "filler words here. " * 30
            + "Your council tax band is C. "
            + "more filler. " * 30
        )
        assert "council tax band is C" in snippet_for(text, "council tax band")

    def test_no_match_falls_back_to_the_start(self) -> None:
        text = "Opening words. " + "x " * 300
        assert snippet_for(text, "boiler warranty") == _snippet(text)

    def test_a_short_text_is_returned_whole(self) -> None:
        assert snippet_for("Boiler   warranty to 2028.", "boiler") == (
            "Boiler warranty to 2028."
        )


class TestPassages:
    """Each source carries the chunks it was given, as quotes for highlighting."""

    def test_passages_are_the_documents_best_chunks_normalised(self) -> None:
        chunks = [
            make_retrieved_chunk(
                chunk_id=n,
                document_id=7,
                text=f"Line  {n}\n\twith gaps",
                page_hint=n,
                rrf_score=n / 10,
            )
            for n in range(1, 5)
        ]
        sources = _assemble(chunks, _reader(make_indexed_document(document_id=7)))
        passages = sources[0].passages
        assert [p.text for p in passages] == [
            "Line 4 with gaps",
            "Line 3 with gaps",
            "Line 2 with gaps",
        ]
        assert [p.page_hint for p in passages] == [4, 3, 2]

    def test_passages_belong_to_their_own_document(self) -> None:
        chunks = [
            make_retrieved_chunk(chunk_id=1, document_id=7, text="seven"),
            make_retrieved_chunk(chunk_id=2, document_id=8, text="eight"),
        ]
        sources = _assemble(
            chunks,
            _reader(
                make_indexed_document(document_id=7),
                make_indexed_document(document_id=8),
            ),
        )
        by_id = {s.document_id: [p.text for p in s.passages] for s in sources}
        assert by_id == {7: ["seven"], 8: ["eight"]}


class TestPassagesFollowTheAnswer:
    """Quotes come from the chunks holding what the answer says, trimmed to fit."""

    def test_passages_are_the_chunks_holding_the_answer(self) -> None:
        chunks = [
            make_retrieved_chunk(
                chunk_id=1,
                document_id=7,
                text="Parking permit renewal for the staff car park.",
                rrf_score=0.9,
            ),
            make_retrieved_chunk(
                chunk_id=2,
                document_id=7,
                text="A performance bonus of 500 pounds is paid in March.",
                rrf_score=0.1,
            ),
        ]
        sources = assemble_sources(
            chunks,
            _reader(make_indexed_document(document_id=7)),
            _BASE_URL,
            _THRESHOLDS,
            answer="The performance bonus was 500 pounds [7].",
        )

        assert [p.text for p in sources[0].passages] == [
            "A performance bonus of 500 pounds is paid in March."
        ]

    def test_a_long_passage_is_trimmed_around_the_answer(self) -> None:
        filler = "lorem ipsum dolor sit amet " * 60
        text = f"{filler}the deposit refund was 750 pounds {filler}"
        chunks = [make_retrieved_chunk(chunk_id=1, document_id=7, text=text)]
        sources = assemble_sources(
            chunks,
            _reader(make_indexed_document(document_id=7)),
            _BASE_URL,
            _THRESHOLDS,
            answer="The deposit refund was 750 pounds [7].",
        )

        passage = sources[0].passages[0].text
        assert len(passage) <= 600
        assert not passage.startswith("…")
        assert "deposit refund was 750 pounds" in passage
