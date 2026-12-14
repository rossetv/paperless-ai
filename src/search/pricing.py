"""Model-price table and the per-call cost calculator.

A local (Ollama) provider prices to $0 with ``local=True``; an unknown model
prices to ``usd=None`` (the UI shows "—") rather than a wrong figure.

Reasoning tokens are a subset of completion tokens (they bill as output), so the
cost uses ``completion`` alone, never completion + reasoning.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from search.models import Cost, TokenUsage


@dataclass(frozen=True, slots=True)
class ModelPrice:
    """USD price per million tokens. A ``None`` cache price means unknown."""

    input_per_mtok: float
    output_per_mtok: float
    cache_read_per_mtok: float | None = None
    cache_write_per_mtok: float | None = None


# OpenAI list prices, USD per 1M tokens — Standard tier, short context
# (https://openai.com/api/pricing), all rows confirmed on 2026-11-23. Ollama
# models are absent: the provider check prices them as free.
#
# Claude rows carry cache read and write prices; OpenAI rows carry the cached
# input price only (OpenAI does not bill cache writes).
#
# Claude rows built here use Anthropic's standard 5-minute cache ratios: read
# 0.1x, write 1.25x input. Models with other published rates are written out.
def _claude_price(input_per_mtok: float, output_per_mtok: float) -> ModelPrice:
    return ModelPrice(
        input_per_mtok,
        output_per_mtok,
        input_per_mtok * 0.1,
        input_per_mtok * 1.25,
    )


# The search path never uses Flex, so Flex pricing is not modelled either.
MODEL_PRICES: dict[str, ModelPrice] = {
    "gpt-6.2-sol": ModelPrice(
        input_per_mtok=2.0, output_per_mtok=10.0, cache_read_per_mtok=0.1
    ),
    "gpt-6.1-terra": ModelPrice(
        input_per_mtok=1.0, output_per_mtok=5.0, cache_read_per_mtok=0.05
    ),
    "gpt-6-luna": ModelPrice(
        input_per_mtok=0.1, output_per_mtok=0.5, cache_read_per_mtok=0.01
    ),
    "gpt-5.6-sol": ModelPrice(
        input_per_mtok=4.0, output_per_mtok=20.0, cache_read_per_mtok=0.5
    ),
    "gpt-5.6-terra": ModelPrice(
        input_per_mtok=2.0, output_per_mtok=12.0, cache_read_per_mtok=0.2
    ),
    "gpt-5.6-luna": ModelPrice(
        input_per_mtok=0.2, output_per_mtok=1.2, cache_read_per_mtok=0.02
    ),
    "gpt-5.5": ModelPrice(
        input_per_mtok=5.0, output_per_mtok=30.0, cache_read_per_mtok=0.5
    ),
    "gpt-5.4": ModelPrice(
        input_per_mtok=2.5, output_per_mtok=15.0, cache_read_per_mtok=0.25
    ),
    "gpt-5.4-mini": ModelPrice(
        input_per_mtok=0.75, output_per_mtok=4.5, cache_read_per_mtok=0.075
    ),
    "gpt-5.4-nano": ModelPrice(
        input_per_mtok=0.2, output_per_mtok=1.25, cache_read_per_mtok=0.02
    ),
    "claude-fable-5-2": ModelPrice(8.0, 40.0, 0.2, 10.0),
    "claude-opus-5-5": ModelPrice(4.0, 20.0, 0.2, 5.0),
    "claude-sonnet-5-5": ModelPrice(2.0, 10.0, 0.1, 2.5),
    "claude-haiku-5-5": ModelPrice(0.1, 0.5, 0.01, 0.125),
    "claude-fable-5-1": ModelPrice(10.0, 50.0, 0.25, 12.5),
    "claude-fable-5": _claude_price(10.0, 50.0),
    "claude-opus-5": _claude_price(5.0, 25.0),
    "claude-opus-4-8": _claude_price(5.0, 25.0),
    "claude-opus-4-7": _claude_price(5.0, 25.0),
    "claude-opus-4-6": _claude_price(5.0, 25.0),
    "claude-sonnet-5": _claude_price(2.0, 10.0),
    "claude-sonnet-4-6": _claude_price(3.0, 15.0),
    "claude-haiku-4-5": _claude_price(1.0, 5.0),
    "claude-haiku-4-5-20251001": _claude_price(1.0, 5.0),
}

# When MODEL_PRICES was last confirmed; the price book stamps its bundled seed
# with it. Update it together with the table.
SEED_PRICES_AS_OF: str = "2026-12-14"


def price_call(
    model: str,
    provider: str,
    usage: TokenUsage,
    *,
    table: Mapping[str, ModelPrice],
) -> Cost:
    """Price one call's *usage*. Local provider → $0/local; unknown model → None.

    *provider* is the endpoint that served this call, so a mixed-provider query
    prices each call correctly. ``table`` has no default so a caller cannot
    silently price against the bundled seed instead of the live price book.
    """
    if provider == "ollama":
        return Cost(usd=0.0, local=True)
    price = table.get(model)
    if price is None:
        return Cost(usd=None, local=False)
    per_tok = 1 / 1_000_000
    read_price = (
        price.input_per_mtok
        if price.cache_read_per_mtok is None
        else price.cache_read_per_mtok
    )
    write_price = price.cache_write_per_mtok
    if write_price is None:
        write_price = price.input_per_mtok * (1.25 if provider == "anthropic" else 1.0)
    plain = usage.prompt - usage.cached - usage.cache_write
    usd = per_tok * (
        plain * price.input_per_mtok
        + usage.cached * read_price
        + usage.cache_write * write_price
        + usage.completion * price.output_per_mtok
    )
    if not (usage.cached or usage.cache_write):
        return Cost(usd=usd, local=False)
    # Net of the write premium, so it can be negative.
    saved = per_tok * (
        usage.cached * (price.input_per_mtok - read_price)
        - usage.cache_write * (write_price - price.input_per_mtok)
    )
    return Cost(usd=usd, local=False, saved_usd=saved)
