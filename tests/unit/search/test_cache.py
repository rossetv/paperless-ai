"""Tests for search.cache, the process-singleton TTL result cache.

An injected clock makes TTL expiry deterministic without sleeping.
"""

from __future__ import annotations

from dataclasses import replace

from search.cache import (
    SearchResultCache,
    build_cache_key,
    get_search_result_cache,
    is_cacheable,
    reset_search_result_cache,
)
from store.reader import SearchFilters
from tests.helpers.factories import make_search_result, make_source_document


class _FakeClock:
    """A manually-advanced monotonic clock for deterministic TTL tests."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _key(
    query: str = "q",
    *,
    filters: SearchFilters | None = None,
    version: str = "1:1",
    asker: str | None = None,
):
    return build_cache_key(
        query=query, filters=filters, index_version=version, asker=asker
    )


def test_different_asker_makes_a_different_key() -> None:
    from search.cache import build_cache_key

    a = build_cache_key(
        query="my passport", filters=None, index_version="1:1", asker="Alice"
    )
    b = build_cache_key(
        query="my passport", filters=None, index_version="1:1", asker="Bob"
    )
    assert a != b


def test_same_asker_makes_the_same_key() -> None:
    from search.cache import build_cache_key

    a = build_cache_key(
        query="my passport", filters=None, index_version="1:1", asker="Alice"
    )
    b = build_cache_key(
        query="my passport", filters=None, index_version="1:1", asker="Alice"
    )
    assert a == b


def test_none_asker_defaults() -> None:
    from search.cache import build_cache_key

    key = build_cache_key(query="x", filters=None, index_version="1:1")
    assert key.asker is None


class TestPutAndGet:
    def test_put_then_get_returns_the_stored_result(self) -> None:
        cache = SearchResultCache(ttl_seconds=100, clock=_FakeClock())
        result = make_search_result(answer="cached answer")
        cache.put(_key(), result)
        assert cache.get(_key()) is result

    def test_miss_returns_none(self) -> None:
        cache = SearchResultCache(ttl_seconds=100, clock=_FakeClock())
        assert cache.get(_key("never stored")) is None

    def test_normalisation_collapses_whitespace_and_case(self) -> None:
        cache = SearchResultCache(ttl_seconds=100, clock=_FakeClock())
        result = make_search_result()
        cache.put(
            build_cache_key(
                query="Show My  Invoices", filters=None, index_version="1:1"
            ),
            result,
        )
        # Different spacing + case → same normalised key → hit.
        hit = cache.get(
            build_cache_key(query="show my invoices", filters=None, index_version="1:1")
        )
        assert hit is result


class TestTtl:
    def test_entry_expires_after_ttl(self) -> None:
        clock = _FakeClock()
        cache = SearchResultCache(ttl_seconds=100, clock=clock)
        cache.put(_key(), make_search_result())
        clock.advance(100)  # exactly at TTL → expired
        assert cache.get(_key()) is None

    def test_entry_lives_within_ttl(self) -> None:
        clock = _FakeClock()
        cache = SearchResultCache(ttl_seconds=100, clock=clock)
        cache.put(_key(), make_search_result())
        clock.advance(99)
        assert cache.get(_key()) is not None

    def test_zero_ttl_disables_the_cache(self) -> None:
        cache = SearchResultCache(ttl_seconds=0, clock=_FakeClock())
        cache.put(_key(), make_search_result())
        assert cache.get(_key()) is None


class TestIndexVersionInvalidation:
    def test_changing_index_version_misses(self) -> None:
        cache = SearchResultCache(ttl_seconds=100, clock=_FakeClock())
        cache.put(_key(version="3:10"), make_search_result())
        # A document indexed → counts change → version string changes → miss.
        assert cache.get(_key(version="4:13")) is None
        # The original version still hits (old entry not evicted, just unmatched).
        assert cache.get(_key(version="3:10")) is not None


class TestFiltersInKey:
    def test_different_filters_do_not_collide(self) -> None:
        cache = SearchResultCache(ttl_seconds=100, clock=_FakeClock())
        f1 = SearchFilters(
            date_from=None,
            date_to=None,
            correspondent_id=1,
            document_type_id=None,
            tag_ids=(),
        )
        f2 = SearchFilters(
            date_from=None,
            date_to=None,
            correspondent_id=2,
            document_type_id=None,
            tag_ids=(),
        )
        r1 = make_search_result(answer="for corr 1")
        cache.put(_key(filters=f1), r1)
        assert cache.get(_key(filters=f2)) is None
        assert cache.get(_key(filters=f1)) is r1


class TestBound:
    def test_eviction_keeps_the_cache_bounded(self) -> None:
        from search.cache import _MAX_ENTRIES

        cache = SearchResultCache(ttl_seconds=10000, clock=_FakeClock())
        for i in range(_MAX_ENTRIES + 50):
            cache.put(_key(f"query-{i}"), make_search_result())
        assert cache.size() <= _MAX_ENTRIES


class TestIsCacheable:
    """Answered (sourced), clarify, and no-match all cache; the synth final-mode
    fallback never does. A no-match relies on the index-version key for
    invalidation, not a timer."""

    def test_answer_with_sources_is_cacheable(self) -> None:
        result = make_search_result(
            answer="A real answer [1].", sources=(make_source_document(),)
        )
        assert is_cacheable(result) is True

    def test_empty_answer_is_not_cacheable(self) -> None:
        result = make_search_result(answer="", sources=(make_source_document(),))
        assert is_cacheable(result) is False

    def test_answered_without_sources_is_not_cacheable(self) -> None:
        result = make_search_result(answer="text", sources=())
        assert is_cacheable(result) is False

    def test_no_match_is_cacheable(self) -> None:
        # A no-match is cached too; the index version evicts it when the corpus
        # changes.
        from search.core import _NO_MATCHES_ANSWER

        result = make_search_result(
            answer=_NO_MATCHES_ANSWER, sources=(), outcome_kind="no_match"
        )
        assert is_cacheable(result) is True

    def test_no_match_from_a_building_index_is_not_cacheable(self) -> None:
        # The corpus may not change the cache version while it fills.
        from search.core import _NO_MATCHES_ANSWER

        result = replace(
            make_search_result(
                answer=_NO_MATCHES_ANSWER, sources=(), outcome_kind="no_match"
            ),
            no_match_reason="index_building",
        )
        assert is_cacheable(result) is False

    def test_clarify_is_cacheable(self) -> None:
        from search.core import _CLARIFY_ANSWER

        result = make_search_result(
            answer=_CLARIFY_ANSWER, sources=(), outcome_kind="clarify"
        )
        assert is_cacheable(result) is True

    def test_synth_final_fallback_sentinel_is_not_cacheable(self) -> None:
        # An "answered" outcome carrying the degrade sentinel must never cache, so
        # a model recovery is visible on the very next query.
        from search.synthesizer import _FALLBACK_FINAL_ANSWER

        result = make_search_result(
            answer=_FALLBACK_FINAL_ANSWER, sources=(make_source_document(),)
        )
        assert is_cacheable(result) is False

    def test_a_refused_answer_is_not_cacheable(self) -> None:
        # Otherwise the same question gets the refusal from the cache for the
        # whole TTL, even once another model or rewording would answer it.
        from search.synthesizer import _REFUSED_FINAL_ANSWER

        result = make_search_result(
            answer=_REFUSED_FINAL_ANSWER, sources=(make_source_document(),)
        )
        assert is_cacheable(result) is False


class TestTraceCostRoundTrip:
    """A populated trace + cost summary survives the cache byte-for-byte, and a
    cache hit emits exactly one ``cache`` phase before returning the cached
    result."""

    def _result_with_trace(self):
        from search.models import (
            Cost,
            CostSummary,
            PhaseRecord,
            SearchResult,
            SearchStats,
            SearchTrace,
            TokenUsage,
        )

        trace = SearchTrace(
            phases=(
                PhaseRecord(
                    phase="plan",
                    label="Planning the query",
                    detail={
                        "rewritten_query": "boiler warranty",
                        "skipped_trivial": False,
                    },
                    tokens=TokenUsage(
                        prompt=100, completion=20, reasoning=5, total=120
                    ),
                    cost=Cost(usd=0.0004, local=False),
                    ms=42,
                ),
                PhaseRecord(
                    phase="retrieve",
                    label="Retrieving documents",
                    detail={"chunk_count": 3, "doc_count": 2, "broadened": False},
                    tokens=None,
                    cost=None,
                    ms=7,
                ),
            )
        )
        cost = CostSummary(
            tokens=TokenUsage(prompt=100, completion=20, reasoning=5, total=120),
            usd=0.0004,
            local=False,
            llm_calls=1,
        )
        stats = SearchStats(
            llm_calls=2, latency_ms=49, refined=False, trace=trace, cost=cost
        )
        return SearchResult(
            answer="A real answer [1].",
            sources=(make_source_document(),),
            plan=make_search_result().plan,
            stats=stats,
        )

    def test_trace_and_cost_survive_the_cache_unchanged(self) -> None:
        cache = SearchResultCache(ttl_seconds=100, clock=_FakeClock())
        result = self._result_with_trace()
        cache.put(_key(), result)
        got = cache.get(_key())
        # The cache stores the object by reference (no copy) — identity holds and
        # the trace/cost are byte-identical.
        assert got is result
        assert got.stats.trace == result.stats.trace
        assert got.stats.cost == result.stats.cost
        assert got.stats.trace.phases[0].phase == "plan"
        assert got.stats.cost.usd == 0.0004


class TestSingletonAccessor:
    def test_accessor_returns_the_same_instance(self) -> None:
        reset_search_result_cache()
        first = get_search_result_cache(100)
        second = get_search_result_cache(100)
        assert first is second

    def test_reset_clears_the_singleton(self) -> None:
        first = get_search_result_cache(100)
        reset_search_result_cache()
        second = get_search_result_cache(100)
        assert first is not second


def test_different_day_makes_a_different_key() -> None:
    from search.cache import build_cache_key

    monday = build_cache_key(
        query="spend last month", filters=None, index_version="1:1", today="2026-12-14"
    )
    tuesday = build_cache_key(
        query="spend last month", filters=None, index_version="1:1", today="2026-12-15"
    )
    assert monday != tuesday


def test_history_makes_a_different_key() -> None:
    from search.cache import build_cache_key

    fresh = build_cache_key(query="and 2024?", filters=None, index_version="1:1")
    follow_up = build_cache_key(
        query="and 2024?",
        filters=None,
        index_version="1:1",
        history=(("tax in 2023?", "It was 100."),),
    )
    assert fresh != follow_up


def test_the_same_documents_in_another_order_make_the_same_key() -> None:
    def scoped(document_ids: tuple[int, ...]) -> SearchFilters:
        return SearchFilters(
            date_from=None,
            date_to=None,
            correspondent_id=None,
            document_type_id=None,
            tag_ids=(),
            document_ids=document_ids,
        )

    assert _key(filters=scoped((9, 4, 7))) == _key(filters=scoped((4, 7, 9)))


class TestNotFoundCacheable:
    """A not-found answer has no sources and is still worth caching."""

    def test_a_not_found_answer_is_cacheable(self) -> None:
        result = replace(
            make_search_result(answer="No council tax bill for 2019.", sources=()),
            answer_status="not_found",
        )
        assert is_cacheable(result) is True

    def test_a_degraded_answer_marked_not_found_is_still_not_cacheable(self) -> None:
        from search.synthesizer import _FALLBACK_FINAL_ANSWER, _REFUSED_FINAL_ANSWER

        for answer in (_FALLBACK_FINAL_ANSWER, _REFUSED_FINAL_ANSWER):
            result = replace(
                make_search_result(answer=answer, sources=()),
                answer_status="not_found",
            )
            assert is_cacheable(result) is False

    def test_an_empty_not_found_answer_is_not_cacheable(self) -> None:
        result = replace(
            make_search_result(answer="", sources=()), answer_status="not_found"
        )
        assert is_cacheable(result) is False


def test_a_larger_read_limit_makes_a_different_key() -> None:
    first = build_cache_key(
        query="gas in 2025", filters=None, index_version="1:1", read_limit=None
    )
    rest = build_cache_key(
        query="gas in 2025", filters=None, index_version="1:1", read_limit=812
    )
    assert first != rest


class TestSetAnswerCacheable:
    """A set question stopped by the moment is asked again, not served again."""

    @staticmethod
    def _partial(reason: str):
        from search.models import Continuation

        return replace(
            make_search_result(
                answer="You paid £10.00 so far [1].",
                sources=(make_source_document(),),
            ),
            answer_status="partial",
            continuation=Continuation(read_limit=300, remaining=5, reason=reason),  # type: ignore[arg-type]
        )

    def test_a_partial_stopped_by_time_errors_or_quota_is_not_cacheable(self) -> None:
        for reason in ("time", "errors", "quota"):
            assert is_cacheable(self._partial(reason)) is False, reason

    def test_a_partial_stopped_at_the_read_limit_is_cacheable(self) -> None:
        assert is_cacheable(self._partial("limit")) is True

    def test_a_set_answer_the_model_did_not_write_is_not_cacheable(self) -> None:
        result = make_search_result(
            answer="12 documents match.", sources=(make_source_document(),)
        )
        assert is_cacheable(result, written=False) is False


def test_an_edit_to_the_answering_agents_code_changes_the_fingerprint(
    monkeypatch,
) -> None:
    from search import cache
    from tests.helpers.factories import make_settings

    settings = make_settings()
    real = cache._read_source
    fingerprints = []
    for module in ("search.agent_prompt", "search.agent", "search.agent_tools"):
        for edited in (False, True):
            monkeypatch.setattr(
                cache,
                "_read_source",
                lambda name, m=module, e=edited: (
                    real(name) + (b"#" if e and name == m else b"")
                ),
            )
            cache._code_digest.cache_clear()
            fingerprints.append(cache.settings_fingerprint(settings))
    cache._code_digest.cache_clear()

    assert len(set(fingerprints)) == 4
