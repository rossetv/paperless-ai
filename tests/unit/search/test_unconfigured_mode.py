"""A server started before its secrets are saved serves setup and refuses search."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from appdb import config as config_store
from appdb.connection import connect
from common.config import (
    _SETTINGS_CACHE,
    _UNCONFIGURED_CACHE,
    Settings,
    current_settings_or_placeholder,
)
from search.api import _reset_core_cache_for_test, create_app

_UNSET = ["PAPERLESS_TOKEN", "OPENAI_API_KEY"]


@pytest.fixture()
def placeholder_settings(tmp_path: Path) -> Iterator[Settings]:
    """Settings as the server boots them with no secret set anywhere."""
    app_db = str(tmp_path / "app.db")
    env = {"APP_DB_PATH": app_db, "INDEX_DB_PATH": str(tmp_path / "index.db")}
    with patch.dict(os.environ, env, clear=True):
        settings, missing = current_settings_or_placeholder(app_db)
        assert missing == _UNSET
        yield settings
    _SETTINGS_CACHE.pop(app_db, None)
    _UNCONFIGURED_CACHE.pop(app_db, None)
    _reset_core_cache_for_test()


@pytest.fixture()
def client(placeholder_settings: Settings) -> TestClient:
    return TestClient(create_app(placeholder_settings), raise_server_exceptions=False)


def _save_secrets(app_db_path: str) -> None:
    conn = connect(app_db_path)
    try:
        config_store.set_many(
            conn, {"PAPERLESS_TOKEN": "pl-test", "OPENAI_API_KEY": "sk-test"}
        )
    finally:
        conn.close()


def test_healthz_is_healthy_and_says_unconfigured(client: TestClient) -> None:
    response = client.get("/api/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "unconfigured", "missing": _UNSET}


@pytest.mark.parametrize(
    ("method", "path"),
    [("POST", "/api/search"), ("POST", "/api/search/stream"), ("POST", "/mcp")],
)
def test_search_and_mcp_answer_503_naming_the_unset_secrets(
    client: TestClient, method: str, path: str
) -> None:
    response = client.request(method, path, json={"query": "electricity bill"})

    assert response.status_code == 503
    assert response.json()["code"] == "unconfigured"
    assert response.json()["missing"] == _UNSET


def test_setup_is_served_while_unconfigured(client: TestClient) -> None:
    response = client.get("/api/setup/status")

    assert response.status_code == 200
    assert response.json() == {
        "needed": True,
        "sso": {"enabled": False, "logoutUrl": None},
    }


def test_saving_the_secrets_lifts_the_gate_without_a_restart(
    client: TestClient, placeholder_settings: Settings
) -> None:
    _save_secrets(placeholder_settings.APP_DB_PATH)

    response = client.get("/api/healthz")

    # No index has been built in this test, so the real check now answers.
    assert response.json() == {"status": "index-not-ready"}
