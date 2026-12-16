"""Every document a set question could be about, and the order to read them in.

A set question ("how much did I spend on gas in 2025") is answered by reading
every candidate, so the candidates are found in the whole store, with no
top-k. They are the union of three sources:

- **F**, the filtered listing: every document matching a search whose filters
  name a sender, type, tag or chosen documents, or a semantic search's date
  range;
- **K**, the filtered keyword hits: every document holding a filtered keyword
  search's terms within its filters;
- **S**, the similar documents: for each semantic search, every document within
  its filters whose best chunk is close enough to it (:data:`MARGIN`). This is
  what finds a bill filed with no sender.

An unfiltered keyword search never adds to the set: "gas" matches every letter
that mentions gas.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from search.retriever import _EMPTY_FILTERS, defines_set

if TYPE_CHECKING:
    from search.facts import Intent
    from search.models import CoverageBasis, RetrievalSpec
    from store.models import SearchFilters
    from store.reader import StoreReader

#: How far below a semantic search's closest document another may be and
#: still count as similar. Relative, because absolute closeness differs a lot
#: between embedding models.
MARGIN = 0.10


@dataclass(frozen=True, slots=True)
class Candidates:
    """The documents a set question could be about, and how each was found.

    ``tier`` ranks how surely each belongs (0 first, see :func:`reading_order`);
    ``similarity`` is the best closeness of each similar document; ``filters``,
    ``keywords`` and ``similar`` count each source's documents.
    """

    ids: frozenset[int]
    tier: Mapping[int, int]
    similarity: Mapping[int, float]
    basis: CoverageBasis
    filters: int
    keywords: int
    similar: int


def _similarity(store_similarity: float) -> float:
    """The store's ``1 - distance`` as the retriever's ``1 / (1 + distance)``.

    The relevance gate's floor is set on the retriever's scale.
    """
    return 1.0 / (2.0 - store_similarity)


def _filter_sets(specs: Sequence[RetrievalSpec]) -> list[SearchFilters]:
    return list(
        dict.fromkeys(
            spec.filters
            for spec in specs
            if defines_set(spec.filters)
            or (
                (spec.mode != "keyword" or not spec.keywords)
                and (
                    spec.filters.date_from is not None
                    or spec.filters.date_to is not None
                )
            )
        )
    )


def _keyword_specs(
    specs: Sequence[RetrievalSpec],
) -> list[tuple[tuple[str, ...], SearchFilters]]:
    return list(
        dict.fromkeys(
            (spec.keywords, spec.filters)
            for spec in specs
            if spec.mode == "keyword"
            and spec.keywords
            and spec.filters != _EMPTY_FILTERS
            # Its kind already counts every document it could hold.
            and not defines_set(spec.filters)
        )
    )


def find_candidates(
    store_reader: StoreReader,
    specs: Sequence[RetrievalSpec],
    embeddings: Mapping[str, Sequence[float]],
    *,
    floor: float,
    margin: float = MARGIN,
) -> Candidates | None:
    """Find every candidate of *specs* in the store, or ``None`` when none.

    *embeddings* maps each semantic search's text to its vector; a search
    with none adds no similar documents. A document is similar to a semantic
    search when its closeness is at least ``max(floor, best - margin)``,
    *best* being the search's closest document.

    Raises:
        StoreError: The store could not be read.
    """
    filter_sets = _filter_sets(specs)
    found_f = (
        store_reader.matching_document_ids(filter_sets) if filter_sets else frozenset()
    )
    found_k: frozenset[int] = frozenset().union(
        *(
            store_reader.keyword_document_ids(terms, filters)
            for terms, filters in _keyword_specs(specs)
        )
    )
    similarity: dict[int, float] = {}
    semantic: dict[tuple[str, SearchFilters], None] = {}
    for spec in specs:
        if spec.mode == "semantic" and spec.semantic and spec.semantic in embeddings:
            semantic[(spec.semantic, spec.filters)] = None
    for text, filters in semantic:
        scores = {
            document_id: _similarity(score)
            for document_id, score in store_reader.similar_document_scores(
                embeddings[text], filters
            ).items()
        }
        if not scores:
            continue
        threshold = max(floor, max(scores.values()) - margin)
        for document_id, score in scores.items():
            if score >= threshold and score > similarity.get(document_id, -1.0):
                similarity[document_id] = score
    found_s = frozenset(similarity)

    ids = found_f | found_k | found_s
    if not ids:
        return None
    tier = {
        document_id: (
            (0 if document_id in found_k or document_id in found_s else 1)
            if document_id in found_f
            else 2
            if document_id in found_k
            else 3
        )
        for document_id in ids
    }
    return Candidates(
        ids=ids,
        tier=tier,
        similarity=similarity,
        basis=_basis(bool(found_f), bool(found_k), bool(found_s)),
        filters=len(found_f),
        keywords=len(found_k),
        similar=len(found_s),
    )


def _basis(by_filters: bool, by_keywords: bool, by_similarity: bool) -> CoverageBasis:
    if by_similarity:
        return "mixed" if by_filters or by_keywords else "similarity"
    if by_filters and by_keywords:
        return "filters_and_keywords"
    return "filters" if by_filters else "keywords"


def reading_order(
    candidates: Candidates, created: Mapping[int, str | None], *, intent: Intent
) -> list[int]:
    """Every candidate's id, in the order to read them.

    For a latest or earliest question, by date alone: newest first, or oldest
    first. Otherwise by tier (in a filtered listing and found by keywords or
    closeness too; in the listing only; by keywords only; by closeness only),
    then newest first. Undated documents come last; ties go to the higher id
    (the lower one for earliest).
    """
    oldest = intent == "earliest"
    order = sorted(candidates.ids, reverse=not oldest)
    if oldest:
        order.sort(key=lambda i: (not created.get(i), created.get(i) or ""))
    else:
        # An undated document ("") sorts lowest, so last.
        order.sort(key=lambda i: created.get(i) or "", reverse=True)
    if intent not in ("latest", "earliest"):
        order.sort(key=lambda i: candidates.tier[i])
    return order
