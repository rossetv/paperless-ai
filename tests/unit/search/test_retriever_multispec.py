"""Tests for the multi-spec Retriever.retrieve: per-spec search and cross-spec RRF."""

from __future__ import annotations

from store.models import ChunkHit
from search.models import RetrievalSignal, RetrievalSpec
from search.core import _is_irrelevant
from search.retriever import Retriever
from store.reader import SearchFilters
from tests.helpers.factories import make_chunk_hit, make_search_settings


class _FakeStoreReader:
    """A store reader that returns canned hits and records the filters per call.

    ``vector_results`` / ``keyword_results`` map the *semantic text* / the
    *keyword tuple* to the ChunkHit list that search should return, so a test
    scripts each spec's hits independently.  Every call appends a
    ``(kind, query, filters)`` triple to ``calls`` for assertion.
    """

    def __init__(
        self,
        *,
        vector_results: dict[str, list[ChunkHit]] | None = None,
        keyword_results: dict[tuple[str, ...], list[ChunkHit]] | None = None,
        any_word_results: dict[tuple[str, ...], list[ChunkHit]] | None = None,
    ) -> None:
        self._vector_results = vector_results or {}
        self._keyword_results = keyword_results or {}
        self._any_word_results = any_word_results or {}
        self.keyword_ks: list[int] = []
        self.date_limits: list[int] = []
        self.dated: list[tuple[int, str]] = []
        self.calls: list[tuple[str, object, SearchFilters]] = []

    def vector_search(
        self, embedding: list[float], k: int, filters: SearchFilters
    ) -> list[ChunkHit]:
        # The fake embedding client returns one vector per text; the test maps a
        # text to its hits via the embedding's first element (see _FakeEmbedder).
        text = _TEXT_BY_VECTOR.get(tuple(embedding), "")
        self.calls.append(("vector", text, filters))
        return self._vector_results.get(text, [])

    def documents_by_date(
        self, filters: SearchFilters, limit: int, *, newest: bool
    ) -> list[tuple[int, str]]:
        self.date_limits.append(limit)
        return sorted(self.dated, key=lambda d: d[1], reverse=newest)[:limit]

    def keyword_search(
        self,
        terms: list[str],
        k: int,
        filters: SearchFilters,
        *,
        match_any: bool = False,
    ) -> list[ChunkHit]:
        key = tuple(terms)
        self.keyword_ks.append(k)
        self.calls.append(("keyword_any" if match_any else "keyword", key, filters))
        results = self._any_word_results if match_any else self._keyword_results
        return results.get(key, [])


# Maps a vector (as a tuple) back to the text that produced it, so the fake
# store can resolve which spec a vector_search call belongs to.
_TEXT_BY_VECTOR: dict[tuple[float, ...], str] = {}


class _FakeEmbedder:
    """Returns one deterministic vector per text and registers the mapping."""

    def __init__(self) -> None:
        self._counter = 0

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            self._counter += 1
            vector = [float(self._counter)]
            _TEXT_BY_VECTOR[tuple(vector)] = text
            vectors.append(vector)
        return vectors


def _spec(
    *,
    mode: str = "semantic",
    semantic: str | None = "q",
    keywords: tuple[str, ...] = (),
    filters: SearchFilters | None = None,
    rationale: str = "r",
) -> RetrievalSpec:
    """Build a RetrievalSpec; filters default to an all-None SearchFilters."""
    return RetrievalSpec(
        mode=mode,  # type: ignore[arg-type]
        semantic=semantic,
        keywords=keywords,
        filters=filters
        if filters is not None
        else SearchFilters(
            date_from=None,
            date_to=None,
            correspondent_id=None,
            document_type_id=None,
            tag_ids=(),
        ),
        rationale=rationale,
    )


def _retriever(store: _FakeStoreReader, **settings_overrides: object) -> Retriever:
    defaults: dict[str, object] = {
        "SEARCH_TOP_K": 10,
        "SEARCH_PER_SPEC_K": 10,
        "SEARCH_MAX_CHUNKS_PER_DOC": 3,
    }
    defaults.update(settings_overrides)
    settings = make_search_settings(**defaults)
    return Retriever(settings, store, _FakeEmbedder())  # type: ignore[arg-type]


def test_document_hit_by_two_specs_outranks_single_spec_hit() -> None:
    """A doc hit by two specs gets a higher fused rrf_score than a single-spec hit."""
    store = _FakeStoreReader(
        vector_results={
            "q1": [
                make_chunk_hit(chunk_id=1, document_id=10, score=0.1),
                make_chunk_hit(chunk_id=2, document_id=20, score=0.2),
            ],
            "q2": [make_chunk_hit(chunk_id=1, document_id=10, score=0.15)],
        }
    )
    retriever = _retriever(store)
    specs = (_spec(semantic="q1"), _spec(semantic="q2"))

    chunks, _ = retriever.retrieve(specs)

    score_by_doc = {c.document_id: c.rrf_score for c in chunks}
    assert score_by_doc[10] > score_by_doc[20]


def test_each_spec_passes_its_own_filters_to_the_store() -> None:
    """The distinct SearchFilters on each spec is the one used for that store call."""
    filters_a = SearchFilters(
        date_from="2025-01-01",
        date_to=None,
        correspondent_id=11,
        document_type_id=None,
        tag_ids=(),
    )
    filters_b = SearchFilters(
        date_from=None,
        date_to=None,
        correspondent_id=None,
        document_type_id=22,
        tag_ids=(),
    )
    filters_kw = SearchFilters(
        date_from=None,
        date_to=None,
        correspondent_id=None,
        document_type_id=None,
        tag_ids=(33,),
    )
    store = _FakeStoreReader()
    retriever = _retriever(store)
    specs = (
        _spec(semantic="alpha", filters=filters_a),
        _spec(semantic="beta", filters=filters_b),
        _spec(mode="keyword", semantic=None, keywords=("kw",), filters=filters_kw),
    )

    retriever.retrieve(specs)

    by_query = {query: filters for _, query, filters in store.calls}
    assert by_query["alpha"] is filters_a
    assert by_query["beta"] is filters_b
    assert by_query[("kw",)] is filters_kw


def test_per_document_chunk_cap_keeps_highest_scoring_chunks() -> None:
    """A doc with 5 candidate chunks yields at most SEARCH_MAX_CHUNKS_PER_DOC chunks.

    Hits are listed best-first (rank 1..5), so RRF gives chunk_id 1 the highest
    fused score and chunk_id 5 the lowest.  With the cap at 3 the kept chunks are
    the three highest-scoring (ids 1, 2, 3).
    """
    store = _FakeStoreReader(
        vector_results={
            "q": [
                make_chunk_hit(chunk_id=cid, document_id=10, score=0.1 * cid)
                for cid in range(1, 6)
            ]
        }
    )
    retriever = _retriever(store, SEARCH_MAX_CHUNKS_PER_DOC=3)

    chunks, _ = retriever.retrieve((_spec(semantic="q"),))

    doc_chunks = [c for c in chunks if c.document_id == 10]
    assert len(doc_chunks) == 3
    assert {c.chunk_id for c in doc_chunks} == {1, 2, 3}


def test_returns_at_most_top_k_documents_sorted_by_score() -> None:
    """The output spans <= SEARCH_TOP_K documents and is sorted by rrf_score desc."""
    store = _FakeStoreReader(
        vector_results={
            "q": [
                make_chunk_hit(chunk_id=cid, document_id=cid * 10, score=0.1 * cid)
                for cid in range(1, 6)
            ]
        }
    )
    retriever = _retriever(store, SEARCH_TOP_K=2)

    chunks, _ = retriever.retrieve((_spec(semantic="q"),))

    document_ids = {c.document_id for c in chunks}
    assert len(document_ids) <= 2
    scores = [c.rrf_score for c in chunks]
    assert scores == sorted(scores, reverse=True)


def test_empty_specs_yield_empty_result_and_default_signal() -> None:
    """No specs at all → ([], RetrievalSignal(None, False))."""
    store = _FakeStoreReader()
    retriever = _retriever(store)

    chunks, signal = retriever.retrieve(())

    assert chunks == []
    assert signal == RetrievalSignal(best_vector_similarity=None, has_keyword_hit=False)


def test_no_hits_yield_empty_result_and_default_signal() -> None:
    """Specs that match nothing → ([], RetrievalSignal(None, False))."""
    store = _FakeStoreReader()
    retriever = _retriever(store)
    specs = (
        _spec(semantic="q"),
        _spec(mode="keyword", semantic=None, keywords=("kw",)),
    )

    chunks, signal = retriever.retrieve(specs)

    assert chunks == []
    assert signal.best_vector_similarity is None
    assert signal.has_keyword_hit is False


def test_keyword_only_chunk_has_no_vector_similarity_vector_chunk_does() -> None:
    """A keyword-only chunk has vector_similarity None; a vector chunk has a float."""
    store = _FakeStoreReader(
        vector_results={"q": [make_chunk_hit(chunk_id=1, document_id=10, score=0.2)]},
        keyword_results={
            ("kw",): [make_chunk_hit(chunk_id=2, document_id=20, score=0.0)]
        },
    )
    retriever = _retriever(store)
    specs = (
        _spec(semantic="q"),
        _spec(mode="keyword", semantic=None, keywords=("kw",)),
    )

    chunks, signal = retriever.retrieve(specs)

    similarity_by_chunk = {c.chunk_id: c.vector_similarity for c in chunks}
    assert similarity_by_chunk[2] is None
    assert isinstance(similarity_by_chunk[1], float)
    # The vector pass set the signal; the keyword pass set has_keyword_hit.
    assert signal.best_vector_similarity is not None
    assert signal.has_keyword_hit is True


def _hit(chunk_id: int, document_id: int) -> ChunkHit:
    return make_chunk_hit(chunk_id=chunk_id, document_id=document_id)


def test_any_word_search_runs_when_every_word_search_finds_fewer_than_k() -> None:
    store = _FakeStoreReader(
        keyword_results={("council", "tax", "band"): []},
        any_word_results={("council", "tax", "band"): [_hit(1, 10)]},
    )
    retriever = _retriever(store)

    chunks, _ = retriever.retrieve(
        (_spec(mode="keyword", semantic=None, keywords=("council", "tax", "band")),)
    )

    assert [c.document_id for c in chunks] == [10]


def test_any_word_search_is_skipped_when_every_word_search_fills_k() -> None:
    hits = [_hit(i, 100 + i) for i in range(1, 4)]
    store = _FakeStoreReader(keyword_results={("a", "b"): hits})
    retriever = _retriever(store, SEARCH_PER_SPEC_K=3, SEARCH_TOP_K=3)

    retriever.retrieve((_spec(mode="keyword", semantic=None, keywords=("a", "b")),))

    assert [kind for kind, _, _ in store.calls] == ["keyword"]


def test_any_word_search_is_skipped_for_a_single_term() -> None:
    store = _FakeStoreReader()
    retriever = _retriever(store)

    retriever.retrieve((_spec(mode="keyword", semantic=None, keywords=("band",)),))

    assert [kind for kind, _, _ in store.calls] == ["keyword"]


def test_document_matching_every_word_outranks_one_matching_any_word() -> None:
    store = _FakeStoreReader(
        keyword_results={("a", "b"): [_hit(1, 10)]},
        any_word_results={("a", "b"): [_hit(2, 20), _hit(1, 10)]},
    )
    retriever = _retriever(store)

    chunks, _ = retriever.retrieve(
        (_spec(mode="keyword", semantic=None, keywords=("a", "b")),)
    )

    assert [c.document_id for c in chunks] == [10, 20]


def test_each_pass_fetches_enough_chunks_for_k_documents() -> None:
    store = _FakeStoreReader()
    retriever = _retriever(store, SEARCH_PER_SPEC_K=4, SEARCH_MAX_CHUNKS_PER_DOC=3)

    retriever.retrieve((_spec(mode="keyword", semantic=None, keywords=("a",)),))

    assert store.keyword_ks == [12]


def test_chunks_of_a_scoped_search_are_not_capped_per_document() -> None:
    hits = [_hit(i, 7) for i in range(1, 6)]
    store = _FakeStoreReader(keyword_results={("a",): hits})
    retriever = _retriever(store, SEARCH_MAX_CHUNKS_PER_DOC=2)
    scoped = SearchFilters(
        date_from=None,
        date_to=None,
        correspondent_id=None,
        document_type_id=None,
        tag_ids=(),
        document_ids=(7,),
    )

    chunks, _ = retriever.retrieve(
        (_spec(mode="keyword", semantic=None, keywords=("a",), filters=scoped),)
    )

    assert len(chunks) == 5


def test_a_hit_on_any_one_word_is_not_a_keyword_hit() -> None:
    terms = ("who", "won", "the", "football", "world", "cup", "in", "1966")
    store = _FakeStoreReader(
        vector_results={"q": [make_chunk_hit(chunk_id=1, document_id=10, score=1.5)]},
        any_word_results={terms: [_hit(2, 20)]},
    )
    retriever = _retriever(store)

    _, signal = retriever.retrieve(
        (_spec(), _spec(mode="keyword", semantic=None, keywords=terms))
    )

    assert signal.has_keyword_hit is False
    assert _is_irrelevant(signal, min_similarity=0.5)


def test_any_word_search_is_skipped_when_every_word_search_fills_its_chunk_limit() -> (
    None
):
    hits = [_hit(i, 100 + i % 2) for i in range(1, 10)]
    store = _FakeStoreReader(keyword_results={("a", "b"): hits})
    retriever = _retriever(store, SEARCH_PER_SPEC_K=3, SEARCH_MAX_CHUNKS_PER_DOC=3)

    retriever.retrieve((_spec(mode="keyword", semantic=None, keywords=("a", "b")),))

    assert [kind for kind, _, _ in store.calls] == ["keyword"]


def test_a_scoped_search_keeps_no_more_chunks_than_an_unscoped_one() -> None:
    hits = [_hit(i, 7) for i in range(1, 10)]
    store = _FakeStoreReader(keyword_results={("a",): hits})
    retriever = _retriever(store, SEARCH_TOP_K=2, SEARCH_MAX_CHUNKS_PER_DOC=2)
    scoped = SearchFilters(
        date_from=None,
        date_to=None,
        correspondent_id=None,
        document_type_id=None,
        tag_ids=(),
        document_ids=(7,),
    )

    chunks, _ = retriever.retrieve(
        (_spec(mode="keyword", semantic=None, keywords=("a",), filters=scoped),)
    )

    assert [c.chunk_id for c in chunks] == [1, 2, 3, 4]


def test_a_limit_widens_each_pass_to_fill_that_many_documents() -> None:
    store = _FakeStoreReader()
    retriever = _retriever(store, SEARCH_PER_SPEC_K=4, SEARCH_MAX_CHUNKS_PER_DOC=3)

    retriever.retrieve(
        (_spec(mode="keyword", semantic=None, keywords=("a",)),), limit=50
    )

    assert store.keyword_ks == [150]


def test_a_limit_keeps_that_many_documents_where_top_k_would_keep_fewer() -> None:
    store = _FakeStoreReader(
        vector_results={
            "q": [
                make_chunk_hit(chunk_id=cid, document_id=cid * 10, score=0.01 * cid)
                for cid in range(1, 9)
            ]
        }
    )
    retriever = _retriever(store, SEARCH_TOP_K=3, SEARCH_PER_SPEC_K=3)
    spec = (_spec(semantic="q"),)

    default_docs = {c.document_id for c in retriever.retrieve(spec)[0]}
    limited_docs = {c.document_id for c in retriever.retrieve(spec, limit=6)[0]}

    assert len(default_docs) == 3
    assert limited_docs == {10, 20, 30, 40, 50, 60}


def test_a_limit_smaller_than_per_spec_k_does_not_narrow_the_fetch() -> None:
    store = _FakeStoreReader()
    retriever = _retriever(store, SEARCH_PER_SPEC_K=4, SEARCH_MAX_CHUNKS_PER_DOC=3)

    retriever.retrieve(
        (_spec(mode="keyword", semantic=None, keywords=("a",)),), limit=2
    )

    assert store.keyword_ks == [12]


def test_a_dated_search_with_a_limit_gives_half_the_limit_to_the_newest() -> None:
    kind = SearchFilters(
        date_from=None,
        date_to=None,
        correspondent_id=None,
        document_type_id=3,
        tag_ids=(),
    )
    store = _FakeStoreReader(
        vector_results={
            "q": [
                make_chunk_hit(chunk_id=cid, document_id=cid, score=0.01 * cid)
                for cid in range(1, 7)
            ]
        }
    )
    store.dated = [(5, "2026-05-01"), (6, "2026-06-01"), (4, "2026-04-01")]
    retriever = _retriever(store, SEARCH_TOP_K=10, SEARCH_PER_SPEC_K=10)

    chunks, _ = retriever.retrieve(
        (_spec(semantic="q", filters=kind),), order="newest", limit=4
    )

    assert store.date_limits == [2]
    # Two slots go to the newest documents, the other two to the best matches.
    assert {c.document_id for c in chunks} == {6, 5, 1, 2}
