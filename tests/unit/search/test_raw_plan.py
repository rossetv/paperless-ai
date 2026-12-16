"""Tests for the plain hybrid plan in search.retriever."""

from __future__ import annotations

from search.models import EMPTY_FILTER_CANDIDATES, RetrievalPlan
from search.retriever import raw_rag_plan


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
