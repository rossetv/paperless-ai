"""An answer call's tries share one deadline."""

from __future__ import annotations

import time
from typing import Any

from tests.helpers.factories import make_search_settings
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
