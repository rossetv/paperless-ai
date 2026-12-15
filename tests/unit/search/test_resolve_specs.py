"""Tests for search.retriever.resolve_specs, per-spec filter resolution.

``ui_filters`` is a global constraint that intersects each resolved spec: it
narrows (later date_from, earlier date_to, its correspondent overriding the
spec's, a union of tag ids) but never widens.
"""

from __future__ import annotations

from datetime import date

from search.models import PlannedSpec, RetrievalPlan
from search.retriever import _intersect, resolve_specs
from store.reader import SearchFilters
from tests.helpers.factories import make_facet_set, make_filter_candidates
from tests.helpers.factories import make_taxonomy_entry as _entry

_TODAY = date(2026, 6, 10)


def _facets() -> object:
    """A FacetSet with one correspondent, one document type, and one tag."""
    return make_facet_set(
        correspondents=(_entry(kind="correspondent", entry_id=132, name="Northwind"),),
        document_types=(_entry(kind="document_type", entry_id=155, name="Payslip"),),
        tags=(_entry(kind="tag", entry_id=7, name="payroll"),),
    )


def _semantic_spec(
    *,
    correspondent: str | None = None,
    document_type: str | None = None,
    tags: tuple[str, ...] = (),
    date_from: str | None = None,
    date_to: str | None = None,
    semantic: str = "find something",
    rationale: str = "because",
) -> PlannedSpec:
    """Build a semantic PlannedSpec carrying the given filter guesses."""
    return PlannedSpec(
        mode="semantic",
        semantic=semantic,
        keywords=(),
        filter_guess=make_filter_candidates(
            correspondent=correspondent,
            document_type=document_type,
            tags=tags,
            date_from=date_from,
            date_to=date_to,
        ),
        rationale=rationale,
    )


def test_resolves_correspondent_and_document_type_and_month_year() -> None:
    """A full guess resolves names to ids and "April 2025" to a month range."""
    spec = _semantic_spec(
        correspondent="Northwind",
        document_type="Payslip",
        date_from="April 2025",
        date_to=None,
    )
    plan = RetrievalPlan(specs=(spec,))

    resolved = resolve_specs(plan, _facets(), ui_filters=None, today=_TODAY)

    assert len(resolved) == 1
    filters = resolved[0].filters
    assert filters.correspondent_id == 132
    assert filters.document_type_id == 155
    assert filters.date_from == "2025-04-01"
    assert filters.date_to == "2025-04-30"


def test_resolves_tag_guess_to_id() -> None:
    """A resolvable tag guess becomes its taxonomy id; the rest stay empty."""
    spec = _semantic_spec(tags=("payroll",))
    plan = RetrievalPlan(specs=(spec,))

    resolved = resolve_specs(plan, _facets(), ui_filters=None, today=_TODAY)

    assert resolved[0].filters.tag_ids == (7,)


def test_unresolvable_correspondent_drops_to_none() -> None:
    """A correspondent guess with no taxonomy match resolves to None, never a guess."""
    spec = _semantic_spec(correspondent="Unknown Ltd")
    plan = RetrievalPlan(specs=(spec,))

    resolved = resolve_specs(plan, _facets(), ui_filters=None, today=_TODAY)

    assert resolved[0].filters.correspondent_id is None


def test_resolves_correspondent_after_case_normalisation() -> None:
    """A case-mismatched guess ("northwind") resolves via the normalised pass."""
    spec = _semantic_spec(correspondent="northwind")
    plan = RetrievalPlan(specs=(spec,))

    resolved = resolve_specs(plan, _facets(), ui_filters=None, today=_TODAY)

    assert resolved[0].filters.correspondent_id == 132


def test_resolves_document_type_after_punctuation_and_case_normalisation() -> None:
    """A guess differing only by punctuation/case ("pay-slip") still resolves."""
    spec = _semantic_spec(document_type="pay-slip")
    plan = RetrievalPlan(specs=(spec,))

    resolved = resolve_specs(plan, _facets(), ui_filters=None, today=_TODAY)

    assert resolved[0].filters.document_type_id == 155


def test_unresolvable_tag_is_dropped_resolvable_tags_kept() -> None:
    """An unresolvable tag is dropped; a resolvable one in the same guess is kept."""
    spec = _semantic_spec(tags=("payroll", "ghost-tag"))
    plan = RetrievalPlan(specs=(spec,))

    resolved = resolve_specs(plan, _facets(), ui_filters=None, today=_TODAY)

    assert resolved[0].filters.tag_ids == (7,)


def test_iso_bounds_pass_through_unchanged() -> None:
    """Planner-supplied ISO bounds are validated and passed straight through."""
    spec = _semantic_spec(date_from="2025-04-01", date_to="2025-04-30")
    plan = RetrievalPlan(specs=(spec,))

    resolved = resolve_specs(plan, _facets(), ui_filters=None, today=_TODAY)

    assert resolved[0].filters.date_from == "2025-04-01"
    assert resolved[0].filters.date_to == "2025-04-30"


def test_malformed_iso_with_no_other_temporal_text_drops_to_none() -> None:
    """A malformed ISO date_from with no other temporal expression drops to None."""
    spec = _semantic_spec(date_from="notadate", date_to=None)
    plan = RetrievalPlan(specs=(spec,))

    resolved = resolve_specs(plan, _facets(), ui_filters=None, today=_TODAY)

    assert resolved[0].filters.date_from is None
    assert resolved[0].filters.date_to is None


def test_ui_date_to_intersects_to_the_earlier_bound() -> None:
    """A UI date_to earlier than the spec's narrows the resolved upper bound."""
    spec = _semantic_spec(date_from="2025-04-01", date_to="2025-04-30")
    plan = RetrievalPlan(specs=(spec,))
    ui = SearchFilters(
        date_from=None,
        date_to="2025-04-15",
        correspondent_id=None,
        document_type_id=None,
        tag_ids=(),
    )

    resolved = resolve_specs(plan, _facets(), ui_filters=ui, today=_TODAY)

    # date_to becomes the earlier of (2025-04-30, 2025-04-15); date_from is the
    # spec's (the UI left it unbounded).
    assert resolved[0].filters.date_from == "2025-04-01"
    assert resolved[0].filters.date_to == "2025-04-15"


def test_ui_correspondent_overrides_the_spec() -> None:
    """A UI correspondent_id AND-narrows, overriding whatever the spec resolved."""
    spec = _semantic_spec(correspondent="Northwind")  # resolves to 132
    plan = RetrievalPlan(specs=(spec,))
    ui = SearchFilters(
        date_from=None,
        date_to=None,
        correspondent_id=999,
        document_type_id=None,
        tag_ids=(),
    )

    resolved = resolve_specs(plan, _facets(), ui_filters=ui, today=_TODAY)

    assert resolved[0].filters.correspondent_id == 999


def test_ui_tag_ids_union_with_spec_tag_ids() -> None:
    """Tag ids are the de-duplicated, order-stable union of spec and UI."""
    spec = _semantic_spec(tags=("payroll",))  # resolves to 7
    plan = RetrievalPlan(specs=(spec,))
    ui = SearchFilters(
        date_from=None,
        date_to=None,
        correspondent_id=None,
        document_type_id=None,
        tag_ids=(7, 42),
    )

    resolved = resolve_specs(plan, _facets(), ui_filters=ui, today=_TODAY)

    assert resolved[0].filters.tag_ids == (7, 42)


def test_ui_date_from_takes_the_later_bound() -> None:
    """When both set date_from, the resolved lower bound is the later (max)."""
    spec = _semantic_spec(date_from="2025-04-01", date_to="2025-04-30")
    plan = RetrievalPlan(specs=(spec,))
    ui = SearchFilters(
        date_from="2025-04-10",
        date_to=None,
        correspondent_id=None,
        document_type_id=None,
        tag_ids=(),
    )

    resolved = resolve_specs(plan, _facets(), ui_filters=ui, today=_TODAY)

    assert resolved[0].filters.date_from == "2025-04-10"
    assert resolved[0].filters.date_to == "2025-04-30"


def test_order_and_metadata_preserved_across_specs() -> None:
    """mode / semantic / keywords / rationale and order survive resolution."""
    spec_a = PlannedSpec(
        mode="semantic",
        semantic="first query",
        keywords=(),
        filter_guess=make_filter_candidates(correspondent="Northwind"),
        rationale="first rationale",
    )
    spec_b = PlannedSpec(
        mode="keyword",
        semantic=None,
        keywords=("invoice", "2025"),
        filter_guess=make_filter_candidates(document_type="Payslip"),
        rationale="second rationale",
    )
    plan = RetrievalPlan(specs=(spec_a, spec_b))

    resolved = resolve_specs(plan, _facets(), ui_filters=None, today=_TODAY)

    assert len(resolved) == 2
    assert resolved[0].mode == "semantic"
    assert resolved[0].semantic == "first query"
    assert resolved[0].keywords == ()
    assert resolved[0].rationale == "first rationale"
    assert resolved[0].filters.correspondent_id == 132

    assert resolved[1].mode == "keyword"
    assert resolved[1].semantic is None
    assert resolved[1].keywords == ("invoice", "2025")
    assert resolved[1].rationale == "second rationale"
    assert resolved[1].filters.document_type_id == 155


def _broad_spec(semantic: str = "find something") -> PlannedSpec:
    """A broad PlannedSpec with no date hints — mimics the degraded/fallback plan."""
    from search.models import EMPTY_FILTER_CANDIDATES

    return PlannedSpec(
        mode="semantic",
        semantic=semantic,
        keywords=(),
        filter_guess=EMPTY_FILTER_CANDIDATES,
        rationale="broad fallback",
    )


class TestDateSafetyNet:
    """resolve_specs appends a date-scoped spec when the query names a period but
    no resolved spec has a date filter (the degraded/fallback planner path)."""

    def test_safety_net_appended_for_dated_query_on_broad_plan(self) -> None:
        """A date-less broad spec + temporal query → safety-net spec appended.

        The recall-floor spec (the original broad, date-unbound spec) is
        preserved as the first spec.  The safety-net spec is second with the
        correct date range.
        """
        plan = RetrievalPlan(specs=(_broad_spec(),))

        resolved = resolve_specs(
            plan,
            _facets(),
            ui_filters=None,
            today=_TODAY,
            query="what was my salary in April 2025",
        )

        # Recall floor preserved — the original spec is still there.
        assert len(resolved) == 2
        broad = resolved[0]
        assert broad.filters.date_from is None
        assert broad.filters.date_to is None

        # Safety-net spec carries the April 2025 date range.
        safety = resolved[1]
        assert safety.filters.date_from == "2025-04-01"
        assert safety.filters.date_to == "2025-04-30"
        assert "safety net" in safety.rationale

    def test_safety_net_not_appended_when_spec_already_has_date(self) -> None:
        """When at least one spec already has a date filter, the safety net does not fire.

        The intentionally-unbound recall spec (if any) must stay unbound.
        """
        dated_spec = _semantic_spec(date_from="2025-04-01", date_to="2025-04-30")
        plan = RetrievalPlan(specs=(dated_spec,))

        resolved = resolve_specs(
            plan,
            _facets(),
            ui_filters=None,
            today=_TODAY,
            query="salary in April 2025",
        )

        # No safety-net spec added — one in, one out.
        assert len(resolved) == 1
        assert resolved[0].filters.date_from == "2025-04-01"
        assert resolved[0].filters.date_to == "2025-04-30"

    def test_safety_net_not_appended_for_non_temporal_query(self) -> None:
        """A query with no recognisable date adds no safety-net spec."""
        plan = RetrievalPlan(specs=(_broad_spec(),))

        resolved = resolve_specs(
            plan,
            _facets(),
            ui_filters=None,
            today=_TODAY,
            query="my salary",
        )

        assert len(resolved) == 1
        assert resolved[0].filters.date_from is None

    def test_safety_net_absent_when_no_query_supplied(self) -> None:
        """When query is omitted (defaults to ''), the safety net never fires."""
        plan = RetrievalPlan(specs=(_broad_spec(),))

        resolved = resolve_specs(
            plan,
            _facets(),
            ui_filters=None,
            today=_TODAY,
            # query not supplied — broadened retrieval pass, safety net off.
        )

        assert len(resolved) == 1

    def test_safety_net_intersects_ui_filters(self) -> None:
        """The safety-net spec's date is intersected with ui_filters (non-date UI constraints).

        A UI filter with a correspondent_id (but no date) does not supply a date
        itself, so the safety net still fires, and the UI correspondent is
        carried into the safety-net spec's filters.
        """
        from store.reader import SearchFilters

        plan = RetrievalPlan(specs=(_broad_spec(),))
        # UI sets a correspondent but no date — the broad spec still has no date
        # after intersection, so the safety net must fire.
        ui = SearchFilters(
            date_from=None,
            date_to=None,
            correspondent_id=999,
            document_type_id=None,
            tag_ids=(),
        )

        resolved = resolve_specs(
            plan,
            _facets(),
            ui_filters=ui,
            today=_TODAY,
            query="what was my salary in April 2025",
        )

        assert len(resolved) == 2
        safety = resolved[1]
        # Safety-net spec carries the April 2025 date range.
        assert safety.filters.date_from == "2025-04-01"
        assert safety.filters.date_to == "2025-04-30"
        # UI correspondent is preserved in the safety-net spec.
        assert safety.filters.correspondent_id == 999

    def test_recall_floor_preserved_alongside_safety_net(self) -> None:
        """The broad, date-unbound recall spec survives when safety net fires.

        Two specs in the plan; neither has a date; the query has a date.
        Both originals survive; one safety-net spec is appended.
        """
        plan = RetrievalPlan(
            specs=(
                _broad_spec("broad semantic query A"),
                _broad_spec("broad semantic query B"),
            )
        )

        resolved = resolve_specs(
            plan,
            _facets(),
            ui_filters=None,
            today=_TODAY,
            query="salary in April 2025",
        )

        # Two originals + one safety-net spec.
        assert len(resolved) == 3
        # Both originals are date-unbound.
        assert resolved[0].filters.date_from is None
        assert resolved[1].filters.date_from is None
        # Safety net is the last one.
        assert resolved[2].filters.date_from == "2025-04-01"
        assert resolved[2].filters.date_to == "2025-04-30"


class TestEmptyPlanSafetyNet:
    """An empty ``RetrievalPlan(specs=())`` must never crash resolve_specs.

    The planner returns it for ``{"specs": []}`` (e.g. a clarify-shaped reply with
    the adequacy gate off). If the query names a period the date safety net fires
    with an empty resolved list and must synthesise a broad-semantic base from the
    raw query rather than index into it.
    """

    def test_empty_plan_with_dated_query_does_not_raise(self) -> None:
        """An empty plan + a year in the query must not raise."""
        resolved = resolve_specs(
            RetrievalPlan(specs=()),
            _facets(),
            ui_filters=None,
            today=_TODAY,
            query="invoices 2025",
            max_specs=8,
        )

        # A date-scoped semantic spec on the raw query is synthesised (plus its
        # unfiltered recall twin), not an IndexError.
        assert len(resolved) >= 1
        safety = resolved[0]
        assert safety.mode == "semantic"
        assert safety.semantic == "invoices 2025"
        assert safety.filters.date_from == "2025-01-01"
        assert safety.filters.date_to == "2025-12-31"
        assert "safety net" in safety.rationale

    def test_empty_plan_dated_query_synthesised_spec_twinned(self) -> None:
        """The synthesised date-scoped spec also yields its unfiltered recall twin.

        ``max_specs`` is set, so the date-carrying safety-net spec gains a
        filter-stripped twin — the same recall insurance every filtered spec gets.
        """
        resolved = resolve_specs(
            RetrievalPlan(specs=()),
            _facets(),
            ui_filters=None,
            today=_TODAY,
            query="invoices 2025",
            max_specs=8,
        )

        assert len(resolved) == 2
        # Original safety-net spec keeps the date; the twin strips all filters.
        assert resolved[0].filters.date_from == "2025-01-01"
        assert _empty_filters(resolved[1].filters)
        assert resolved[1].semantic == resolved[0].semantic

    def test_empty_plan_non_dated_query_yields_no_specs(self) -> None:
        """An empty plan with a non-temporal query resolves to no specs (clean)."""
        resolved = resolve_specs(
            RetrievalPlan(specs=()),
            _facets(),
            ui_filters=None,
            today=_TODAY,
            query="invoices",
            max_specs=8,
        )

        assert resolved == ()

    def test_empty_plan_dated_query_intersects_ui_filters(self) -> None:
        """A UI correspondent (no date) is carried into the synthesised spec."""
        ui = SearchFilters(
            date_from=None,
            date_to=None,
            correspondent_id=42,
            document_type_id=None,
            tag_ids=(),
        )

        resolved = resolve_specs(
            RetrievalPlan(specs=()),
            _facets(),
            ui_filters=ui,
            today=_TODAY,
            query="invoices 2025",
        )

        assert len(resolved) == 1
        assert resolved[0].filters.date_from == "2025-01-01"
        assert resolved[0].filters.correspondent_id == 42


def _empty_filters(filters: object) -> bool:
    return (
        filters.correspondent_id is None
        and filters.document_type_id is None
        and not filters.tag_ids
        and filters.date_from is None
        and filters.date_to is None
    )


def test_filtered_spec_gets_unfiltered_twin() -> None:
    """A spec with a resolved filter gains a filter-stripped twin (same query)."""
    plan = RetrievalPlan(specs=(_semantic_spec(correspondent="Northwind"),))

    specs = resolve_specs(plan, _facets(), ui_filters=None, today=_TODAY, max_specs=8)

    assert len(specs) == 2
    assert specs[0].filters.correspondent_id == 132  # original keeps its filter
    assert _empty_filters(specs[1].filters)  # twin has none
    assert specs[1].semantic == specs[0].semantic  # same query
    assert specs[1].mode == specs[0].mode


def test_unfiltered_spec_gets_no_twin() -> None:
    """A spec that resolved to no filters needs no twin."""
    plan = RetrievalPlan(specs=(_semantic_spec(),))

    specs = resolve_specs(plan, _facets(), ui_filters=None, today=_TODAY, max_specs=8)

    assert len(specs) == 1


def test_twin_deduped_against_existing_unfiltered_spec() -> None:
    """A twin identical to an already-present unfiltered spec is dropped."""
    filtered = _semantic_spec(correspondent="Northwind", semantic="same")
    plain = _semantic_spec(semantic="same")
    plan = RetrievalPlan(specs=(filtered, plain))

    specs = resolve_specs(plan, _facets(), ui_filters=None, today=_TODAY, max_specs=8)

    # filtered + plain only; the twin equals `plain` and is deduped away.
    assert len(specs) == 2


def test_twins_respect_max_specs_dropping_twins_not_originals() -> None:
    """At the cap, twins are dropped from the tail; originals always survive."""
    plan = RetrievalPlan(
        specs=(
            _semantic_spec(correspondent="Northwind", semantic="a"),
            _semantic_spec(document_type="Payslip", semantic="b"),
        )
    )

    specs = resolve_specs(plan, _facets(), ui_filters=None, today=_TODAY, max_specs=3)

    assert len(specs) == 3  # 2 originals + 1 twin (capped)
    assert specs[0].filters.correspondent_id == 132
    assert specs[1].filters.document_type_id == 155


def test_max_specs_none_means_no_twins() -> None:
    """The default (max_specs=None) disables twinning — the broadened pass case."""
    plan = RetrievalPlan(specs=(_semantic_spec(correspondent="Northwind"),))

    specs = resolve_specs(plan, _facets(), ui_filters=None, today=_TODAY)

    assert len(specs) == 1


def test_safety_net_twin_deduplicates_against_original_broad_spec() -> None:
    """With max_specs on, the safety-net spec's twin equals the original broad
    spec (same query, no filters) and is deduped — no spurious third spec."""
    plan = RetrievalPlan(specs=(_broad_spec(),))

    specs = resolve_specs(
        plan,
        _facets(),
        ui_filters=None,
        today=_TODAY,
        query="salary in April 2025",
        max_specs=8,
    )

    # original broad (no date) + safety-net (date-scoped); the safety-net's
    # filter-stripped twin equals the original broad spec, so it is deduped away.
    assert len(specs) == 2
    assert specs[0].filters.date_from is None
    assert specs[1].filters.date_from == "2025-04-01"


def _resolved_dates(date_from: str | None, date_to: str | None) -> tuple:
    spec = _semantic_spec(date_from=date_from, date_to=date_to)
    plan = RetrievalPlan(specs=(spec,), clarify=None)
    filters = resolve_specs(plan, make_facet_set(), ui_filters=None, today=_TODAY)[
        0
    ].filters
    return filters.date_from, filters.date_to


def test_a_bare_year_as_the_only_upper_bound_means_the_end_of_that_year() -> None:
    assert _resolved_dates(None, "2024") == (None, "2024-12-31")


def test_year_month_bounds_resolve_to_first_and_last_day() -> None:
    assert _resolved_dates("2024-03", "2024-06") == ("2024-03-01", "2024-06-30")


def test_an_iso_bound_does_not_stop_the_other_bound_resolving() -> None:
    assert _resolved_dates("2024-03-05", "June 2024") == ("2024-03-05", "2024-06-30")


def test_a_lone_period_as_lower_bound_names_the_whole_period() -> None:
    assert _resolved_dates("2024", None) == ("2024-01-01", "2024-12-31")


def test_bounds_given_in_the_wrong_order_span_both_periods() -> None:
    assert _resolved_dates("last month", "2024-03") == ("2024-03-01", "2026-05-31")


def test_iso_bounds_given_in_the_wrong_order_are_swapped() -> None:
    assert _resolved_dates("2025-06-01", "2025-01-15") == ("2025-01-15", "2025-06-01")


def _scope(*document_ids: int) -> SearchFilters:
    return SearchFilters(
        date_from=None,
        date_to=None,
        correspondent_id=None,
        document_type_id=None,
        tag_ids=(),
        document_ids=document_ids,
    )


def test_a_dated_scoped_spec_gets_a_twin_holding_only_the_scope() -> None:
    plan = RetrievalPlan(specs=(_semantic_spec(date_from="2025-04-01"),), clarify=None)

    resolved = resolve_specs(
        plan, make_facet_set(), ui_filters=_scope(4, 9), today=_TODAY, max_specs=4
    )

    assert [s.filters for s in resolved] == [
        SearchFilters(
            date_from="2025-04-01",
            date_to=None,
            correspondent_id=None,
            document_type_id=None,
            tag_ids=(),
            document_ids=(4, 9),
        ),
        _scope(4, 9),
    ]


def test_a_scope_with_no_other_filter_gets_no_twin() -> None:
    plan = RetrievalPlan(specs=(_semantic_spec(),), clarify=None)

    resolved = resolve_specs(
        plan, make_facet_set(), ui_filters=_scope(4, 9), today=_TODAY, max_specs=4
    )

    assert len(resolved) == 1


def test_a_ui_scope_narrows_a_spec_scope_to_the_documents_in_both() -> None:
    assert _intersect(_scope(1, 4, 9), _scope(9, 4, 5)).document_ids == (9, 4)


def test_a_ui_scope_applies_when_the_spec_has_none() -> None:
    assert _intersect(_scope(), _scope(4, 9)).document_ids == (4, 9)


def test_scopes_with_no_document_in_common_keep_the_users_scope() -> None:
    assert _intersect(_scope(1), _scope(4, 9)).document_ids == (4, 9)
