"""Who may read the setup checklist, and the pipeline-tag routes over the real app."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from appdb import config as config_store
from common.config import _SETTINGS_CACHE, _UNCONFIGURED_CACHE
from search.appstate import get_app_state
from tests.integration.accounts_helpers import (
    build_account_client,
    login,
    make_settings,
    open_app_db,
    seed_admin,
    seed_user,
)

_SECRETS = {"PAPERLESS_TOKEN": "pl-test", "OPENAI_API_KEY": "sk-test"}


@pytest.fixture()
def app_db(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = open_app_db(tmp_path)
    path = str(tmp_path / "app.db")
    env = {"APP_DB_PATH": path, "INDEX_DB_PATH": str(tmp_path / "index.db")}
    with patch.dict(os.environ, env, clear=True):
        yield conn
    conn.close()
    _SETTINGS_CACHE.pop(path, None)
    _UNCONFIGURED_CACHE.pop(path, None)


@pytest.fixture()
def client(tmp_path: Path, app_db: sqlite3.Connection) -> TestClient:
    settings = make_settings(tmp_path)
    return build_account_client(settings, app_db, MagicMock())


def _setup_token(client: TestClient) -> str:
    state = get_app_state(Request({"type": "http", "app": client.app}))
    assert state.setup_state.token is not None
    return state.setup_state.token


def test_before_any_user_the_checklist_needs_the_setup_token(
    client: TestClient,
) -> None:
    assert client.get("/api/setup/readiness").status_code == 401
    wrong = client.get("/api/setup/readiness", headers={"X-Setup-Token": "guess"})
    assert wrong.status_code == 401

    response = client.get(
        "/api/setup/readiness", headers={"X-Setup-Token": _setup_token(client)}
    )

    assert response.status_code == 200
    assert response.json()["missing"] == ["PAPERLESS_TOKEN", "OPENAI_API_KEY"]


def test_once_an_admin_exists_only_an_admin_reads_the_checklist(
    client: TestClient, app_db: sqlite3.Connection
) -> None:
    token = _setup_token(client)
    seed_admin(app_db)
    seed_user(app_db, username="member", password="member-password")

    # The setup token no longer opens it.
    by_token = client.get("/api/setup/readiness", headers={"X-Setup-Token": token})
    assert by_token.status_code == 401
    login(client, username="member", password="member-password")
    assert client.get("/api/setup/readiness").status_code == 403

    login(client, username="admin", password="admin-password")
    assert client.get("/api/setup/readiness").status_code == 200


def test_pipeline_tags_wait_for_the_paperless_token(
    client: TestClient, app_db: sqlite3.Connection
) -> None:
    seed_admin(app_db)
    login(client, username="admin", password="admin-password")

    response = client.get("/api/setup/pipeline-tags")

    assert response.status_code == 503
    assert response.json()["code"] == "unconfigured"


@pytest.fixture()
def admin_with_paperless(
    client: TestClient, app_db: sqlite3.Connection
) -> Iterator[MagicMock]:
    """An admin signed in, the secrets saved, and a fake Paperless with two tags."""
    seed_admin(app_db)
    config_store.set_many(app_db, _SECRETS)
    login(client, username="admin", password="admin-password")
    paperless = MagicMock()
    paperless.list_tags.return_value = [
        {"id": 443, "name": "OCR queue"},
        {"id": 444, "name": "OCR done"},
    ]
    paperless.create_tag.return_value = {"id": 600, "name": "OCR error"}
    with patch("search.readiness_routes.PaperlessClient", return_value=paperless):
        yield paperless


def test_pipeline_tags_report_which_configured_ids_exist(
    client: TestClient, admin_with_paperless: MagicMock
) -> None:
    response = client.get("/api/setup/pipeline-tags")

    assert response.status_code == 200
    assert [
        (t["setting"], t["tag_id"], t["exists"]) for t in response.json()["tags"]
    ] == [
        ("PRE_TAG_ID", 443, True),
        ("POST_TAG_ID", 444, True),
        ("ERROR_TAG_ID", 552, False),
    ]


def test_ensuring_an_existing_tag_name_creates_no_duplicate(
    client: TestClient, admin_with_paperless: MagicMock
) -> None:
    response = client.post("/api/setup/tags", json={"name": "  ocr QUEUE "})

    assert response.json() == {"id": 443, "name": "OCR queue", "created": False}
    admin_with_paperless.create_tag.assert_not_called()


def test_ensuring_a_new_tag_name_creates_it(
    client: TestClient, admin_with_paperless: MagicMock
) -> None:
    response = client.post("/api/setup/tags", json={"name": "OCR error"})

    assert response.json() == {"id": 600, "name": "OCR error", "created": True}
    admin_with_paperless.create_tag.assert_called_once_with("OCR error")


def test_an_unreadable_settings_store_is_a_failing_item_not_a_500(
    client: TestClient, app_db: sqlite3.Connection
) -> None:
    seed_admin(app_db)
    login(client, username="admin", password="admin-password")

    with patch(
        "search.readiness_routes.current_settings_or_placeholder",
        side_effect=ValueError("cannot decrypt"),
    ):
        response = client.get("/api/setup/readiness")

    assert response.status_code == 200
    body = response.json()
    assert body["ready"] is False
    config = next(i for i in body["items"] if i["key"] == "configuration")
    assert config["ok"] is False
    assert "cannot decrypt" not in config["message"]
