"""Tests for search.pricing — the model-price table and per-call cost calculator."""

import re

import pytest

from search.models import Cost, TokenUsage
from search.pricing import (
    MODEL_PRICES,
    SEED_PRICES_AS_OF,
    ModelPrice,
    price_call,
)


def test_prices_a_known_openai_model():
    # input 1.0 $/Mtok, output 4.0 $/Mtok hypothetical
    price = ModelPrice(input_per_mtok=1.0, output_per_mtok=4.0)
    usage = TokenUsage(
        prompt=1_000_000, completion=500_000, reasoning=100_000, total=1_500_000
    )
    # cost = 1.0 + 0.5*4.0 = 3.0; reasoning is INSIDE completion, not added
    got = price_call("m", "openai", usage, table={"m": price})
    assert got == Cost(usd=3.0, local=False)


def test_ollama_is_local_zero():
    got = price_call("gemma3:12b", "ollama", TokenUsage(10, 20, 0, 30), table={})
    assert got == Cost(usd=0.0, local=True)


def test_unknown_openai_model_is_unpriced():
    got = price_call("mystery", "openai", TokenUsage(10, 20, 0, 30), table={})
    assert got == Cost(usd=None, local=False)


def test_default_table_is_populated_and_typed():
    assert isinstance(MODEL_PRICES, dict)
    assert all(isinstance(v, ModelPrice) for v in MODEL_PRICES.values())


def test_seed_prices_as_of_is_an_iso_date():
    """The seed as-of date is a YYYY-MM-DD string the price book can stamp."""
    assert isinstance(SEED_PRICES_AS_OF, str)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", SEED_PRICES_AS_OF)


@pytest.mark.parametrize(
    ("model", "input_rate", "output_rate"),
    [
        ("gpt-6.2-sol", 2.0, 10.0),
        ("gpt-6.1-terra", 1.0, 5.0),
        ("gpt-6-luna", 0.1, 0.5),
    ],
)
def test_gpt6_family_is_priced(model, input_rate, output_rate):
    price = MODEL_PRICES[model]
    assert price.input_per_mtok == input_rate
    assert price.output_per_mtok == output_rate


_OPENAI = ModelPrice(input_per_mtok=2.0, output_per_mtok=10.0, cache_read_per_mtok=0.2)
_CLAUDE = ModelPrice(
    input_per_mtok=4.0,
    output_per_mtok=20.0,
    cache_read_per_mtok=0.4,
    cache_write_per_mtok=5.0,
)


def _usage(prompt: int, completion: int = 0, cached: int = 0, cache_write: int = 0):
    return TokenUsage(
        prompt,
        completion,
        0,
        prompt + completion,
        cached=cached,
        cache_write=cache_write,
    )


def test_openai_cached_tokens_bill_at_the_cache_read_price():
    got = price_call(
        "m", "openai", _usage(1_000_000, 100_000, cached=600_000), table={"m": _OPENAI}
    )
    # 0.4*2.0 + 0.6*0.2 + 0.1*10.0
    assert got.usd == pytest.approx(1.92)
    assert got.saved_usd == pytest.approx(0.6 * (2.0 - 0.2))


def test_claude_cache_reads_and_writes_bill_at_their_own_prices():
    got = price_call(
        "m",
        "anthropic",
        _usage(1_000_000, 0, cached=500_000, cache_write=200_000),
        table={"m": _CLAUDE},
    )
    # 0.3*4.0 + 0.5*0.4 + 0.2*5.0
    assert got.usd == pytest.approx(2.4)


def test_saved_is_net_of_the_write_premium_and_can_be_negative():
    got = price_call(
        "m", "anthropic", _usage(1_000_000, cache_write=1_000_000), table={"m": _CLAUDE}
    )
    assert got.saved_usd == pytest.approx(-1.0)
    assert got.usd == pytest.approx(5.0)


def test_unknown_cache_read_price_falls_back_to_input_price():
    price = ModelPrice(input_per_mtok=2.0, output_per_mtok=10.0)
    got = price_call(
        "m", "openai", _usage(1_000_000, cached=500_000), table={"m": price}
    )
    assert got.usd == pytest.approx(2.0)
    assert got.saved_usd == pytest.approx(0.0)


def test_unknown_cache_write_price_is_a_quarter_over_input_for_anthropic_only():
    price = ModelPrice(input_per_mtok=4.0, output_per_mtok=20.0)
    usage = _usage(1_000_000, cache_write=1_000_000)
    claude = price_call("m", "anthropic", usage, table={"m": price})
    other = price_call("m", "openai", usage, table={"m": price})
    assert claude.usd == pytest.approx(5.0)
    assert other.usd == pytest.approx(4.0)


def test_no_cache_tokens_prices_exactly_as_before_with_no_saving():
    got = price_call("m", "anthropic", _usage(1_000_000, 100_000), table={"m": _CLAUDE})
    assert got == Cost(usd=pytest.approx(6.0), local=False)


def test_unpriced_model_stays_unknown_even_with_cache_tokens():
    got = price_call("zzz", "anthropic", _usage(10, cached=5), table={})
    assert got == Cost(usd=None, local=False)


def test_seed_table_prices_the_claude_models_and_openai_cache_reads():
    for model in (
        "claude-fable-5-2",
        "claude-opus-5-5",
        "claude-sonnet-5-5",
        "claude-haiku-5-5",
    ):
        assert MODEL_PRICES[model].cache_write_per_mtok is not None
    assert MODEL_PRICES["gpt-5.5"].cache_read_per_mtok == 0.5


@pytest.mark.parametrize(
    ("model", "input_rate", "output_rate"),
    [
        ("claude-fable-5", 10.0, 50.0),
        ("claude-opus-5", 5.0, 25.0),
        ("claude-opus-4-8", 5.0, 25.0),
        ("claude-opus-4-7", 5.0, 25.0),
        ("claude-opus-4-6", 5.0, 25.0),
        ("claude-sonnet-5", 2.0, 10.0),
        ("claude-sonnet-4-6", 3.0, 15.0),
        ("claude-haiku-4-5", 1.0, 5.0),
        ("claude-haiku-4-5-20251001", 1.0, 5.0),
    ],
)
def test_reachable_claude_models_are_priced_with_standard_cache_ratios(
    model, input_rate, output_rate
):
    price = MODEL_PRICES[model]
    assert (price.input_per_mtok, price.output_per_mtok) == (input_rate, output_rate)
    assert price.cache_read_per_mtok == pytest.approx(input_rate * 0.1)
    assert price.cache_write_per_mtok == pytest.approx(input_rate * 1.25)


def test_fable_5_1_cache_reads_use_the_published_rate():
    price = MODEL_PRICES["claude-fable-5-1"]
    assert (price.input_per_mtok, price.output_per_mtok) == (10.0, 50.0)
    assert (price.cache_read_per_mtok, price.cache_write_per_mtok) == (0.25, 12.5)


def test_a_fallback_answer_from_sonnet_5_gets_a_cost():
    usage = TokenUsage(1_000_000, 1_000_000, 0, 2_000_000)
    got = price_call("claude-sonnet-5", "anthropic", usage, table=MODEL_PRICES)
    assert got.usd == pytest.approx(12.0)
