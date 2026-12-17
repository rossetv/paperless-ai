"""The ``/api/conversations`` routes, over a real ``app.db``: a caller reads,
renames and deletes only their own conversations."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from functools import partial

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from appdb import config as config_store
from appdb import conversations
from appdb.connection import connect
from appdb.schema import ensure_schema
from appdb.users import create as create_user
from search.appstate import AppState, attach_app_state
from search.auth import SESSION_COOKIE_NAME
from search.conversation_routes import build_conversation_router
from search.sessions import begin_session
from search.setup import SetupState

_NOON = datetime(2026, 3, 9, 12, 0, tzinfo=timezone.utc)

_RESULT = {
    "answer": "Three letters [doc 7].",
    "sources": [],
    "plan": {"specs": []},
    "stats": {"llm_calls": 2, "latency_ms": 900, "refined": False},
    "trace": {"phases": []},
    "cost": {
        "tokens": {
            "prompt": 10,
            "completion": 5,
            "reasoning": 0,
            "total": 15,
            "cached": 0,
            "cache_write": 0,
        },
        "usd": 0.01,
        "local": False,
        "llm_calls": 2,
    },
    "blocks": [{"type": "figure", "value": "3", "label": "Letters"}],
}


@pytest.fixture(autouse=True)
def _clock(monkeypatch) -> None:
    """The routes read the age at an hour past noon."""
    monkeypatch.setattr(
        conversations,
        "expire",
        partial(conversations.expire, now=_NOON + timedelta(hours=1)),
    )


@pytest.fixture()
def db(tmp_path) -> Iterator[tuple[str, object]]:
    path = str(tmp_path / "app.db")
    conn = connect(path)
    ensure_schema(conn)
    yield path, conn
    conn.close()


def _client(path: str, conn, username: str) -> tuple[TestClient, int]:
    user = create_user(conn, username=username, password_hash="h", role="readonly")
    app = FastAPI()
    attach_app_state(app.state, AppState(app_db_path=path, setup_state=SetupState()))
    app.include_router(build_conversation_router())
    client = TestClient(app, base_url="https://testserver")
    token = begin_session(conn, user_id=user.id, ttl_seconds=3600).token
    client.cookies.set(SESSION_COOKIE_NAME, token)
    return client, user.id


def _conversation(
    conn, user_id: int, *, minutes: int = 0, title=None, days_ago: int = 0
) -> str:
    cid = conversations.create(conn, user_id, now=_NOON - timedelta(days=days_ago))
    turns = [
        {"question": "How many letters?", "answer": "Three.", "result": _RESULT},
        {"question": "From whom?", "answer": "The council."},
    ]
    conversations.save(
        conn,
        cid,
        user_id,
        ["model items"],
        turns,
        title=title,
        now=_NOON + timedelta(minutes=minutes) - timedelta(days=days_ago),
    )
    return cid


def test_the_list_holds_only_the_callers_conversations_newest_first(db) -> None:
    path, conn = db
    client, me = _client(path, conn, "alice")
    _, other = _client(path, conn, "bob")
    older = _conversation(conn, me, minutes=1)
    newer = _conversation(conn, me, minutes=2, title="Council letters")
    _conversation(conn, other, minutes=3)

    response = client.get("/api/conversations")

    assert response.status_code == 200
    listed = response.json()["conversations"]
    assert [(c["id"], c["title"], c["questions"]) for c in listed] == [
        (newer, "Council letters", 2),
        (older, "How many letters?", 2),
    ]
    assert set(listed[0]) == {"id", "title", "questions", "created_at", "updated_at"}
    paged = client.get("/api/conversations", params={"limit": 1, "offset": 1})
    assert [c["id"] for c in paged.json()["conversations"]] == [older]


def test_a_conversation_reads_back_whole_with_no_result_for_an_older_turn(
    db,
) -> None:
    path, conn = db
    client, me = _client(path, conn, "alice")
    cid = _conversation(conn, me, title="Council letters")

    response = client.get(f"/api/conversations/{cid}")

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == cid and body["title"] == "Council letters"
    first, second = body["turns"]
    assert first["question"] == "How many letters?"
    assert first["result"]["answer"] == "Three letters [doc 7]."
    assert first["result"]["blocks"] == _RESULT["blocks"]
    assert first["result"]["cost"]["usd"] == 0.01
    assert second["answer"] == "The council." and second["result"] is None
    assert "items" not in body


def test_a_rename_is_trimmed_and_returns_the_summary(db) -> None:
    path, conn = db
    client, me = _client(path, conn, "alice")
    cid = _conversation(conn, me, title="Council letters")

    response = client.patch(
        f"/api/conversations/{cid}", json={"title": "  Letters   from the council "}
    )

    assert response.status_code == 200
    assert response.json()["title"] == "Letters from the council"
    assert response.json()["questions"] == 2


@pytest.mark.parametrize("title", ["", "   ", "x" * 81])
def test_a_blank_or_too_long_title_is_refused(db, title: str) -> None:
    path, conn = db
    client, me = _client(path, conn, "alice")
    cid = _conversation(conn, me, title="Council letters")

    response = client.patch(f"/api/conversations/{cid}", json={"title": title})

    assert response.status_code == 422
    found = conversations.summary(conn, cid, me)
    assert found is not None and found.title == "Council letters"


def test_delete_answers_204_and_the_conversation_is_gone(db) -> None:
    path, conn = db
    client, me = _client(path, conn, "alice")
    cid = _conversation(conn, me)

    assert client.delete(f"/api/conversations/{cid}").status_code == 204

    assert client.get(f"/api/conversations/{cid}").status_code == 404
    assert client.get("/api/conversations").json() == {"conversations": []}


@pytest.mark.parametrize("owner", ["other", "nobody"])
def test_another_accounts_or_an_unknown_conversation_is_not_found(
    db, owner: str
) -> None:
    path, conn = db
    client, _ = _client(path, conn, "alice")
    _, other = _client(path, conn, "bob")
    cid = _conversation(conn, other, title="Bob's") if owner == "other" else "f00d"

    assert client.get(f"/api/conversations/{cid}").status_code == 404
    renamed = client.patch(f"/api/conversations/{cid}", json={"title": "Mine"})
    assert renamed.status_code == 404
    assert client.delete(f"/api/conversations/{cid}").status_code == 404
    if owner == "other":
        found = conversations.summary(conn, cid, other)
        assert found is not None and found.title == "Bob's"


def test_the_routes_need_a_signed_in_caller(db) -> None:
    path, conn = db
    client, me = _client(path, conn, "alice")
    cid = _conversation(conn, me)
    client.cookies.clear()

    assert client.get("/api/conversations").status_code == 401
    assert client.get(f"/api/conversations/{cid}").status_code == 401
    assert client.delete(f"/api/conversations/{cid}").status_code == 401


def test_the_list_leaves_out_and_deletes_conversations_past_their_age(db) -> None:
    path, conn = db
    client, me = _client(path, conn, "alice")
    _, other = _client(path, conn, "bob")
    kept = _conversation(conn, me, days_ago=6)
    _conversation(conn, me, days_ago=8)
    _conversation(conn, other, days_ago=8)

    response = client.get("/api/conversations")

    assert [c["id"] for c in response.json()["conversations"]] == [kept]
    assert [r[0] for r in conn.execute("SELECT id FROM conversations")] == [kept]


def test_a_conversation_past_its_age_is_not_found(db) -> None:
    path, conn = db
    client, me = _client(path, conn, "alice")
    cid = _conversation(conn, me, days_ago=8)

    assert client.get(f"/api/conversations/{cid}").status_code == 404
    assert conversations.load(conn, cid, me) is None


def test_a_saved_age_applies_to_the_next_request(db) -> None:
    path, conn = db
    client, me = _client(path, conn, "alice")
    cid = _conversation(conn, me, days_ago=40)
    config_store.set_value(conn, "CONVERSATION_RETENTION_DAYS", "0")
    assert client.get(f"/api/conversations/{cid}").status_code == 200

    config_store.set_value(conn, "CONVERSATION_RETENTION_DAYS", "30")

    assert client.get("/api/conversations").json()["conversations"] == []
    assert client.get(f"/api/conversations/{cid}").status_code == 404
