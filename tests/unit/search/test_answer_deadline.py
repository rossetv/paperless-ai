"""An answer call's tries share one deadline."""

from __future__ import annotations

import time
from typing import Any

from search.core import _ANSWER_FLOOR_S, _answer_deadline
from search.facts import aggregate
from tests.helpers.factories import make_retrieved_chunk, make_search_settings
from tests.unit.search.conftest import build_synthesizer


def _tries(deadline: float | None, models: list[str]) -> list[dict[str, Any]]:
    synthesizer = build_synthesizer(make_search_settings(), "unused")
    tried: list[dict[str, Any]] = []

    def refuse(params: dict[str, Any], _model: str, **_: Any) -> None:
        tried.append(params)

    synthesizer._create_with_compat = refuse  # type: ignore[method-assign]
    synthesizer._complete_with_model_fallback(
        primary_model=models[0],
        fallback_models=models[1:],
        messages=[],
        log_event_prefix="test",
        timeout=120,
        deadline=deadline,
    )
    return tried


def test_no_further_model_is_tried_once_the_deadline_has_passed():
    tried = _tries(time.monotonic() - 1, ["a", "b", "c"])

    assert [p["model"] for p in tried] == ["a"]


def test_every_try_is_held_to_what_is_left_of_the_deadline():
    tried = _tries(time.monotonic() + 30, ["a", "b"])

    assert tried and all(p["timeout"] <= 30 for p in tried)


def test_without_a_deadline_the_tries_keep_their_own_timeout():
    tried = _tries(None, ["a", "b"])

    assert [p["timeout"] for p in tried] == [120, 120]


def test_a_try_keeps_its_own_timeout_when_the_deadline_is_further_off():
    tried = _tries(time.monotonic() + 300, ["a"])

    assert [p["timeout"] for p in tried] == [120]


def _sent_timeouts(answer: Any) -> list[float]:
    synthesizer = build_synthesizer(make_search_settings(), "unused")
    tried: list[dict[str, Any]] = []

    def refuse(params: dict[str, Any], _model: str, **_: Any) -> None:
        tried.append(params)

    synthesizer._create_with_compat = refuse  # type: ignore[method-assign]
    answer(synthesizer, time.monotonic() + 5)
    return [p["timeout"] for p in tried]


def test_a_lookup_answer_holds_its_tries_to_the_deadline():
    timeouts = _sent_timeouts(
        lambda s, deadline: s.synthesise(
            "When did I last pay?",
            [make_retrieved_chunk(chunk_id=1, document_id=1, text="Paid 3 May")],
            mode="final",
            deadline=deadline,
        )
    )

    assert timeouts and all(t <= 5 for t in timeouts)


def test_a_set_answer_holds_its_tries_to_the_deadline():
    facts = aggregate([], [], intent="total", fields=(), measure="amount")
    timeouts = _sent_timeouts(
        lambda s, deadline: s.write_set_answer(
            "How much on gas?", facts, deadline=deadline
        )
    )

    assert timeouts and all(t <= 5 for t in timeouts)


def test_an_answer_past_the_cap_still_gets_the_floor():
    now = time.monotonic()

    assert _answer_deadline(now - 10) >= now + _ANSWER_FLOOR_S


def test_an_answer_with_time_to_spare_keeps_the_cap():
    cap = time.monotonic() + 600

    assert _answer_deadline(cap) == cap
