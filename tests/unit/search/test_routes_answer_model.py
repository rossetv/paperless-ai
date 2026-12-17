"""A refusing or failing answer model reaches the person in its own words."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from appdb.connection import connect
from appdb.schema import ensure_schema
from appdb.users import create as create_user
from search import routes
from search.appstate import AppState, attach_app_state
from search.auth import SESSION_COOKIE_NAME
from search.core import AnswerModelError
from search.deps import get_current_user, require_role
from search.offload import LazySemaphore
from search.sessions import begin_session
from search.setup import SetupState
from search.wire import SearchRequest
from tests.helpers.factories import make_search_settings

_WORDS = "The AI service is busy. Try again in a few minutes."


def _failing_core() -> MagicMock:
    core = MagicMock()
    core.answer.side_effect = AnswerModelError(_WORDS, "busy")
    return core


@pytest.mark.anyio
async def test_the_stream_ends_with_a_model_error_frame_saying_which_failure() -> None:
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
    assert lines[-1]["reason"] == "busy"


def test_a_plain_search_answers_502_in_its_words_saying_which_failure(
    tmp_path: Any,
) -> None:
    settings = make_search_settings()
    core = _failing_core()
    core.settings = settings
    app = FastAPI()
    attach_app_state(
        app.state,
        AppState(app_db_path=str(tmp_path / "app.db"), setup_state=SetupState()),
    )
    app.include_router(
        routes.build_api_router(
            settings,
            lambda _path: core,
            MagicMock(),
            require_reader=require_role("readonly"),
            require_member=require_role("member"),
            get_current_user=get_current_user,
            search_semaphore=LazySemaphore(settings.SEARCH_MAX_CONCURRENT),
            current_settings=lambda: settings,
        )
    )
    conn = connect(str(tmp_path / "app.db"))
    try:
        ensure_schema(conn)
        user = create_user(conn, username="sam", password_hash="h", role="readonly")
        token = begin_session(conn, user_id=user.id, ttl_seconds=3600).token
    finally:
        conn.close()
    client = TestClient(app, base_url="https://testserver")
    client.cookies.set(SESSION_COOKIE_NAME, token)

    response = client.post("/api/search", json={"query": "my passport"})

    assert response.status_code == 502
    assert response.json() == {"detail": _WORDS, "reason": "busy"}
