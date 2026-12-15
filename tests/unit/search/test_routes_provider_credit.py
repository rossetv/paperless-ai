"""An AI account out of credit reaches the person as its own error."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from search import routes
from search.errors import ProviderOutOfCreditError
from search.offload import LazySemaphore
from search.wire import SearchRequest


def _refused_core() -> MagicMock:
    core = MagicMock()
    core.answer.side_effect = ProviderOutOfCreditError()
    return core


async def _lines(resp: Any) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    async for chunk in resp.body_iterator:
        text = chunk.decode() if isinstance(chunk, bytes) else chunk
        out.extend(json.loads(line) for line in text.splitlines() if line.strip())
    return out


@pytest.mark.anyio
async def test_the_stream_ends_with_a_provider_error_frame() -> None:
    resp = await routes._search_stream(
        SearchRequest(query="when does my passport expire"),
        _refused_core(),
        LazySemaphore(0),
        asker=None,
    )
    last = (await _lines(resp))[-1]

    assert last["type"] == "error"
    assert last["kind"] == "provider"
    assert "out of credit" in str(last["message"])


@pytest.mark.anyio
async def test_a_plain_search_answers_502_naming_the_empty_account(
    tmp_path: Any,
) -> None:
    with pytest.raises(HTTPException) as raised:
        await routes._search(
            SearchRequest(query="when does my passport expire"),
            _refused_core(),
            LazySemaphore(0),
            asker=None,
            app_db_path=str(tmp_path / "app.db"),
            api_key_id=None,
            quota=0,
        )

    assert raised.value.status_code == 502
    assert "out of credit" in str(raised.value.detail)
