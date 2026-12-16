"""A refusing or failing answer model reaches the person in its own words."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from search import routes
from search.core import AnswerModelError
from search.offload import LazySemaphore
from search.wire import SearchRequest

_WORDS = "The AI service is busy. Try again in a few minutes."


def _failing_core() -> MagicMock:
    core = MagicMock()
    core.answer.side_effect = AnswerModelError(_WORDS)
    return core


@pytest.mark.anyio
async def test_the_stream_ends_with_a_model_error_frame_in_its_words() -> None:
    resp = await routes._search_stream(
        SearchRequest(query="when does my passport expire"),
        _failing_core(),
        LazySemaphore(0),
        asker=None,
    )
    lines: list[dict[str, object]] = []
    async for chunk in resp.body_iterator:
        text = chunk.decode() if isinstance(chunk, bytes) else chunk
        lines.extend(json.loads(line) for line in text.splitlines() if line.strip())

    assert lines[-1]["type"] == "error"
    assert lines[-1]["kind"] == "model"
    assert lines[-1]["message"] == _WORDS


@pytest.mark.anyio
async def test_a_plain_search_answers_502_in_its_words(tmp_path: Any) -> None:
    with pytest.raises(HTTPException) as raised:
        await routes._search(
            SearchRequest(query="when does my passport expire"),
            _failing_core(),
            LazySemaphore(0),
            asker=None,
            app_db_path=str(tmp_path / "app.db"),
            api_key_id=None,
            quota=0,
        )

    assert raised.value.status_code == 502
    assert raised.value.detail == _WORDS
