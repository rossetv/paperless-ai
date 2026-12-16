"""A tag named like a year is read as that year's dates, not as a kind of document."""

from __future__ import annotations

from dataclasses import dataclass, replace

from search.matching import find_candidates
from search.models import RetrievalSpec
from search.retriever import _EMPTY_FILTERS
from store.models import SearchFilters, TaxonomyEntry

GAS_SENDER = 7
YEAR_TAG = 50
GAS_TAG = 51


@dataclass(frozen=True)
class _Doc:
    created: str
    correspondent: int | None
    tags: frozenset[int]
    text: str


class _Store:
    """An archive held in memory that applies filters the way the store does."""

    def __init__(self, docs: dict[int, _Doc]) -> None:
        self.docs = docs

    def get_taxonomy(self, kind: str) -> list[TaxonomyEntry]:
        assert kind == "tag"
        return [
            TaxonomyEntry("tag", YEAR_TAG, "2025"),
            TaxonomyEntry("tag", GAS_TAG, "gas"),
        ]

    def _matches(self, doc: _Doc, f: SearchFilters) -> bool:
        return (
            (f.correspondent_id is None or doc.correspondent == f.correspondent_id)
            and set(f.tag_ids) <= doc.tags
            and (f.date_from is None or doc.created >= f.date_from)
            and (f.date_to is None or doc.created <= f.date_to)
        )

    def matching_document_ids(self, filter_sets: list[SearchFilters]) -> frozenset[int]:
        return frozenset(
            i
            for i, doc in self.docs.items()
            if any(self._matches(doc, f) for f in filter_sets)
        )

    def keyword_document_ids(
        self, terms: tuple[str, ...], filters: SearchFilters
    ) -> frozenset[int]:
        return frozenset(
            i
            for i, doc in self.docs.items()
            if self._matches(doc, filters) and all(t in doc.text for t in terms)
        )

    def similar_document_scores(
        self, embedding: object, filters: SearchFilters
    ) -> dict[int, float]:
        return {}


def _archive() -> _Store:
    docs = {
        i: _Doc(f"2025-{(i % 12) + 1:02d}-10", None, frozenset({YEAR_TAG}), "receipt")
        for i in range(100, 400)
    }
    gas_bills = {
        i: _Doc(f"2025-{i:02d}-05", GAS_SENDER, frozenset({YEAR_TAG}), "gas bill")
        for i in range(1, 13)
    }
    # Filed with no sender; only its words say what it is.
    unsent = {20: _Doc("2025-06-01", None, frozenset({YEAR_TAG}), "gas bill")}
    return _Store(docs | gas_bills | unsent)


def _spec(mode: str, filters: SearchFilters) -> RetrievalSpec:
    return RetrievalSpec(
        mode=mode,  # type: ignore[arg-type]
        semantic="gas bill" if mode == "semantic" else None,
        keywords=("gas",) if mode == "keyword" else (),
        filters=filters,
        rationale="",
    )


def test_a_year_tag_does_not_list_every_document_of_that_year() -> None:
    year = replace(_EMPTY_FILTERS, tag_ids=(YEAR_TAG,))
    specs = [
        _spec("semantic", replace(year, correspondent_id=GAS_SENDER)),
        _spec("semantic", year),
        _spec("keyword", year),
    ]

    found = find_candidates(_archive(), specs, {}, floor=0.0)

    assert found is not None
    assert found.ids == set(range(1, 13)) | {20}


def test_a_tag_that_is_not_a_year_still_lists_everything_tagged_with_it() -> None:
    store = _archive()
    store.docs[30] = _Doc("2025-03-01", None, frozenset({GAS_TAG}), "meter reading")

    found = find_candidates(
        store,
        [_spec("semantic", replace(_EMPTY_FILTERS, tag_ids=(GAS_TAG,)))],
        {},
        floor=0.0,
    )

    assert found is not None and found.ids == {30}
