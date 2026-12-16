"""Tests for search.retriever.resolve_specs: every spec is bound by the user's filters alone."""

from __future__ import annotations

from search.retriever import raw_rag_plan, resolve_specs
from store.reader import SearchFilters


def _filters(**kw: object) -> SearchFilters:
    base: dict[str, object] = {
        "date_from": None,
        "date_to": None,
        "correspondent_id": None,
        "document_type_id": None,
        "tag_ids": (),
    }
    return SearchFilters(**{**base, **kw})  # type: ignore[arg-type]


_PLAN = raw_rag_plan("electricity bill in March 2023")


def test_no_user_filters_means_unfiltered_specs_in_plan_order() -> None:
    resolved = resolve_specs(_PLAN, ui_filters=None)

    assert [s.mode for s in resolved] == ["semantic", "keyword"]
    assert [s.rationale for s in resolved] == [s.rationale for s in _PLAN.specs]
    assert all(s.filters == _filters() for s in resolved)


def test_every_spec_carries_the_users_filters_and_nothing_else_is_added() -> None:
    ui = _filters(
        date_from="2024-01-01",
        date_to="2024-12-31",
        correspondent_id=7,
        document_type_id=2,
        tag_ids=(3, 5),
        document_ids=(4, 9),
    )

    resolved = resolve_specs(_PLAN, ui_filters=ui)

    # The query names March 2023, yet no spec guesses a date or drops a filter.
    assert len(resolved) == len(_PLAN.specs)
    assert all(s.filters == ui for s in resolved)


def test_a_timestamp_bound_is_cut_to_its_date() -> None:
    resolved = resolve_specs(
        _PLAN, ui_filters=_filters(date_from="2025-04-10T08:00:00+00:00")
    )

    assert resolved[0].filters.date_from == "2025-04-10"


def test_a_bound_that_is_not_a_date_is_dropped_not_applied() -> None:
    resolved = resolve_specs(
        _PLAN, ui_filters=_filters(date_from="April 2025", date_to="2024-13-45")
    )

    assert resolved[0].filters.date_from is None
    assert resolved[0].filters.date_to is None
