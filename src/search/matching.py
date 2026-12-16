"""Every document a set question could be about, and the order to read them in.

A set question ("how much did I spend on gas in 2025") is answered by reading
every candidate, so the candidates are found in the whole store, with no
top-k. They are the union of three sources:

- **F**, the filtered listing: every document matching a search whose filters
  name a sender, type, tag or chosen documents; a semantic search's date range
  alone lists its documents only when no search names a kind of document;
- **K**, the filtered keyword hits: every document holding a filtered keyword
  search's terms within its filters;
- **S**, the similar documents: for each semantic search, every document within
  its filters whose best chunk is close enough to it (:data:`MARGIN`). This is
  what finds a bill filed with no sender.

An unfiltered keyword search never adds to the set: "gas" matches every letter
that mentions gas.

A tag named like a year ("2025") is not a kind of document: every document
carries one, so it would list the whole year. A search with words whose only
kind is a year tag lists nothing; its keyword hits and similar documents still
count. One without words lists the year, as a date range alone does.
With a sender or type, it lists that kind's documents tagged with the year or
dated in it.

Dates never remove a document the question could be about. A search with
dates of its own looks :data:`PERIOD_MARGIN_DAYS` either side of them: a bill
for December is often issued in January, and which documents count is decided
later by a step that sees the period each one covers. A search without dates
(a recall copy) is held to the planner's dates, widened the same way, only
when they agree with the period the question names; what that leaves out is
counted (``Candidates.outside``). The period orders reading: documents within
it are read first.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import TYPE_CHECKING

from search.retriever import _EMPTY_FILTERS, _earlier_iso, _later_iso, defines_set

if TYPE_CHECKING:
    from search.facts import Intent
    from search.models import CoverageBasis, RetrievalSpec
    from store.models import SearchFilters
    from store.reader import StoreReader

#: How far below a semantic search's closest document another may be and
#: still count as similar. Relative, because absolute closeness differs a lot
#: between embedding models.
MARGIN = 0.08
#: How far either side of a search's own dates a set question also looks.
PERIOD_MARGIN_DAYS = 92
#: How near the planner's dates must come to the period the question names,
#: at each end, to hold the searches without dates to them.
_AGREE_DAYS = 31
_YEAR = re.compile(r"\d{4}")

Period = tuple[str | None, str | None]


@dataclass(frozen=True, slots=True)
class Candidates:
    """The documents a set question could be about, and how each was found.

    ``tier`` ranks how surely each belongs (0 first, see :func:`reading_order`);
    ``similarity`` is the best closeness of each similar document; ``filters``,
    ``keywords`` and ``similar`` count each source's documents. ``outside``
    counts the documents the searches without dates would have added had
    they not been held to the question's period.
    """

    ids: frozenset[int]
    tier: Mapping[int, int]
    similarity: Mapping[int, float]
    basis: CoverageBasis
    filters: int
    keywords: int
    similar: int
    outside: int = 0


def _similarity(store_similarity: float) -> float:
    """The store's ``1 - distance`` as the retriever's ``1 / (1 + distance)``.

    The relevance gate's floor is set on the retriever's scale.
    """
    return 1.0 / (2.0 - store_similarity)


def _year_tags(store_reader: StoreReader, today: date) -> dict[int, int]:
    """The year each tag named like a plausible one names, by tag id."""
    years: dict[int, int] = {}
    for entry in store_reader.get_taxonomy("tag"):
        name = entry.name.strip()
        # "1099" or "4711" is a form or a product, not a year.
        if _YEAR.fullmatch(name) and 1900 <= int(name) <= today.year + 5:
            years[entry.id] = int(name)
    return years


def _kind(filters: SearchFilters, years: Mapping[int, int]) -> SearchFilters:
    """*filters* without their year tags."""
    return replace(filters, tag_ids=tuple(t for t in filters.tag_ids if t not in years))


def _listings(filters: SearchFilters, years: Mapping[int, int]) -> list[SearchFilters]:
    """What a search naming a kind lists: with a year tag, that kind's
    documents tagged with the year or dated in it (or in the search's own
    dates), since a document's tag and its date can name different years."""
    named = [years[t] for t in filters.tag_ids if t in years]
    if not named:
        return [filters]
    kind = _kind(filters, years)
    if not _dated(filters):
        kind = replace(
            kind, date_from=f"{min(named)}-01-01", date_to=f"{max(named)}-12-31"
        )
    return [filters, kind]


def _filter_sets(
    specs: Sequence[RetrievalSpec], years: Mapping[int, int]
) -> list[SearchFilters]:
    kinds = [
        listing
        for spec in specs
        if defines_set(_kind(spec.filters, years))
        for listing in _listings(spec.filters, years)
    ]
    if kinds:
        # "Gas bills in 2025" is not every document of 2025.
        return list(dict.fromkeys(kinds))
    listed: list[SearchFilters] = []
    for spec in specs:
        if any(t in years for t in spec.filters.tag_ids):
            # A year tag says which year, not which documents: a search with
            # words lists none on it; one without lists the year, as dates do.
            if not (spec.semantic if spec.mode == "semantic" else spec.keywords):
                listed.extend(_listings(spec.filters, years))
        elif (spec.mode != "keyword" or not spec.keywords) and _dated(spec.filters):
            listed.append(spec.filters)
    return list(dict.fromkeys(listed))


def _day(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value[:10]) if value else None
    except ValueError:
        return None


def _shifted(value: str | None, days: int) -> str | None:
    day = _day(value)
    return (day + timedelta(days=days)).isoformat() if day else value


def _dated(filters: SearchFilters) -> bool:
    return filters.date_from is not None or filters.date_to is not None


def _looked_at(filters: SearchFilters, bound: Period | None) -> SearchFilters:
    """*filters* as a set question searches them: its own dates widened by
    :data:`PERIOD_MARGIN_DAYS`, or, with none, held to *bound*."""
    if _dated(filters):
        return replace(
            filters,
            date_from=_shifted(filters.date_from, -PERIOD_MARGIN_DAYS),
            date_to=_shifted(filters.date_to, PERIOD_MARGIN_DAYS),
        )
    if bound is None:
        return filters
    return replace(
        filters,
        date_from=_later_iso(filters.date_from, bound[0]),
        date_to=_earlier_iso(filters.date_to, bound[1]),
    )


def _near(left: str | None, right: str | None) -> bool:
    a, b = _day(left), _day(right)
    if a is None or b is None:
        return a is None and b is None
    return abs((a - b).days) <= _AGREE_DAYS


def planned_period(specs: Sequence[RetrievalSpec]) -> Period:
    """The span of the dates the searches carry, or ``(None, None)``; open at
    an end when any dated search is."""
    dated = [spec.filters for spec in specs if _dated(spec.filters)]
    if not dated:
        return None, None
    starts = [f.date_from for f in dated]
    ends = [f.date_to for f in dated]
    return (
        None if None in starts else min(s for s in starts if s),
        None if None in ends else max(e for e in ends if e),
    )


def period_bound(specs: Sequence[RetrievalSpec], named: Period) -> Period | None:
    """What the searches without dates are held to: the planner's dates and
    the *named* period together, widened by :data:`PERIOD_MARGIN_DAYS`, when
    the two agree; else ``None``, holding them to nothing."""
    planned = planned_period(specs)
    if named == (None, None) or planned == (None, None):
        return None
    if not (_near(planned[0], named[0]) and _near(planned[1], named[1])):
        return None
    start = min((d for d in (planned[0], named[0]) if d), default=None)
    end = max((d for d in (planned[1], named[1]) if d), default=None)
    return (
        _shifted(start, -PERIOD_MARGIN_DAYS),
        _shifted(end, PERIOD_MARGIN_DAYS),
    )


def _keyword_specs(
    specs: Sequence[RetrievalSpec], years: Mapping[int, int]
) -> list[tuple[tuple[str, ...], SearchFilters]]:
    return list(
        dict.fromkeys(
            (spec.keywords, spec.filters)
            for spec in specs
            if spec.mode == "keyword"
            and spec.keywords
            and spec.filters != _EMPTY_FILTERS
            # Its kind already counts every document it could hold.
            and not defines_set(_kind(spec.filters, years))
        )
    )


def _gather(
    store_reader: StoreReader,
    specs: Sequence[RetrievalSpec],
    embeddings: Mapping[str, Sequence[float]],
    *,
    floor: float,
    margin: float,
    bound: Period | None,
    years: Mapping[int, int],
) -> tuple[frozenset[int], frozenset[int], dict[int, float]]:
    """The filtered listing, the keyword hits and the similar documents."""
    filter_sets = list(
        dict.fromkeys(_looked_at(f, bound) for f in _filter_sets(specs, years))
    )
    found_f = (
        store_reader.matching_document_ids(filter_sets) if filter_sets else frozenset()
    )
    found_k: frozenset[int] = frozenset().union(
        *(
            store_reader.keyword_document_ids(terms, _looked_at(filters, bound))
            for terms, filters in _keyword_specs(specs, years)
        )
    )
    similarity: dict[int, float] = {}
    semantic: dict[tuple[str, SearchFilters], None] = {}
    for spec in specs:
        if spec.mode == "semantic" and spec.semantic and spec.semantic in embeddings:
            semantic[(spec.semantic, _looked_at(spec.filters, bound))] = None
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
    return found_f, found_k, similarity


def find_candidates(
    store_reader: StoreReader,
    specs: Sequence[RetrievalSpec],
    embeddings: Mapping[str, Sequence[float]],
    *,
    floor: float,
    margin: float = MARGIN,
    period: Period = (None, None),
    today: date | None = None,
) -> Candidates | None:
    """Find every candidate of *specs* in the store, or ``None`` when none.

    *embeddings* maps each semantic search's text to its vector; a search
    with none adds no similar documents. A document is similar to a semantic
    search when its closeness is at least ``max(floor, best - margin)``,
    *best* being the search's closest document. *period* is the
    ``(date_from, date_to)`` the question names; see the module docstring for
    what it may hold the searches to. *today* (by default the real one)
    bounds which tag names count as years.

    Raises:
        StoreError: The store could not be read.
    """
    years = (
        _year_tags(store_reader, today or date.today())
        if any(spec.filters.tag_ids for spec in specs)
        else {}
    )
    bound = period_bound(specs, period)
    found_f, found_k, similarity = _gather(
        store_reader,
        specs,
        embeddings,
        floor=floor,
        margin=margin,
        bound=bound,
        years=years,
    )
    found_s = frozenset(similarity)
    ids = found_f | found_k | found_s
    outside = 0
    if bound is not None:
        free_f, free_k, free_s = _gather(
            store_reader,
            specs,
            embeddings,
            floor=floor,
            margin=margin,
            bound=None,
            years=years,
        )
        outside = len((free_f | free_k | frozenset(free_s)) - ids)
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
        outside=outside,
    )


def _basis(by_filters: bool, by_keywords: bool, by_similarity: bool) -> CoverageBasis:
    if by_similarity:
        return "mixed" if by_filters or by_keywords else "similarity"
    if by_filters and by_keywords:
        return "filters_and_keywords"
    return "filters" if by_filters else "keywords"


def reading_order(
    candidates: Candidates,
    created: Mapping[int, str | None],
    *,
    intent: Intent,
    period: Period = (None, None),
) -> list[int]:
    """Every candidate's id, in the order to read them.

    For a latest or earliest question, by date alone: newest first, or oldest
    first. Otherwise those dated within *period* (the question's) first, then
    by tier (in a filtered listing and found by keywords or closeness too; in
    the listing only; by keywords only; by closeness only), then newest first.
    Undated documents come last; ties go to the higher id (the lower one for
    earliest).
    """
    oldest = intent == "earliest"
    order = sorted(candidates.ids, reverse=not oldest)
    if oldest:
        order.sort(key=lambda i: (not created.get(i), created.get(i) or ""))
    else:
        # An undated document ("") sorts lowest, so last.
        order.sort(key=lambda i: created.get(i) or "", reverse=True)
    if intent not in ("latest", "earliest"):
        start, end = period

        def outside(document_id: int) -> bool:
            day = (created.get(document_id) or "")[:10]
            if start is None and end is None:
                return False
            return not day or (start or "") > day or day > (end or "9999")

        order.sort(key=lambda i: (outside(i), candidates.tier[i]))
    return order
