"""Hybrid retrieval with Reciprocal Rank Fusion.

:func:`resolve_specs` binds each planned search to the user's filters;
:class:`Retriever` searches each spec and fuses the ranked lists.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import openai
import structlog

from common.embeddings import EMBEDDING_FAILURE_EXCEPTIONS
from common.redaction import describe_error
from search.dates import normalise_iso_date
from search.models import (
    EMPTY_FILTER_CANDIDATES,
    PlannedSpec,
    RetrievalPlan,
    RetrievalSignal,
    RetrievalSpec,
    RetrievedChunk,
)
from store.models import ChunkHit
from store.reader import SearchFilters, StoreReader

if TYPE_CHECKING:
    from common.config import Settings
    from common.embeddings import EmbeddingClient

log = structlog.get_logger(__name__)

# The standard RRF smoothing constant (Cormack, Clarke, Buettcher 2009).
_RRF_K = 60


def raw_rag_plan(query: str) -> RetrievalPlan:
    """Return a deterministic hybrid (vector + FTS) RetrievalPlan — no LLM call.

    Two specs on the raw *query*: one ``semantic`` spec (the retriever's vector
    pass) and one ``keyword`` spec (its FTS/BM25 pass). The retriever runs the
    vector pass only for semantic specs and the FTS pass only for keyword specs,
    so genuine hybrid retrieval needs both spelled out. Backs
    :meth:`~search.core.SearchCore.retrieve`, which must cost zero chat LLM calls.
    """
    # Naive whitespace tokens: FTS5/BM25 already down-weights common terms, so
    # a stopword strip waits until recall measurably suffers.
    return RetrievalPlan(
        specs=(
            PlannedSpec(
                mode="semantic",
                semantic=query,
                keywords=(),
                filter_guess=EMPTY_FILTER_CANDIDATES,
                rationale="raw RAG: vector pass on the raw query",
            ),
            PlannedSpec(
                mode="keyword",
                semantic=None,
                keywords=tuple(query.split()),
                filter_guess=EMPTY_FILTER_CANDIDATES,
                rationale="raw RAG: FTS pass on the raw query",
            ),
        ),
        clarify=None,
    )


def resolve_specs(
    plan: RetrievalPlan,
    *,
    ui_filters: SearchFilters | None,
) -> tuple[RetrievalSpec, ...]:
    """Turn every planned spec into a store search bound by *ui_filters* alone.

    Nothing widens or narrows the user's filters: no unfiltered twin, no guessed
    date. A date that is not ISO is dropped rather than applied.
    """
    filters = _EMPTY_FILTERS if ui_filters is None else _normalised(ui_filters)
    return tuple(
        RetrievalSpec(
            mode=spec.mode,
            semantic=spec.semantic,
            keywords=spec.keywords,
            filters=filters,
            rationale=spec.rationale,
        )
        for spec in plan.specs
    )


_EMPTY_FILTERS = SearchFilters(
    date_from=None,
    date_to=None,
    correspondent_id=None,
    document_type_id=None,
    tag_ids=(),
    document_ids=(),
)


def _normalised(filters: SearchFilters) -> SearchFilters:
    """Return *filters* with each date as ``YYYY-MM-DD``, or None when unreadable."""
    return replace(
        filters,
        date_from=normalise_iso_date(filters.date_from) if filters.date_from else None,
        date_to=normalise_iso_date(filters.date_to) if filters.date_to else None,
    )


def _fuse_with_rrf(
    ranked_lists: list[list[ChunkHit]],
) -> tuple[dict[int, float], dict[int, ChunkHit]]:
    """Fuse best-first ranked lists: each chunk scores ``Σ 1 / (_RRF_K + rank)``.

    Ranks are 1-based, as in the original paper. Returns the fused scores and
    each chunk's first-seen :class:`ChunkHit`.
    """
    fused_score: dict[int, float] = {}
    first_hit: dict[int, ChunkHit] = {}

    for ranked_list in ranked_lists:
        for position, hit in enumerate(ranked_list):
            rank = position + 1
            contribution = 1.0 / (_RRF_K + rank)
            if hit.chunk_id in fused_score:
                fused_score[hit.chunk_id] += contribution
            else:
                fused_score[hit.chunk_id] = contribution
                first_hit[hit.chunk_id] = hit

    return fused_score, first_hit


def _top_document_ids(
    fused_score: dict[int, float],
    first_hit: dict[int, ChunkHit],
    top_k: int,
) -> set[int]:
    """Return the ids of the *top_k* documents by their best chunk's score."""
    doc_best_score: dict[int, float] = {}
    for chunk_id, score in fused_score.items():
        document_id = first_hit[chunk_id].document_id
        if score > doc_best_score.get(document_id, -1.0):
            doc_best_score[document_id] = score

    kept: list[int] = []
    ranked_doc_ids = sorted(doc_best_score.items(), key=lambda kv: kv[1], reverse=True)
    for document_id, _ in ranked_doc_ids:
        if len(kept) >= top_k:
            break
        if document_id not in kept:
            kept.append(document_id)
    return set(kept)


def _distance_to_similarity(distance: float | None) -> float | None:
    """Map a cosine distance to ``1 / (1 + distance)``, passing None through."""
    if distance is None:
        return None
    return 1.0 / (1.0 + distance)


@dataclass(frozen=True, slots=True)
class _RetrievalPasses:
    """The ranked lists and vector signals from running every spec's search.

    A chunk missing from ``vector_distance_by_chunk`` was found by keyword
    search alone.
    """

    ranked_lists: list[list[ChunkHit]]
    best_vector_distance: float | None
    vector_distance_by_chunk: dict[int, float]
    has_keyword_hit: bool
    embedding_out_of_credit: bool


class Retriever:
    """Hybrid retriever: searches each spec with its own filters, fuses with RRF.

    Documents rank by their best chunk's fused score; the top
    ``SEARCH_TOP_K`` are kept, each capped at ``SEARCH_MAX_CHUNKS_PER_DOC``
    chunks.
    """

    def __init__(
        self,
        settings: Settings,
        store_reader: StoreReader,
        embedding_client: EmbeddingClient,
    ) -> None:
        self._settings = settings
        self._store_reader = store_reader
        self._embedding_client = embedding_client

    def embed(self, texts: list[str]) -> tuple[list[list[float]], bool]:
        """Embed *texts*; on failure return no vectors.

        A search must not 500 because the embedding backend is down; it just
        gets no vector results. The flag says the failure was an account out of
        credit, which the caller must not pass off as a poor match.
        """
        try:
            return self._embedding_client.embed(texts), False
        except EMBEDDING_FAILURE_EXCEPTIONS as exc:
            if (
                isinstance(exc, openai.RateLimitError)
                and exc.code == "insufficient_quota"
            ):
                log.warning("retriever.embedding_out_of_credit")
                return [], True
            log.warning(
                "retriever.embedding_failed",
                error=describe_error(exc),
                error_type=type(exc).__name__,
                query_count=len(texts),
            )
            return [], False

    def retrieve(
        self,
        specs: tuple[RetrievalSpec, ...],
        limit: int | None = None,
    ) -> tuple[list[RetrievedChunk], RetrievalSignal]:
        """Search every spec, fuse, and return the top chunks by fused score.

        The :class:`~search.models.RetrievalSignal` keeps the pre-fusion quality
        signals that RRF discards.

        With a *limit*, that many documents are kept in place of
        ``SEARCH_TOP_K``, and each spec's search reads deep enough to fill them.
        """
        top_k = limit if limit is not None else self._settings.SEARCH_TOP_K
        passes = self._run_passes(specs, limit)

        best_vector_similarity = _distance_to_similarity(passes.best_vector_distance)
        signal = RetrievalSignal(
            best_vector_similarity=best_vector_similarity,
            has_keyword_hit=passes.has_keyword_hit,
            embedding_out_of_credit=passes.embedding_out_of_credit,
        )

        if not passes.ranked_lists:
            return [], signal

        fused_score, first_hit = _fuse_with_rrf(passes.ranked_lists)
        if not fused_score:
            return [], signal

        top_doc_ids = _top_document_ids(fused_score, first_hit, top_k)
        scoped = any(spec.filters.document_ids for spec in specs)
        chunks = self._build_capped_chunks(
            fused_score,
            first_hit,
            top_doc_ids,
            passes.vector_distance_by_chunk,
            cap_per_doc=not scoped,
            top_k=top_k,
        )

        log.debug(
            "retriever.retrieve.complete",
            spec_count=len(specs),
            ranked_lists_count=len(passes.ranked_lists),
            fused_chunks=len(fused_score),
            returned_chunks=len(chunks),
        )
        return chunks, signal

    def _run_passes(
        self,
        specs: tuple[RetrievalSpec, ...],
        limit: int | None = None,
    ) -> _RetrievalPasses:
        """Run each spec's store search; semantic specs share one embedding call."""
        per_spec_k = self._settings.SEARCH_PER_SPEC_K
        if limit is not None:
            per_spec_k = max(per_spec_k, limit)
        # The store limits chunks, not documents: fetch enough for per_spec_k
        # documents to each fill the per-document cap.
        fetch_k = per_spec_k * max(1, self._settings.SEARCH_MAX_CHUNKS_PER_DOC)
        ranked_lists: list[list[ChunkHit]] = []
        best_vector_distance: float | None = None
        vector_distance_by_chunk: dict[int, float] = {}

        semantic_specs = [
            spec for spec in specs if spec.mode == "semantic" and spec.semantic
        ]
        embeddings, out_of_credit = (
            self.embed([spec.semantic for spec in semantic_specs])  # type: ignore[misc]
            if semantic_specs
            else ([], False)
        )
        # On embedding failure embeddings is [], so no vector passes run.
        for spec, embedding in zip(semantic_specs, embeddings):
            hits = self._store_reader.vector_search(embedding, fetch_k, spec.filters)
            if not hits:
                continue
            ranked_lists.append(hits)
            pass_min = min(hit.score for hit in hits)
            if best_vector_distance is None or pass_min < best_vector_distance:
                best_vector_distance = pass_min
            for hit in hits:
                prior = vector_distance_by_chunk.get(hit.chunk_id)
                if prior is None or hit.score < prior:
                    vector_distance_by_chunk[hit.chunk_id] = hit.score

        has_keyword_hit = False
        for spec in specs:
            if spec.mode != "keyword" or not spec.keywords:
                continue
            terms = list(spec.keywords)
            hits = self._store_reader.keyword_search(terms, fetch_k, spec.filters)
            if hits:
                # Only every-word matches count: one common word is no evidence.
                has_keyword_hit = True
                ranked_lists.append(hits)
            # A pass under its chunk limit holds every match, so its document
            # count is the whole count.
            exhausted = len(hits) < fetch_k
            if (
                len(terms) > 1
                and exhausted
                and len({h.document_id for h in hits}) < per_spec_k
            ):
                # Every-word matching found too few documents: add any-word
                # matching, fused with it so documents holding every word lead.
                any_hits = self._store_reader.keyword_search(
                    terms, fetch_k, spec.filters, match_any=True
                )
                if any_hits:
                    ranked_lists.append(any_hits)

        return _RetrievalPasses(
            ranked_lists=ranked_lists,
            best_vector_distance=best_vector_distance,
            vector_distance_by_chunk=vector_distance_by_chunk,
            has_keyword_hit=has_keyword_hit,
            embedding_out_of_credit=out_of_credit,
        )

    def _build_capped_chunks(
        self,
        fused_score: dict[int, float],
        first_hit: dict[int, ChunkHit],
        top_doc_ids: set[int],
        vector_distance_by_chunk: dict[int, float],
        *,
        cap_per_doc: bool = True,
        top_k: int,
    ) -> list[RetrievedChunk]:
        """Build the chunks of *top_doc_ids*, best first, capped per document.

        With ``cap_per_doc`` false (the user chose the documents) one document may
        fill the whole budget, but the total stays what an unscoped search allows.
        """
        chunks = [
            RetrievedChunk(
                chunk_id=chunk_id,
                document_id=first_hit[chunk_id].document_id,
                text=first_hit[chunk_id].text,
                page_hint=first_hit[chunk_id].page_hint,
                rrf_score=score,
                vector_similarity=_distance_to_similarity(
                    vector_distance_by_chunk.get(chunk_id)
                ),
            )
            for chunk_id, score in fused_score.items()
            if first_hit[chunk_id].document_id in top_doc_ids
        ]
        chunks.sort(key=lambda chunk: chunk.rrf_score, reverse=True)
        max_per_doc = self._settings.SEARCH_MAX_CHUNKS_PER_DOC
        if not cap_per_doc:
            return chunks[: top_k * max_per_doc]

        # Already sorted best-first, so a running per-doc count keeps the best.
        kept_per_doc: dict[int, int] = {}
        capped: list[RetrievedChunk] = []
        for chunk in chunks:
            count = kept_per_doc.get(chunk.document_id, 0)
            if count >= max_per_doc:
                continue
            kept_per_doc[chunk.document_id] = count + 1
            capped.append(chunk)
        return capped
