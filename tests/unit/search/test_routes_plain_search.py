"""The plain (non-streaming) search's time ceiling and its stop when the caller goes."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from search import routes
from search.offload import LazySemaphore
from search.wire import SearchRequest
from tests.helpers.factories import make_search_result


def _core(asked: list[bool]) -> MagicMock:
    core = MagicMock()

    def answer(*, should_stop: Any = None, **_kwargs: Any) -> Any:
        asked.append(should_stop is not None and should_stop())
        return make_search_result()

    core.answer.side_effect = answer
    return core


async def _search(core: MagicMock, tmp_path: Any, gone: bool) -> None:
    async def is_disconnected() -> bool:
        return gone

    await routes._search(
        SearchRequest(query="when does my passport expire"),
        core,
        LazySemaphore(0),
        asker=None,
        app_db_path=str(tmp_path / "app.db"),
        api_key_id=None,
        quota=0,
        is_disconnected=is_disconnected,
    )


@pytest.mark.anyio
@pytest.mark.parametrize("gone", [True, False])
async def test_a_plain_search_stops_once_its_caller_has_gone(
    tmp_path: Any, gone: bool
) -> None:
    asked: list[bool] = []
    await _search(_core(asked), tmp_path, gone)

    assert asked == [gone]


@pytest.mark.anyio
async def test_a_plain_search_ends_within_what_a_caller_waits(tmp_path: Any) -> None:
    core = _core([])
    await _search(core, tmp_path, False)

    kwargs = core.answer.call_args.kwargs
    assert kwargs["max_seconds"] + kwargs["answer_seconds"] <= 100
    assert kwargs["answer_seconds"] >= 30
