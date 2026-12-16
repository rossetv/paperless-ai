"""A tag named like a year is read as that year's dates, not as a kind of document."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date

from search.matching import find_candidates
from search.models import RetrievalSpec
from search.retriever import _EMPTY_FILTERS
from store.models import SearchFilters, TaxonomyEntry

GAS_SENDER = 7
YEAR_TAG = 50
GAS_TAG = 51
FORM_TAG = 52
TODAY = date(2026, 12, 16)
YEAR = replace(_EMPTY_FILTERS, tag_ids=(YEAR_TAG,))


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
            TaxonomyEntry("tag", FORM_TAG, "1099"),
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

    found = find_candidates(_archive(), specs, {}, floor=0.0, today=TODAY)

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
        today=TODAY,
    )

    assert found is not None and found.ids == {30}


def test_a_plan_with_only_year_tags_lists_nothing_beyond_its_hits() -> None:
    store = _archive()
    for i in range(500, 560):
        store.docs[i] = _Doc(f"2026-0{(i % 3) + 1}-15", None, frozenset(), "receipt")

    found = find_candidates(
        store,
        [_spec("semantic", YEAR), _spec("keyword", YEAR)],
        {},
        floor=0.0,
        today=TODAY,
    )

    assert found is not None and found.ids == set(range(1, 13)) | {20}


def test_a_four_digit_tag_that_cannot_be_a_year_still_lists_its_documents() -> None:
    store = _Store(
        {
            1: _Doc("2025-02-01", None, frozenset({FORM_TAG}), "form"),
            2: _Doc("2024-02-01", None, frozenset({FORM_TAG}), "form"),
        }
    )

    found = find_candidates(
        store,
        [_spec("semantic", replace(_EMPTY_FILTERS, tag_ids=(FORM_TAG,)))],
        {},
        floor=0.0,
        today=TODAY,
    )

    assert found is not None and found.ids == {1, 2}


def test_a_sender_with_a_year_tag_keeps_tagged_and_dated_documents_of_that_year() -> (
    None
):
    store = _archive()
    # The tag names the year billed; the date is when the statement came.
    store.docs[900] = _Doc("2026-06-01", GAS_SENDER, frozenset({YEAR_TAG}), "statement")
    store.docs[901] = _Doc("2025-03-01", GAS_SENDER, frozenset(), "statement")

    found = find_candidates(
        store,
        [_spec("semantic", replace(YEAR, correspondent_id=GAS_SENDER))],
        {},
        floor=0.0,
        today=TODAY,
    )

    assert found is not None and {900, 901} <= found.ids


def test_a_year_tag_with_no_search_words_lists_that_year() -> None:
    store = _archive()
    listing = RetrievalSpec(
        mode="keyword", semantic=None, keywords=(), filters=YEAR, rationale=""
    )

    found = find_candidates(store, [listing], {}, floor=0.0, today=TODAY)

    assert found is not None and found.ids == set(store.docs)
