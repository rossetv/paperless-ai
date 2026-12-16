"""Finding every candidate of a set question, and the order they are read in."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import MagicMock

from search.matching import (
    PERIOD_MARGIN_DAYS,
    Candidates,
    find_candidates,
    reading_order,
)
from search.models import RetrievalSpec
from search.retriever import _EMPTY_FILTERS

GAS = replace(_EMPTY_FILTERS, correspondent_id=7)
YEAR = replace(_EMPTY_FILTERS, date_from="2025-01-01", date_to="2025-12-31")
# The year as a set question searches it: widened either side.
WIDE_YEAR = replace(_EMPTY_FILTERS, date_from="2024-10-01", date_to="2026-04-02")
assert PERIOD_MARGIN_DAYS == 92


def _spec(
    mode: str = "semantic",
    *,
    semantic: str | None = "gas bill",
    keywords: tuple[str, ...] = (),
    filters=_EMPTY_FILTERS,
) -> RetrievalSpec:
    return RetrievalSpec(
        mode=mode,  # type: ignore[arg-type]
        semantic=semantic,
        keywords=keywords,
        filters=filters,
        rationale="",
    )


def _store(
    *,
    listing: frozenset[int] = frozenset(),
    keywords: dict[object, frozenset[int]] | None = None,
    similar: dict[object, dict[int, float]] | None = None,
) -> MagicMock:
    """A store whose keyword and closeness answers depend on the filters asked with."""
    store = MagicMock()
    store.matching_document_ids.return_value = listing
    store.keyword_document_ids.side_effect = lambda terms, filters: (
        keywords or {}
    ).get(filters, frozenset())
    store.similar_document_scores.side_effect = lambda embedding, filters: dict(
        (similar or {}).get(filters, {})
    )
    return store


def _store_similarity(retriever_similarity: float) -> float:
    """The store's ``1 - distance`` for a closeness on the retriever's scale."""
    return 1.0 - (1.0 / retriever_similarity - 1.0)


def test_the_set_is_the_listing_the_filtered_keyword_hits_and_the_similar_documents() -> (
    None
):
    store = _store(
        listing=frozenset({1, 2}),
        keywords={WIDE_YEAR: frozenset({3}), _EMPTY_FILTERS: frozenset({90, 91})},
        similar={_EMPTY_FILTERS: {4: _store_similarity(0.9)}},
    )
    specs = [
        _spec(filters=GAS),
        _spec("keyword", semantic=None, keywords=("gas",), filters=YEAR),
        _spec("keyword", semantic=None, keywords=("gas",)),
        _spec(),
    ]

    found = find_candidates(store, specs, {"gas bill": [1.0]}, floor=0.0)

    assert found is not None
    # The unfiltered keyword search's hits (90, 91) stay out.
    assert found.ids == {1, 2, 3, 4}
    assert (found.filters, found.keywords, found.similar) == (2, 1, 1)


def test_a_document_joins_by_closeness_only_within_the_margin_and_over_the_floor() -> (
    None
):
    scores = {
        1: _store_similarity(0.90),
        2: _store_similarity(0.85),  # within 0.10 of the best
        3: _store_similarity(0.75),  # past the margin
    }
    store = _store(similar={_EMPTY_FILTERS: scores})

    within = find_candidates(store, [_spec()], {"gas bill": [1.0]}, floor=0.0)
    floored = find_candidates(store, [_spec()], {"gas bill": [1.0]}, floor=0.88)

    assert within is not None and within.ids == {1, 2}
    assert floored is not None and floored.ids == {1}
    assert within.basis == "similarity"


def test_a_semantic_search_with_no_vector_adds_nothing_and_an_empty_set_is_none() -> (
    None
):
    store = _store(similar={_EMPTY_FILTERS: {1: 0.9}})

    assert find_candidates(store, [_spec()], {}, floor=0.0) is None


def test_the_basis_says_how_the_set_was_found() -> None:
    by_filters = _store(listing=frozenset({1}))
    mixed = _store(
        listing=frozenset({1}), similar={_EMPTY_FILTERS: {2: _store_similarity(0.9)}}
    )
    both = _store(listing=frozenset({1}), keywords={WIDE_YEAR: frozenset({2})})
    keyword_spec = _spec("keyword", semantic=None, keywords=("gas",), filters=YEAR)

    def basis(store: MagicMock, specs: list[RetrievalSpec]) -> str:
        found = find_candidates(store, specs, {"gas bill": [1.0]}, floor=0.0)
        assert found is not None
        return found.basis

    assert basis(by_filters, [_spec(semantic=None, filters=GAS)]) == "filters"
    assert basis(mixed, [_spec(filters=GAS), _spec()]) == "mixed"
    assert basis(both, [_spec(semantic=None, filters=GAS), keyword_spec]) == (
        "filters_and_keywords"
    )


def _candidates(tier: dict[int, int]) -> Candidates:
    return Candidates(
        ids=frozenset(tier),
        tier=tier,
        similarity={},
        basis="mixed",
        filters=0,
        keywords=0,
        similar=0,
    )


CREATED = {
    1: "2025-03-01",
    2: "2025-06-01",
    3: None,
    4: "2025-09-01",
    5: "2025-01-01",
    6: "2025-06-01",
}


def test_a_set_is_read_by_tier_then_newest_first_with_undated_documents_last() -> None:
    # 1, 2, 3 in the listing and found another way; 4 and 6 in the listing
    # only; 5 found by closeness only.
    candidates = _candidates({1: 0, 2: 0, 3: 0, 4: 1, 6: 1, 5: 3})

    assert reading_order(candidates, CREATED, intent="total") == [2, 1, 3, 4, 6, 5]


def test_latest_and_earliest_are_read_by_date_alone() -> None:
    candidates = _candidates({1: 0, 2: 0, 3: 0, 4: 1, 6: 1, 5: 3})

    assert reading_order(candidates, CREATED, intent="latest") == [4, 6, 2, 1, 5, 3]
    assert reading_order(candidates, CREATED, intent="earliest") == [5, 1, 2, 6, 4, 3]


def test_the_floor_is_on_the_scale_of_the_relevance_gate() -> None:
    # The store's 0.5 is 1 / (1 + 0.5) = 0.67 on the gate's scale, over a 0.6
    # floor; 0.1 is 0.53, under it.
    store = _store(similar={_EMPTY_FILTERS: {1: 0.5, 2: 0.1}})

    found = find_candidates(store, [_spec()], {"gas bill": [1.0]}, floor=0.6, margin=1)

    assert found is not None and found.ids == {1}


THE_YEAR = ("2025-01-01", "2025-12-31")


def test_a_named_period_holds_an_undated_search_only_where_the_planner_agrees() -> None:
    gas_year = replace(GAS, date_from=THE_YEAR[0], date_to=THE_YEAR[1])
    held = replace(_EMPTY_FILTERS, date_from="2024-10-01", date_to="2026-04-02")
    store = _store(
        similar={
            _EMPTY_FILTERS: {1: 0.9, 2: 0.9},  # gas bills of every year
            held: {1: 0.9},  # those near this year
        },
    )
    store.matching_document_ids.return_value = frozenset({1})

    found = find_candidates(
        store,
        [_spec(semantic=None, filters=gas_year), _spec()],
        {"gas bill": [1.0]},
        floor=0.0,
        period=THE_YEAR,
    )

    assert found is not None and found.ids == {1}
    assert found.outside == 1  # counted, not silently dropped
    listed = store.matching_document_ids.call_args.args[0]
    assert listed == [replace(GAS, date_from="2024-10-01", date_to="2026-04-02")]


def test_a_period_the_planner_reads_otherwise_holds_no_search_to_the_words() -> None:
    # "the 2024/25 tax year": the words read as 2024, the planner as April to April.
    tax_year = replace(GAS, date_from="2024-04-06", date_to="2025-04-05")
    store = _store(similar={_EMPTY_FILTERS: {1: 0.9, 2: 0.9}})

    found = find_candidates(
        store,
        [_spec(semantic=None, filters=tax_year), _spec()],
        {"gas bill": [1.0]},
        floor=0.0,
        period=("2024-01-01", "2024-12-31"),
    )

    assert found is not None and found.ids == {1, 2} and found.outside == 0
    listed = store.matching_document_ids.call_args.args[0]
    assert listed == [replace(GAS, date_from="2024-01-05", date_to="2025-07-06")]


def test_a_named_period_with_no_dates_from_the_planner_holds_nothing() -> None:
    store = _store(similar={GAS: {1: 0.9, 2: 0.9}})

    found = find_candidates(
        store, [_spec(filters=GAS)], {"gas bill": [1.0]}, floor=0.0, period=THE_YEAR
    )

    assert found is not None and found.ids == {1, 2} and found.outside == 0
    asked = store.similar_document_scores.call_args.args[1]
    assert asked == GAS


def test_a_period_alone_lists_its_documents_only_when_no_search_names_a_kind() -> None:
    store = _store(listing=frozenset({1, 2, 3}))

    find_candidates(store, [_spec(filters=GAS), _spec(filters=YEAR)], {}, floor=0.0)
    with_kind = store.matching_document_ids.call_args.args[0]
    find_candidates(store, [_spec(filters=YEAR)], {}, floor=0.0)
    alone = store.matching_document_ids.call_args.args[0]

    assert with_kind == [GAS]
    assert alone == [WIDE_YEAR]


def test_an_unfiltered_keyword_search_stays_out_when_the_period_bounds_it() -> None:
    bounded = replace(_EMPTY_FILTERS, date_from=THE_YEAR[0], date_to=THE_YEAR[1])
    store = _store(listing=frozenset({1}), keywords={bounded: frozenset({90})})

    found = find_candidates(
        store,
        [
            _spec(semantic=None, filters=GAS),
            _spec("keyword", semantic=None, keywords=("gas",)),
        ],
        {},
        floor=0.0,
        period=THE_YEAR,
    )

    assert found is not None and found.ids == {1}


def test_a_dated_keyword_search_is_widened_never_held_to_the_named_period() -> None:
    years = replace(_EMPTY_FILTERS, date_from="2020-01-01", date_to="2025-12-31")
    widened = replace(years, date_from="2019-10-01", date_to="2026-04-02")
    store = _store(keywords={widened: frozenset({1, 2})})

    found = find_candidates(
        store,
        [_spec("keyword", semantic=None, keywords=("gas",), filters=years)],
        {},
        floor=0.0,
        period=THE_YEAR,
    )

    assert found is not None and found.ids == {1, 2}


def test_documents_within_the_period_are_read_first() -> None:
    candidates = _candidates({1: 0, 2: 0, 3: 0, 4: 1, 6: 1, 5: 3})

    order = reading_order(
        candidates, CREATED, intent="total", period=("2025-05-01", "2025-12-31")
    )

    assert order == [2, 4, 6, 1, 3, 5]
