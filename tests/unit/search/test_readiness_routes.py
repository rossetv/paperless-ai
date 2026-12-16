"""The setup checklist reports each step from the live settings, Paperless and index."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest

from appdb import config as config_store
from appdb.connection import connect
from appdb.schema import ensure_schema
from appdb.users import create as create_user
from common.config import _SETTINGS_CACHE, _UNCONFIGURED_CACHE
from search.readiness_routes import collect_readiness
from store.models import IndexStats

_TAGS = [
    {"id": 443, "name": "ocr-queue"},
    {"id": 444, "name": "ocr-done"},
    {"id": 552, "name": "ocr-error"},
]
_SECRETS = {"PAPERLESS_TOKEN": "pl-test", "OPENAI_API_KEY": "sk-test"}


@pytest.fixture()
def app_db(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    path = str(tmp_path / "app.db")
    conn = connect(path)
    ensure_schema(conn)
    env = {"APP_DB_PATH": path, "INDEX_DB_PATH": str(tmp_path / "index.db")}
    with patch.dict(os.environ, env, clear=True):
        yield conn
    conn.close()
    _SETTINGS_CACHE.pop(path, None)
    _UNCONFIGURED_CACHE.pop(path, None)


def _built_index(model: str = "text-embedding-3-small") -> MagicMock:
    Path(os.environ["INDEX_DB_PATH"]).touch()
    reader = MagicMock()
    reader.get_stats.return_value = IndexStats(
        document_count=3,
        chunk_count=9,
        last_reconcile_at="2026-01-02T03:04:05Z",
        embedding_model=model,
    )
    return reader


def _paperless(
    tags: list[dict[str, object]] | None = None, **kwargs: object
) -> MagicMock:
    client = MagicMock(**kwargs)
    client.list_tags.return_value = _TAGS if tags is None else tags
    return client


def _check(
    conn: sqlite3.Connection, reader: MagicMock, paperless: MagicMock
) -> tuple[bool, dict[str, tuple[bool, str]]]:
    with patch("search.readiness_routes.PaperlessClient", return_value=paperless):
        result = collect_readiness(os.environ["APP_DB_PATH"], conn, reader)
    return result.ready, {i.key: (i.ok, i.message) for i in result.items}


def test_a_fresh_install_lists_every_step_as_left_to_do(
    app_db: sqlite3.Connection,
) -> None:
    paperless = _paperless()

    ready, items = _check(app_db, MagicMock(), paperless)

    assert not ready
    assert {k: ok for k, (ok, _) in items.items()} == {
        "admin": False,
        "paperless_token": False,
        "paperless_reachable": False,
        "pipeline_tags": False,
        "openai_key": False,
        "index_built": False,
        "embeddings_ready": False,
    }
    # Paperless is not called with a placeholder token.
    paperless.ping.assert_not_called()


def test_a_finished_setup_is_ready(app_db: sqlite3.Connection) -> None:
    create_user(app_db, username="admin", password_hash="unused", role="admin")
    config_store.set_many(app_db, _SECRETS)

    ready, items = _check(app_db, _built_index(), _paperless())

    assert ready, items


def test_a_pipeline_tag_missing_in_paperless_is_named(
    app_db: sqlite3.Connection,
) -> None:
    config_store.set_many(app_db, _SECRETS)

    _, items = _check(app_db, _built_index(), _paperless(tags=_TAGS[:2]))

    ok, message = items["pipeline_tags"]
    assert not ok
    assert "Could not read" in message
    assert "552" in message
    assert "ERROR_TAG_ID" not in message


def test_the_first_read_is_described_without_index_jargon(
    app_db: sqlite3.Connection,
) -> None:
    config_store.set_many(app_db, _SECRETS)

    _, items = _check(app_db, MagicMock(), _paperless())

    for key in ("index_built", "embeddings_ready", "pipeline_tags"):
        message = items[key][1].lower()
        assert not any(word in message for word in ("embedding", "sync", "pipeline")), (
            key,
            message,
        )


def test_a_rejected_paperless_token_is_said_plainly(
    app_db: sqlite3.Connection,
) -> None:
    config_store.set_many(app_db, _SECRETS)
    request = httpx.Request("GET", "http://paperless:8000/api/")
    rejected = httpx.HTTPStatusError(
        "401", request=request, response=httpx.Response(401, request=request)
    )

    _, items = _check(
        app_db, _built_index(), _paperless(ping=MagicMock(side_effect=rejected))
    )

    ok, message = items["paperless_reachable"]
    assert not ok
    assert "rejected the access token" in message


def test_an_anthropic_step_needs_its_own_key(app_db: sqlite3.Connection) -> None:
    config_store.set_many(app_db, {**_SECRETS, "SEARCH_ANSWER_PROVIDER": "anthropic"})

    _, items = _check(app_db, _built_index(), _paperless())

    assert items["anthropic_key"][0] is False
    assert items["openai_key"][0] is True


@pytest.mark.parametrize(
    "key",
    ["SEARCH_PLANNER_PROVIDER", "SEARCH_READER_PROVIDER", "SEARCH_NOTES_PROVIDER"],
)
def test_a_retired_step_on_anthropic_does_not_ask_for_its_key(
    app_db: sqlite3.Connection, key: str
) -> None:
    config_store.set_many(app_db, {**_SECRETS, key: "anthropic"})

    _, items = _check(app_db, _built_index(), _paperless())

    assert "anthropic_key" not in items


def test_a_hidden_judge_on_anthropic_does_not_ask_for_its_key(
    app_db: sqlite3.Connection,
) -> None:
    config_store.set_many(app_db, {**_SECRETS, "SEARCH_JUDGE_PROVIDER": "anthropic"})

    _, items = _check(app_db, _built_index(), _paperless())

    assert "anthropic_key" not in items


def test_embeddings_from_another_model_are_not_ready(
    app_db: sqlite3.Connection,
) -> None:
    config_store.set_many(app_db, _SECRETS)

    _, items = _check(app_db, _built_index(model="an-older-model"), _paperless())

    assert items["index_built"][0] is True
    assert items["embeddings_ready"][0] is False
