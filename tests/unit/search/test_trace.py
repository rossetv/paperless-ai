"""Tests for the _Telemetry accumulator and phase events in search.trace."""

import pytest

from search.models import LlmCallUsage, PhaseRecord, TokenUsage
from search.pricing import SEED_PRICES_AS_OF, ModelPrice
from search.pricing_book import (
    BUNDLED_SOURCE,
    PriceBook,
    reset_current_price_book,
    set_current_price_book,
)
from search.trace import PhaseStart, _Telemetry


def test_done_summarises_sink_prices_and_emits():
    events = []
    tele = _Telemetry(on_event=events.append)
    tele.start("judge", "Judging relevance")
    sink = [
        LlmCallUsage(
            model="gpt-5.4-mini",
            provider="openai",
            prompt=1_000_000,
            completion=0,
            reasoning=0,
            total=1_000_000,
        )
    ]
    tele.done(
        "judge",
        "Judging relevance",
        {"kept": 2},
        usage_sink=sink,
        started=0.0,
        now=lambda: 0.05,
    )
    assert isinstance(events[0], PhaseStart) and events[0].phase == "judge"
    rec = events[1]
    assert isinstance(rec, PhaseRecord)
    assert rec.detail == {"kept": 2, "model": "gpt-5.4-mini"}
    assert rec.tokens == TokenUsage(
        prompt=1_000_000, completion=0, reasoning=0, total=1_000_000
    )
    assert rec.cost.usd == 0.75 and rec.ms == 50  # gpt-5.4-mini input 0.75 $/Mtok


def test_cost_summary_totals_and_marks_unpriced():
    tele = _Telemetry(on_event=None)
    tele.done(
        "plan",
        "Planning",
        {},
        usage_sink=[LlmCallUsage("gpt-5.4-mini", "openai", 1_000_000, 0, 0, 1_000_000)],
        started=0.0,
        now=lambda: 0.0,
    )
    tele.done(
        "synth",
        "Synth",
        {},
        usage_sink=[LlmCallUsage("unknown", "openai", 1_000_000, 0, 0, 1_000_000)],
        started=0.0,
        now=lambda: 0.0,
    )
    cs = tele.cost_summary()
    assert cs.usd is None  # one call unpriced → no honest total
    assert cs.llm_calls == 2 and cs.tokens.prompt == 2_000_000


def test_each_call_is_priced_against_its_own_provider():
    """A mixed-provider query prices each call by the endpoint that served it.

    A local (Ollama) judge call on a model absent from the price table is free,
    not an unknown-OpenAI call — so it must NOT poison the whole-query total to
    None. The OpenAI planner call still contributes its real dollars.
    """
    tele = _Telemetry(on_event=None)
    tele.done(
        "plan",
        "Planning",
        {},
        usage_sink=[LlmCallUsage("gpt-5.4-mini", "openai", 1_000_000, 0, 0, 1_000_000)],
        started=0.0,
        now=lambda: 0.0,
    )
    tele.done(
        "judge",
        "Judging",
        {},
        usage_sink=[LlmCallUsage("gemma3:12b", "ollama", 500_000, 0, 0, 500_000)],
        started=0.0,
        now=lambda: 0.0,
    )
    cs = tele.cost_summary()
    # gpt-5.4-mini input is 0.75 $/Mtok; the Ollama judge is free, not unpriced.
    assert cs.usd == 0.75
    assert cs.local is False  # at least one paid (OpenAI) call ran
    assert cs.llm_calls == 2


def test_local_only_query_is_free_even_when_provider_field_drives_pricing():
    """Every call on Ollama → whole-query cost is $0 and marked local."""
    tele = _Telemetry(on_event=None)
    tele.done(
        "plan",
        "Planning",
        {},
        usage_sink=[LlmCallUsage("gemma3:12b", "ollama", 1_000_000, 0, 0, 1_000_000)],
        started=0.0,
        now=lambda: 0.0,
    )
    cs = tele.cost_summary()
    assert cs.usd == 0.0 and cs.local is True


def test_non_llm_phase_has_no_tokens():
    events = []
    tele = _Telemetry(on_event=events.append)
    tele.done(
        "retrieve",
        "Retrieving",
        {"chunk_count": 3},
        usage_sink=[],
        started=0.0,
        now=lambda: 0.0,
    )
    assert events[0].tokens is None and events[0].cost is None


def test_cost_summary_carries_seed_provenance_by_default():
    """With no book injected, the telemetry reports the live (seed) provenance."""
    reset_current_price_book()
    tele = _Telemetry(on_event=None)
    cs = tele.cost_summary()
    assert cs.prices_source == BUNDLED_SOURCE
    assert cs.prices_as_of == SEED_PRICES_AS_OF


def test_telemetry_prices_against_the_live_book_by_default():
    """A swapped-in live book changes the dollars the default telemetry computes."""
    reset_current_price_book()
    # 2 $/Mtok input — distinct from the seed's gpt-5.4-mini (0.75) so the swap
    # is observable in the dollar figure.
    set_current_price_book(
        PriceBook(
            table={"gpt-5.4-mini": ModelPrice(input_per_mtok=2.0, output_per_mtok=8.0)},
            as_of="2099-01-01",
            source="https://prices.example/openai.json",
            fetched_at="2099-01-01T00:00:00+00:00",
        )
    )
    try:
        tele = _Telemetry(on_event=None)
        tele.done(
            "plan",
            "Planning",
            {},
            usage_sink=[
                LlmCallUsage("gpt-5.4-mini", "openai", 1_000_000, 0, 0, 1_000_000)
            ],
            started=0.0,
            now=lambda: 0.0,
        )
        cs = tele.cost_summary()
        assert cs.usd == 2.0  # 1 Mtok input × 2 $/Mtok, the swapped-in rate
        assert cs.prices_source == "https://prices.example/openai.json"
        assert cs.prices_as_of == "2099-01-01"
    finally:
        reset_current_price_book()


def test_injected_book_overrides_the_live_book_for_determinism():
    """An explicit price_book is used verbatim, ignoring the live singleton."""
    # Set a different live book to prove the injected one wins.
    set_current_price_book(
        PriceBook(
            table={"gpt-5.4-mini": ModelPrice(99.0, 99.0)},
            as_of="2000-01-01",
            source="ignored",
            fetched_at="2000-01-01T00:00:00+00:00",
        )
    )
    try:
        injected = PriceBook(
            table={"gpt-5.4-mini": ModelPrice(input_per_mtok=1.0, output_per_mtok=4.0)},
            as_of="2030-06-06",
            source="injected-source",
            fetched_at="2030-06-06T00:00:00+00:00",
        )
        tele = _Telemetry(on_event=None, price_book=injected)
        tele.done(
            "plan",
            "Planning",
            {},
            usage_sink=[
                LlmCallUsage("gpt-5.4-mini", "openai", 1_000_000, 0, 0, 1_000_000)
            ],
            started=0.0,
            now=lambda: 0.0,
        )
        cs = tele.cost_summary()
        assert cs.usd == 1.0  # the injected rate, not the live 99.0
        assert cs.prices_source == "injected-source"
        assert cs.prices_as_of == "2030-06-06"
    finally:
        reset_current_price_book()


def _call(model, provider, prompt, completion=0, *, read=0, write=0):
    return LlmCallUsage(
        model,
        provider,
        prompt,
        completion,
        0,
        prompt + completion,
        cache_read=read,
        cache_write=write,
    )


def _done(tele, phase, sink):
    tele.done(phase, phase, {}, usage_sink=sink, started=0.0, now=lambda: 0.0)


def test_cache_tokens_and_savings_are_summed_per_phase_and_in_total():
    events = []
    tele = _Telemetry(on_event=events.append)
    # sonnet 5.5: input 2, cache read 0.10, cache write 2.5 per Mtok
    _done(
        tele,
        "judge",
        [
            _call("claude-sonnet-5-5", "anthropic", 1_000_000, read=600_000),
            _call("claude-sonnet-5-5", "anthropic", 1_000_000, read=400_000),
        ],
    )
    _done(
        tele,
        "answer",
        [_call("claude-sonnet-5-5", "anthropic", 1_000_000, write=1_000_000)],
    )
    judge, answer = events
    assert judge.tokens.cached == 1_000_000 and judge.tokens.cache_write == 0
    assert judge.cost.saved_usd == pytest.approx(1.9)  # 1M read: (2 - 0.1)
    assert answer.tokens.cache_write == 1_000_000
    assert answer.cost.saved_usd == pytest.approx(-0.5)  # write premium
    cs = tele.cost_summary()
    assert cs.tokens.cached == 1_000_000 and cs.tokens.cache_write == 1_000_000
    assert cs.cache_saved_usd == pytest.approx(1.4)


def test_cache_tokens_count_in_the_total_the_daily_cap_reads():
    tele = _Telemetry(on_event=None)
    _done(tele, "judge", [_call("gpt-5.4-mini", "openai", 1000, 50, read=800)])
    assert tele.cost_summary().tokens.total == 1050


def test_a_call_without_cache_tokens_has_no_saving():
    events = []
    tele = _Telemetry(on_event=events.append)
    _done(tele, "judge", [_call("gpt-5.4-mini", "openai", 1000, 50)])
    assert events[0].cost.saved_usd is None
    assert events[0].tokens.cached == 0 and events[0].tokens.cache_write == 0
    assert tele.cost_summary().cache_saved_usd is None


def test_an_unpriced_cached_call_leaves_the_saving_unknown():
    tele = _Telemetry(on_event=None)
    _done(tele, "judge", [_call("mystery", "openai", 1000, read=500)])
    assert tele.cost_summary().cache_saved_usd is None


def test_phase_detail_names_the_models_in_call_order():
    events = []
    tele = _Telemetry(on_event=events.append)
    tele.done(
        "a",
        "a",
        {"kept": 1},
        usage_sink=[_call("gpt-5.4-mini", "openai", 10)],
        started=0.0,
        now=lambda: 0.0,
    )
    tele.done(
        "b",
        "b",
        {},
        usage_sink=[
            _call("gpt-5.4", "openai", 10),
            _call("gpt-5.4-mini", "openai", 10),
            _call("gpt-5.4", "openai", 10),
        ],
        started=0.0,
        now=lambda: 0.0,
    )
    tele.done("c", "c", {"n": 3}, usage_sink=[], started=0.0, now=lambda: 0.0)
    assert events[0].detail == {"kept": 1, "model": "gpt-5.4-mini"}
    assert events[1].detail == {"model": "gpt-5.4, gpt-5.4-mini"}
    assert events[2].detail == {"n": 3}


def test_a_refusal_fallback_counts_as_one_llm_call_but_costs_both_attempts():
    tele = _Telemetry(on_event=None)
    first = _call("claude-sonnet-5-5", "anthropic", 1_000_000)
    second = LlmCallUsage(
        "claude-sonnet-5-5",
        "anthropic",
        1_000_000,
        0,
        0,
        1_000_000,
        continues_request=True,
    )
    _done(tele, "judge", [first, second])
    cs = tele.cost_summary()
    assert cs.llm_calls == 1
    assert cs.tokens.prompt == 2_000_000
    assert cs.usd == pytest.approx(4.0)  # sonnet 5.5 input is 2 per Mtok
