"""Tests for the plain hybrid plan and the broadened plan in search.retriever."""

from __future__ import annotations

from search.models import (
    EMPTY_FILTER_CANDIDATES,
    PlannedSpec,
    RetrievalPlan,
)
from search.retriever import broaden_plan, raw_rag_plan
from tests.helpers.factories import make_filter_candidates


def _populated_spec(*, semantic: str = "boiler warranty letter") -> PlannedSpec:
    """A PlannedSpec with a populated filter guess — the broaden_plan input."""
    return PlannedSpec(
        mode="semantic",
        semantic=semantic,
        keywords=("boiler", "warranty"),
        filter_guess=make_filter_candidates(
            correspondent="npower",
            document_type="invoice",
            tags=("electricity",),
            date_from="2024-01-01",
            date_to="2024-12-31",
        ),
        rationale="semantic pass for boiler warranty",
    )


def _populated_plan() -> RetrievalPlan:
    """A RetrievalPlan with two populated specs and no clarify."""
    return RetrievalPlan(
        specs=(
            _populated_spec(semantic="boiler warranty letter"),
            _populated_spec(semantic="heating guarantee"),
        ),
        clarify=None,
    )


class TestBroadenPlan:
    def test_returns_a_new_retrieval_plan_instance(self) -> None:
        original = _populated_plan()
        broadened = broaden_plan(original)
        assert broadened is not original
        assert isinstance(broadened, RetrievalPlan)

    def test_original_plan_is_unchanged(self) -> None:
        original = _populated_plan()
        broaden_plan(original)
        # frozen dataclass — mutation is structurally impossible, but confirm
        # the original spec still carries its filter guess.
        assert original.specs[0].filter_guess.correspondent == "npower"

    def test_every_spec_filter_guess_is_cleared(self) -> None:
        broadened = broaden_plan(_populated_plan())
        for spec in broadened.specs:
            assert spec.filter_guess is EMPTY_FILTER_CANDIDATES
            assert spec.filter_guess.correspondent is None
            assert spec.filter_guess.document_type is None
            assert spec.filter_guess.tags == ()
            assert spec.filter_guess.date_from is None
            assert spec.filter_guess.date_to is None

    def test_spec_count_and_order_are_preserved(self) -> None:
        original = _populated_plan()
        broadened = broaden_plan(original)
        assert len(broadened.specs) == len(original.specs)

    def test_mode_semantic_keywords_rationale_are_preserved(self) -> None:
        original = _populated_plan()
        broadened = broaden_plan(original)
        for original_spec, broadened_spec in zip(original.specs, broadened.specs):
            assert broadened_spec.mode == original_spec.mode
            assert broadened_spec.semantic == original_spec.semantic
            assert broadened_spec.keywords == original_spec.keywords
            assert broadened_spec.rationale == original_spec.rationale

    def test_clarify_is_preserved(self) -> None:
        original = RetrievalPlan(specs=(_populated_spec(),), clarify=None)
        broadened = broaden_plan(original)
        assert broadened.clarify is None

    def test_already_empty_filters_stay_empty(self) -> None:
        original = RetrievalPlan(
            specs=(
                PlannedSpec(
                    mode="semantic",
                    semantic="q",
                    keywords=(),
                    filter_guess=EMPTY_FILTER_CANDIDATES,
                    rationale="r",
                ),
            ),
            clarify=None,
        )
        broadened = broaden_plan(original)
        assert broadened.specs[0].filter_guess is EMPTY_FILTER_CANDIDATES

    def test_empty_plan_yields_empty_plan(self) -> None:
        broadened = broaden_plan(RetrievalPlan(specs=(), clarify=None))
        assert broadened.specs == ()


class TestRawRagPlan:
    """raw_rag_plan returns a deterministic hybrid vector+FTS plan, no LLM."""

    def test_emits_a_semantic_and_a_keyword_spec(self) -> None:
        plan = raw_rag_plan("boiler warranty 2024")
        assert [spec.mode for spec in plan.specs] == ["semantic", "keyword"]
        assert plan.clarify is None

    def test_semantic_spec_carries_the_raw_query(self) -> None:
        semantic = next(
            s for s in raw_rag_plan("boiler warranty").specs if s.mode == "semantic"
        )
        assert semantic.semantic == "boiler warranty"
        assert semantic.keywords == ()
        assert semantic.filter_guess == EMPTY_FILTER_CANDIDATES

    def test_keyword_spec_tokenises_the_query(self) -> None:
        keyword = next(
            s for s in raw_rag_plan("boiler warranty").specs if s.mode == "keyword"
        )
        assert keyword.keywords == ("boiler", "warranty")
        assert keyword.semantic is None
        assert keyword.filter_guess == EMPTY_FILTER_CANDIDATES

    def test_returns_a_retrieval_plan(self) -> None:
        assert isinstance(raw_rag_plan("x").specs, tuple)
        assert isinstance(raw_rag_plan("x"), RetrievalPlan)
