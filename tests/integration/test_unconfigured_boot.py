"""A first start with no secrets boots the server and leads through setup.

Runs the real entry point with an empty environment, then drives the app it
would serve: create the admin with the logged setup token, save the secrets in
Settings, and see the server leave unconfigured mode without a restart.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request

from common.config import _SETTINGS_CACHE, _UNCONFIGURED_CACHE
from search.api import _reset_core_cache_for_test, main
from search.appstate import get_app_state


@pytest.fixture()
def booted_app(tmp_path: Path) -> Iterator[FastAPI]:
    """The app ``main()`` hands to uvicorn when no secret is set anywhere."""
    app_db = str(tmp_path / "app.db")
    env = {
        "APP_DB_PATH": app_db,
        "INDEX_DB_PATH": str(tmp_path / "index.db"),
        "SEARCH_SERVER_PORT": "18080",
    }
    with (
        patch.dict(os.environ, env, clear=True),
        patch("common.bootstrap.register_signal_handlers"),
        patch("common.bootstrap.configure_logging"),
        patch("search.api.uvicorn.run") as run,
    ):
        main()
        yield run.call_args.args[0]
    _SETTINGS_CACHE.pop(app_db, None)
    _UNCONFIGURED_CACHE.pop(app_db, None)
    _reset_core_cache_for_test()


def _setup_token(app: FastAPI) -> str:
    token = get_app_state(Request({"type": "http", "app": app})).setup_state.token
    assert token is not None
    return token


def test_first_start_serves_setup_then_settings_then_leaves_unconfigured_mode(
    booted_app: FastAPI,
) -> None:
    client = TestClient(
        booted_app, raise_server_exceptions=False, base_url="https://testserver"
    )
    assert client.get("/api/healthz").json()["status"] == "unconfigured"

    created = client.post(
        "/api/setup",
        json={
            "token": _setup_token(booted_app),
            "username": "admin",
            "password": "a-long-admin-password",
        },
    )
    assert created.status_code == 201

    # A route that needs the search core says what is missing, not a 500.
    documents = client.get("/api/documents")
    assert documents.status_code == 503
    assert documents.json()["missing"] == ["PAPERLESS_TOKEN", "OPENAI_API_KEY"]

    saved = client.put(
        "/api/settings",
        json={"changes": {"PAPERLESS_TOKEN": "pl-test", "OPENAI_API_KEY": "sk-test"}},
    )
    assert saved.status_code == 200

    assert client.get("/api/healthz").json() == {"status": "index-not-ready"}
